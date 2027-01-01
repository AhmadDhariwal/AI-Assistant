using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace Assistant.PolicyEnforcer
{
    // No method in this boundary grants ACL access or installs policy.
    internal interface IRemovalApi
    {
        uint Open(out IntPtr engine);
        uint Close(IntPtr engine);
        uint Begin(IntPtr engine);
        uint Commit(IntPtr engine);
        uint Abort(IntPtr engine);
        List<Guid> OwnedFilters(IntPtr engine);
        uint DeleteFilter(IntPtr engine, Guid key);
        uint DeleteSublayer(IntPtr engine);
        uint DeleteProvider(IntPtr engine);
        bool Absent(IntPtr engine);
    }

    internal sealed class RemovalResult
    {
        public string outcome = "REMOVAL_FAILED";
        public bool policy_objects_absent;
        public bool engine_acl_restored = false;
        public List<string> errors = new List<string>();
    }

    internal static class Removal
    {
        internal static bool ObserveAbsent(Func<uint> begin, Func<bool> inspect,
            Func<uint> commit, Func<uint> abort)
        {
            Check(begin(), "FwpmTransactionBegin0(read)");
            try {
                bool absent = inspect();
                Check(commit(), "FwpmTransactionCommit0(read)");
                return absent;
            } catch (Exception primary) {
                try {
                    Check(abort(), "FwpmTransactionAbort0(read)");
                } catch (Exception cleanup) {
                    throw new InvalidOperationException(primary.Message + ";" + cleanup.Message);
                }
                throw;
            }
        }

        internal static void Check(uint code, string operation)
        {
            if (code != 0) throw new InvalidOperationException(operation + ":0x" + code.ToString("x8"));
        }

        internal static List<Guid> EnumerateWithCleanup(Func<List<Guid>> read, Func<uint> destroy)
        {
            Exception primary = null;
            List<Guid> keys = null;
            try {
                keys = read();
            } catch (Exception failure) {
                primary = failure;
            }
            uint code;
            try {
                code = destroy();
            } catch (Exception cleanup) {
                if (primary != null) throw new InvalidOperationException(primary.Message + ";" + cleanup.Message);
                throw;
            }
            if (primary != null && code != 0)
                throw new InvalidOperationException(primary.Message + ";FwpmFilterDestroyEnumHandle0:0x" + code.ToString("x8"));
            if (primary != null) throw primary;
            Check(code, "FwpmFilterDestroyEnumHandle0");
            return keys;
        }

        internal static RemovalResult Run(IRemovalApi api)
        {
            var result = new RemovalResult();
            IntPtr engine = IntPtr.Zero;
            bool transaction = false, commitAttempted = false, opened = false;
            try {
                Check(api.Open(out engine), "FwpmEngineOpen0");
                opened = true;
                Check(api.Begin(engine), "FwpmTransactionBegin0");
                transaction = true;
                foreach (Guid key in api.OwnedFilters(engine)) {
                    uint code = api.DeleteFilter(engine, key);
                    if (code != 0x80320003) Check(code, "FwpmFilterDeleteByKey0");
                }
                uint sl = api.DeleteSublayer(engine);
                if (sl != 0x80320007) Check(sl, "FwpmSubLayerDeleteByKey0");
                uint provider = api.DeleteProvider(engine);
                if (provider != 0x80320005) Check(provider, "FwpmProviderDeleteByKey0");
                commitAttempted = true;
                Check(api.Commit(engine), "FwpmTransactionCommit0");
                transaction = false;
                result.outcome = "POLICY_STATE_UNKNOWN";
                // A fresh enumeration/get-by-key observation, never the deletion snapshot.
                result.policy_objects_absent = api.Absent(engine);
                if (result.policy_objects_absent) result.outcome = "PARTIAL_CLEANUP";
                else result.errors.Add("POLICY_OBJECTS_REMAIN");
            } catch (Exception failure) {
                result.errors.Add(failure.Message);
                if (commitAttempted) result.outcome = "POLICY_STATE_UNKNOWN";
                if (transaction) {
                    try {
                        Check(api.Abort(engine), "FwpmTransactionAbort0");
                    } catch (Exception abort) {
                        result.errors.Add(abort.Message);
                        result.outcome = "POLICY_STATE_UNKNOWN";
                    }
                }
            } finally {
                if (opened) {
                    try {
                        Check(api.Close(engine), "FwpmEngineClose0");
                    } catch (Exception close) {
                        result.errors.Add(close.Message);
                        result.outcome = "POLICY_STATE_UNKNOWN";
                    }
                }
            }
            return result;
        }
    }

    internal static partial class Program
    {
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmSubLayerGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);
        [DllImport("fwpuclnt.dll")]
        private static extern uint FwpmProviderGetByKey0(IntPtr engine, ref Guid key, out IntPtr data);

        private sealed class NativeRemovalApi : IRemovalApi
        {
            public uint Open(out IntPtr engine)
            {
                return FwpmEngineOpen0(IntPtr.Zero, 10, IntPtr.Zero, IntPtr.Zero, out engine);
            }

            public uint Close(IntPtr engine)
            {
                return FwpmEngineClose0(engine);
            }

            public uint Begin(IntPtr engine)
            {
                return FwpmTransactionBegin0(engine, 0);
            }

            public uint Commit(IntPtr engine)
            {
                return FwpmTransactionCommit0(engine);
            }

            public uint Abort(IntPtr engine)
            {
                return FwpmTransactionAbort0(engine);
            }

            public uint DeleteFilter(IntPtr engine, Guid key)
            {
                return FwpmFilterDeleteByKey0(engine, ref key);
            }

            public uint DeleteSublayer(IntPtr engine)
            {
                Guid key = SublayerKey;
                return FwpmSubLayerDeleteByKey0(engine, ref key);
            }

            public uint DeleteProvider(IntPtr engine)
            {
                Guid key = ProviderKey;
                return FwpmProviderDeleteByKey0(engine, ref key);
            }

            public List<Guid> OwnedFilters(IntPtr engine)
            {
                var keys = new List<Guid>();
                IntPtr handle;
                CheckRc(FwpmFilterCreateEnumHandle0(engine, IntPtr.Zero, out handle), "FwpmFilterCreateEnumHandle0");
                return Removal.EnumerateWithCleanup(() => {
                    while (true) {
                        IntPtr entries = IntPtr.Zero;
                        uint count;
                        uint code = FwpmFilterEnum0(engine, handle, 128, out entries, out count);
                        try {
                            CheckRc(code, "FwpmFilterEnum0");
                            if (count > 128 || (count != 0 && entries == IntPtr.Zero))
                                throw new InvalidOperationException("FILTER_PAGE_INVALID");
                            for (int i = 0; i < count; i++) {
                                var filter = (FilterData)Marshal.PtrToStructure(Marshal.ReadIntPtr(entries, i * IntPtr.Size), typeof(FilterData));
                                bool provider = filter.Provider != IntPtr.Zero &&
                                    (Guid)Marshal.PtrToStructure(filter.Provider, typeof(Guid)) == ProviderKey;
                                if (filter.Sublayer == SublayerKey || provider) {
                                    if (filter.Sublayer != SublayerKey || !provider)
                                        throw new InvalidOperationException("POLICY_OWNERSHIP_UNPROVEN");
                                    keys.Add(filter.Key);
                                }
                            }
                            if (count < 128) break;
                        } finally {
                            if (entries != IntPtr.Zero) FwpmFreeMemory0(ref entries);
                        }
                    }
                    return keys;
                }, () => FwpmFilterDestroyEnumHandle0(engine, handle));
            }

            public bool Absent(IntPtr engine)
            {
                // Keep postconditions in one read transaction, separate from deletion.
                return Removal.ObserveAbsent(() => FwpmTransactionBegin0(engine, 1),
                    () => ObjectsAbsent(engine), () => FwpmTransactionCommit0(engine),
                    () => FwpmTransactionAbort0(engine));
            }

            private bool ObjectsAbsent(IntPtr engine)
            {
                if (OwnedFilters(engine).Count != 0) return false;
                Guid key = SublayerKey;
                IntPtr data = IntPtr.Zero;
                uint code = FwpmSubLayerGetByKey0(engine, ref key, out data);
                try {
                    if (code == 0) return false;
                    if (code != 0x80320007) CheckRc(code, "FwpmSubLayerGetByKey0");
                } finally {
                    if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
                }
                key = ProviderKey;
                code = FwpmProviderGetByKey0(engine, ref key, out data);
                try {
                    if (code == 0) return false;
                    if (code != 0x80320005) CheckRc(code, "FwpmProviderGetByKey0");
                } finally {
                    if (data != IntPtr.Zero) FwpmFreeMemory0(ref data);
                }
                return true;
            }
        }
    }
}
