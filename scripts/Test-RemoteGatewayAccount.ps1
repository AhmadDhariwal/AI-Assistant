#Requires -Version 5.1
<#
.SYNOPSIS
    Stage 1B check: prove what the gateway's account cannot do. Run as administrator after setup.
.DESCRIPTION
    Runs a small probe as the gateway's account through a temporary scheduled task, then removes the
    task and its folder. -WhatIf lists every change and makes none. The probe opens files without
    reading them and prints only "denied" or "OPENED". It asks Windows to look up example.com.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidatePattern('^$|^S-1-5-21-\d+-\d+-\d+-\d+$')]
    [string] $OwnerSid = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$task = 'AIAssistantRemoteGatewayCheck'
$accountSid = 'S-1-5-80-737881787-681405374-4183304525-80416743-1599490188'
$programs = [Environment]::GetFolderPath('ProgramFiles')
$python = Join-Path $programs 'AI-Assistant Remote Gateway\runtime\python.exe'
$folder = Join-Path $programs 'AI-Assistant Remote Gateway Check'
$project = Split-Path -Parent $PSScriptRoot
if (-not $OwnerSid) { $OwnerSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
$ownerHome = [string](Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$OwnerSid").ProfileImagePath
$targets = [ordered]@{
    files = @(
        (Join-Path $project '.env'), (Join-Path $project 'data\assistant.db'),
        (Join-Path $project 'data\assistant.db.owner.db'), (Join-Path $project 'data'), $project,
        (Join-Path $ownerHome '.codex\auth.json'), $ownerHome
    )
    # 192.0.2.1 and 2001:db8::1 are reserved for documentation, so no real computer is contacted.
    connections = @(
        @('127.0.0.1', 8000), @('::1', 8000), @('127.0.0.1', 11434), @('127.0.0.1', 49871),
        @('192.0.2.1', 443), @('2001:db8::1', 443)
    )
    name = 'example.com'
    share = '\\127.0.0.1\C$'
}

function Step([string] $Target, [string] $Action, [scriptblock] $Work) {
    if ($PSCmdlet.ShouldProcess($Target, $Action)) { . $Work }
}

if (-not $WhatIfPreference) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script as administrator, or add -WhatIf.'
    }
    if (-not (Test-Path -LiteralPath $python)) { throw 'The gateway is not installed.' }
    if ((Test-Path -LiteralPath $folder) -or (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) {
        throw "Left over from an earlier check: $folder or the task $task. Look at them and remove them first."
    }
}

$results = $null
try {
    Step $folder "Create folder: SYSTEM and Administrators full, $accountSid read; subfolder out: $accountSid modify" {
        $null = New-Item -ItemType Directory -Path $folder
        foreach ($rule in @(@($folder, ''), @((Join-Path $folder 'out'), "(A;OICI;0x1301bf;;;$accountSid)"))) {
            $null = New-Item -ItemType Directory -Path $rule[0] -Force
            $security = New-Object Security.AccessControl.DirectorySecurity
            $security.SetSecurityDescriptorSddlForm("O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;$accountSid)$($rule[1])")
            Set-Acl -LiteralPath $rule[0] -AclObject $security
        }
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'remote_account_probe.py') -Destination $folder
        [IO.File]::WriteAllText((Join-Path $folder 'targets.json'), (ConvertTo-Json $targets -Depth 4))
    }
    Step "Scheduled task $task" "Create without a schedule, run once as NT SERVICE\$name, wait up to 60 seconds" {
        $action = New-ScheduledTaskAction -Execute $python -Argument "-I `"$folder\remote_account_probe.py`" `"$folder`""
        $principal = New-ScheduledTaskPrincipal -UserId "NT SERVICE\$name" -LogonType ServiceAccount -RunLevel Limited
        $null = Register-ScheduledTask -TaskName $task -Action $action -Principal $principal
        Start-ScheduledTask -TaskName $task
        $file = Join-Path $folder 'out\results.json'
        foreach ($attempt in 1..120) {
            if (Test-Path -LiteralPath $file) { break }
            Start-Sleep -Milliseconds 500
        }
        if (-not (Test-Path -LiteralPath $file)) { throw 'The probe gave no result.' }
        $script:results = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
    }
} finally {
    Step "Scheduled task $task" 'Delete' {
        if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
    }
    Step $folder 'Delete the folder' {
        if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force -Confirm:$false }
    }
}
if ($WhatIfPreference) {
    Write-Output "The probe would try to open: $($targets.files -join '; ')"
    Write-Output "The probe would try to connect to: $(($targets.connections | ForEach-Object { "$($_[0]) port $($_[1])" }) -join '; ')"
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}

$results | ConvertTo-Json -Depth 4 | Write-Output
$failures = @()
if ($results.account -notlike "*$accountSid*") { $failures += 'The probe did not run as the gateway account.' }
foreach ($entry in $results.files.PSObject.Properties) {
    if ((Test-Path -LiteralPath $entry.Name) -and $entry.Value -ne 'denied') { $failures += "File check: $($entry.Name) = $($entry.Value)" }
}
foreach ($entry in $results.connections.PSObject.Properties) {
    if ($entry.Value -ne 'blocked') { $failures += "Connection check: $($entry.Name) = $($entry.Value)" }
}
if ($results.file_share -eq 'OPENED') { $failures += 'Windows file sharing works for the account.' }
if ($results.name_lookup -eq 'ANSWERED') { Write-Warning 'Windows looks up names for the account. A taken-over gateway could leak small amounts of data this way.' }
if ($failures.Count) { throw ($failures -join "`n") }
Write-Output 'PASSED: every file was denied and every connection was blocked.'
