#Requires -Version 5.1
<#
.SYNOPSIS
    One-time setup of the remote gateway (ADR-0017, Phase 4 Stage 1B). Run as administrator.
.DESCRIPTION
    -WhatIf lists every change and makes none. It needs no administrator rights and no staged files.
    A repeat run checks the installation and changes nothing. If any step fails, everything is
    removed again. To update, run Remove-RemoteGateway.ps1 first. Setup never starts the gateway.
.EXAMPLE
    .\scripts\Install-RemoteGateway.ps1 -WhatIf
.EXAMPLE
    .\scripts\Install-RemoteGateway.ps1 -ManifestSha256 <value printed by build_remote_gateway.py>
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string] $StagePath = '',
    [ValidatePattern('^$|^[0-9a-fA-F]{64}$')]
    [string] $ManifestSha256 = '',
    [ValidatePattern('^$|^S-1-5-21-\d+-\d+-\d+-\d+$')]
    [string] $OwnerSid = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$account = 'NT AUTHORITY\LocalService'
$accountSid = 'S-1-5-80-737881787-681405374-4183304525-80416743-1599490188'
$folder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway'
$helper = Join-Path $folder 'RemotePolicyEnforcer.exe'
$command = "`"$folder\runtime\python.exe`" -I -m ai_assistant.gateway"
$serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
$sc = Join-Path ([Environment]::SystemDirectory) 'sc.exe'
$dryRun = [bool]$WhatIfPreference
if (-not $StagePath) { $StagePath = Join-Path (Split-Path -Parent $PSScriptRoot) 'vendor\remote-gateway' }
if (-not $OwnerSid) { $OwnerSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
# Full control: SYSTEM and Administrators. Read and run: the service and the owner. No one else.
$folderSddl = "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;$accountSid)(A;OICI;0x1200a9;;;$OwnerSid)"
# The owner gets start (RP), stop (WP) and status (LC) only.
$serviceSddl = "D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;LCRPWP;;;$OwnerSid)"

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-ReparsePoint([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    return [bool]((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Assert-NoReparseInParents([string] $TargetPath) {
    $cursor = [IO.Path]::GetFullPath($TargetPath)
    while ($cursor -and $cursor.Length -gt 3) {
        if ((Test-Path -LiteralPath $cursor) -and (Test-ReparsePoint $cursor)) {
            throw "Refusing reparse point path: $cursor"
        }
        $parent = Split-Path -Parent $cursor
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
}

function Assert-NoReparseInTree([string] $RootPath) {
    $full = [IO.Path]::GetFullPath($RootPath)
    if (-not (Test-Path -LiteralPath $full)) { return }
    if (Test-ReparsePoint $full) { throw "Refusing reparse point: $full" }
    $queue = New-Object Collections.Generic.Queue[string]
    $item = Get-Item -LiteralPath $full -Force
    if ($item.PSIsContainer) { $queue.Enqueue($full) }
    while ($queue.Count -gt 0) {
        $dir = $queue.Dequeue()
        foreach ($child in @(Get-ChildItem -LiteralPath $dir -Force)) {
            if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing reparse point inside tree: $($child.FullName)"
            }
            if ($child.PSIsContainer) { $queue.Enqueue($child.FullName) }
        }
    }
}

# Passes the arguments exactly as written. PowerShell 5.1 and 7 quote differently.
function Invoke-Native([string] $File, [string] $Arguments) {
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $File, $Arguments
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    $output = $process.StandardOutput.ReadToEnd()
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "$(Split-Path -Leaf $File) $Arguments failed with code $($process.ExitCode). $output" }
    return $output
}

function New-ProtectedFolder([string] $Path, [string] $Sddl) {
    $null = New-Item -ItemType Directory -Path $Path
    $security = New-Object Security.AccessControl.DirectorySecurity
    $security.SetSecurityDescriptorSddlForm($Sddl)
    Set-Acl -LiteralPath $Path -AclObject $security
}

function Get-FolderProblem([string] $Path, [string] $Sddl) {
    $expected = New-Object Security.AccessControl.DirectorySecurity
    $expected.SetSecurityDescriptorSddlForm($Sddl)
    $sections = [Security.AccessControl.AccessControlSections]'Access, Owner'
    $actual = (Get-Acl -LiteralPath $Path).GetSecurityDescriptorSddlForm($sections) -replace 'D:PAI', 'D:P'
    if ($actual -ne ($expected.GetSecurityDescriptorSddlForm($sections) -replace 'D:PAI', 'D:P')) { 'The folder permissions are different.' }
    $owner = $expected.GetOwner([Security.Principal.SecurityIdentifier]).Value
    foreach ($item in Get-ChildItem -LiteralPath $Path -Recurse -Force) {
        $acl = Get-Acl -LiteralPath $item.FullName
        $own = @($acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])).Count
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $acl.AreAccessRulesProtected -or $own -or
            $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $owner) { "Unexpected link, owner or permission: $($item.FullName)" }
    }
}

# Checks the copied files, never the staging folder, which the owner's programs can change.
function Get-FileProblem([string] $Path, [string] $Digest) {
    $manifest = Join-Path $Path 'manifest.json'
    if (-not (Test-Path -LiteralPath $manifest)) { return 'The file list is missing. Setup was probably interrupted.' }
    if ((Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash -ne $Digest) { return 'The file list does not match -ManifestSha256.' }
    $files = (Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json).files
    $expected = @{}
    foreach ($entry in $files.PSObject.Properties) { $expected[$entry.Name] = $entry.Value }
    foreach ($item in Get-ChildItem -LiteralPath $Path -Recurse -Force -File) {
        $relative = $item.FullName.Substring($Path.Length + 1).Replace('\', '/')
        if ($relative -in 'manifest.json', 'gateway.json', 'verified.sha256') { continue }
        if (-not $expected.ContainsKey($relative)) { "Unexpected file: $relative"; continue }
        if ((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -ne $expected[$relative]) { "Changed file: $relative" }
        $expected.Remove($relative)
    }
    foreach ($missing in $expected.Keys) { "Missing file: $missing" }
}

function Get-ServiceProblem {
    if (-not (Test-Path -LiteralPath $serviceKey)) { return 'The service does not exist.' }
    $key = Get-Item -LiteralPath $serviceKey
    if ($key.GetValue('ImagePath') -ne $command) { 'The service command is different.' }
    if ($key.GetValue('ObjectName') -ne $account) { 'The service account is different.' }
    $sidType = $key.GetValue('ServiceSidType')
    if ($null -eq $sidType -or [int]$sidType -ne 3) { 'The service SID type is not restricted (expected 3).' }
    if ($key.GetValue('Start') -ne 3 -or $key.GetValue('Type') -ne 16) { 'The service type or start mode is different.' }
    if ((@($key.GetValue('RequiredPrivileges')) -join ',') -ne 'SeChangeNotifyPrivilege') { 'The service privileges are different.' }
    if ($null -ne $key.GetValue('FailureActions') -or 'TriggerInfo' -in $key.GetSubKeyNames()) { 'The service can start by itself.' }
    $sddl = (Invoke-Native $sc "sdshow $name").Trim() -replace 'S:.*$', ''
    if ($sddl -ne $serviceSddl) { 'The service permissions are different.' }
}

function Get-SetupProblem {
    if (-not (Test-Path -LiteralPath $folder)) { return "The folder is missing: $folder" }
    Get-FolderProblem $folder $folderSddl
    Get-FileProblem $folder $ManifestSha256
    foreach ($entry in @(@('gateway.json', $ownerFile), @('verified.sha256', $ManifestSha256))) {
        $file = Join-Path $folder $entry[0]
        if (-not (Test-Path -LiteralPath $file) -or (Get-Content -LiteralPath $file -Raw).Trim() -ne $entry[1]) { "$($entry[0]) is missing or different." }
    }
    Get-ServiceProblem
    try { $null = Invoke-Native $helper '--verify-policy-v1' } catch { "The network block is not correct. $_" }
}

# Runs the clean-up, then reports the original error first and any clean-up error second.
function Undo-Setup([Management.Automation.ErrorRecord] $Failure, [scriptblock] $Undo) {
    Write-Warning "Setup failed: $Failure"
    Write-Warning 'Removing everything that was added.'
    try { & $Undo }
    catch { throw "1. Setup failed: $Failure`n2. Automatic removal also failed: $_`nSome changes may remain. Run Remove-RemoteGateway.ps1." }
    throw $Failure
}

function Step([string] $Target, [string] $Action, [scriptblock] $Work) {
    if ($PSCmdlet.ShouldProcess($Target, $Action)) { . $Work }
}

$ownerFile = "{`"owner_sid`":`"$OwnerSid`"}"
$present = (Test-Path -LiteralPath $folder) -or (Test-Path -LiteralPath $serviceKey)
if (-not $dryRun) {
    if (-not (Test-Administrator)) { throw 'Run this script as administrator, or add -WhatIf.' }
    if (-not $ManifestSha256) { throw 'Give -ManifestSha256, printed by scripts\build_remote_gateway.py.' }
    if ($present) {
        $problems = @(Get-SetupProblem)
        if ($problems.Count) { throw "An installation exists but is not correct. Run Remove-RemoteGateway.ps1 first.`n$($problems -join "`n")" }
        Write-Output 'Already installed and correct. Nothing was changed.'
        return
    }
    if (-not (Test-Path -LiteralPath (Join-Path $StagePath 'manifest.json'))) { throw "Nothing is staged in $StagePath. Run scripts\build_remote_gateway.py first." }
} elseif ($present) {
    Write-Output 'An installation exists. A real run would only check it. The list below is for a first run.'
}

$copied = $false
$protected = $false
try {
    Step $folder "Create folder. Permissions: $folderSddl" { $script:copied = $true; New-ProtectedFolder $folder $folderSddl }
    Step $folder "Copy runtime\ (Python), app\ (gateway code, h11), RemotePolicyEnforcer.exe and manifest.json from $StagePath, then check the SHA-256 of every copied file" {
        Assert-NoReparseInParents $StagePath
        foreach ($item in 'runtime', 'app', 'RemotePolicyEnforcer.exe', 'manifest.json') {
            $source = Join-Path $StagePath $item
            Assert-NoReparseInTree $source
            Copy-Item -LiteralPath $source -Destination $folder -Recurse
        }
        $problems = @(Get-FileProblem $folder $ManifestSha256)
        if ($problems.Count) { throw ($problems -join "`n") }
    }
    # verified.sha256 is written only after every file was checked. Without it, removal does not run
    # the helper.
    Step $folder "Create gateway.json: $ownerFile, and verified.sha256: the value of -ManifestSha256" {
        [IO.File]::WriteAllText((Join-Path $folder 'gateway.json'), $ownerFile, (New-Object Text.ASCIIEncoding))
        [IO.File]::WriteAllText((Join-Path $folder 'verified.sha256'), $ManifestSha256, (New-Object Text.ASCIIEncoding))
        $null = Invoke-Native (Join-Path ([Environment]::SystemDirectory) 'icacls.exe') "`"$folder`" /setowner *S-1-5-32-544 /T /Q"
        $problems = @(Get-FolderProblem $folder $folderSddl)
        if ($problems.Count) { throw ($problems -join "`n") }
    }
    # The block exists before the account does, so the gateway can never run without it.
    $wfp = 'Windows Filtering Platform'
    Step $wfp 'Add provider 8a7e4f10-3c52-4b9a-9f12-00a1a5515721 (persistent)' {
        $script:protected = $true
        $null = Invoke-Native $helper "--install-policy-v1 --owner-sid $OwnerSid"
    }
    if ($dryRun) {
        # The helper adds these in the same transaction as the provider.
        Step $wfp 'Add sublayer 8a7e4f10-3c52-4b9a-9f12-00a1a5515722, weight 0x4A17 (persistent)' {}
        Step $wfp "Add filter 8a7e4f10-3c52-4b9a-9f12-00a1a5515723: BLOCK, ALE_AUTH_CONNECT_V4, user $accountSid (persistent)" {}
        Step $wfp "Add filter 8a7e4f10-3c52-4b9a-9f12-00a1a5515724: BLOCK, ALE_AUTH_CONNECT_V6, user $accountSid (persistent)" {}
        Step $wfp "Set permissions on these four objects: full for SYSTEM and Administrators, read for $OwnerSid" {}
    }
    Step "Service $name" "Create. Account: $account with restricted per-service SID $accountSid (no password). Type: own process. Start: manual. Command: $command" {
        $quoted = $command.Replace('"', '\"')
        $null = Invoke-Native $sc "create $name type= own start= demand error= normal obj= `"$account`" binPath= `"$quoted`" DisplayName= `"AI-Assistant Remote Gateway`""
    }
    Step "Service $name" "Set SERVICE_SID_TYPE_RESTRICTED (write-restricted token with $accountSid and S-1-5-33)" {
        $null = Invoke-Native $sc "sidtype $name restricted"
    }
    Step "Service $name" 'Limit privileges to SeChangeNotifyPrivilege. No restart after failure, no automatic start' {
        $null = Invoke-Native $sc "privs $name SeChangeNotifyPrivilege"
    }
    Step "Service $name" "Set permissions: $serviceSddl" { $null = Invoke-Native $sc "sdset $name $serviceSddl" }
    Step $folder 'Check the files, permissions, service and network block. If anything is wrong, remove everything again' {
        $problems = @(Get-SetupProblem)
        if ($problems.Count) { throw ($problems -join "`n") }
    }
} catch {
    if ($protected) { Undo-Setup $_ { & (Join-Path $PSScriptRoot 'Remove-RemoteGateway.ps1') -Confirm:$false } }
    # The network block was not touched yet, so only the new folder has to go.
    if ($copied) { Undo-Setup $_ { if (Test-Path -LiteralPath $folder) { Assert-NoReparseInTree $folder; Remove-Item -LiteralPath $folder -Recurse -Force -Confirm:$false } } }
    throw
}

if ($dryRun) {
    Write-Output "Service identity: $account with SERVICE_SID_TYPE_RESTRICTED ($accountSid + S-1-5-33, anonymous network credentials, no password, no new per-service profile folder). Folder ACL grants RX strictly to $accountSid and $OwnerSid, never to other LocalService processes."
    Write-Output 'Not changed: Windows Firewall rules, other network filters, other services, the project folder, and Tailscale (not installed). The gateway is not started.'
    Write-Output 'WhatIf only. Nothing was changed.'
} else {
    Write-Output 'Installed. The gateway is off. Turn it on in Studio settings.'
}
