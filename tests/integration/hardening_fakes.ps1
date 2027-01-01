# SIMULATED Windows commands for test_remote_network_hardening.py. They have the same names and the
# same kinds of answers as the real ones, and only change the values in $sim.
$sim = [IO.File]::ReadAllText($simFile) | ConvertFrom-Json
$log = New-Object Collections.ArrayList
$reads = 0
function Do-Change([string] $Text) {
    $null = $log.Add($Text)
    if ($sim.fail -and $Text -like $sim.fail) { throw 'simulated failure' }
}
function Get-CodexDigest {
    $n = $script:reads; $script:reads++
    if ($n -lt @($sim.digests).Count) { return @($sim.digests)[$n] }
    return $expectedCodex
}
function Get-CimInstance([string] $ClassName, [string] $Filter) {
    if ($ClassName -eq 'Win32_LogicalDisk') { foreach ($d in $sim.drives) { @{ ProviderName = $d } }; return }
    if ($Filter -ne "Name='WebClient'") { throw 'unexpected query' }
    if ($sim.start -eq 'missing') { return }
    New-Object PSObject -Property @{ StartMode = $sim.start; DelayedAutoStart = $sim.delayed; State = $(if ($sim.running) { 'Running' } else { 'Stopped' }) }
}
function Invoke-Native([string] $File, [string] $Arguments) {
    if ($File -notlike '*\System32\sc.exe' -or $Arguments -notmatch '^config WebClient start= (\S+)$') { throw 'unexpected program' }
    $kind = $Matches[1]
    Do-Change "sc $Arguments"
    $sim.start = @{ disabled = 'Disabled'; demand = 'Manual'; auto = 'Auto'; 'delayed-auto' = 'Auto' }[$kind]
    $sim.delayed = $kind -eq 'delayed-auto'
}
function Get-Service([string] $Name) { if ($sim.tailscale) { @{ Name = $Name } } }
function Stop-Service([string] $Name, $WarningAction) { Do-Change "stop $Name"; $sim.running = $false }
function Start-Service([string] $Name) {
    Do-Change "start $Name"
    if ($sim.start -eq 'Disabled') { throw 'disabled' }
    $sim.running = $true
}
function Get-NetFirewallRule([string] $Name, [string] $PolicyStore) {
    if ($sim.fail -eq 'read rules') { Write-Error -Message 'Access denied' -ErrorId 'Windows System Error 5' -ErrorAction Stop }
    if (-not $sim.rules.PSObject.Properties[$Name]) {
        Write-Error -Message 'none' -ErrorId 'CmdletizationQuery_NotFound_InstanceID' -ErrorAction Stop
    }
    $r = $sim.rules.$Name
    New-Object PSObject -Property @{ Enabled = $r.enabled; Direction = $r.direction; Action = $r.action; Profile = $r.profile; r = $r }
}
function Get-NetFirewallPortFilter { process { New-Object PSObject -Property @{ Protocol = $_.r.protocol; RemotePort = $_.r.port } } }
function Get-NetFirewallAddressFilter { process { New-Object PSObject -Property @{ RemoteAddress = $_.r.addresses } } }
function Get-NetFirewallApplicationFilter { process { New-Object PSObject -Property @{ Program = 'Any' } } }
function New-NetFirewallRule($Name, $DisplayName, $Description, $PolicyStore, $Direction, $Action, $Profile, $Enabled, $Protocol, $RemotePort, $RemoteAddress) {
    Do-Change "new rule $Name"
    $sim.rules | Add-Member -NotePropertyName $Name -NotePropertyValue (New-Object PSObject -Property @{
        enabled = $Enabled; direction = $Direction; action = $Action; profile = $Profile
        protocol = $Protocol; port = $RemotePort; addresses = $RemoteAddress })
    'output that must not become the exit code'
}
function Remove-NetFirewallRule([string] $Name, [string] $PolicyStore) { Do-Change "remove rule $Name"; $sim.rules.PSObject.Properties.Remove($Name) }
function Get-NetAdapter([string] $Name) { if ($sim.adapter) { New-Object PSObject -Property @{ Name = $Name; InterfaceDescription = $sim.adapter } } }
function Get-NetAdapterBinding([string] $Name, [string] $ComponentID) { New-Object PSObject -Property @{ Enabled = $sim.bindings."$Name/$ComponentID" } }
function Enable-NetAdapterBinding([string] $Name, [string] $ComponentID) { Do-Change "enable $Name/$ComponentID"; $sim.bindings."$Name/$ComponentID" = $true }
function Disable-NetAdapterBinding([string] $Name, [string] $ComponentID) { Do-Change "disable $Name/$ComponentID"; $sim.bindings."$Name/$ComponentID" = $false }
function Get-NetFirewallProfile { New-Object PSObject -Property @{ Name = 'Public'; Enabled = $true } }
function Get-SmbMapping { foreach ($d in $sim.drives) { @{ RemotePath = $d } } }
function Get-Printer { foreach ($p in $sim.printers) { New-Object PSObject -Property @{ Name = $p; PortName = 'x' } } }
function Set-Acl { throw 'not simulated' }
function New-ProtectedFolder([string] $Path, [string] $Sddl) {
    Do-Change 'save folder'
    if ($log.Count -ne 1) { throw 'saved too late' }
    $null = New-Item -ItemType Directory -Path $Path
}
function Assert-Protected { if ($sim.fail -eq 'untrusted folder') { throw 'untrusted' } }
try { $code = ACTION } catch { Say "STOPPED: $($_.Exception.Message)"; $code = 1 }
$sim.fail = ''
[IO.File]::WriteAllText($outFile, (ConvertTo-Json @{ code = @($code); sim = $sim; log = @($log) } -Depth 8))
