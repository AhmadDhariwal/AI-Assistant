#Requires -Version 5.1
<#
.SYNOPSIS
    Remove everything that Install-RemoteGateway.ps1 added. Run as administrator.
.DESCRIPTION
    -WhatIf lists every change and makes none. Safe to run again, also after an interrupted setup.
    The network block is removed after the service, and the folder last, so the gateway never runs
    without its block. The installed helper runs only if setup had finished checking it. Otherwise
    Windows' own netsh shows whether the block exists. Without that proof, this script ends with an
    error that says so.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param()
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$accountSid = 'S-1-5-80-737881787-681405374-4183304525-80416743-1599490188'
$folder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway'
$serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
$sc = Join-Path ([Environment]::SystemDirectory) 'sc.exe'
$dryRun = [bool]$WhatIfPreference
# Loading this module creates command aliases, which would fill the -WhatIf list.
$WhatIfPreference = $false
Import-Module CimCmdlets
$WhatIfPreference = $dryRun

function Step([string] $Target, [string] $Action, [bool] $Present, [scriptblock] $Work) {
    if (-not $Present) { Write-Output "Not present: $Target"; if (-not $dryRun) { return } }
    if ($PSCmdlet.ShouldProcess($Target, $Action)) { . $Work }
}

function Wait-Until([scriptblock] $Test, [string] $Failure) {
    foreach ($attempt in 1..75) {
        if (& $Test) { return }
        Start-Sleep -Milliseconds 200
    }
    throw $Failure
}

function Get-GatewayProfile {
    if ($accountSid -notmatch '^S-1-5-80-\d+-\d+-\d+-\d+-\d+$') { return $null }
    Get-CimInstance -ClassName Win32_UserProfile -Filter "SID='$accountSid'" -Verbose:$false
}

function Test-ReparsePoint([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    return [bool]((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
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

# Only SYSTEM and Administrators may own or change the item. Everyone else may at most read and run.
function Test-AdminOnly([string] $Path, [string[]] $Trusted) {
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    $acl = Get-Acl -LiteralPath $Path
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $Trusted) { return $false }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $Trusted -and
            ([int]$rule.FileSystemRights -band (-bnot 0x1200a9))) { return $false }
    }
    return $true
}

# Says why the installed helper must not run. No output means that setup had checked this exact file.
function Get-HelperProblem([string] $Path, [string[]] $Trusted) {
    try {
        foreach ($item in '', 'verified.sha256', 'manifest.json', 'RemotePolicyEnforcer.exe') {
            $full = if ($item) { Join-Path $Path $item } else { $Path }
            if (-not (Test-Path -LiteralPath $full)) { return "$item is missing. Setup was probably interrupted." }
            if (-not (Test-AdminOnly $full $Trusted)) { return "Others can change $full." }
        }
        $manifest = Join-Path $Path 'manifest.json'
        $digest = (Get-Content -LiteralPath (Join-Path $Path 'verified.sha256') -Raw).Trim()
        if ((Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash -ne $digest) { return 'The file list was changed after setup.' }
        $expected = (Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json).files.'RemotePolicyEnforcer.exe'
        if ((Get-FileHash -LiteralPath (Join-Path $Path 'RemotePolicyEnforcer.exe') -Algorithm SHA256).Hash -ne $expected) {
            return 'The helper was changed after setup.'
        }
    } catch { return "The helper could not be checked. $_" }
}

# Reads Windows' own list. Anything unexpected is "unknown", never "absent".
function Read-BlockState([string] $Text) {
    if ($Text -match '8a7e4f10-3c52-4b9a-9f12-00a1a551572[1-4]') { return 'present' }
    try { $state = [xml]$Text.Substring($Text.IndexOf('<')) } catch { return 'unknown' }
    foreach ($part in 'providers', 'subLayers', 'layers') {
        $found = @($state.GetElementsByTagName($part))
        if (-not $found.Count -or -not @($found[0].GetElementsByTagName('item')).Count) { return 'unknown' }
    }
    return 'absent'
}

function Get-BlockState {
    $text = & (Join-Path ([Environment]::SystemDirectory) 'netsh.exe') wfp show state file=- | Out-String
    if ($LASTEXITCODE -ne 0) { return 'unknown' }
    return Read-BlockState $text
}

$hasFolder = Test-Path -LiteralPath $folder
$hasService = Test-Path -LiteralPath $serviceKey
if (-not $dryRun) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script as administrator, or add -WhatIf.'
    }
}
if ($hasService -and (Get-Item -LiteralPath $serviceKey).GetValue('ImagePath') -notlike "`"$folder\*") {
    throw "The service $name runs another program. It was not created by this setup, so nothing was removed."
}
$problem = $null
if ($hasFolder) {
    if ((Get-Item -LiteralPath $folder -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$folder is a link. Nothing was removed." }
    $known = 'runtime', 'app', 'RemotePolicyEnforcer.exe', 'manifest.json', 'gateway.json', 'verified.sha256'
    $foreign = @(Get-ChildItem -LiteralPath $folder -Force | Where-Object { $_.Name -notin $known })
    if ($foreign.Count) { throw "Setup did not create this: $($foreign[0].FullName). Look at it and move it away. Nothing was removed." }
    $problem = Get-HelperProblem $folder @('S-1-5-18', 'S-1-5-32-544')
    if ($problem) { Write-Warning "The installed network helper will not be run. $problem" }
}
$useHelper = $hasFolder -and -not $problem

Step "Service $name" 'Stop. If the process does not end within 15 seconds, end it' $hasService {
    if ((Get-Service -Name $name).Status -ne 'Stopped') {
        & $sc stop $name | Out-Null
        $stopped = { (Get-Service -Name $name).Status -eq 'Stopped' }
        try { Wait-Until $stopped 'timeout' }
        catch {
            $gateway = (Get-CimInstance -ClassName Win32_Service -Filter "Name='$name'").ProcessId
            if ($gateway) { Stop-Process -Id $gateway -Force -Confirm:$false }
            Wait-Until $stopped 'The gateway did not stop. Nothing was removed.'
        }
    }
}
Step "Service $name" 'Delete the service. Its virtual account disappears with it' $hasService {
    & $sc delete $name | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "The service could not be deleted (code $LASTEXITCODE)." }
    Wait-Until { -not (Test-Path -LiteralPath $serviceKey) } 'Windows has not finished deleting the service. Close the Services window, then run this again.'
}
$block = 'unknown'
if ($useHelper -or $dryRun) {
    Step 'Windows Filtering Platform' 'Remove filters 8a7e4f10-3c52-4b9a-9f12-00a1a5515723 and ...5724, sublayer ...5722 and provider ...5721. The helper then checks that they are gone' $useHelper {
        & (Join-Path $folder 'RemotePolicyEnforcer.exe') --remove-policy-v1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'The network block could not be removed. The folder was kept, so this can be run again.' }
        $script:block = 'absent'
    }
} else {
    $block = Get-BlockState
}
Step $folder 'Delete the folder and everything in it' $hasFolder {
    Assert-NoReparseInTree $folder
    Remove-Item -LiteralPath $folder -Recurse -Force -Confirm:$false
}
$profileDeferred = $false
$legacyProfile = Get-GatewayProfile
Step "Windows profile of $accountSid" 'Delete the legacy virtual-account profile folder and its registry key, if unloaded' ([bool]$legacyProfile) {
    if ([bool]$legacyProfile.Loaded) {
        Write-Warning "Legacy virtual-account profile ($accountSid) is still loaded by Windows (HKEY_USERS) and cannot be deleted until reboot. It is unused by LocalService."
        $script:profileDeferred = $true
    } else {
        try {
            $legacyProfile | Remove-CimInstance -Confirm:$false
        } catch {
            if ("$($_.Exception.Message) $($_.FullyQualifiedErrorId)" -match '0x80070020|being used by another process') {
                Write-Warning "Legacy virtual-account profile ($accountSid) is still locked by Windows (0x80070020) and cannot be deleted until reboot. It is unused by LocalService."
                $script:profileDeferred = $true
            } else {
                throw
            }
        }
    }
}

if ($dryRun) {
    if (-not $useHelper) { Write-Output 'Without a checked helper, a real run only reads the network block with: netsh wfp show state file=-' }
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}
if ((Test-Path -LiteralPath $folder) -or (Test-Path -LiteralPath $serviceKey) -or (-not $profileDeferred -and (Get-GatewayProfile))) {
    throw 'Removal is not complete. Run this again.'
}
if ($block -ne 'absent') {
    $found = if ($block -eq 'present') { 'STILL PRESENT' } else { 'NOT PROVEN to be gone' }
    throw "The service and folder are gone, but the network block is $found. It affects only the gateway's account. To finish: run Install-RemoteGateway.ps1 completely, then run this script again."
}
if ($profileDeferred) {
    Write-Output 'Removed. The service, folder, and network block are gone. Note: legacy virtual-account profile remains loaded by Windows until reboot.'
} else {
    Write-Output 'Removed. The service, profile and folder are gone, and a check found no network block.'
}
