using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;

namespace Assistant.RemotePolicyEnforcer
{
    // Blocks every outgoing connection of the remote gateway's service account (ADR-0017).
    // Two block filters only, in their own provider and sublayer. Never touches the Codex or
    // Phase 2 policies. The account is fixed: it is calculated from the service name below.
    internal static class Program
    {
        private const string ServiceName = "AIAssistantRemoteGateway";
        private static readonly Guid ProviderKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515721");
        private static readonly Guid SublayerKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515722");
        private static readonly Guid FilterV4Key = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515723");
        private static readonly Guid FilterV6Key = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515724");

        private static readonly Guid LayerConnectV4 = new Guid("c38d57d1-05a7-4c33-904f-7fbceee60e82");
        private static readonly Guid LayerConnectV6 = new Guid("4a72393b-319f-44bc-84c3-ba54dcb3b6b4");
        private static readonly Guid CondAleUserId = new Guid("af043a0a-b34d-4f86-979c-c90371af6e66");

        // Below the whole range that the Codex installer accepts (0xFF00-0xFFFE).
        private const ushort SublayerWeight = 0x4A17;
        private const ulong FilterWeight = 100UL;
        private const uint Persistent = 1, ClearActionRight = 8;
        private const uint ActionBlock = 0x1001, ActionPermit = 0x1002;
        private const uint TypeUint64 = 4, TypeSecurityDescriptor = 14;
        private const uint ReadRights = 0x000201D4u, AllRights = 0x000F07FFu;
        private const uint FilterNotFound = 0x80320003, ProviderNotFound = 0x80320005,
            SublayerNotFound = 0x80320007;

        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();

        private static readonly Dictionary<Guid, Guid> Filters = new Dictionary<Guid, Guid> {
            { FilterV4Key, LayerConnectV4 }, { FilterV6Key, LayerConnectV6 }
        };

        [StructLayout(LayoutKind.Sequential)]
        private struct Blob { internal uint Size; internal IntPtr Data; }

        [StructLayout(LayoutKind.Sequential)]
        private struct Value { internal uint Type; internal IntPtr Raw; }

        [StructLayout(LayoutKind.Sequential)]
        private struct Condition { internal Guid Key; internal uint Match; internal Value Value; }

        [StructLayout(LayoutKind.Sequential)]
        private struct ProviderData
        {
            internal Guid Key;
            internal IntPtr Name, Description;
            internal uint Flags;
            internal Blob Data;
            internal IntPtr ServiceName;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct SublayerData
        {
            internal Guid Key;
            internal IntPtr Name, Description;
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
            internal uint ActionType;
            internal Guid ActionKey;
            internal ulong Context, ContextHigh;
            internal IntPtr Reserved;
            internal ulong Id;
            internal Value EffectiveWeight;
        }

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(
            string sddl, uint revision, out IntPtr descriptor, out uint size);
        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr handle);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineOpen0(
            IntPtr server, uint auth, IntPtr id, IntPtr session, out IntPtr engine);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineClose0(IntPtr engine);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmTransactionBegin0(IntPtr engine, uint flags);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmTransactionCommit0(IntPtr engine);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmTransactionAbort0(IntPtr engine);
        [DllImport("fwpuclnt.dll")]
        private static extern void FwpmFreeMemory0(ref IntPtr value);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderAdd0(IntPtr engine, ref ProviderData data, IntPtr sd);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderDeleteByKey0(IntPtr engine, ref Guid key);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerAdd0(IntPtr engine, ref SublayerData data, IntPtr sd);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerDeleteByKey0(IntPtr engine, ref Guid key);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterAdd0(
            IntPtr engine, ref FilterData data, IntPtr sd, out ulong id);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterDeleteByKey0(IntPtr engine, ref Guid key);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterCreateEnumHandle0(
            IntPtr engine, IntPtr template, out IntPtr handle);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterEnum0(
            IntPtr engine, IntPtr handle, uint requested, out IntPtr entries, out uint returned);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterDestroyEnumHandle0(IntPtr engine, IntPtr handle);

        private static Exception Fail(string code) { return new InvalidOperationException(code); }

        private static void Check(uint code, string call)
        {
            if (code != 0)
                throw Fail(call + ":0x" + code.ToString("x8", CultureInfo.InvariantCulture));
        }

        private static void CheckOrMissing(uint code, uint notFound, string call)
        {
            if (code != notFound) Check(code, call);
        }

        private static T Read<T>(IntPtr pointer)
        {
            return (T)Marshal.PtrToStructure(pointer, typeof(T));
        }

        private static string ServiceSid()
        {
            using (var sha = SHA1.Create()) {
                byte[] hash = sha.ComputeHash(Encoding.Unicode.GetBytes(ServiceName.ToUpperInvariant()));
                return "S-1-5-80-" + String.Join("-", Enumerable.Range(0, 5).Select(
                    i => BitConverter.ToUInt32(hash, i * 4).ToString(CultureInfo.InvariantCulture)));
            }
        }

        // Windows grants the "match" right (1) only to a process that runs as the service account.
        private static string AccountCondition()
        {
            return "O:SYG:SYD:(A;;0x1;;;" + ServiceSid() + ")";
        }

        private static string OwnerSid(string raw)
        {
            var sid = new SecurityIdentifier(raw);
            if (!sid.Value.StartsWith("S-1-5-21-", StringComparison.Ordinal)) throw Fail("INVALID_OWNER_SID");
            return sid.Value;
        }

        private static string ObjectSddl(string owner)
        {
            return String.Format(CultureInfo.InvariantCulture,
                "D:P(A;;0x{0:x8};;;BA)(A;;0x{0:x8};;;SY)(A;;0x{1:x8};;;{2})",
                AllRights, ReadRights, owner);
        }

        private static IntPtr Descriptor(string sddl, out uint size)
        {
            IntPtr descriptor;
            if (!ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1, out descriptor, out size))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            return descriptor;
        }

        // Compares meaning, not bytes, because Windows may store the same rule in another layout.
        private static string Rules(RawSecurityDescriptor value)
        {
            return value.GetSddlForm(AccessControlSections.Access);
        }

        private static bool IsAccountCondition(IntPtr data, int size)
        {
            if (data == IntPtr.Zero || size < 20 || size > 65536) return false;
            var bytes = new byte[size];
            Marshal.Copy(data, bytes, 0, size);
            return Rules(new RawSecurityDescriptor(bytes, 0)) ==
                Rules(new RawSecurityDescriptor(AccountCondition()));
        }

        private static void RequireAdministrator()
        {
            using (var identity = WindowsIdentity.GetCurrent()) {
                if (!new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator))
                    throw Fail("ADMINISTRATOR_REQUIRED");
            }
        }

        private static void WithEngine(Action<IntPtr> work)
        {
            IntPtr engine;
            Check(FwpmEngineOpen0(IntPtr.Zero, 10, IntPtr.Zero, IntPtr.Zero, out engine), "EngineOpen");
            try { work(engine); } finally { FwpmEngineClose0(engine); }
        }

        private static void Transaction(IntPtr engine, Action work)
        {
            Check(FwpmTransactionBegin0(engine, 0), "TransactionBegin");
            bool open = true;
            try {
                work();
                Check(FwpmTransactionCommit0(engine), "TransactionCommit");
                open = false;
            } finally {
                if (open) FwpmTransactionAbort0(engine);
            }
        }

        // Finds our filters, and foreign permits that could override a block at the same layers.
        private static List<Guid> Survey(IntPtr engine, bool refuseHardPermits)
        {
            var owned = new List<Guid>();
            IntPtr handle;
            Check(FwpmFilterCreateEnumHandle0(engine, IntPtr.Zero, out handle), "FilterEnumOpen");
            try {
                while (true) {
                    IntPtr entries = IntPtr.Zero;
                    uint count;
                    Check(FwpmFilterEnum0(engine, handle, 128, out entries, out count), "FilterEnum");
                    try {
                        for (int i = 0; i < count; i++) {
                            var f = Read<FilterData>(Marshal.ReadIntPtr(entries, i * IntPtr.Size));
                            bool ours = f.Provider != IntPtr.Zero && Read<Guid>(f.Provider) == ProviderKey;
                            if (ours != (f.Sublayer == SublayerKey)) throw Fail("POLICY_OWNERSHIP_UNPROVEN");
                            if (ours) owned.Add(f.Key);
                            else if (refuseHardPermits && Filters.ContainsValue(f.Layer) &&
                                f.ActionType == ActionPermit && (f.Flags & ClearActionRight) != 0)
                                throw Fail("EXTERNAL_HARD_PERMIT_FOUND");
                        }
                        if (count < 128) return owned;
                    } finally {
                        if (entries != IntPtr.Zero) FwpmFreeMemory0(ref entries);
                    }
                }
            } finally {
                FwpmFilterDestroyEnumHandle0(engine, handle);
            }
        }

        private static void RemoveAll(IntPtr engine, List<Guid> owned)
        {
            foreach (Guid item in owned) {
                Guid key = item;
                CheckOrMissing(FwpmFilterDeleteByKey0(engine, ref key), FilterNotFound, "FilterDelete");
            }
            Guid sublayer = SublayerKey, provider = ProviderKey;
            CheckOrMissing(FwpmSubLayerDeleteByKey0(engine, ref sublayer), SublayerNotFound, "SublayerDelete");
            CheckOrMissing(FwpmProviderDeleteByKey0(engine, ref provider), ProviderNotFound, "ProviderDelete");
        }

        private static void AddAll(IntPtr engine, string owner)
        {
            uint size, accountSize;
            IntPtr sd = Descriptor(ObjectSddl(owner), out size);
            IntPtr account = Descriptor(AccountCondition(), out accountSize);
            var memory = new List<IntPtr>();
            Func<int, IntPtr> allocate = bytes => {
                IntPtr block = Marshal.AllocHGlobal(bytes);
                memory.Add(block);
                return block;
            };
            try {
                IntPtr name = Marshal.StringToHGlobalUni("AI-Assistant Remote Gateway network block");
                memory.Add(name);
                IntPtr providerKey = allocate(16);
                Marshal.StructureToPtr(ProviderKey, providerKey, false);
                var provider = new ProviderData {
                    Key = ProviderKey, Name = name, Description = name, Flags = Persistent
                };
                Check(FwpmProviderAdd0(engine, ref provider, sd), "ProviderAdd");
                var sublayer = new SublayerData {
                    Key = SublayerKey, Name = name, Description = name, Flags = Persistent,
                    Provider = providerKey, Weight = SublayerWeight
                };
                Check(FwpmSubLayerAdd0(engine, ref sublayer, sd), "SublayerAdd");

                IntPtr blob = allocate(Marshal.SizeOf(typeof(Blob)));
                Marshal.StructureToPtr(new Blob { Size = accountSize, Data = account }, blob, false);
                IntPtr condition = allocate(Marshal.SizeOf(typeof(Condition)));
                Marshal.StructureToPtr(new Condition {
                    Key = CondAleUserId, Match = 0,
                    Value = new Value { Type = TypeSecurityDescriptor, Raw = blob }
                }, condition, false);
                IntPtr weight = allocate(8);
                Marshal.WriteInt64(weight, (long)FilterWeight);
                foreach (var item in Filters) {
                    var filter = new FilterData {
                        Key = item.Key, Name = name, Description = name, Flags = Persistent,
                        Provider = providerKey, Layer = item.Value, Sublayer = SublayerKey,
                        Weight = new Value { Type = TypeUint64, Raw = weight },
                        Count = 1, Conditions = condition, ActionType = ActionBlock
                    };
                    ulong id;
                    Check(FwpmFilterAdd0(engine, ref filter, sd, out id), "FilterAdd");
                }
            } finally {
                foreach (IntPtr block in memory) Marshal.FreeHGlobal(block);
                LocalFree(account);
                LocalFree(sd);
            }
        }

        private static void Verify(IntPtr engine)
        {
            Guid key = ProviderKey;
            IntPtr data = IntPtr.Zero;
            Check(FwpmProviderGetByKey0(engine, ref key, out data), "ProviderGet");
            FwpmFreeMemory0(ref data);
            key = SublayerKey;
            Check(FwpmSubLayerGetByKey0(engine, ref key, out data), "SublayerGet");
            try {
                var sublayer = Read<SublayerData>(data);
                if (sublayer.Weight != SublayerWeight || (sublayer.Flags & Persistent) == 0 ||
                    sublayer.Provider == IntPtr.Zero || Read<Guid>(sublayer.Provider) != ProviderKey)
                    throw Fail("SUBLAYER_DRIFT");
            } finally {
                FwpmFreeMemory0(ref data);
            }
            foreach (var item in Filters) {
                key = item.Key;
                Check(FwpmFilterGetByKey0(engine, ref key, out data), "FilterGet");
                try {
                    var f = Read<FilterData>(data);
                    if (f.Provider == IntPtr.Zero || Read<Guid>(f.Provider) != ProviderKey ||
                        f.Sublayer != SublayerKey || f.Layer != item.Value ||
                        f.ActionType != ActionBlock || (f.Flags & Persistent) == 0 ||
                        (f.Flags & ClearActionRight) != 0 || f.Count != 1)
                        throw Fail("FILTER_DRIFT");
                    var condition = Read<Condition>(f.Conditions);
                    if (condition.Key != CondAleUserId || condition.Match != 0 ||
                        condition.Value.Type != TypeSecurityDescriptor)
                        throw Fail("FILTER_CONDITION_DRIFT");
                    var blob = Read<Blob>(condition.Value.Raw);
                    if (!IsAccountCondition(blob.Data, (int)blob.Size)) throw Fail("FILTER_ACCOUNT_DRIFT");
                } finally {
                    FwpmFreeMemory0(ref data);
                }
            }
        }

        private static bool Present(IntPtr engine)
        {
            Guid provider = ProviderKey, sublayer = SublayerKey;
            IntPtr data;
            uint first = FwpmProviderGetByKey0(engine, ref provider, out data);
            if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
            CheckOrMissing(first, ProviderNotFound, "ProviderGet");
            uint second = FwpmSubLayerGetByKey0(engine, ref sublayer, out data);
            if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
            CheckOrMissing(second, SublayerNotFound, "SublayerGet");
            return first == 0 || second == 0;
        }

        private static void SelfTest()
        {
            if (IntPtr.Size != 8 || Marshal.SizeOf(typeof(Value)) != 16 ||
                Marshal.SizeOf(typeof(Condition)) != 40 || Marshal.SizeOf(typeof(SublayerData)) != 72 ||
                Marshal.SizeOf(typeof(ProviderData)) != 64 || Marshal.SizeOf(typeof(FilterData)) != 200 ||
                Marshal.OffsetOf(typeof(FilterData), "Weight").ToInt32() != 96 ||
                Marshal.OffsetOf(typeof(FilterData), "ActionType").ToInt32() != 128 ||
                Marshal.OffsetOf(typeof(FilterData), "EffectiveWeight").ToInt32() != 184)
                throw Fail("LAYOUT_MISMATCH");
            uint size;
            IntPtr descriptor = Descriptor(AccountCondition(), out size);
            try {
                if (!IsAccountCondition(descriptor, (int)size)) throw Fail("DESCRIPTOR_MISMATCH");
            } finally {
                LocalFree(descriptor);
            }
            descriptor = Descriptor("O:SYG:SYD:(A;;0x1;;;WD)", out size);
            try {
                if (IsAccountCondition(descriptor, (int)size)) throw Fail("DESCRIPTOR_COMPARE_BROKEN");
            } finally {
                LocalFree(descriptor);
            }
        }

        private static object Plan(string owner)
        {
            return new {
                read_only = true,
                provider = ProviderKey.ToString("D"),
                sublayer = SublayerKey.ToString("D"),
                sublayer_weight = "0x" + SublayerWeight.ToString("X4", CultureInfo.InvariantCulture),
                account = ServiceSid(),
                object_permissions = ObjectSddl(owner),
                filters = Filters.Select(f => new {
                    key = f.Key.ToString("D"),
                    layer = f.Value == LayerConnectV4 ? "ALE_AUTH_CONNECT_V4" : "ALE_AUTH_CONNECT_V6",
                    action = "block",
                    condition = "ALE_USER_ID " + AccountCondition(),
                    persistent = true
                }).ToArray()
            };
        }

        private static object Run(string[] args)
        {
            string mode = args.Length > 0 ? args[0] : "";
            bool named = args.Length == 3 && args[1] == "--owner-sid";
            if (args.Length != 1 && !named) throw Fail("INVALID_ARGUMENTS");
            string owner = named ? OwnerSid(args[2]) : null;
            if (mode == "--selftest-v1" && !named) {
                SelfTest();
                return new { passed = true };
            }
            if (mode == "--describe-plan-v1" && named) return Plan(owner);
            if (mode == "--install-policy-v1" && named) {
                RequireAdministrator();
                SelfTest();
                WithEngine(engine => {
                    var old = Survey(engine, true);
                    Transaction(engine, () => {
                        RemoveAll(engine, old);
                        AddAll(engine, owner);
                        Verify(engine);
                    });
                });
                return new { outcome = "INSTALLED", filters = 2 };
            }
            if (mode == "--verify-policy-v1" && !named) {
                RequireAdministrator();
                WithEngine(engine => {
                    Verify(engine);
                    var found = Survey(engine, true);
                    if (found.Count != 2 || found.Any(k => !Filters.ContainsKey(k)))
                        throw Fail("FILTER_COUNT_DRIFT");
                });
                return new { verified = true, filters = 2 };
            }
            if (mode == "--remove-policy-v1" && !named) {
                RequireAdministrator();
                WithEngine(engine => {
                    var old = Survey(engine, false);
                    Transaction(engine, () => RemoveAll(engine, old));
                    if (Survey(engine, false).Count != 0 || Present(engine)) throw Fail("REMOVAL_INCOMPLETE");
                });
                return new { outcome = "REMOVED" };
            }
            throw Fail("INVALID_ARGUMENTS");
        }

        private static int Main(string[] args)
        {
            try {
                Console.WriteLine(Json.Serialize(Run(args)));
                return 0;
            } catch (Exception error) {
                Console.Error.WriteLine(error.Message);
                return 1;
            }
        }
    }
}
