#Requires -Version 5.1
<#
.SYNOPSIS
    Closes the Windows file sharing and WebDAV ways out of the remote gateway (P4_STAGE2.md).
.DESCRIPTION
    Without a switch it only reads. It shows the state now, what -Apply would change, and what could
    stop working. Run it in a normal window, so that it sees your network drives:

        powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1

    -Apply and -Undo need a PowerShell window that was opened as administrator.

    -Apply  1. Turns the Windows service WebClient (WebDAV) off and sets it to Disabled.
            2. Adds two firewall rules that block outgoing TCP 445 and 139 to internet addresses.
            3. Takes "File and Printer Sharing" and "Client for Microsoft Networks" off the
               Tailscale adapter. No other adapter is touched.
            The state from before is saved first. If a step fails, or the Codex attestation is not the
            expected one afterwards, everything that this run changed is put back.
    -Undo   Puts back exactly the saved state.

    Both are safe to run twice. DNS is not changed.
#>
[CmdletBinding(DefaultParameterSetName = 'Check')]
param(
    [Parameter(ParameterSetName = 'Apply', Mandatory = $true)] [switch] $Apply,
    [Parameter(ParameterSetName = 'Undo', Mandatory = $true)] [switch] $Undo
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$project = Split-Path -Parent $PSScriptRoot
$expectedCodex = '6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377'
# Only administrators can create or change anything below Program Files.
$folder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Network Hardening'
$folderSddl = 'O:BAG:SYD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FRFX;;;BU)'
$adapterName = 'Tailscale'
$adapterKind = 'Tailscale Tunnel'
# Every public address. Not in the list: home networks, this laptop, link-local, and 100.64.0.0/10,
# which Tailscale uses. 64:ff9b::/96 is how IPv6-only mobile networks reach IPv4 addresses.
$internet = @(
    '1.0.0.0-9.255.255.255', '11.0.0.0-100.63.255.255', '100.128.0.0-126.255.255.255',
    '128.0.0.0-169.253.255.255', '169.255.0.0-172.15.255.255', '172.32.0.0-192.167.255.255',
    '192.169.0.0-223.255.255.255', '2000::/3', '64:ff9b::/96'
)
# In the order in which they are changed.
$titles = [ordered]@{
    webclient_start   = 'WebClient service (WebDAV), start type'
    webclient_running = 'WebClient service (WebDAV), running'
    rule_445          = 'Firewall rule: block outgoing TCP 445 to the internet'
    rule_139          = 'Firewall rule: block outgoing TCP 139 to the internet'
    ms_server         = 'Tailscale adapter: File and Printer Sharing'
    ms_msclient       = 'Tailscale adapter: Client for Microsoft Networks'
}

function Say([string] $Text = '', [string] $Color = 'Gray') { Write-Host $Text -ForegroundColor $Color }

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# Passes the arguments exactly as written, with a time limit.
function Invoke-Native([string] $File, [string] $Arguments) {
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $File, $Arguments
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    $output = $process.StandardOutput.ReadToEndAsync()
    if (-not $process.WaitForExit(60000)) { $process.Kill(); throw "$(Split-Path -Leaf $File) did not answer." }
    if ($process.ExitCode -ne 0) { throw "$(Split-Path -Leaf $File) failed with code $($process.ExitCode)." }
    return $output.Result
}

function Get-CodexDigest {
    $code = "import sys; sys.path.insert(0, r'$(Join-Path $project 'scripts')'); import remote_phone_qual; print(remote_phone_qual.codex_digest())"
    foreach ($attempt in 1..2) {
        try { return (Invoke-Native (Join-Path $project '.venv\Scripts\python.exe') "-I -B -c `"$code`"").Trim() } catch {}
        Start-Sleep -Milliseconds 500
    }
    return 'could not be checked'
}

# ----- Reading -----

function Get-RuleName([string] $Port) { return "AIAssistant-Block-SMB-TCP$Port-Out" }

function Read-Rule([string] $Port) {
    try { $rule = Get-NetFirewallRule -Name (Get-RuleName $Port) -PolicyStore PersistentStore -ErrorAction Stop } catch {
        # Only a clear "not found" counts as absent.
        if ($_.FullyQualifiedErrorId -like 'CmdletizationQuery_NotFound*') { return 'absent' }
        throw
    }
    $ports = $rule | Get-NetFirewallPortFilter
    $addresses = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress)
    $program = ($rule | Get-NetFirewallApplicationFilter).Program
    $same = "$($rule.Enabled) $($rule.Direction) $($rule.Action) $($rule.Profile)" -eq 'True Outbound Block Any' -and
        "$($ports.Protocol) $($ports.RemotePort)" -eq "TCP $Port" -and $program -eq 'Any' -and
        -not (Compare-Object $addresses $internet)
    return $(if ($same) { 'present' } else { 'changed' })
}

function Read-Setting([string] $Name) {
    if ($Name -like 'webclient_*') {
        $service = Get-CimInstance -ClassName Win32_Service -Filter "Name='WebClient'"
        if (-not $service) { return $(if ($Name -eq 'webclient_start') { 'missing' } else { $false }) }
        if ($Name -eq 'webclient_running') { return $service.State -ne 'Stopped' }
        return "$($service.StartMode)$(if ($service.StartMode -eq 'Auto' -and $service.DelayedAutoStart) { 'Delayed' })"
    }
    if ($Name -like 'rule_*') { return Read-Rule $Name.Substring(5) }
    # Exactly this adapter, by its name and its kind.
    $adapters = @(Get-NetAdapter -Name $adapterName -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceDescription -eq $adapterKind })
    if ($adapters.Count -ne 1) { return 'missing' }
    $binding = @(Get-NetAdapterBinding -Name $adapterName -ComponentID $Name)
    if ($binding.Count -ne 1) { return 'missing' }
    return [bool]$binding[0].Enabled
}

function Read-State {
    $state = [ordered]@{}
    foreach ($name in $titles.Keys) { $state[$name] = Read-Setting $name }
    return $state
}

function Get-Wanted($Now) {
    $wanted = [ordered]@{
        webclient_start = 'Disabled'; webclient_running = $false; rule_445 = 'present'; rule_139 = 'present'
        ms_server = $false; ms_msclient = $false
    }
    # Without the service there is nothing to turn off.
    if ($Now.webclient_start -eq 'missing') { $wanted.webclient_start = 'missing' }
    return $wanted
}

function Get-Differences($Now, $Wanted) {
    return @($titles.Keys | Where-Object { "$($Now[$_])" -ne "$($Wanted[$_])" })
}

# As text: PowerShell takes $true -eq 'missing' for true.
function Test-NoAdapter($State) { return 'missing' -in "$($State.ms_server)", "$($State.ms_msclient)" }

# ----- Changing -----

function Set-Setting([string] $Name, $Value) {
    if ("$(Read-Setting $Name)" -eq "$Value") { return }
    switch -Wildcard ($Name) {
        'webclient_start' {
            $kinds = @{ Disabled = 'disabled'; Manual = 'demand'; Auto = 'auto'; AutoDelayed = 'delayed-auto' }
            if (-not $kinds.ContainsKey("$Value")) { throw "The start type $Value is unknown." }
            $null = Invoke-Native (Join-Path ([Environment]::SystemDirectory) 'sc.exe') "config WebClient start= $($kinds["$Value"])"
        }
        'webclient_running' { if ($Value) { Start-Service -Name WebClient } else { Stop-Service -Name WebClient -WarningAction SilentlyContinue } }
        'rule_*' {
            $port = $Name.Substring(5)
            if ($Value -eq 'present') {
                $null = New-NetFirewallRule -Name (Get-RuleName $port) -DisplayName "AI Assistant: block file sharing to the internet (TCP $port)" `
                    -Description 'Made by Set-RemoteNetworkHardening.ps1. Remove it with -Undo.' -PolicyStore PersistentStore `
                    -Direction Outbound -Action Block -Profile Any -Enabled True -Protocol TCP -RemotePort $port -RemoteAddress $internet
            } else {
                Remove-NetFirewallRule -Name (Get-RuleName $port) -PolicyStore PersistentStore
            }
        }
        'ms_*' {
            if ("$(Read-Setting $Name)" -eq 'missing') { throw 'The Tailscale adapter was not found. Start Tailscale first.' }
            if ($Value) { Enable-NetAdapterBinding -Name $adapterName -ComponentID $Name }
            else { Disable-NetAdapterBinding -Name $adapterName -ComponentID $Name }
        }
    }
    $now = Read-Setting $Name
    if ("$now" -ne "$Value") { throw "It is '$now' and not '$Value'." }
}

# Puts back every setting. One that fails does not stop the others.
function Restore-State($Before) {
    # Tailscale was uninstalled, for example by the Codex rollback. Its adapter settings went with it.
    $gone = -not (Get-Service -Name 'Tailscale' -ErrorAction SilentlyContinue)
    foreach ($name in $titles.Keys) {
        if ($name -like 'ms_*' -and $gone -and "$(Read-Setting $name)" -eq 'missing') {
            Say "  not needed, Tailscale is not installed: $($titles[$name])"
            continue
        }
        try { $null = Set-Setting $name $Before[$name] } catch { "$($titles[$name]): $($_.Exception.Message)" }
    }
}

# ----- The saved state -----

function New-ProtectedFolder([string] $Path, [string] $Sddl) {
    $null = New-Item -ItemType Directory -Path $Path
    $security = New-Object Security.AccessControl.DirectorySecurity
    $security.SetSecurityDescriptorSddlForm($Sddl)
    Set-Acl -LiteralPath $Path -AclObject $security
}

# Anything that somebody else could have changed is not trusted.
function Assert-Protected([string] $Path, [string] $Sddl) {
    $expected = New-Object Security.AccessControl.DirectorySecurity
    $expected.SetSecurityDescriptorSddlForm($Sddl)
    $sections = [Security.AccessControl.AccessControlSections]'Access, Owner'
    $actual = (Get-Acl -LiteralPath $Path).GetSecurityDescriptorSddlForm($sections) -replace 'D:PAI', 'D:P'
    if ($actual -ne ($expected.GetSecurityDescriptorSddlForm($sections) -replace 'D:PAI', 'D:P')) { throw "The permissions of $Path are not the expected ones." }
    foreach ($item in @(Get-Item -LiteralPath $Path -Force) + @(Get-ChildItem -LiteralPath $Path -Force)) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$($item.FullName) is a link." }
        if ($item.PSIsContainer) { continue }
        $acl = Get-Acl -LiteralPath $item.FullName
        if ($acl.AreAccessRulesProtected -or @($acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])).Count -or
            $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin 'S-1-5-32-544', 'S-1-5-18') {
            throw "$($item.FullName) has an unexpected owner or permission."
        }
    }
}

function Get-SavedPath { return Join-Path $folder 'before.json' }

function Read-Saved {
    if (-not (Test-Path -LiteralPath (Get-SavedPath))) { return $null }
    Assert-Protected $folder $folderSddl
    $content = [IO.File]::ReadAllText((Get-SavedPath)) | ConvertFrom-Json
    $before = [ordered]@{}
    foreach ($name in $titles.Keys) { $before[$name] = $content.$name }
    $good = "$($before.webclient_start)" -in 'Disabled', 'Manual', 'Auto', 'AutoDelayed', 'missing' -and
        $before.webclient_running -is [bool] -and $before.ms_server -is [bool] -and $before.ms_msclient -is [bool] -and
        "$($before.rule_445) $($before.rule_139)" -eq 'absent absent'
    if (-not $good) { throw "The saved state in $(Get-SavedPath) is damaged." }
    return $before
}

function Save-State($State) {
    if (-not (Test-Path -LiteralPath $folder)) { New-ProtectedFolder $folder $folderSddl }
    Assert-Protected $folder $folderSddl
    $new = Join-Path $folder 'before.new'
    [IO.File]::WriteAllText($new, (ConvertTo-Json $State), (New-Object Text.ASCIIEncoding))
    # The name appears only when the file is complete.
    [IO.File]::Move($new, (Get-SavedPath))
    if (@(Get-Differences (Read-Saved) $State).Count) { throw 'The saved state is not the state that was read.' }
}

function Remove-Saved {
    foreach ($name in 'before.new', 'before.json') {
        $file = Join-Path $folder $name
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
    }
    # Without -Recurse: if anything else is in there, it stays.
    if ((Test-Path -LiteralPath $folder) -and -not @(Get-ChildItem -LiteralPath $folder -Force).Count) { Remove-Item -LiteralPath $folder -Force }
}

# ----- The three actions -----

# What would happen to one network folder. It does not look up names and does not connect.
function Get-PathEffect([string] $Path) {
    if ($Path -match '^https?://|^\\\\[^\\]+@(SSL|\d+)|\\DavWWWRoot(\\|$)') { return 'STOPS (WebDAV)' }
    $server = ($Path -replace '^\\\\', '' -split '\\')[0].Trim('[', ']').ToLowerInvariant()
    $address = $null
    if ([Net.IPAddress]::TryParse($server, [ref]$address)) {
        $b = $address.GetAddressBytes()
        if ($b.Length -eq 16) {
            if ($server.StartsWith('fd7a:115c:a1e0:')) { return 'CHECK: should stop (Tailscale)' }
            return $(if (($b[0] -band 0xE0) -eq 0x20) { 'STOPS (internet address)' } else { 'keeps working' })
        }
        if ($b[0] -eq 100 -and ($b[1] -band 0xC0) -eq 64) { return 'CHECK: should stop (Tailscale)' }
        $local = $b[0] -in 10, 127 -or ($b[0] -eq 172 -and ($b[1] -band 0xF0) -eq 16) -or
            ($b[0] -eq 192 -and $b[1] -eq 168) -or ($b[0] -eq 169 -and $b[1] -eq 254)
        return $(if ($local) { 'keeps working' } else { 'STOPS (internet address)' })
    }
    if ($server.EndsWith('.ts.net')) { return 'CHECK: should stop (Tailscale)' }
    if ($server.EndsWith('.file.core.windows.net')) { return 'STOPS (Azure Files)' }
    if ($server -notmatch '\.' -or $server -match '\.(local|lan|home|internal|home\.arpa|fritz\.box)$') { return 'keeps working, if it is in your home network' }
    return 'CHECK: stops if this server is on the internet or is reached through Tailscale'
}

function Get-NetworkUses {
    $paths = @()
    try { $paths += @(Get-SmbMapping -ErrorAction Stop | ForEach-Object { [string]$_.RemotePath }) } catch { 'Network drives: could not be read completely.' }
    try { $paths += @(Get-CimInstance -ClassName Win32_LogicalDisk -Filter 'DriveType=4' | ForEach-Object { [string]$_.ProviderName }) } catch { 'Network drives: could not be read completely.' }
    if (Test-Path -LiteralPath 'HKCU:\Network') {
        $paths += @(Get-ChildItem -LiteralPath 'HKCU:\Network' | ForEach-Object { [string]$_.GetValue('RemotePath') })
    }
    foreach ($path in @($paths | Where-Object { $_ } | Sort-Object -Unique)) { "Network drive ${path}: $(Get-PathEffect $path)" }
    $places = Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'Microsoft\Windows\Network Shortcuts'
    if (Test-Path -LiteralPath $places) {
        foreach ($place in Get-ChildItem -LiteralPath $places) { "Network location '$($place.BaseName)': CHECK: stops if it is a web folder, or a server on the internet or in Tailscale" }
    }
    try {
        foreach ($printer in Get-Printer -ErrorAction Stop) {
            $path = @($printer.Name, $printer.PortName | Where-Object { $_ -like '\\*' })[0]
            if ($path) { "Printer ${path}: $(Get-PathEffect $path)" }
        }
    } catch { 'Printers: could not be read.' }
}

function Format-Value($Value) {
    if ($Value -is [bool]) { return $(if ($Value) { 'on' } else { 'off' }) }
    return "$Value"
}

function Show-State($Now, $Wanted) {
    foreach ($name in $titles.Keys) {
        $change = if ("$($Now[$name])" -eq "$($Wanted[$name])") { 'no change' } else { "-Apply makes it: $(Format-Value $Wanted[$name])" }
        Say ('  {0,-58} {1,-10} {2}' -f $titles[$name], (Format-Value $Now[$name]), $change)
    }
}

function Show-Limits {
    Say
    Say 'What this does not do:' Cyan
    Say '  - Tailscale makes its adapter new at every start. After a restart of Windows or Tailscale, expect the'
    Say '    two adapter settings to be on again. Run this check then, and -Apply again if they are.'
    Say '  - Windows can also use file sharing over QUIC (UDP 443) and over other ports. The two rules do not block'
    Say '    that, so this way out becomes smaller but is not closed (P4_STAGE2.md).'
    Say '  - Windows name lookups (DNS) stay as they are.'
}

function Invoke-Check {
    Say 'READ-ONLY CHECK. Nothing is changed.' Cyan
    $now = Read-State
    $wanted = Get-Wanted $now
    Show-State $now $wanted
    Say "  Saved state for -Undo: $(if (Test-Path -LiteralPath (Get-SavedPath)) { 'exists' } else { 'none' })"
    $digest = Get-CodexDigest
    Say "  Codex attestation: $(if ($digest -eq $expectedCodex) { 'as expected' } else { "NOT as expected ($digest). -Apply would change nothing." })"
    if (Test-NoAdapter $now) { Say '  The Tailscale adapter was not found. Start Tailscale before -Apply.' Yellow }
    if ('changed' -in $now.rule_445, $now.rule_139) { Say '  A rule with the name of this script has other content. Run -Undo first.' Yellow }
    $off = @(Get-NetFirewallProfile | Where-Object { "$($_.Enabled)" -ne 'True' } | ForEach-Object { $_.Name })
    if ($off.Count) { Say "  Windows Firewall is off for: $($off -join ', '). The two rules do nothing there." Yellow }
    Say
    Say 'What could stop working:' Cyan
    Say '  - Web folders (WebDAV) in Explorer, such as old SharePoint views. OneDrive and browsers do not use this.'
    Say '  - Network drives on the internet, such as Azure Files, and a server at home that is reached by its'
    Say '    public IPv6 address. Drives and printers at home by name or private address keep working.'
    Say '  - File and printer sharing through Tailscale, in both directions.'
    Say
    Say 'Network drives and printers that use these features, in this Windows account:' Cyan
    $uses = @(Get-NetworkUses)
    if (-not $uses.Count) { Say '  None found.' Green }
    foreach ($line in $uses) { Say "  - $line" $(if ($line -match ': (STOPS|CHECK)') { 'Yellow' } else { 'Gray' }) }
    Show-Limits
    return 0
}

function Invoke-Apply {
    $now = Read-State
    $wanted = Get-Wanted $now
    $saved = Read-Saved
    # Every reason to stop comes before the first change.
    if (Test-NoAdapter $now) { throw 'The Tailscale adapter was not found. Start Tailscale first. Nothing was changed.' }
    if ('changed' -in $now.rule_445, $now.rule_139) { throw 'A firewall rule with the name of this script has other content. Run -Undo first. Nothing was changed.' }
    if (-not $saved -and 'present' -in $now.rule_445, $now.rule_139) { throw 'The rules exist, but the saved state is missing. Nothing was changed. Report this.' }
    $digest = Get-CodexDigest
    if ($digest -ne $expectedCodex) { throw "The Codex attestation is not the expected one ($digest). Nothing was changed. Report this." }
    if (-not @(Get-Differences $now $wanted).Count) { Say 'Everything is already set. Nothing was changed.' Green; Show-Limits; return 0 }
    # The first saved state stays. A second run must not overwrite it.
    if (-not $saved) {
        try { Save-State $now } catch {
            $reason = $_.Exception.Message
            try { Remove-Saved } catch {}
            throw "The state could not be saved. Nothing was changed. $reason"
        }
    }
    $reason = ''
    foreach ($name in $titles.Keys) {
        try { $null = Set-Setting $name $wanted[$name]; Say "  done: $($titles[$name])" } catch { $reason = "$($titles[$name]): $($_.Exception.Message)"; break }
    }
    if (-not $reason) {
        $digest = Get-CodexDigest
        if ($digest -ne $expectedCodex) { $reason = "The Codex attestation changed ($digest)." }
    }
    if ($reason) {
        Say "FAILED. $reason" Red
        Say 'Everything that this run changed is put back.' Yellow
        $problems = @(Restore-State $now)
        foreach ($text in $problems) { Say "  could not be put back: $text" Red }
        if (-not $problems.Count) {
            if (-not $saved) { Remove-Saved }
            Say 'Everything is as before this run.' Yellow
        } else { Say "The saved state is in $(Get-SavedPath). Run this script again with -Undo." Red }
        $digest = Get-CodexDigest
        Say "Codex attestation now: $(if ($digest -eq $expectedCodex) { 'as expected' } else { "NOT as expected ($digest). Do not use Codex. Report this." })" Yellow
        return 1
    }
    Say 'DONE. All settings are made, and the Codex attestation is unchanged.' Green
    Say "The state from before is saved in $(Get-SavedPath). -Undo puts it back."
    Show-Limits
    return 0
}

function Invoke-Undo {
    $saved = Read-Saved
    if (-not $saved) {
        $now = Read-State
        if (@($now.rule_445, $now.rule_139 | Where-Object { $_ -ne 'absent' }).Count) { throw 'The rules exist, but the saved state is missing. Nothing was changed. Report this.' }
        # Left behind when saving was interrupted. Nothing had been changed then.
        if (Test-Path -LiteralPath $folder) { Assert-Protected $folder $folderSddl; Remove-Saved }
        Say 'There is no saved state, so there is nothing to undo.' Green
        return 0
    }
    $problems = @(Restore-State $saved)
    foreach ($text in $problems) { Say "  could not be put back: $text" Red }
    if ($problems.Count) {
        Say "FAILED. The saved state stays in $(Get-SavedPath). Run -Undo again." Red
        return 1
    }
    Remove-Saved
    $digest = Get-CodexDigest
    Say 'DONE. Everything is as it was before.' Green
    if ($digest -eq $expectedCodex) { return 0 }
    Say "The Codex attestation is NOT as expected ($digest). Do not use Codex. Report this." Red
    return 1
}

# ----- Start. The tests replace everything below this line. -----

try {
    if (($Apply -or $Undo) -and -not (Test-Administrator)) { throw 'Open a PowerShell window as administrator for this. Nothing was changed.' }
    $code = if ($Apply) { Invoke-Apply } elseif ($Undo) { Invoke-Undo } else { Invoke-Check }
    exit $code
} catch {
    Say "STOPPED: $($_.Exception.Message)" Red
    exit 1
}
