using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace Assistant.PolicyVerifier
{
    internal static class WindowsInspection
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct FileInformation
        {
            internal uint Attributes, CreationLow, CreationHigh, AccessLow, AccessHigh,
                WriteLow, WriteHigh, Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInformation data);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandle(SafeFileHandle file, StringBuilder path, uint capacity, uint flags);

        internal static string Hash(byte[] data)
        {
            using (var hash = SHA256.Create()) return Hex(hash.ComputeHash(data));
        }

        private static string Hex(byte[] data)
        {
            return BitConverter.ToString(data).Replace("-", "").ToLowerInvariant();
        }

        internal static string HostId()
        {
            using (var hive = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            using (var key = hive.OpenSubKey(@"SOFTWARE\Microsoft\Cryptography", false)) {
                Guid machine;
                if (key == null || !Guid.TryParse(key.GetValue("MachineGuid") as string, out machine))
                    throw new Denied("HOST_UNAVAILABLE");
                return Hash(Program.Utf8.GetBytes("assistant-host-v1:" + machine.ToString("D")));
            }
        }

        internal static void ValidatePath(string path)
        {
            if (path.Length < 4 || path.Length > 512 || path[1] != ':' ||
                path[2] != '\\' || !Path.IsPathRooted(path) ||
                !String.Equals(Path.GetFullPath(path), path, StringComparison.OrdinalIgnoreCase) ||
                path.Substring(2).IndexOf(':') >= 0 || path.Split('\\').Any(
                    part => part.EndsWith(".", StringComparison.Ordinal) || part.EndsWith(" ", StringComparison.Ordinal)))
                throw new Denied("PATH_INVALID");
            for (var parent = new DirectoryInfo(Path.GetDirectoryName(path)); parent != null; parent = parent.Parent) {
                if (!parent.Exists) throw new DirectoryNotFoundException();
                if ((parent.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new Denied("PATH_INVALID");
            }
        }

        internal static FileStream OpenPinned(string path, long maximum)
        {
            ValidatePath(path);
            var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            try {
                FileInformation info;
                var final = new StringBuilder(1024);
                uint length = GetFinalPathNameByHandle(stream.SafeFileHandle, final, (uint)final.Capacity, 0);
                if (length == 0 || length >= final.Capacity ||
                    !String.Equals(final.ToString(), @"\\?\" + path, StringComparison.OrdinalIgnoreCase) ||
                    !GetFileInformationByHandle(stream.SafeFileHandle, out info) ||
                    ((FileAttributes)info.Attributes & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0 ||
                    info.Links != 1 || stream.Length < 1 || stream.Length > maximum)
                    throw new Denied("ARTIFACT_INVALID");
                return stream;
            } catch {
                stream.Dispose();
                throw;
            }
        }

        internal sealed class Fingerprint
        {
            public long length { get; set; }
            public string sha256 { get; set; }
        }

        internal static Fingerprint HashFile(string path)
        {
            using (var stream = OpenPinned(path, 8L * 1024 * 1024 * 1024))
            using (var hash = SHA256.Create()) {
                return new Fingerprint { length = stream.Length, sha256 = Hex(hash.ComputeHash(stream)) };
            }
        }

        internal sealed class ProcessView
        {
            public int pid { get; set; }
            public long created { get; set; }
            public string image_sha256 { get; set; }
            internal string Image;
        }

        internal static ProcessView ObserveProcess(int pid)
        {
            if (pid <= 0) throw new Denied("PROCESS_CHANGED");
            using (var process = Process.GetProcessById(pid)) {
                long created = process.StartTime.ToUniversalTime().ToFileTimeUtc();
                string image = process.MainModule.FileName;
                var fingerprint = HashFile(image);
                if (process.HasExited || process.StartTime.ToUniversalTime().ToFileTimeUtc() != created)
                    throw new Denied("PROCESS_CHANGED");
                return new ProcessView {
                    pid = pid, created = created, Image = image, image_sha256 = fingerprint.sha256
                };
            }
        }

        internal static Dictionary<int, int> ProcessParents()
        {
            var result = new Dictionary<int, int>();
            var options = new EnumerationOptions { Timeout = TimeSpan.FromSeconds(2), ReturnImmediately = true };
            using (var source = new ManagementObjectSearcher(
                new ManagementScope(@"\\.\root\cimv2"), new ObjectQuery(
                    "SELECT ProcessId, ParentProcessId FROM Win32_Process"), options))
            using (var rows = source.Get()) {
                foreach (ManagementObject row in rows) using (row) {
                    result.Add(Convert.ToInt32(row["ProcessId"]), Convert.ToInt32(row["ParentProcessId"]));
                    if (result.Count > 65536) throw new Denied("PROCESS_TREE_UNAVAILABLE");
                }
            }
            return result;
        }

        internal static string CommandDigest(int pid)
        {
            var options = new EnumerationOptions { Timeout = TimeSpan.FromSeconds(2), ReturnImmediately = true };
            using (var source = new ManagementObjectSearcher(
                new ManagementScope(@"\\.\root\cimv2"), new ObjectQuery(
                    "SELECT CommandLine FROM Win32_Process WHERE ProcessId=" +
                    pid.ToString(CultureInfo.InvariantCulture)), options))
            using (var rows = source.Get()) {
                foreach (ManagementObject row in rows) using (row) {
                    var arguments = row["CommandLine"] as string;
                    if (!String.IsNullOrEmpty(arguments) && arguments.Length <= 32768)
                        return Hash(Program.Utf8.GetBytes(arguments));
                }
            }
            throw new Denied("COMMAND_LINE_UNAVAILABLE");
        }

        [DllImport("iphlpapi.dll")]
        private static extern uint GetExtendedTcpTable(IntPtr table, ref uint bytes, bool sort, uint family, int tableClass, uint reserved);

        internal static int OllamaListener()
        {
            var owners = new List<int>();
            foreach (uint family in new uint[] {2, 23}) {
                uint size = 0;
                if (GetExtendedTcpTable(IntPtr.Zero, ref size, false, family, 3, 0) != 122 ||
                    size < 4 || size > 8 * 1024 * 1024)
                    throw new Denied("LISTENER_UNAVAILABLE");
                IntPtr table = Marshal.AllocHGlobal((int)size);
                uint allocated = size;
                try {
                    if (GetExtendedTcpTable(table, ref size, false, family, 3, 0) != 0 ||
                        size > allocated || size < 4)
                        throw new Denied("LISTENER_UNAVAILABLE");
                    int count = Marshal.ReadInt32(table);
                    int rowSize = family == 2 ? 24 : 56;
                    if (count < 0 || 4L + (long)count * rowSize > size)
                        throw new Denied("LISTENER_UNAVAILABLE");
                    for (int i = 0; i < count; i++) {
                        int offset = 4 + i * rowSize;
                        int port = Marshal.ReadInt32(table, offset + (family == 2 ? 8 : 20));
                        int decoded = ((port & 0xff) << 8) | ((port >> 8) & 0xff);
                        if (decoded != 11434) continue;
                        if (family != 2 || Marshal.ReadInt32(table, offset + 4) != 0x0100007f)
                            throw new Denied("LISTENER_NOT_LOOPBACK");
                        owners.Add(Marshal.ReadInt32(table, offset + 20));
                    }
                } finally { Marshal.FreeHGlobal(table); }
            }
            if (owners.Count != 1 || owners[0] <= 0) throw new Denied("LISTENER_UNAVAILABLE");
            return owners[0];
        }

        [StructLayout(LayoutKind.Sequential)] private struct Value { internal uint Type; internal IntPtr Raw; }
        [StructLayout(LayoutKind.Sequential)] private struct Blob { internal uint Size; internal IntPtr Data; }
        [StructLayout(LayoutKind.Sequential)] private struct Condition { internal Guid Key; internal uint Match; internal Value Value; }
        [StructLayout(LayoutKind.Sequential)] private struct Action { internal uint Type; internal Guid Key; }
        [StructLayout(LayoutKind.Explicit)] private struct Context {
            [FieldOffset(0)] internal ulong Raw;
            [FieldOffset(0)] internal Guid Key;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct FilterData
        {
            internal Guid Key;
            internal IntPtr Name, Description;
            internal uint Flags;
            internal IntPtr Provider;
            internal Blob ProviderData;
            internal Guid Layer, Sublayer;
            internal Value Weight;
            internal uint Count;
            internal IntPtr Conditions;
            internal Action Action;
            internal Context Context;
            internal IntPtr Reserved;
            internal ulong Id;
            internal Value EffectiveWeight;
        }

        [DllImport("fwpuclnt.dll")] private static extern uint FwpmEngineOpen0(IntPtr server, uint authentication, IntPtr identity, IntPtr session, out IntPtr engine);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmEngineClose0(IntPtr engine);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterGetByKey0(IntPtr engine, ref Guid key, out IntPtr filter);
        [DllImport("fwpuclnt.dll")] private static extern void FwpmFreeMemory0(ref IntPtr value);

        private static string BlobId(Blob blob)
        {
            if (blob.Size > 65536 || (blob.Size > 0 && blob.Data == IntPtr.Zero))
                throw new Denied("WFP_CONDITION_UNSUPPORTED");
            var bytes = new byte[(int)blob.Size];
            if (blob.Size != 0) Marshal.Copy(blob.Data, bytes, 0, bytes.Length);
            return Hash(bytes);
        }

        private static string ValueId(Value value)
        {
            switch (value.Type) {
                case 0: return "empty";
                case 1: return ((byte)value.Raw.ToInt64()).ToString(CultureInfo.InvariantCulture);
                case 2: return ((ushort)value.Raw.ToInt64()).ToString(CultureInfo.InvariantCulture);
                case 3: return ((uint)value.Raw.ToInt64()).ToString(CultureInfo.InvariantCulture);
                case 4:
                    if (value.Raw == IntPtr.Zero) throw new Denied("WFP_CONDITION_UNSUPPORTED");
                    return ((ulong)Marshal.ReadInt64(value.Raw)).ToString(CultureInfo.InvariantCulture);
                case 12: case 14:
                    if (value.Raw == IntPtr.Zero) throw new Denied("WFP_CONDITION_UNSUPPORTED");
                    return BlobId(Marshal.PtrToStructure<Blob>(value.Raw));
                default: throw new Denied("WFP_CONDITION_UNSUPPORTED");
            }
        }

        internal static string Filter(Guid key)
        {
            IntPtr engine, filter = IntPtr.Zero;
            if (FwpmEngineOpen0(IntPtr.Zero, 10, IntPtr.Zero, IntPtr.Zero, out engine) != 0)
                throw new Denied("WFP_READ_UNAVAILABLE");
            try {
                if (FwpmFilterGetByKey0(engine, ref key, out filter) != 0 || filter == IntPtr.Zero)
                    throw new Denied("WFP_FILTER_UNAVAILABLE");
                var data = Marshal.PtrToStructure<FilterData>(filter);
                if (data.Key != key || data.Count > 64 || (data.Count > 0 && data.Conditions == IntPtr.Zero) ||
                    (data.Flags & 0x20) != 0 || (data.Action.Type != 0x1001 && data.Action.Type != 0x1002))
                    throw new Denied("WFP_FILTER_UNSUPPORTED");
                var conditions = new List<object>();
                for (int i = 0; i < data.Count; i++) {
                    var item = Marshal.PtrToStructure<Condition>(
                        IntPtr.Add(data.Conditions, i * Marshal.SizeOf(typeof(Condition))));
                    conditions.Add(new { item.Key, item.Match, item.Value.Type, value = ValueId(item.Value) });
                }
                var description = new {
                    key, data.Layer, data.Sublayer, data.Flags, data.Action.Type, data.Action.Key,
                    provider = data.Provider == IntPtr.Zero ? Guid.Empty : Marshal.PtrToStructure<Guid>(data.Provider),
                    providerData = BlobId(data.ProviderData),
                    context = (data.Flags & 4) == 0 ? data.Context.Raw.ToString(CultureInfo.InvariantCulture)
                        : data.Context.Key.ToString("D"),
                    weight = ValueId(data.Weight), effectiveWeight = ValueId(data.EffectiveWeight), conditions
                };
                return Hash(Program.Utf8.GetBytes(Program.Json.Serialize(description)));
            } finally {
                if (filter != IntPtr.Zero) FwpmFreeMemory0(ref filter);
                FwpmEngineClose0(engine);
            }
        }
    }
}
