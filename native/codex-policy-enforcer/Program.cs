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

namespace Assistant.CodexPolicyEnforcer
{
    // Dedicated, non-conflicting WFP policy manager strictly for AI.Assistant.Codex.
    // Sublayer weight 0xFFFE explicitly avoids colliding with Phase 2 PolicyVerifier's
    // weight 0xFFFF exclusivity check (native/policy-verifier/WindowsInspection.cs:567).
    internal static class Program
    {
        private static readonly Guid ProviderKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515711");
        private static readonly Guid SublayerKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515712");
        private static readonly Guid Phase2ProviderKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515701");
        private static readonly Guid Phase2SublayerKey = new Guid("8a7e4f10-3c52-4b9a-9f12-00a1a5515702");

        private static readonly Guid LayerConnectV4 = new Guid("c38d57d1-05a7-4c33-904f-7fbceee60e82");
        private static readonly Guid LayerConnectV6 = new Guid("4a72393b-319f-44bc-84c3-ba54dcb3b6b4");
        private static readonly Guid LayerRecvAcceptV4 = new Guid("e1cd9fe7-f4b5-4273-96c0-592e487b8650");
        private static readonly Guid LayerRecvAcceptV6 = new Guid("a3b42c97-9f04-4672-b87e-cee9c483257f");
        private static readonly Guid LayerListenV4 = new Guid("88bb5dad-76d7-4227-9c71-df0a3ed7be7e");
        private static readonly Guid LayerListenV6 = new Guid("7ac9de24-17dd-4814-b4bd-a9fbc95a321b");

        private static readonly Guid CondAlePackageId = new Guid("71bc78fa-f17c-4997-a602-6abb261f351c");
        private static readonly Guid CondLocalAddr = new Guid("d9ee00de-c1ef-4617-bfe3-ffd8f5a08957");
        private static readonly Guid CondRemoteAddr = new Guid("b235ae9a-1d64-49b8-a44c-5ff3d9095045");
        private static readonly Guid CondProtocol = new Guid("3971ef2b-623e-4f9a-8cb1-6e79b806b9a7");
        private static readonly Guid CondRemotePort = new Guid("c35a604d-d22b-4e1a-91b4-68f674ee674b");

        private const ushort CodexSublayerWeight = 0xFFFE;
        private const uint FwpmSessionFlagDynamic = 0x00000001;
        private const uint FwpmProviderFlagPersistent = 0x00000001;
        private const ushort FwpmSublayerFlagPersistent = 0x0001;
        private const uint FwpmFilterFlagPersistent = 0x00000001;
        private const uint FwpmFilterFlagClearActionRight = 0x00000008;
        private const uint FwpActionBlock = 0x1001;
        private const uint FwpActionPermit = 0x1002;
        private const uint FwpMatchEqual = 0;
        private const uint FwpUint8 = 1;
        private const uint FwpUint16 = 2;
        private const uint FwpUint32 = 3;
        private const uint FwpUint64 = 4;
        private const uint FwpSid = 13;
        private const uint FwpmGenericRead = 0x000200EC;
        private const uint FwpmGenericAll = 0x000F0FFF;
        private const uint DaclSecurityInformation = 4;
        private const uint ErrorAccessDenied = 5;
        private const uint FwpEFilterNotFound = 0x80320003;
        private const uint FwpEProviderNotFound = 0x80320005;
        private const uint FwpESublayerNotFound = 0x80320007;
        private const uint RpcCAuthnWinnt = 10;

        private static readonly JavaScriptSerializer Json = new JavaScriptSerializer {
            MaxJsonLength = 262144,
            RecursionLimit = 12
        };
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        [StructLayout(LayoutKind.Sequential)]
        private struct DisplayData
        {
            internal IntPtr Name, Description;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Blob
        {
            internal uint Size;
            internal IntPtr Data;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Value
        {
            internal uint Type;
            internal IntPtr Raw;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Condition
        {
            internal Guid Key;
            internal uint Match;
            internal Value Value;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Action
        {
            internal uint Type;
            internal Guid Key;
        }

        [StructLayout(LayoutKind.Explicit)]
        private struct Context
        {
            [FieldOffset(0)]
            internal ulong Raw;
            [FieldOffset(0)]
            internal Guid Key;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct SessionData
        {
            internal Guid SessionKey;
            internal DisplayData DisplayData;
            internal uint Flags;
            internal uint TxnWaitTimeoutInMSec;
            internal uint ProcessId;
            internal IntPtr Sid;
            internal IntPtr Username;
            internal int KernelMode;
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
            internal ushort Flags;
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

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(
            string sddl, uint revision, out IntPtr sd, out uint size);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool ConvertStringSidToSidW(string sidString, out IntPtr sid);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern bool EqualSid(IntPtr sid1, IntPtr sid2);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern uint GetSecurityDescriptorLength(IntPtr sd);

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
        private static extern uint FwpmProviderAdd0(IntPtr engine, ref ProviderData provider, IntPtr sd);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderDeleteByKey0(IntPtr engine, ref Guid key);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerAdd0(IntPtr engine, ref SubLayerData sublayer, IntPtr sd);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerDeleteByKey0(IntPtr engine, ref Guid key);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterAdd0(IntPtr engine, ref FilterData filter, IntPtr sd, out ulong id);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterDeleteByKey0(IntPtr engine, ref Guid key);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterCreateEnumHandle0(IntPtr engine, IntPtr template, out IntPtr handle);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterEnum0(IntPtr engine, IntPtr handle, uint requested, out IntPtr entries, out uint returned);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmFilterDestroyEnumHandle0(IntPtr engine, IntPtr handle);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineGetSecurityInfo0(
            IntPtr engine, uint securityInfo, out IntPtr owner, out IntPtr group,
            out IntPtr dacl, out IntPtr sacl, out IntPtr sd);

        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmEngineSetSecurityInfo0(
            IntPtr engine, uint securityInfo, IntPtr owner, IntPtr group, IntPtr dacl, IntPtr sacl);

        private sealed class FilterSpec
        {
            internal Guid Key;
            internal string Name;
            internal Guid Layer;
            internal uint Action;
            internal ulong Weight;
            internal bool PermitBrokerTcp;
            internal int BrokerPort;
        }

        private static Guid DeterministicGuid(string name)
        {
            using (var sha = SHA256.Create()) {
                byte[] bytes = sha.ComputeHash(Utf8.GetBytes("ai-assistant-codex-wfp-v1:" + name));
                var guidBytes = new byte[16];
                Array.Copy(bytes, 0, guidBytes, 0, 16);
                guidBytes[6] = (byte)((guidBytes[6] & 0x0F) | 0x50);
                guidBytes[8] = (byte)((guidBytes[8] & 0x3F) | 0x80);
                return new Guid(guidBytes);
            }
        }

        private static bool IsAdministrator()
        {
            using (var identity = WindowsIdentity.GetCurrent()) {
                return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
            }
        }

        private static void CheckRc(uint rc, string op)
        {
            if (rc != 0)
                throw new InvalidOperationException(op + ":0x" + rc.ToString("x8", CultureInfo.InvariantCulture));
        }

        private static string ValidateAppContainerSid(string raw)
        {
            if (String.IsNullOrEmpty(raw) || !raw.StartsWith("S-1-15-2-", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("INVALID_CODEX_SID");
            IntPtr ptr;
            if (!ConvertStringSidToSidW(raw, out ptr) || ptr == IntPtr.Zero)
                throw new InvalidOperationException("INVALID_CODEX_SID");
            LocalFree(ptr);
            return raw;
        }

        private static SecurityIdentifier ParseOwnerSid(string raw)
        {
            var sid = new SecurityIdentifier(raw);
            if (!sid.Value.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("INVALID_OWNER_SID");
            return sid;
        }

        private static int ParseBrokerPort(string raw)
        {
            int port;
            if (!Int32.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out port) ||
                port < 49152 || port > 65535)
                throw new InvalidOperationException("INVALID_BROKER_PORT");
            return port;
        }

        private static List<FilterSpec> BuildSpecs(int brokerPort)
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
            foreach (var layer in layers) {
                string id = "codex-block-" + layer.Name;
                specs.Add(new FilterSpec {
                    Key = DeterministicGuid(id),
                    Name = "AI-Assistant " + id,
                    Layer = layer.Guid,
                    Action = FwpActionBlock,
                    Weight = 100UL
                });
            }
            string permitId = "codex-permit-broker-tcp-v4-" + brokerPort.ToString(CultureInfo.InvariantCulture);
            specs.Add(new FilterSpec {
                Key = DeterministicGuid(permitId),
                Name = "AI-Assistant " + permitId,
                Layer = LayerConnectV4,
                Action = FwpActionPermit,
                Weight = 200UL,
                PermitBrokerTcp = true,
                BrokerPort = brokerPort
            });
            return specs;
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

        private static void GrantEngineReadAccess(IntPtr engine, SecurityIdentifier ownerSid)
        {
            IntPtr owner, group, dacl, sacl, sd;
            CheckRc(FwpmEngineGetSecurityInfo0(engine, DaclSecurityInformation, out owner, out group, out dacl, out sacl, out sd),
                "FwpmEngineGetSecurityInfo0");
            try {
                int len = (int)GetSecurityDescriptorLength(sd);
                var bytes = new byte[len];
                Marshal.Copy(sd, bytes, 0, len);
                var managed = new RawSecurityDescriptor(bytes, 0);
                var acl = managed.DiscretionaryAcl ?? new RawAcl(2, 4);
                bool present = false;
                for (int i = 0; i < acl.Count; i++) {
                    var ace = acl[i] as CommonAce;
                    if (ace != null && ace.SecurityIdentifier.Equals(ownerSid) &&
                        ace.AceQualifier == AceQualifier.AccessAllowed &&
                        ((uint)ace.AccessMask & FwpmGenericRead) == FwpmGenericRead) {
                        present = true;
                        break;
                    }
                }
                if (!present) {
                    acl.InsertAce(acl.Count, new CommonAce(
                        AceFlags.None, AceQualifier.AccessAllowed, unchecked((int)FwpmGenericRead), ownerSid, false, null));
                    var daclBytes = new byte[acl.BinaryLength];
                    acl.GetBinaryForm(daclBytes, 0);
                    IntPtr unmanagedDacl = Marshal.AllocHGlobal(daclBytes.Length);
                    try {
                        Marshal.Copy(daclBytes, 0, unmanagedDacl, daclBytes.Length);
                        CheckRc(FwpmEngineSetSecurityInfo0(engine, DaclSecurityInformation, IntPtr.Zero, IntPtr.Zero, unmanagedDacl, IntPtr.Zero),
                            "FwpmEngineSetSecurityInfo0");
                    } finally {
                        Marshal.FreeHGlobal(unmanagedDacl);
                    }
                }
            } finally {
                if (sd != IntPtr.Zero) FwpmFreeMemory0(ref sd);
            }
        }

        private static void AddFilter(IntPtr engine, FilterSpec spec, string codexSid, IntPtr sd, uint filterFlags)
        {
            IntPtr sidPtr = IntPtr.Zero;
            if (!ConvertStringSidToSidW(codexSid, out sidPtr) || sidPtr == IntPtr.Zero)
                throw new InvalidOperationException("INVALID_CODEX_SID");
            var allocs = new List<IntPtr>();
            try {
                var conds = new List<Condition>();
                conds.Add(new Condition {
                    Key = CondAlePackageId,
                    Match = FwpMatchEqual,
                    Value = new Value { Type = FwpSid, Raw = sidPtr }
                });
                if (spec.PermitBrokerTcp) {
                    conds.Add(new Condition {
                        Key = CondProtocol,
                        Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint8, Raw = (IntPtr)6 }
                    });
                    conds.Add(new Condition {
                        Key = CondLocalAddr,
                        Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint32, Raw = (IntPtr)0x7F000001L }
                    });
                    conds.Add(new Condition {
                        Key = CondRemoteAddr,
                        Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint32, Raw = (IntPtr)0x7F000001L }
                    });
                    conds.Add(new Condition {
                        Key = CondRemotePort,
                        Match = FwpMatchEqual,
                        Value = new Value { Type = FwpUint16, Raw = (IntPtr)spec.BrokerPort }
                    });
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
                IntPtr weightPtr = Marshal.AllocHGlobal(sizeof(ulong));
                allocs.Add(weightPtr);
                Marshal.WriteInt64(weightPtr, unchecked((long)spec.Weight));

                var filter = new FilterData {
                    Key = spec.Key,
                    Name = namePtr,
                    Description = namePtr,
                    Flags = filterFlags,
                    Provider = provPtr,
                    Layer = spec.Layer,
                    Sublayer = SublayerKey,
                    Weight = new Value { Type = FwpUint64, Raw = weightPtr },
                    Count = (uint)conds.Count,
                    Conditions = condArray,
                    Action = new Action { Type = spec.Action, Key = Guid.Empty }
                };
                ulong id;
                CheckRc(FwpmFilterAdd0(engine, ref filter, sd, out id), "FwpmFilterAdd0(" + spec.Name + ")");
            } finally {
                if (sidPtr != IntPtr.Zero) LocalFree(sidPtr);
                foreach (var ptr in allocs) Marshal.FreeHGlobal(ptr);
            }
        }

        private static string VerifyFilterConditionsAndDigest(FilterData f, FilterSpec expected, IntPtr expectedSidPtr)
        {
            if (f.Sublayer != SublayerKey || f.Provider == IntPtr.Zero ||
                (Guid)Marshal.PtrToStructure(f.Provider, typeof(Guid)) != ProviderKey)
                throw new InvalidOperationException("FILTER_OWNERSHIP_DRIFT:" + expected.Name);
            if (f.Layer != expected.Layer)
                throw new InvalidOperationException("FILTER_LAYER_DRIFT:" + expected.Name);
            if (f.Action.Type != expected.Action)
                throw new InvalidOperationException("FILTER_ACTION_DRIFT:" + expected.Name);
            if ((f.Flags & FwpmFilterFlagPersistent) == 0)
                throw new InvalidOperationException("FILTER_NOT_PERSISTENT:" + expected.Name);
            if ((f.Flags & FwpmFilterFlagClearActionRight) != 0)
                throw new InvalidOperationException("CLEAR_ACTION_RIGHT_FORBIDDEN:" + expected.Name);
            if (f.Weight.Type != FwpUint64 || f.Weight.Raw == IntPtr.Zero ||
                unchecked((ulong)Marshal.ReadInt64(f.Weight.Raw)) != expected.Weight)
                throw new InvalidOperationException("FILTER_WEIGHT_DRIFT:" + expected.Name);
            if (f.EffectiveWeight.Type != FwpUint64 || f.EffectiveWeight.Raw == IntPtr.Zero ||
                unchecked((ulong)Marshal.ReadInt64(f.EffectiveWeight.Raw)) != expected.Weight)
                throw new InvalidOperationException("FILTER_EFFECTIVE_WEIGHT_DRIFT:" + expected.Name);

            uint expectedCount = expected.PermitBrokerTcp ? 5u : 1u;
            if (f.Count != expectedCount || f.Conditions == IntPtr.Zero)
                throw new InvalidOperationException("FILTER_CONDITION_COUNT_DRIFT:" + expected.Name);

            bool hasPkg = false, hasProto = false, hasLocal = false, hasRemote = false, hasPort = false;
            int condSize = Marshal.SizeOf(typeof(Condition));
            for (int i = 0; i < (int)f.Count; i++) {
                var cond = (Condition)Marshal.PtrToStructure(IntPtr.Add(f.Conditions, i * condSize), typeof(Condition));
                if (cond.Match != FwpMatchEqual)
                    throw new InvalidOperationException("FILTER_MATCH_DRIFT:" + expected.Name);
                if (cond.Key == CondAlePackageId) {
                    if (cond.Value.Type != FwpSid || cond.Value.Raw == IntPtr.Zero ||
                        !EqualSid(cond.Value.Raw, expectedSidPtr))
                        throw new InvalidOperationException("FILTER_SID_DRIFT:" + expected.Name);
                    hasPkg = true;
                } else if (expected.PermitBrokerTcp && cond.Key == CondProtocol) {
                    if (cond.Value.Type != FwpUint8 || ((byte)cond.Value.Raw.ToInt64()) != 6)
                        throw new InvalidOperationException("FILTER_PROTO_DRIFT:" + expected.Name);
                    hasProto = true;
                } else if (expected.PermitBrokerTcp && cond.Key == CondLocalAddr) {
                    if (cond.Value.Type != FwpUint32 || ((uint)cond.Value.Raw.ToInt64()) != 0x7F000001u)
                        throw new InvalidOperationException("FILTER_LOCAL_ADDR_DRIFT:" + expected.Name);
                    hasLocal = true;
                } else if (expected.PermitBrokerTcp && cond.Key == CondRemoteAddr) {
                    if (cond.Value.Type != FwpUint32 || ((uint)cond.Value.Raw.ToInt64()) != 0x7F000001u)
                        throw new InvalidOperationException("FILTER_REMOTE_ADDR_DRIFT:" + expected.Name);
                    hasRemote = true;
                } else if (expected.PermitBrokerTcp && cond.Key == CondRemotePort) {
                    if (cond.Value.Type != FwpUint16 || ((ushort)cond.Value.Raw.ToInt64()) != (ushort)expected.BrokerPort)
                        throw new InvalidOperationException("FILTER_REMOTE_PORT_DRIFT:" + expected.Name);
                    hasPort = true;
                } else {
                    throw new InvalidOperationException("FILTER_EXTRA_CONDITION:" + expected.Name);
                }
            }
            if (!hasPkg || (expected.PermitBrokerTcp && !(hasProto && hasLocal && hasRemote && hasPort)))
                throw new InvalidOperationException("FILTER_CONDITION_MISSING:" + expected.Name);

            return String.Format(
                CultureInfo.InvariantCulture,
                "{0}|{1}|{2}|{3}|{4}|{5}|{6}",
                f.Key.ToString("D"),
                f.Layer.ToString("D"),
                f.Action.Type == FwpActionPermit ? "permit" : "block",
                expected.Weight,
                f.Flags,
                f.Count,
                expected.PermitBrokerTcp ? expected.BrokerPort : 0);
        }

        private static bool TryCountExternalPreemptingPermits(IntPtr engine, out int preempting, out bool accessDenied)
        {
            var aleLayers = new HashSet<Guid> {
                LayerConnectV4, LayerConnectV6,
                LayerRecvAcceptV4, LayerRecvAcceptV6,
                LayerListenV4, LayerListenV6
            };
            preempting = 0;
            accessDenied = false;
            IntPtr handle;
            uint openRc = FwpmFilterCreateEnumHandle0(engine, IntPtr.Zero, out handle);
            if (openRc == ErrorAccessDenied) {
                accessDenied = true;
                return false;
            }
            CheckRc(openRc, "FwpmFilterCreateEnumHandle0(all)");
            try {
                while (true) {
                    IntPtr entries = IntPtr.Zero;
                    uint count;
                    CheckRc(FwpmFilterEnum0(engine, handle, 128, out entries, out count), "FwpmFilterEnum0(all)");
                    try {
                        for (int i = 0; i < count; i++) {
                            var f = (FilterData)Marshal.PtrToStructure(Marshal.ReadIntPtr(entries, i * IntPtr.Size), typeof(FilterData));
                            if (f.Sublayer == SublayerKey) continue;
                            if (aleLayers.Contains(f.Layer) &&
                                f.Action.Type == FwpActionPermit &&
                                (f.Flags & FwpmFilterFlagClearActionRight) != 0) {
                                preempting++;
                            }
                        }
                        if (count < 128) break;
                    } finally {
                        if (entries != IntPtr.Zero) FwpmFreeMemory0(ref entries);
                    }
                }
            } finally {
                FwpmFilterDestroyEnumHandle0(engine, handle);
            }
            return true;
        }

        private static bool TryEnumerateOwnedFilterKeys(IntPtr engine, out List<Guid> keys, out bool accessDenied)
        {
            keys = new List<Guid>();
            accessDenied = false;
            IntPtr handle;
            uint openRc = FwpmFilterCreateEnumHandle0(engine, IntPtr.Zero, out handle);
            if (openRc == ErrorAccessDenied) {
                accessDenied = true;
                return false;
            }
            CheckRc(openRc, "FwpmFilterCreateEnumHandle0");
            try {
                while (true) {
                    IntPtr entries = IntPtr.Zero;
                    uint count;
                    CheckRc(FwpmFilterEnum0(engine, handle, 128, out entries, out count), "FwpmFilterEnum0");
                    try {
                        for (int i = 0; i < count; i++) {
                            var f = (FilterData)Marshal.PtrToStructure(Marshal.ReadIntPtr(entries, i * IntPtr.Size), typeof(FilterData));
                            bool isProv = f.Provider != IntPtr.Zero &&
                                (Guid)Marshal.PtrToStructure(f.Provider, typeof(Guid)) == ProviderKey;
                            if (f.Sublayer == SublayerKey || isProv) {
                                if (f.Sublayer != SublayerKey || !isProv)
                                    throw new InvalidOperationException("POLICY_OWNERSHIP_UNPROVEN");
                                keys.Add(f.Key);
                            }
                        }
                        if (count < 128) break;
                    } finally {
                        if (entries != IntPtr.Zero) FwpmFreeMemory0(ref entries);
                    }
                }
            } finally {
                FwpmFilterDestroyEnumHandle0(engine, handle);
            }
            return true;
        }

        private static List<Guid> EnumerateOwnedFilterKeys(IntPtr engine)
        {
            List<Guid> keys;
            bool accessDenied;
            if (!TryEnumerateOwnedFilterKeys(engine, out keys, out accessDenied))
                CheckRc(ErrorAccessDenied, "FwpmFilterCreateEnumHandle0");
            return keys;
        }

        private static bool ObjectExists(IntPtr engine, Guid key, bool isProvider)
        {
            IntPtr data = IntPtr.Zero;
            uint code = isProvider
                ? FwpmProviderGetByKey0(engine, ref key, out data)
                : FwpmSubLayerGetByKey0(engine, ref key, out data);
            if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
            if (code == 0) return true;
            uint notFound = isProvider ? FwpEProviderNotFound : FwpESublayerNotFound;
            if (code == notFound) return false;
            CheckRc(code, isProvider ? "FwpmProviderGetByKey0" : "FwpmSubLayerGetByKey0");
            return false;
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
                if (mode == "--selftest-marshaling-v1") {
                    int valueSize = Marshal.SizeOf(typeof(Value));
                    int valueRawOffset = Marshal.OffsetOf(typeof(Value), "Raw").ToInt32();
                    int condSize = Marshal.SizeOf(typeof(Condition));
                    int sublayerSize = Marshal.SizeOf(typeof(SubLayerData));
                    int filterSize = Marshal.SizeOf(typeof(FilterData));
                    int weightOffset = Marshal.OffsetOf(typeof(FilterData), "Weight").ToInt32();
                    int effWeightOffset = Marshal.OffsetOf(typeof(FilterData), "EffectiveWeight").ToInt32();
                    if (IntPtr.Size != 8) throw new InvalidOperationException("ARCH_NOT_X64");
                    if (valueSize != 16 || valueRawOffset != 8) throw new InvalidOperationException("VALUE_LAYOUT_MISMATCH");
                    if (condSize != 40) throw new InvalidOperationException("CONDITION_LAYOUT_MISMATCH");
                    if (sublayerSize != 72) throw new InvalidOperationException("SUBLAYER_LAYOUT_MISMATCH");
                    if (filterSize != 200 || weightOffset != 96 || effWeightOffset != 184)
                        throw new InvalidOperationException("FILTER_LAYOUT_MISMATCH");

                    ulong[] probes = new[] { 100UL, 200UL, 210UL };
                    IntPtr ptr = Marshal.AllocHGlobal(sizeof(ulong));
                    try {
                        foreach (ulong w in probes) {
                            Marshal.WriteInt64(ptr, unchecked((long)w));
                            var val = new Value { Type = FwpUint64, Raw = ptr };
                            if (val.Type != FwpUint64 || val.Raw == IntPtr.Zero ||
                                unchecked((ulong)Marshal.ReadInt64(val.Raw)) != w)
                                throw new InvalidOperationException("WEIGHT_ROUNDTRIP_FAILED");
                        }
                    } finally {
                        Marshal.FreeHGlobal(ptr);
                    }

                    var specs = BuildSpecs(49871);
                    int blocks = specs.Count(s => s.Action == FwpActionBlock && s.Weight == 100UL);
                    int permits = specs.Count(s => s.Action == FwpActionPermit && s.Weight == 200UL);
                    if (specs.Count != 7 || blocks != 6 || permits != 1)
                        throw new InvalidOperationException("SPEC_PRECEDENCE_MISMATCH");

                    Console.WriteLine(Json.Serialize(new {
                        passed = true,
                        weight_type = "FWP_UINT64",
                        value_size = valueSize,
                        filter_size = filterSize,
                        weight_offset = weightOffset,
                        effective_weight_offset = effWeightOffset,
                        block_weight = 100UL,
                        permit_weight = 200UL,
                        dynamic_probe_weight = 210UL
                    }));
                    return 0;
                }
                if (mode == "--describe-plan-v1") {
                    string codexSid = ValidateAppContainerSid(Req(map, "codex-sid"));
                    int brokerPort = ParseBrokerPort(Req(map, "broker-port"));
                    var ownerSid = ParseOwnerSid(Req(map, "owner-sid"));
                    var specs = BuildSpecs(brokerPort);
                    var plan = new {
                        schema = 1,
                        provider_key = ProviderKey.ToString("D"),
                        sublayer_key = SublayerKey.ToString("D"),
                        sublayer_weight = (int)CodexSublayerWeight,
                        phase2_provider_key = Phase2ProviderKey.ToString("D"),
                        phase2_sublayer_key = Phase2SublayerKey.ToString("D"),
                        phase2_non_conflicting = true,
                        condition_key = CondAlePackageId.ToString("D"),
                        condition_type = "FWP_SID",
                        weight_type = "FWP_UINT64",
                        codex_sid = codexSid,
                        owner_sid = ownerSid.Value,
                        broker_port = brokerPort,
                        clear_action_right = false,
                        filter_count = specs.Count,
                        filters = specs.Select(s => new {
                            key = s.Key.ToString("D"),
                            name = s.Name,
                            layer = s.Layer.ToString("D"),
                            action = s.Action == FwpActionPermit ? "permit" : "block",
                            weight = s.Weight,
                            weight_type = "FWP_UINT64",
                            permit_broker_tcp = s.PermitBrokerTcp,
                            broker_port = s.BrokerPort
                        }).ToArray()
                    };
                    Console.WriteLine(Json.Serialize(plan));
                    return 0;
                }
                if (mode == "--inspect-state-v1") {
                    string portRaw;
                    int brokerPort = map.TryGetValue("broker-port", out portRaw) && !String.IsNullOrEmpty(portRaw)
                        ? ParseBrokerPort(portRaw)
                        : 49871;
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    try {
                        List<Guid> ownedKeys;
                        bool accessDenied;
                        string enumScope;
                        int filterCount;
                        if (TryEnumerateOwnedFilterKeys(engine, out ownedKeys, out accessDenied)) {
                            enumScope = "global";
                            filterCount = ownedKeys.Count;
                        } else {
                            enumScope = "keyed";
                            filterCount = 0;
                            foreach (var spec in BuildSpecs(brokerPort)) {
                                Guid k = spec.Key;
                                IntPtr fPtr = IntPtr.Zero;
                                uint rc = FwpmFilterGetByKey0(engine, ref k, out fPtr);
                                if (fPtr != IntPtr.Zero) FwpmFreeMemory0(ref fPtr);
                                if (rc == 0) filterCount++;
                                else if (rc != FwpEFilterNotFound) CheckRc(rc, "FwpmFilterGetByKey0(" + spec.Name + ")");
                            }
                        }
                        var state = new {
                            codex_provider_present = ObjectExists(engine, ProviderKey, true),
                            codex_sublayer_present = ObjectExists(engine, SublayerKey, false),
                            codex_filter_count = filterCount,
                            filter_enum_scope = enumScope,
                            phase2_provider_present = ObjectExists(engine, Phase2ProviderKey, true),
                            phase2_sublayer_present = ObjectExists(engine, Phase2SublayerKey, false)
                        };
                        Console.WriteLine(Json.Serialize(state));
                        return 0;
                    } finally {
                        FwpmEngineClose0(engine);
                    }
                }
                if (mode == "--install-policy-v1") {
                    if (!IsAdministrator()) throw new InvalidOperationException("ADMINISTRATOR_REQUIRED");
                    string codexSid = ValidateAppContainerSid(Req(map, "codex-sid"));
                    int brokerPort = ParseBrokerPort(Req(map, "broker-port"));
                    var ownerSid = ParseOwnerSid(Req(map, "owner-sid"));
                    var specs = BuildSpecs(brokerPort);
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    IntPtr sd = BuildObjectSd(ownerSid);
                    IntPtr provName = Marshal.StringToHGlobalUni("AI-Assistant Codex Broker Isolation Provider");
                    IntPtr slName = Marshal.StringToHGlobalUni("AI-Assistant Codex Broker Isolation Sublayer");
                    IntPtr provKeyPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Guid)));
                    Marshal.StructureToPtr(ProviderKey, provKeyPtr, false);
                    bool txn = false;
                    try {
                        GrantEngineReadAccess(engine, ownerSid);
                        CheckRc(FwpmTransactionBegin0(engine, 0), "FwpmTransactionBegin0");
                        txn = true;
                        // Remove any prior Codex-only objects atomically before re-installing.
                        foreach (Guid filterKey in EnumerateOwnedFilterKeys(engine)) {
                            Guid k = filterKey;
                            uint rc = FwpmFilterDeleteByKey0(engine, ref k);
                            if (rc != FwpEFilterNotFound) CheckRc(rc, "FwpmFilterDeleteByKey0");
                        }
                        Guid slDel = SublayerKey;
                        uint slRc = FwpmSubLayerDeleteByKey0(engine, ref slDel);
                        if (slRc != FwpESublayerNotFound) CheckRc(slRc, "FwpmSubLayerDeleteByKey0");
                        Guid pDel = ProviderKey;
                        uint pRc = FwpmProviderDeleteByKey0(engine, ref pDel);
                        if (pRc != FwpEProviderNotFound) CheckRc(pRc, "FwpmProviderDeleteByKey0");

                        var prov = new ProviderData {
                            Key = ProviderKey,
                            Display = new DisplayData { Name = provName, Description = provName },
                            Flags = FwpmProviderFlagPersistent
                        };
                        CheckRc(FwpmProviderAdd0(engine, ref prov, sd), "FwpmProviderAdd0");

                        var sl = new SubLayerData {
                            Key = SublayerKey,
                            Display = new DisplayData { Name = slName, Description = slName },
                            Flags = FwpmSublayerFlagPersistent,
                            Provider = provKeyPtr,
                            Weight = CodexSublayerWeight
                        };
                        CheckRc(FwpmSubLayerAdd0(engine, ref sl, sd), "FwpmSubLayerAdd0");

                        foreach (var s in specs)
                            AddFilter(engine, s, codexSid, sd, FwpmFilterFlagPersistent);

                        CheckRc(FwpmTransactionCommit0(engine), "FwpmTransactionCommit0");
                        txn = false;
                        Console.WriteLine(Json.Serialize(new {
                            outcome = "INSTALLED",
                            provider_key = ProviderKey.ToString("D"),
                            sublayer_key = SublayerKey.ToString("D"),
                            sublayer_weight = (int)CodexSublayerWeight,
                            filter_count = specs.Count,
                            codex_sid = codexSid,
                            broker_port = brokerPort
                        }));
                        return 0;
                    } finally {
                        if (txn) FwpmTransactionAbort0(engine);
                        Marshal.FreeHGlobal(provKeyPtr);
                        Marshal.FreeHGlobal(slName);
                        Marshal.FreeHGlobal(provName);
                        LocalFree(sd);
                        FwpmEngineClose0(engine);
                    }
                }
                if (mode == "--verify-policy-v1") {
                    string codexSid = ValidateAppContainerSid(Req(map, "codex-sid"));
                    int brokerPort = ParseBrokerPort(Req(map, "broker-port"));
                    var expectedMap = BuildSpecs(brokerPort).ToDictionary(s => s.Key, s => s);
                    IntPtr expectedSidPtr = IntPtr.Zero;
                    if (!ConvertStringSidToSidW(codexSid, out expectedSidPtr) || expectedSidPtr == IntPtr.Zero)
                        throw new InvalidOperationException("INVALID_CODEX_SID");
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    try {
                        if (!ObjectExists(engine, ProviderKey, true))
                            throw new InvalidOperationException("CODEX_PROVIDER_MISSING");
                        IntPtr slPtr = IntPtr.Zero;
                        Guid slKey = SublayerKey;
                        CheckRc(FwpmSubLayerGetByKey0(engine, ref slKey, out slPtr), "FwpmSubLayerGetByKey0");
                        ushort weight;
                        uint slFlags;
                        Guid slProvider;
                        try {
                            var slData = (SubLayerData)Marshal.PtrToStructure(slPtr, typeof(SubLayerData));
                            weight = slData.Weight;
                            slFlags = slData.Flags;
                            slProvider = slData.Provider != IntPtr.Zero
                                ? (Guid)Marshal.PtrToStructure(slData.Provider, typeof(Guid))
                                : Guid.Empty;
                        } finally {
                            if (slPtr != IntPtr.Zero) FwpmFreeMemory0(ref slPtr);
                        }
                        if (weight != CodexSublayerWeight)
                            throw new InvalidOperationException("SUBLAYER_WEIGHT_DRIFT");
                        if ((slFlags & FwpmSublayerFlagPersistent) == 0 || slProvider != ProviderKey)
                            throw new InvalidOperationException("SUBLAYER_METADATA_DRIFT");

                        var canonicalParts = new List<string>();
                        foreach (var expected in expectedMap.Values) {
                            Guid k = expected.Key;
                            IntPtr filterPtr = IntPtr.Zero;
                            uint getRc = FwpmFilterGetByKey0(engine, ref k, out filterPtr);
                            if (getRc == FwpEFilterNotFound)
                                throw new InvalidOperationException("FILTER_MISSING:" + expected.Name);
                            CheckRc(getRc, "FwpmFilterGetByKey0(" + expected.Name + ")");
                            try {
                                var f = (FilterData)Marshal.PtrToStructure(filterPtr, typeof(FilterData));
                                canonicalParts.Add(VerifyFilterConditionsAndDigest(f, expected, expectedSidPtr));
                            } finally {
                                if (filterPtr != IntPtr.Zero) FwpmFreeMemory0(ref filterPtr);
                            }
                        }
                        canonicalParts.Sort(StringComparer.Ordinal);

                        bool isAdmin = IsAdministrator();
                        List<Guid> ownedKeys;
                        bool ownedDenied;
                        bool globalEnumVerified = false;
                        int externalPreempting = 0;
                        if (TryEnumerateOwnedFilterKeys(engine, out ownedKeys, out ownedDenied)) {
                            if (ownedKeys.Count != expectedMap.Count)
                                throw new InvalidOperationException("FILTER_COUNT_DRIFT");
                            foreach (Guid k in ownedKeys) {
                                if (!expectedMap.ContainsKey(k))
                                    throw new InvalidOperationException("FILTER_KEY_DRIFT");
                            }
                            bool preemptDenied;
                            if (!TryCountExternalPreemptingPermits(engine, out externalPreempting, out preemptDenied)) {
                                if (isAdmin) CheckRc(ErrorAccessDenied, "FwpmFilterCreateEnumHandle0(all)");
                            } else {
                                if (externalPreempting > 0)
                                    throw new InvalidOperationException("EXTERNAL_PREEMPTING_PERMIT_FOUND");
                                globalEnumVerified = true;
                            }
                        } else if (isAdmin) {
                            CheckRc(ErrorAccessDenied, "FwpmFilterCreateEnumHandle0");
                        }

                        string canonical = String.Format(
                            CultureInfo.InvariantCulture,
                            "provider={0};sublayer={1};weight={2};sid={3};port={4};filters={5}",
                            ProviderKey.ToString("D"),
                            SublayerKey.ToString("D"),
                            (int)weight,
                            codexSid,
                            brokerPort,
                            String.Join(";", canonicalParts.ToArray()));
                        string policyDigest;
                        using (var sha = SHA256.Create()) {
                            policyDigest = BitConverter.ToString(sha.ComputeHash(Utf8.GetBytes(canonical)))
                                .Replace("-", "")
                                .ToLowerInvariant();
                        }

                        Console.WriteLine(Json.Serialize(new {
                            verified = true,
                            sublayer_weight = (int)weight,
                            weight_type = "FWP_UINT64",
                            filter_count = canonicalParts.Count,
                            conditions_verified = true,
                            clear_action_right = false,
                            global_enum_verified = globalEnumVerified,
                            external_preempting_permits = externalPreempting,
                            policy_digest = policyDigest,
                            codex_sid = codexSid,
                            broker_port = brokerPort,
                            phase2_provider_present = ObjectExists(engine, Phase2ProviderKey, true),
                            phase2_sublayer_present = ObjectExists(engine, Phase2SublayerKey, false)
                        }));
                        return 0;
                    } finally {
                        LocalFree(expectedSidPtr);
                        FwpmEngineClose0(engine);
                    }
                }
                if (mode == "--probe-dynamic-evaporation-v1") {
                    if (!IsAdministrator()) throw new InvalidOperationException("ADMINISTRATOR_REQUIRED");
                    string codexSid = ValidateAppContainerSid(Req(map, "codex-sid"));
                    int brokerPort = ParseBrokerPort(Req(map, "broker-port"));
                    Guid probeKey = DeterministicGuid("codex-dynamic-probe-" + Guid.NewGuid().ToString("N"));
                    var spec = new FilterSpec {
                        Key = probeKey,
                        Name = "AI-Assistant codex-dynamic-evaporation-probe",
                        Layer = LayerConnectV4,
                        Action = FwpActionPermit,
                        Weight = 210UL,
                        PermitBrokerTcp = true,
                        BrokerPort = brokerPort
                    };
                    var session = new SessionData { Flags = FwpmSessionFlagDynamic };
                    IntPtr sessPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(SessionData)));
                    Marshal.StructureToPtr(session, sessPtr, false);
                    IntPtr dynEngine = IntPtr.Zero;
                    bool presentWhileOpen = false;
                    bool absentAfterClose = false;
                    try {
                        CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, sessPtr, out dynEngine), "FwpmEngineOpen0(dyn)");
                        AddFilter(dynEngine, spec, codexSid, IntPtr.Zero, 0);
                        IntPtr data = IntPtr.Zero;
                        uint rcOpen = FwpmFilterGetByKey0(dynEngine, ref probeKey, out data);
                        if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
                        presentWhileOpen = (rcOpen == 0);
                    } finally {
                        if (dynEngine != IntPtr.Zero) FwpmEngineClose0(dynEngine);
                        Marshal.FreeHGlobal(sessPtr);
                    }
                    IntPtr checkEngine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, IntPtr.Zero, out checkEngine), "FwpmEngineOpen0(check)");
                    try {
                        IntPtr data = IntPtr.Zero;
                        uint rcClosed = FwpmFilterGetByKey0(checkEngine, ref probeKey, out data);
                        if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
                        absentAfterClose = (rcClosed == FwpEFilterNotFound);
                    } finally {
                        FwpmEngineClose0(checkEngine);
                    }
                    Console.WriteLine(Json.Serialize(new {
                        present_while_open = presentWhileOpen,
                        absent_after_close = absentAfterClose,
                        passed = presentWhileOpen && absentAfterClose
                    }));
                    return (presentWhileOpen && absentAfterClose) ? 0 : 1;
                }
                if (mode == "--remove-policy-v1") {
                    if (!IsAdministrator()) throw new InvalidOperationException("ADMINISTRATOR_REQUIRED");
                    IntPtr engine;
                    CheckRc(FwpmEngineOpen0(IntPtr.Zero, RpcCAuthnWinnt, IntPtr.Zero, IntPtr.Zero, out engine), "FwpmEngineOpen0");
                    bool txn = false;
                    try {
                        CheckRc(FwpmTransactionBegin0(engine, 0), "FwpmTransactionBegin0");
                        txn = true;
                        int deleted = 0;
                        foreach (Guid filterKey in EnumerateOwnedFilterKeys(engine)) {
                            Guid k = filterKey;
                            uint rc = FwpmFilterDeleteByKey0(engine, ref k);
                            if (rc != FwpEFilterNotFound) { CheckRc(rc, "FwpmFilterDeleteByKey0"); deleted++; }
                        }
                        Guid slKey = SublayerKey;
                        uint slRc = FwpmSubLayerDeleteByKey0(engine, ref slKey);
                        if (slRc != FwpESublayerNotFound) CheckRc(slRc, "FwpmSubLayerDeleteByKey0");
                        Guid pKey = ProviderKey;
                        uint pRc = FwpmProviderDeleteByKey0(engine, ref pKey);
                        if (pRc != FwpEProviderNotFound) CheckRc(pRc, "FwpmProviderDeleteByKey0");
                        CheckRc(FwpmTransactionCommit0(engine), "FwpmTransactionCommit0");
                        txn = false;

                        bool absent = EnumerateOwnedFilterKeys(engine).Count == 0 &&
                            !ObjectExists(engine, SublayerKey, false) &&
                            !ObjectExists(engine, ProviderKey, true);
                        Console.WriteLine(Json.Serialize(new {
                            outcome = absent ? "REMOVED" : "INCOMPLETE",
                            filters_deleted = deleted,
                            objects_absent = absent,
                            phase2_provider_present = ObjectExists(engine, Phase2ProviderKey, true),
                            phase2_sublayer_present = ObjectExists(engine, Phase2SublayerKey, false)
                        }));
                        return absent ? 0 : 2;
                    } finally {
                        if (txn) FwpmTransactionAbort0(engine);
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
