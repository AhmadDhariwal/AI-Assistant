using System;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Assistant.PolicyEnforcer;

internal sealed class FakeRemoval : IRemovalApi
{
    internal string Scenario;
    internal List<string> Calls = new List<string>();
    private bool deleted;
    private uint Step(string name)
    {
        Calls.Add(name);
        if (Scenario == "Timeout" && name == "Begin") return 0x80320012u;
        return Array.IndexOf(Scenario.Split('+'), name) >= 0 ? 5u : 0u;
    }

    public uint Open(out IntPtr engine)
    {
        engine = new IntPtr(1);
        return Step("Open");
    }

    public uint Close(IntPtr engine)
    {
        return Step("Close");
    }

    public uint Begin(IntPtr engine)
    {
        return Step("Begin");
    }

    public uint Commit(IntPtr engine)
    {
        uint rc = Step("Commit");
        if (rc == 0) deleted = true;
        return rc;
    }

    public uint Abort(IntPtr engine)
    {
        return Step("Abort");
    }

    public List<Guid> OwnedFilters(IntPtr engine)
    {
        Removal.Check(Step("CreateEnumeration"), "FwpmFilterCreateEnumHandle0");
        return Removal.EnumerateWithCleanup(() => {
            Removal.Check(Step("Enumerate"), "FwpmFilterEnum0");
            return deleted ? new List<Guid>() : new List<Guid> { Guid.Empty };
        }, () => Step("DestroyEnumeration"));
    }

    public uint DeleteFilter(IntPtr engine, Guid key)
    {
        uint rc = Step("DeleteFilter");
        if (Scenario == "MissingFilter") return 0x80320003u;
        if (Scenario == "WrongMissing") return 0x80320004u;
        return rc;
    }

    public uint DeleteSublayer(IntPtr engine)
    {
        uint rc = Step("DeleteSublayer");
        return deleted && rc == 0 ? 0x80320007u : rc;
    }

    public uint DeleteProvider(IntPtr engine)
    {
        uint rc = Step("DeleteProvider");
        return deleted && rc == 0 ? 0x80320005u : rc;
    }

    public bool Absent(IntPtr engine)
    {
        return Removal.ObserveAbsent(() => Step("BeginRead"), () => {
            Removal.Check(Step("Verify"), "Verify");
            return Scenario != "Remains";
        }, () => Step("CommitRead"), () => Step("AbortRead"));
    }

    internal static int Main(string[] args)
    {
        var api = new FakeRemoval { Scenario = args[0] };
        var result = Removal.Run(api);
        var again = args[0] == "Repeat" ? Removal.Run(api) : null;
        Console.WriteLine(new JavaScriptSerializer().Serialize(new { result, again, calls = api.Calls }));
        return 0;
    }
}
