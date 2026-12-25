#Requires -Version 5.1
<#
.SYNOPSIS
    Remove everything that Install-RemoteGateway.ps1 added. Run as administrator.
.DESCRIPTION
    -WhatIf lists every change and makes none. Safe to run again, also after a partial removal. The
    network block is removed after the service, and the folder last, so the gateway never runs
    without its block and the helper stays available until the block is gone.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param()
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$accountSid = 'S-1-5-80-737881787-681405374-4183304525-80416743-1599490188'
$folder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway'
$helper = Join-Path $folder 'RemotePolicyEnforcer.exe'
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
    Get-CimInstance -ClassName Win32_UserProfile -Filter "SID='$accountSid'" -Verbose:$false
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
if ($hasFolder -and -not (Test-Path -LiteralPath $helper)) {
    throw "$helper is missing, so the network block cannot be removed. Restore the file from the staging folder, then run this again."
}
if ($hasFolder -and ((Get-Item -LiteralPath $folder -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw "$folder is a link. Nothing was removed."
}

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
Step 'Windows Filtering Platform' 'Remove filters 8a7e4f10-3c52-4b9a-9f12-00a1a5515723 and ...5724, sublayer ...5722 and provider ...5721' $hasFolder {
    & $helper --remove-policy-v1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'The network block could not be removed. The folder was kept, so this can be run again.' }
}
Step "Windows profile of $accountSid" 'Delete the profile folder and its registry key, if Windows created them' ([bool](Get-GatewayProfile)) {
    Get-GatewayProfile | Remove-CimInstance -Confirm:$false
}
Step $folder 'Delete the folder and everything in it' $hasFolder {
    Remove-Item -LiteralPath $folder -Recurse -Force -Confirm:$false
}

if ($dryRun) {
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}
if ((Test-Path -LiteralPath $folder) -or (Test-Path -LiteralPath $serviceKey) -or (Get-GatewayProfile)) {
    throw 'Removal is not complete. Run this again.'
}
if ($hasFolder) { Write-Output 'Removed. The service, network block, profile and folder are gone.' }
else { Write-Output 'Nothing left to remove. Without the folder, the network block could not be checked; it is always removed before the folder.' }
