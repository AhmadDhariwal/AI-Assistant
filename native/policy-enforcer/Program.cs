using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

namespace Assistant.PolicyEnforcer
{
    internal static class Program
    {
        private static readonly Guid ProviderKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515701");
        private static readonly Guid SublayerKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515702");

        private static readonly Guid LayerConnectV4 = new Guid("c38d57d1-05a7-4c33-904f-7fbceee60e82");
        private static readonly Guid LayerConnectV6 = new Guid("4a72393b-319f-44bc-84c3-ba54dcb3b6b4");
        private static readonly Guid LayerRecvAcceptV4 = new Guid("e1cd9fe7-f4b5-4273-96c0-592e487b8650");
        private static readonly Guid LayerRecvAcceptV6 = new Guid("a3b42c97-9f04-4672-b87e-cee9c483257f");
        private static readonly Guid LayerListenV4 = new Guid("88bb5dad-76d7-4227-9c71-df0a3ed7be7e");
        private static readonly Guid LayerListenV6 = new Guid("7ac9de24-17dd-4814-b4bd-a9fbc95a321b");

        private static readonly Guid CondAppId = new Guid("d78e1e87-8644-4ea5-9437-d809ecefc971");
        private static readonly Guid CondLocalAddr = new Guid("d9ee00de-c1ef-4617-bfe3-ffd8f5a08957");
        private static readonly Guid CondRemoteAddr = new Guid("b235ae9a-1d64-49b8-a44c-5ff3d9095045");
        private static readonly Guid CondProtocol = new Guid("3971ef2b-623e-4f9a-8cb1-6e79b806b9a7");
        private static readonly Guid CondLocalPort = new Guid("0c1ba1af-5765-453f-af22-a8f791ac775b");
        private static readonly Guid CondRemotePort = new Guid("c35a604d-d22b-4e1a-91b4-68f674ee674b");

        private const uint FwpmProviderFlagPersistent = 0x00000001;
        private const uint FwpmSublayerFlagPersistent = 0x00000001;
        private const uint FwpmFilterFlagPersistent = 0x00000002;
        private const uint FwpActionBlock = 0x1001;
        private const uint FwpActionPermit = 0x1002;
        private const uint FwpMatchEqual = 0;
        private const uint FwpMatchRange = 5;
        private const uint FwpUint8 = 1;
        private const uint FwpUint16 = 2;
        private const uint FwpUint32 = 3;
        private const uint FwpByteBlobType = 12;
        private const uint FwpRangeType = 258;
        private const uint FwpmGenericRead = 0x000200EC;
        private const uint FwpmGenericAll = 0x000F0FFF;
        private const uint DaclSecurityInformation = 4;
        private const uint ErrorNotFound = 0x80320004;
        private const uint FwpESublayerNotFound = 0x80320007;
        private const uint FwpEFilterNotFound = 0x80320003;
        private const uint FwpEProviderNotFound = 0x80320005;

        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer {
            MaxJsonLength = 262144, RecursionLimit = 12
        };
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        [StructLayout(LayoutKind.Sequential)]
        private struct FileInformation
        {
            internal uint Attributes, CreationLow, CreationHigh, AccessLow, AccessHigh,
                WriteLow, WriteHigh, Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }

        [StructLayout(LayoutKind.Sequential)] private struct DisplayData { internal IntPtr Name, Description; }
        [StructLayout(LayoutKind.Sequential)] private struct Blob { internal uint Size; internal IntPtr Data; }
        [StructLayout(LayoutKind.Sequential)] private struct Value { internal uint Type; internal IntPtr Raw; }
        [StructLayout(LayoutKind.Sequential)] private struct RangeValue { internal Value Low, High; }
        [StructLayout(LayoutKind.Sequential)] private struct Condition { internal Guid Key; internal uint Match; internal Value Value; }
        [StructLayout(LayoutKind.Sequential)] private struct Action { internal uint Type; internal Guid Key; }
        [StructLayout(LayoutKind.Explicit)] private struct Context {
            [FieldOffset(0)] internal ulong Raw;
            [FieldOffset(0)] internal Guid Key;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct ProviderData
        {
            internal Guid Key;
            internal DisplayData Display;
            internal uint Flags;
            internal Blob Data;
            internal IntPtr ServiceName;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct SubLayerData
        {
            internal Guid Key;
            internal DisplayData Display;
            internal uint Flags;
            internal IntPtr Provider;
            internal Blob ProviderData;
            internal ushort Weight;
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

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInformation data);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandle(SafeFileHandle file, StringBuilder path, uint capacity, uint flags);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(
            string sddl, uint revision, out IntPtr sd, out uint size);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern uint GetSecurityDescriptorLength(IntPtr sd);

        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr handle);

        [DllImport("fwpuclnt.dll")] private static extern uint FwpmEngineOpen0(IntPtr server, uint auth, IntPtr id, IntPtr session, out IntPtr engine);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmEngineClose0(IntPtr engine);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmTransactionBegin0(IntPtr engine, uint flags);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmTransactionCommit0(IntPtr engine);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmTransactionAbort0(IntPtr engine);
        [DllImport("fwpuclnt.dll", CharSet = CharSet.Unicode)] private static extern uint FwpmGetAppIdFromFileName0(string fileName, out IntPtr appId);
        [DllImport("fwpuclnt.dll")] private static extern void FwpmFreeMemory0(ref IntPtr value);

        [DllImport("fwpuclnt.dll")] private static extern uint FwpmProviderAdd0(IntPtr engine, ref ProviderData provider, IntPtr sd);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmProviderDeleteByKey0(IntPtr engine, ref Guid key);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmSubLayerAdd0(IntPtr engine, ref SubLayerData sublayer, IntPtr sd);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmSubLayerDeleteByKey0(IntPtr engine, ref Guid key);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterAdd0(IntPtr engine, ref FilterData filter, IntPtr sd, out ulong id);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterDeleteByKey0(IntPtr engine, ref Guid key);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineGetSecurityInfo0(
            IntPtr engine, uint securityInfo, out IntPtr owner, out IntPtr group,
            out IntPtr dacl, out IntPtr sacl, out IntPtr sd);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineSetSecurityInfo0(
            IntPtr engine, uint securityInfo, IntPtr owner, IntPtr group, IntPtr dacl, IntPtr sacl);

        [DllImport("fwpuclnt.dll")] private static extern uint FwpmSubLayerCreateEnumHandle0(IntPtr engine, IntPtr template, out IntPtr handle);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmSubLayerEnum0(IntPtr engine, IntPtr handle, uint requested, out IntPtr entries, out uint returned);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmSubLayerDestroyEnumHandle0(IntPtr engine, IntPtr handle);

        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterCreateEnumHandle0(IntPtr engine, IntPtr template, out IntPtr handle);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterEnum0(IntPtr engine, IntPtr handle, uint requested, out IntPtr entries, out uint returned);
        [DllImport("fwpuclnt.dll")] private static extern uint FwpmFilterDestroyEnumHandle0(IntPtr engine, IntPtr handle);

        private sealed class FilterSpec
        {
            internal Guid Key;
            internal string Name;
            internal string Subject;
            internal Guid Layer;
            internal uint Action;
            internal byte Weight;
            internal string BinaryPath;
            internal int Port;
            internal int RangeLow;
            internal int RangeHigh;
            internal bool LoopbackTcp;
            internal bool RemotePort;
        }

        private static string Hash(byte[] data)
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
        }

        private static Guid DeterministicGuid(string name)
        {
            using (var sha = SHA256.Create()) {
                byte[] bytes = sha.ComputeHash(Utf8.GetBytes("ai-assistant-wfp-v1:" + name));
                var guidBytes = new byte[16];
                Array.Copy(bytes, 0, guidBytes, 0, 16);
                guidBytes[6] = (byte)((guidBytes[6] & 0x0F) | 0x50);
                guidBytes[8] = (byte)((guidBytes[8] & 0x3F) | 0x80);
                return new Guid(guidBytes);
            }
        }

        private static string ValidateBinary(string path)
        {
            if (String.IsNullOrEmpty(path) || path.Length < 4 || path.Length > 512 ||
                path[1] != ':' || path[2] != '\\' || !Path.IsPathRooted(path) ||
                !String.Equals(Path.GetFullPath(path), path, StringComparison.OrdinalIgnoreCase) ||
                !path.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("INVALID_BINARY_PATH:" + path);
            for (var parent = new DirectoryInfo(Path.GetDirectoryName(path)); parent != null; parent = parent.Parent) {
                if (!parent.Exists || (parent.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("INVALID_BINARY_PATH:" + path);
            }
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)) {
                FileInformation info;
                var final = new StringBuilder(1024);
                uint len = GetFinalPathNameByHandle(stream.SafeFileHandle, final, (uint)final.Capacity, 0);
                if (len == 0 || len >= final.Capacity ||
                    !String.Equals(final.ToString(), @"\\?\" + path, StringComparison.OrdinalIgnoreCase) ||
                    !GetFileInformationByHandle(stream.SafeFileHandle, out info) ||
                    ((FileAttributes)info.Attributes & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0 ||
                    info.Links != 1 || stream.Length < 1)
                    throw new InvalidOperationException("INVALID_BINARY_FILE:" + path);
            }
            return path;
        }

        private static List<FilterSpec> BuildSpecs(string ollama, string whisper, string sapiHost)
        {
            var specs = new List<FilterSpec>();
            var layers = new[] {
                new { Name = "connect-v4", Guid = LayerConnectV4 },
                new { Name = "connect-v6", Guid = LayerConnectV6 },
                new { Name = "recv-accept-v4", Guid = LayerRecvAcceptV4 },
                new { Name = "recv-accept-v6", Guid = LayerRecvAcceptV6 },
                new { Name = "listen-v4", Guid = LayerListenV4 },
                new { Name = "listen-v6", Guid = LayerListenV6 }
            };
            var binaries = new[] {
                new { Subject = "ollama", Path = ollama },
                new { Subject = "whisper", Path = whisper },
                new { Subject = "sapi_host", Path = sapiHost }
            };
            foreach (var bin in binaries) {
                foreach (var layer in layers) {
                    string id = bin.Subject + "-block-" + layer.Name;
                    specs.Add(new FilterSpec {
                        Key = DeterministicGuid(id), Name = "AI-Assistant " + id,
                        Subject = bin.Subject, Layer = layer.Guid, Action = FwpActionBlock,
                        Weight = 100, BinaryPath = bin.Path
                    });
                }
            }
            // Narrow IPv4 TCP loopback permits for ollama.exe only
            specs.Add(new FilterSpec {
                Key = DeterministicGuid("ollama-permit-listen-11434"),
                Name = "AI-Assistant ollama-permit-listen-11434",
                Subject = "ollama", Layer = LayerListenV4, Action = FwpActionPermit,
                Weight = 200, BinaryPath = ollama, LoopbackTcp = true, Port = 11434
            });
            specs.Add(new FilterSpec {
                Key = DeterministicGuid("ollama-permit-accept-11434"),
                Name = "AI-Assistant ollama-permit-accept-11434",
                Subject = "ollama", Layer = LayerRecvAcceptV4, Action = FwpActionPermit,
                Weight = 200, BinaryPath = ollama, LoopbackTcp = true, Port = 11434
            });
            specs.Add(new FilterSpec {
                Key = DeterministicGuid("ollama-permit-listen-runners"),
                Name = "AI-Assistant ollama-permit-listen-runners",
                Subject = "ollama", Layer = LayerListenV4, Action = FwpActionPermit,
                Weight = 200, BinaryPath = ollama, LoopbackTcp = true, RangeLow = 49152, RangeHigh = 65535
            });
            specs.Add(new FilterSpec {
                Key = DeterministicGuid("ollama-permit-accept-runners"),
                Name = "AI-Assistant ollama-permit-accept-runners",
                Subject = "ollama", Layer = LayerRecvAcceptV4, Action = FwpActionPermit,
                Weight = 200, BinaryPath = ollama, LoopbackTcp = true, RangeLow = 49152, RangeHigh = 65535
            });
            specs.Add(new FilterSpec {
                Key = DeterministicGuid("ollama-permit-connect-runners"),
                Name = "AI-Assistant ollama-permit-connect-runners",
                Subject = "ollama", Layer = LayerConnectV4, Action = FwpActionPermit,
                Weight = 200, BinaryPath = ollama, LoopbackTcp = true, RemotePort = true,
                RangeLow = 49152, RangeHigh = 65535
            });
            return specs;
        }

        private static bool IsAdministrator()
        {
            using (var identity = WindowsIdentity.GetCurrent()) {
                return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
            }
        }

        private static SecurityIdentifier ParseOwnerSid(string raw)
        {
            var sid = new SecurityIdentifier(raw);
            if (!sid.Value.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("INVALID_OWNER_SID");
            return sid;
        }

        private static void CheckRc(uint rc, string op)
        {
            if (rc != 0) throw new InvalidOperationException(op + ":0x" + rc.ToString("x8", CultureInfo.InvariantCulture));
        }

        private static IntPtr BuildObjectSd(SecurityIdentifier ownerSid)
        {
            string sddl = String.Format(
                CultureInfo.InvariantCulture,
                "D:P(A;;0x{0:x8};;;BA)(A;;0x{0:x8};;;SY)(A;;0x{1:x8};;;{2})",
                FwpmGenericAll, FwpmGenericRead, ownerSid.Value);
            IntPtr sd;
            uint len;
            if (!ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1, out sd, out len))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            return sd;
        }

        private static void UpdateEngineReadAccess(IntPtr engine, SecurityIdentifier sid, bool grant)
        {
            IntPtr owner, group, dacl, sacl, sd;
            CheckRc(FwpmEngineGetSecurityInfo0(engine, DaclSecurityInformation, out owner, out group, out dacl, out sacl, out sd),
                "FwpmEngineGetSecurityInfo0");
            try {
                var len = (int)GetSecurityDescriptorLength(sd);
                var bytes = new byte[len];
                Marshal.Copy(sd, bytes, 0, len);
                var managed = new RawSecurityDescriptor(bytes, 0);
                var acl = managed.DiscretionaryAcl ?? new RawAcl(2, 4);
                for (int i = acl.Count - 1; i >= 0; i--) {
                    var ace = acl[i] as CommonAce;
                    if (ace != null && (sid == null
                        ? (ace.SecurityIdentifier.Value.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase) &&
                           ace.AceQualifier == AceQualifier.AccessAllowed &&
                           (uint)ace.AccessMask == FwpmGenericRead)
                        : (ace.SecurityIdentifier.Equals(sid) && (uint)ace.AccessMask == FwpmGenericRead))) {
                        acl.RemoveAce(i);
                    }
                }
                if (grant && sid != null) {
                    acl.InsertAce(acl.Count, new CommonAce(
                        AceFlags.None, AceQualifier.AccessAllowed, unchecked((int)FwpmGenericRead), sid, false, null));
                }
                managed.DiscretionaryAcl = acl;
                var updated = new byte[managed.BinaryLength];
                managed.GetBinaryForm(updated, 0);
                IntPtr unmanagedSd = Marshal.AllocHGlobal(updated.Length);
                try {
                    Marshal.Copy(updated, 0, unmanagedSd, updated.Length);
                    var rawNew = new RawSecurityDescriptor(updated, 0);
                    int daclOffset = updated.Length - rawNew.DiscretionaryAcl.BinaryLength;
                    // Pass DACL pointer extracted via GetSecurityDescriptorDacl or copy DACL bytes directly
                    var daclBytes = new byte[rawNew.DiscretionaryAcl.BinaryLength];
                    rawNew.DiscretionaryAcl.GetBinaryForm(daclBytes, 0);
                    IntPtr unmanagedDacl = Marshal.AllocHGlobal(daclBytes.Length);
                    try {
                        Marshal.Copy(daclBytes, 0, unmanagedDacl, daclBytes.Length);
                        CheckRc(FwpmEngineSetSecurityInfo0(engine, DaclSecurityInformation, IntPtr.Zero, IntPtr.Zero, unmanagedDacl, IntPtr.Zero),
                            "FwpmEngineSetSecurityInfo0");
                    } finally {
                        Marshal.FreeHGlobal(unmanagedDacl);
                    }
                } finally {
                    Marshal.FreeHGlobal(unmanagedSd);
                }
            } finally {
                if (sd != IntPtr.Zero) FwpmFreeMemory0(ref sd);
            }
        }

        private static void DeleteKnownPolicy(IntPtr engine, List<FilterSpec> specs)
        {
            foreach (var spec in specs) {
                Guid k = spec.Key;
                uint rc = FwpmFilterDeleteByKey0(engine, ref k);
                if (rc != 0 && rc != FwpEFilterNotFound && rc != ErrorNotFound)
                    CheckRc(rc, "FwpmFilterDeleteByKey0");
            }
            // Also delete any stray filters inside our sublayer
            IntPtr enumHandle;
            if (FwpmFilterCreateEnumHandle0(engine, IntPtr.Zero, out enumHandle) == 0) {
                try {
                    while (true) {
                        IntPtr entries;
                        uint returned;
                        if (FwpmFilterEnum0(engine, enumHandle, 128, out entries, out returned) != 0 || returned == 0)
                            break;
                        try {
                            for (int i = 0; i < (int)returned; i++) {
                                IntPtr ptr = Marshal.ReadIntPtr(entries, i * IntPtr.Size);
                                var f = Marshal.PtrToStructure<FilterData>(ptr);
                                if (f.Sublayer == SublayerKey) {
                                    Guid fk = f.Key;
                                    FwpmFilterDeleteByKey0(engine, ref fk);
                                }
                            }
                        } finally {
                            FwpmFreeMemory0(ref entries);
                        }
                    }
                } finally {
                    FwpmFilterDestroyEnumHandle0(engine, enumHandle);
                }
            }
            Guid sl = SublayerKey;
            uint slRc = FwpmSubLayerDeleteByKey0(engine, ref sl);
            if (slRc != 0 && slRc != FwpESublayerNotFound && slRc != ErrorNotFound)
                CheckRc(slRc, "FwpmSubLayerDeleteByKey0");
            Guid prov = ProviderKey;
            uint prRc = FwpmProviderDeleteByKey0(engine, ref prov);
            if (prRc != 0 && prRc != FwpEProviderNotFound && prRc != ErrorNotFound)
                CheckRc(prRc, "FwpmProviderDeleteByKey0");
        }

        private static void AddFilter(IntPtr engine, FilterSpec spec, IntPtr sd)
        {
            IntPtr appBlobPtr;
            CheckRc(FwpmGetAppIdFromFileName0(spec.BinaryPath, out appBlobPtr), "FwpmGetAppIdFromFileName0");
            var allocs = new List<IntPtr>();
            try {
                var conds = new List<Condition>();
                conds.Add(new Condition {
                    Key = CondAppId, Match = FwpMatchEqual,
                    Value = new Value { Type = FwpByteBlobType, Raw = appBlobPtr }
                });
                if (spec.LoopbackTcp) {
                    conds.Add(new Condition {
                        Key = CondProtocol, Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint8, Raw = (IntPtr)6 }
                    });
                    conds.Add(new Condition {
                        Key = CondLocalAddr, Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint32, Raw = (IntPtr)0x7F000001L }
                    });
                    if (spec.Layer != LayerListenV4) {
                        conds.Add(new Condition {
                            Key = CondRemoteAddr, Match = FwpMatchEqual,
                            Value = new Value { Type = FwpUint32, Raw = (IntPtr)0x7F000001L }
                        });
                    }
                    Guid portField = spec.RemotePort ? CondRemotePort : CondLocalPort;
                    if (spec.Port > 0) {
                        conds.Add(new Condition {
                            Key = portField, Match = FwpMatchEqual,
                            Value = new Value { Type = FwpUint16, Raw = (IntPtr)spec.Port }
                        });
                    } else {
                        var range = new RangeValue {
                            Low = new Value { Type = FwpUint16, Raw = (IntPtr)spec.RangeLow },
                            High = new Value { Type = FwpUint16, Raw = (IntPtr)spec.RangeHigh }
                        };
                        IntPtr rangePtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(RangeValue)));
                        allocs.Add(rangePtr);
                        Marshal.StructureToPtr(range, rangePtr, false);
                        conds.Add(new Condition {
                            Key = portField, Match = FwpMatchRange,
                            Value = new Value { Type = FwpRangeType, Raw = rangePtr }
                        });
                    }
                }
                int condSize = Marshal.SizeOf(typeof(Condition));
                IntPtr condArray = Marshal.AllocHGlobal(condSize * conds.Count);
                allocs.Add(condArray);
                for (int i = 0; i < conds.Count; i++)
                    Marshal.StructureToPtr(conds[i], IntPtr.Add(condArray, i * condSize), false);

                IntPtr namePtr = Marshal.StringToHGlobalUni(spec.Name);
                allocs.Add(namePtr);
                IntPtr provPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Guid)));
                allocs.Add(provPtr);
                Marshal.StructureToPtr(ProviderKey, provPtr, false);

                var filter = new FilterData {
                    Key = spec.Key,
                    Name = namePtr,
                    Description = namePtr,
                    Flags = FwpmFilterFlagPersistent,
                    Provider = provPtr,
                    Layer = spec.Layer,
                    Sublayer = SublayerKey,
                    Weight = new Value { Type = FwpUint8, Raw = (IntPtr)spec.Weight },
                    Count = (uint)conds.Count,
                    Conditions = condArray,
                    Action = new Action { Type = spec.Action, Key = Guid.Empty }
                };
                ulong id;
                CheckRc(FwpmFilterAdd0(engine, ref filter, sd, out id), "FwpmFilterAdd0(" + spec.Name + ")");
            } finally {
                if (appBlobPtr != IntPtr.Zero) FwpmFreeMemory0(ref appBlobPtr);
                foreach (var ptr in allocs) Marshal.FreeHGlobal(ptr);
            }
        }

        private static Dictionary<string, string> ParseArgs(string[] args, out string mode)
        {
            if (args.Length < 1) throw new InvalidOperationException("USAGE");
            mode = args[0];
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            for (int i = 1; i < args.Length; i++) {
                if (!args[i].StartsWith("--", StringComparison.Ordinal) || i + 1 >= args.Length)
                    throw new InvalidOperationException("USAGE");
                map[args[i].Substring(2)] = args[++i];
            }
            return map;
        }

        private static string Req(Dictionary<string, string> map, string key)
        {
            string val;
            if (!map.TryGetValue(key, out val) || String.IsNullOrEmpty(val))
                throw new InvalidOperationException("MISSING_ARG:" + key);
            return val;
        }

        private static int Main(string[] args)
        {
            try {
                string mode;
                var map = ParseArgs(args, out mode);
                if (mode == "--describe-plan-v1") {
                    string ollama = ValidateBinary(Req(map, "ollama"));
                    string whisper = ValidateBinary(Req(map, "whisper"));
                    string sapiHost = ValidateBinary(Req(map, "sapi-host"));
                    var sid = ParseOwnerSid(Req(map, "owner-sid"));
                    var specs = BuildSpecs(ollama, whisper, sapiHost);
                    var plan = new {
                        schema = 1,
                        provider_key = ProviderKey.ToString("D"),
                        sublayer_key = SublayerKey.ToString("D"),
                        sublayer_weight = 65535,
                        owner_sid = sid.Value,
                        filter_count = specs.Count,
                        filters = specs.Select(s => new {
                            key = s.Key.ToString("D"),
                            name = s.Name,
                            subject = s.Subject,
                            layer = s.Layer.ToString("D"),
                            action = s.Action == FwpActionPermit ? "permit" : "block",
                            weight = (int)s.Weight,
                            port = s.Port,
                            range_low = s.RangeLow,
                            range_high = s.RangeHigh,
                            loopback_tcp = s.LoopbackTcp
                        }).ToArray()
                    };
                    Console.WriteLine(Json.Serialize(plan));
                    return 0;
                }
                if (mode == "--remove-policy-v1") {
                    if (!IsAdministrator()) throw new InvalidOperationException("ADMINISTRATOR_REQUIRED");
                    SecurityIdentifier sid = null;
                    string rawSid;
                    if (map.TryGetValue("owner-sid", out rawSid) && !String.IsNullOrEmpty(rawSid))
                        sid = ParseOwnerSid(rawSid);
                    var specs = BuildSpecs("C:\\dummy.exe", "C:\\dummy.exe", "C:\\dummy.exe");
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, 10, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    try {
                        CheckRc(FwpmTransactionBegin0(engine, 0), "FwpmTransactionBegin0");
                        try {
                            DeleteKnownPolicy(engine, specs);
                            UpdateEngineReadAccess(engine, sid, false);
                            CheckRc(FwpmTransactionCommit0(engine), "FwpmTransactionCommit0");
                        } catch {
                            FwpmTransactionAbort0(engine);
                            throw;
                        }
                    } finally {
                        FwpmEngineClose0(engine);
                    }
                    Console.WriteLine(Json.Serialize(new { removed = true, provider_key = ProviderKey.ToString("D"), sublayer_key = SublayerKey.ToString("D") }));
                    return 0;
                }
                if (mode == "--install-policy-v1") {
                    if (!IsAdministrator()) throw new InvalidOperationException("ADMINISTRATOR_REQUIRED");
                    string ollama = ValidateBinary(Req(map, "ollama"));
                    string whisper = ValidateBinary(Req(map, "whisper"));
                    string sapiHost = ValidateBinary(Req(map, "sapi-host"));
                    var sid = ParseOwnerSid(Req(map, "owner-sid"));
                    var specs = BuildSpecs(ollama, whisper, sapiHost);
                    IntPtr sd = BuildObjectSd(sid);
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, 10, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    try {
                        long installFileTime = DateTime.UtcNow.ToFileTimeUtc();
                        byte[] timeBytes = BitConverter.GetBytes(installFileTime);
                        CheckRc(FwpmTransactionBegin0(engine, 0), "FwpmTransactionBegin0");
                        IntPtr timePtr = Marshal.AllocHGlobal(timeBytes.Length);
                        IntPtr provName = Marshal.StringToHGlobalUni("AI-Assistant Local Isolation Provider");
                        IntPtr subName = Marshal.StringToHGlobalUni("AI-Assistant Local Isolation Sublayer");
                        IntPtr provKeyPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Guid)));
                        try {
                            DeleteKnownPolicy(engine, specs);
                            Marshal.Copy(timeBytes, 0, timePtr, timeBytes.Length);
                            Marshal.StructureToPtr(ProviderKey, provKeyPtr, false);

                            var provider = new ProviderData {
                                Key = ProviderKey,
                                Display = new DisplayData { Name = provName, Description = provName },
                                Flags = FwpmProviderFlagPersistent,
                                Data = new Blob { Size = (uint)timeBytes.Length, Data = timePtr }
                            };
                            CheckRc(FwpmProviderAdd0(engine, ref provider, sd), "FwpmProviderAdd0");

                            var sublayer = new SubLayerData {
                                Key = SublayerKey,
                                Display = new DisplayData { Name = subName, Description = subName },
                                Flags = FwpmSublayerFlagPersistent,
                                Provider = provKeyPtr,
                                Weight = 0xFFFF
                            };
                            CheckRc(FwpmSubLayerAdd0(engine, ref sublayer, sd), "FwpmSubLayerAdd0");

                            foreach (var spec in specs) AddFilter(engine, spec, sd);
                            UpdateEngineReadAccess(engine, sid, true);
                            CheckRc(FwpmTransactionCommit0(engine), "FwpmTransactionCommit0");
                        } catch {
                            FwpmTransactionAbort0(engine);
                            throw;
                        } finally {
                            Marshal.FreeHGlobal(timePtr);
                            Marshal.FreeHGlobal(provName);
                            Marshal.FreeHGlobal(subName);
                            Marshal.FreeHGlobal(provKeyPtr);
                        }

                        // Verify no competing 0xFFFF sublayers exist in BFE
                        var competing = new List<string>();
                        IntPtr slEnum;
                        CheckRc(FwpmSubLayerCreateEnumHandle0(engine, IntPtr.Zero, out slEnum), "FwpmSubLayerCreateEnumHandle0");
                        try {
                            while (true) {
                                IntPtr entries;
                                uint count;
                                CheckRc(FwpmSubLayerEnum0(engine, slEnum, 128, out entries, out count), "FwpmSubLayerEnum0");
                                if (count == 0) break;
                                try {
                                    for (int i = 0; i < (int)count; i++) {
                                        var item = Marshal.PtrToStructure<SubLayerData>(Marshal.ReadIntPtr(entries, i * IntPtr.Size));
                                        if (item.Weight == 0xFFFF && item.Key != SublayerKey)
                                            competing.Add(item.Key.ToString("D"));
                                    }
                                } finally {
                                    FwpmFreeMemory0(ref entries);
                                }
                            }
                        } finally {
                            FwpmSubLayerDestroyEnumHandle0(engine, slEnum);
                        }

                        Console.WriteLine(Json.Serialize(new {
                            installed = true,
                            provider_key = ProviderKey.ToString("D"),
                            sublayer_key = SublayerKey.ToString("D"),
                            sublayer_weight = 65535,
                            installed_filetime_utc = installFileTime,
                            competing_max_weight_sublayers = competing.ToArray(),
                            filter_keys = specs.Select(s => s.Key.ToString("D")).ToArray()
                        }));
                        return competing.Count == 0 ? 0 : 2;
                    } finally {
                        if (sd != IntPtr.Zero) LocalFree(sd);
                        FwpmEngineClose0(engine);
                    }
                }
                throw new InvalidOperationException("UNKNOWN_MODE");
            } catch (Exception ex) {
                Console.Error.WriteLine(ex.Message);
                return 1;
            }
        }
    }
}
