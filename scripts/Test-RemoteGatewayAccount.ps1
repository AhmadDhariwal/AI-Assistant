#Requires -Version 5.1
<#
.SYNOPSIS
    Stage 1B check: prove what the gateway's account cannot do. Run as administrator after setup.
.DESCRIPTION
    Runs a small probe as the gateway's account through a temporary scheduled task, then removes the
    task and its folder. -WhatIf lists every change and makes none. The probe opens files without
    reading them. It asks Windows to look up example.com and to open this laptop's own C$ share.
    Results: PASSED; FAILED; INCOMPLETE when a required target is missing; OWNER DECISION NEEDED
    when Windows file sharing answered or gave an unclear result (exit code 2).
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
    # Project folder, data folder, settings, main database and owner vault.
    required = @(
        $project, (Join-Path $project 'data'), (Join-Path $project '.env'),
        (Join-Path $project 'data\assistant.db'), (Join-Path $project 'data\assistant.db.owner.db')
    )
    optional = @($ownerHome, (Join-Path $ownerHome '.codex\auth.json'))
    # 192.0.2.1 and 2001:db8::1 are reserved for documentation, so no real computer is contacted.
    connections = @(
        @('127.0.0.1', 8000), @('::1', 8000), @('127.0.0.1', 11434), @('127.0.0.1', 49871),
        @('192.0.2.1', 443), @('2001:db8::1', 443)
    )
    name = 'example.com'
    share = '\\127.0.0.1\C$'
}

# Existing: the targets that an administrator can see. FileServer: whether file sharing runs here.
function Get-CheckResult($Results, $Targets, [string[]] $Existing, [bool] $FileServer) {
    $check = @{ Outcome = 'PASSED'; Text = ''; Failures = @(); NotTested = @(); Decisions = @(); LookupWarning = '' }
    $incomplete = $false
    if ($Results.account -notlike "*$accountSid*") { $check.Failures += 'The probe did not run as the gateway account.' }
    foreach ($path in @($Targets.required) + @($Targets.optional)) {
        $entry = $Results.files.PSObject.Properties[$path]
        $required = $path -in $Targets.required
        if ($path -notin $Existing) {
            $kind = if ($required) { 'required, ' } else { '' }
            $check.NotTested += "$path (${kind}does not exist)"
            if ($required) { $incomplete = $true }
        } elseif ($null -eq $entry) {
            $check.NotTested += "$path (no result)"
            $incomplete = $true
        } elseif ($entry.Value -ne 'denied') { $check.Failures += "File check: $path = $($entry.Value)" }
    }
    foreach ($pair in $Targets.connections) {
        $label = "$($pair[0]) port $($pair[1])"
        $entry = $Results.connections.PSObject.Properties[$label]
        if ($null -eq $entry) { $check.NotTested += "$label (no result)"; $incomplete = $true }
        elseif ($entry.Value -ne 'blocked') { $check.Failures += "Connection check: $label = $($entry.Value)" }
    }
    $share = [string]$Results.file_share
    if ($share -eq 'OPENED') { $check.Failures += "Windows file sharing: the account opened $($Targets.share)." }
    elseif ($share -like 'REACHED *') { $check.Decisions += "Windows file sharing answered the account ($share). The network block does not cover this route." }
    elseif ($share -notlike 'NOT REACHED *') { $check.Decisions += "The file sharing check gave an unclear result ($share)." }
    elseif (-not $FileServer) { $check.Decisions += "The file sharing check proves nothing ($share), because file sharing is not running on this laptop." }
    if ($Results.name_lookup -eq 'ANSWERED') { $check.LookupWarning = 'Windows looks up names for the account. A taken-over gateway could leak small amounts of data this way.' }
    if ($check.Failures.Count) { $check.Outcome = 'FAILED' }
    elseif ($incomplete) { $check.Outcome = 'INCOMPLETE' }
    elseif ($check.Decisions.Count) {
        $check.Outcome = 'OWNER DECISION NEEDED'
        $check.Text = 'OWNER DECISION NEEDED: the files were denied and the connections were blocked, but file sharing is not proven to be blocked. This is not a pass.'
    } else { $check.Text = 'PASSED: every existing file was denied, every connection was blocked and file sharing was not reached.' }
    return $check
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

$existing = @(@($targets.required) + @($targets.optional) | Where-Object { Test-Path -LiteralPath $_ })
$server = Get-Service -Name LanmanServer -ErrorAction SilentlyContinue
$fileServer = $null -ne $server -and $server.Status -eq 'Running'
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
    Step "Scheduled task $task" "Create without a schedule, run once as NT SERVICE\$name, also on battery power, wait up to 90 seconds" {
        $action = New-ScheduledTaskAction -Execute $python -Argument "-I `"$folder\remote_account_probe.py`" `"$folder`""
        $principal = New-ScheduledTaskPrincipal -UserId "NT SERVICE\$name" -LogonType ServiceAccount -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
        $null = Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings
        Start-ScheduledTask -TaskName $task
        $file = Join-Path $folder 'out\results.json'
        foreach ($attempt in 1..180) {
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
    foreach ($path in @($targets.required) + @($targets.optional)) {
        if ($path -in $existing) { Write-Output "The probe would try to open: $path" } else { Write-Output "NOT TESTED, because it does not exist: $path" }
    }
    Write-Output "The probe would try to open the file share: $($targets.share)"
    Write-Output "The probe would try to connect to: $(($targets.connections | ForEach-Object { "$($_[0]) port $($_[1])" }) -join '; ')"
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}

$results | ConvertTo-Json -Depth 4 | Write-Output
$check = Get-CheckResult $results $targets $existing $fileServer
foreach ($line in $check.NotTested) { Write-Output "NOT TESTED: $line" }
if ($check.LookupWarning) { Write-Warning $check.LookupWarning }
foreach ($line in $check.Decisions) { Write-Warning "OWNER DECISION NEEDED: $line" }
if ($check.Outcome -in 'FAILED', 'INCOMPLETE') { throw "$($check.Outcome)`n$(@($check.Failures + $check.NotTested) -join "`n")" }
Write-Output $check.Text
if ($check.Outcome -ne 'PASSED') { exit 2 }
