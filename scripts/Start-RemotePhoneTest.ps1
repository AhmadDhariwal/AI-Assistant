#Requires -Version 5.1
<#
.SYNOPSIS
    The owner's one-run test of remote access with the real phone (Phase 4 Stage 2).
.DESCRIPTION
    Run it in a normal PowerShell window, not as administrator:

        powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1

    Order: read-only check, gateway update and measurements (one administrator question), Stage 1
    checks with the updated gateway, phone and policy, Shields Up off, live test, and then always:
    remote off, Serve confirmed empty, Shields Up on, policy back to {"acls": []}, Codex check.

    The end part runs after an error, after Ctrl+C and after the window was closed. A second run
    first finishes what an interrupted run left behind. Only the phone's address is typed by hand.

    -DryRun does the real read-only check and only lists every change.
    -DryRun -FailAt <step> simulates everything, with a failure at that step.
#>
[CmdletBinding()]
param(
    [switch] $DryRun,
    [ValidateSet('', 'None', 'Preflight', 'Build', 'Administrator', 'Lifecycle', 'Phone', 'Policy',
        'PolicyChanged', 'ShieldsOff', 'ShieldsOffUnclear', 'Live', 'Hold', 'GatewayStop', 'ServeEmpty',
        'ShieldsOn', 'Unsafe', 'PolicyBack', 'CodexAfter', 'CodexUnknown', 'Rollback', 'Databases')]
    [string] $FailAt = '',
    [string] $ResultFolder = '',
    # The rest is used only by the script itself.
    [ValidateSet('Main', 'Gateway', 'Finish', 'Guard', 'Rollback')]
    [string] $Part = 'Main',
    [string] $Run = '',
    [ValidatePattern('^$|^S-1-[0-9-]+$')]
    [string] $Owner = '',
    [ValidatePattern('^$|^[0-9a-f]{64}$')]
    [string] $Manifest = '',
    [ValidatePattern('^$|^[0-9a-fA-F]{64}$')]
    [string] $Probe = '',
    [string] $Stage = '',
    [int] $Watch = 0,
    [switch] $KeepOpen
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$project = Split-Path -Parent $PSScriptRoot
$system = [Environment]::SystemDirectory
$shell = Join-Path $system 'WindowsPowerShell\v1.0\powershell.exe'
$tailscale = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Tailscale\tailscale.exe'
$installed = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway'
$service = 'AIAssistantRemoteGateway'
$closed = '{"acls": []}'
$policyPage = 'https://login.tailscale.com/admin/acls/file'
$machinesPage = 'https://login.tailscale.com/admin/machines'
$expectedCodex = '6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377'
$pause = if ($DryRun) { 50 } else { 2000 }
$ownerSeconds = if ($DryRun) { 2 } else { 1800 }
$programs = @{
    python     = Join-Path $project '.venv\Scripts\python.exe'
    powershell = $shell
    sc         = Join-Path $system 'sc.exe'
    msiexec    = Join-Path $system 'msiexec.exe'
    tailscale  = $tailscale
}
if ($FailAt -and -not $DryRun) { throw '-FailAt needs -DryRun.' }
if ($ResultFolder -and -not $DryRun) { throw '-ResultFolder needs -DryRun.' }
if (-not $ResultFolder) { $ResultFolder = Join-Path $project 'artifacts\p4-stage2' }
$ResultFolder = [IO.Path]::GetFullPath($ResultFolder).TrimEnd('\')
$marker = Join-Path $ResultFolder $(if ($DryRun) { 'unfinished-dry-run.txt' } else { 'unfinished.txt' })
$lockName = 'Local\AIAssistantPhoneTest' + $(if ($DryRun) { $ResultFolder -replace '[^0-9A-Za-z]', '' })
$script:trusted = $false
$script:admin = $null
$script:live = $null

# ----- Small helpers -----

function Say([string] $Text = '', [string] $Color = 'Gray') { Write-Host $Text -ForegroundColor $Color }

function Save-Text([string] $Path, [string] $Text) {
    [IO.File]::WriteAllText($Path, $Text, (New-Object Text.UTF8Encoding $false))
}

function Save-Run { Save-Text (Join-Path $Run 'run.json') (ConvertTo-Json $script:state -Depth 12) }

function Read-Json([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return ([IO.File]::ReadAllText($Path) | ConvertFrom-Json)
}

function Get-OwnerSid { [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-SelfArguments([string] $Name, [string] $More = '') {
    $text = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Part $Name -Run `"$Run`""
    if ($DryRun) { $text += " -DryRun -ResultFolder `"$ResultFolder`"" }
    if ($FailAt) { $text += " -FailAt $FailAt" }
    return "$text $More".TrimEnd()
}

function Assert-Tailscale {
    if ($script:trusted) { return }
    $signature = Get-AuthenticodeSignature -LiteralPath $tailscale
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(^|, )O=Tailscale Inc\.(,|$)') {
        throw 'tailscale.exe is not signed by Tailscale Inc. It was not started.'
    }
    $script:trusted = $true
}

function New-StartInfo([string] $File, [string] $Arguments) {
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $File, $Arguments
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $project
    return $start
}

# Every outside program is started here, by its full path, with a time limit.
function Invoke-Tool([string] $Tool, [string] $Arguments, [int] $Seconds = 30) {
    if ($DryRun -and ($FailAt -or $Arguments -notmatch 'remote_phone_qual\.py" (preflight|policy)')) { return Invoke-Simulated $Tool $Arguments }
    if ($Tool -eq 'tailscale') { Assert-Tailscale }
    $start = New-StartInfo $programs[$Tool] $Arguments
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $out = $process.StandardOutput.ReadToEndAsync()
        $err = $process.StandardError.ReadToEndAsync()
        $end = [DateTime]::UtcNow.AddSeconds($Seconds)
        while (-not $process.WaitForExit(200)) {
            if ([DateTime]::UtcNow -gt $end) {
                try { $process.Kill() } catch {}
                return @{ code = -1; text = "$Tool did not answer in $Seconds seconds." }
            }
        }
        $null = [Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($out, $err), 5000)
        $text = if ($out.IsCompleted) { $out.Result } else { '' }
        if ($process.ExitCode -ne 0 -and -not $text -and $err.IsCompleted) { $text = $err.Result }
        return @{ code = $process.ExitCode; text = $text.Trim() }
    } finally {
        $process.Dispose()
    }
}

function Invoke-Qual([string] $Arguments, [int] $Seconds = 90) {
    return Invoke-Tool 'python' ('"' + (Join-Path $PSScriptRoot 'remote_phone_qual.py') + '" ' + $Arguments) $Seconds
}

# ----- Simulation for -DryRun. It keeps its state in a file, because the parts are own processes. -----

function Invoke-Simulated([string] $Tool, [string] $Arguments) {
    $file = Join-Path $Run 'simulated.json'
    $sim = Read-Json $file
    if ($null -eq $sim) {
        $sim = New-Object PSObject -Property @{ shields = $true; serve = $false; gateway = $false; up = $true; policy = 'closed'; checks = 0 }
    }
    $line = "$Tool $Arguments".Replace($project, '.').Replace($Run, '<run>') -replace '--phone \S+', '--phone <phone>'
    [IO.File]::AppendAllText((Join-Path $Run 'simulated.log'), "$line`r`n")
    $code = 0
    $text = ''
    if ($line -match 'remote_phone_qual\.py" preflight') {
        $sim.checks += 1
        $later = $sim.checks -gt 1
        $digest = if ($later -and $FailAt -in 'CodexAfter', 'Rollback') { 'not eligible' } else { 'simulated digest' }
        $problems = @(if ($FailAt -eq 'Preflight') { 'Simulated problem.' })
        $text = if ($later -and $FailAt -eq 'CodexUnknown') { 'no answer' } else {
            ConvertTo-Json @{
                problems = $problems; codex_digest = $digest; gateway_is_current = $false
                databases = @{ 'assistant.db' = $(if ($later -and $FailAt -eq 'Databases') { 'ok changed' } else { 'ok same' }) }
            }
        }
        $code = [int]($problems.Count -gt 0)
    } elseif ($line -match 'remote_phone_qual\.py" policy') {
        $text = '{ "the policy text": "for the typed address" }'
        $sim.policy = 'open'  # The owner pastes it.
    } elseif ($line -match 'remote_phone_qual\.py" delivered') {
        $sim.checks += 1
        $bad = $FailAt -eq 'Policy' -or ($FailAt -eq 'PolicyChanged' -and $sim.policy -eq 'confirmed')
        if (-not $bad) { $sim.policy = 'confirmed' }
        $code = [int]$bad
        $text = if ($bad) { 'The policy opens more than port 443 of this laptop.' } else { 'ok' }
    } elseif ($line -match 'remote_phone_qual\.py" empty') {
        $code = [int]($FailAt -eq 'PolicyBack')
        $text = if ($code) { 'still open' } else { 'ok' }
        if (-not $code) { $sim.policy = 'closed' }
    } elseif ($line -match 'remote_phone_qual\.py" run') {
        $sim.serve = $sim.gateway = $FailAt -in 'Live', 'Hold', 'GatewayStop', 'ServeEmpty'
        $code = [int]($FailAt -eq 'Live')
    } elseif ($line -match 'build_remote_gateway') {
        $code = [int]($FailAt -eq 'Build')
        $text = 'ManifestSha256 ' + ('a' * 64)
    } elseif ($line -match '-Mode ReinstallAndProbe') {
        $code = if ($FailAt -eq 'Administrator') { 1 } else { 2 }
        if ($code -eq 2) { Save-Text (Join-Path $Run 'account-probe-option1.json') '{"check": {"Decisions": ["Simulated decision."]}}' }
    } elseif ($line -match '-Mode OwnerLifecycle') {
        $code = [int]($FailAt -eq 'Lifecycle')
    } elseif ($line -match 'Remove-RemoteGateway') {
        $code = [int]($FailAt -eq 'Rollback')
        $text = 'Removed.'
    } elseif ($line -match '^sc stop') {
        if ($FailAt -ne 'GatewayStop') { $sim.gateway = $false }
    } elseif ($line -match '^sc query') {
        $text = if ($sim.gateway) { 'STATE : 4  RUNNING' } else { 'STATE : 1  STOPPED' }
    } elseif ($line -match '^tailscale serve status') {
        $text = if ($sim.serve) { '{"TCP": {"443": {"HTTPS": true}}}' } else { '{}' }
    } elseif ($line -match '^tailscale serve reset') {
        if ($FailAt -ne 'ServeEmpty') { $sim.serve = $false }
    } elseif ($line -match '^tailscale set --shields-up=false') {
        if ($FailAt -ne 'ShieldsOff') { $sim.shields = $false }
        $code = [int]($FailAt -in 'ShieldsOff', 'ShieldsOffUnclear')
    } elseif ($line -match '^tailscale set --shields-up=true') {
        if ($FailAt -notin 'ShieldsOn', 'Unsafe') { $sim.shields = $true } else { $code = 1 }
    } elseif ($line -match '^tailscale debug prefs') {
        $text = ConvertTo-Json @{ ShieldsUp = $sim.shields }
    } elseif ($line -match '^tailscale down') {
        if ($FailAt -ne 'Unsafe') { $sim.up = $false }
    } elseif ($line -match '^tailscale status') {
        $text = ConvertTo-Json @{ BackendState = $(if ($sim.up) { 'Running' } else { 'Stopped' }) }
    }
    Save-Text $file (ConvertTo-Json $sim)
    return @{ code = $code; text = $text }
}

# ----- Turning everything off. Used at the end, by the guard and by the next run. -----

function Repeat-Until([scriptblock] $Test, [scriptblock] $Work) {
    foreach ($attempt in 1..5) {
        try { if (& $Test) { return $true } } catch {}
        try { $null = & $Work } catch {}
        Start-Sleep -Milliseconds $pause
    }
    try { return [bool](& $Test) } catch { return $false }
}

function Test-GatewayStopped {
    $reply = Invoke-Tool 'sc' "query $service"
    return ($reply.code -eq 1060 -or $reply.text -match ':\s+1\s+STOPPED')
}

function Test-ShieldsUp([bool] $Wanted) {
    $reply = Invoke-Tool 'tailscale' 'debug prefs'
    return ($reply.code -eq 0 -and ($reply.text | ConvertFrom-Json).ShieldsUp -eq $Wanted)
}

function Test-ServeEmpty {
    $reply = Invoke-Tool 'tailscale' 'serve status --json'
    return ($reply.code -eq 0 -and $reply.text -match '^\{\s*\}$')
}

# Each step runs also when an earlier one failed.
function Invoke-Restore {
    $done = [ordered]@{ gateway_stopped = $false; serve_empty = $false; shields_up = $false; tailscale_turned_off = $false }
    $done.gateway_stopped = Repeat-Until { Test-GatewayStopped } { Invoke-Tool 'sc' "stop $service" }
    $done.serve_empty = Repeat-Until { Test-ServeEmpty } { Invoke-Tool 'tailscale' 'serve reset' }
    $done.shields_up = Repeat-Until { Test-ShieldsUp $true } { Invoke-Tool 'tailscale' 'set --shields-up=true' }
    if (-not $done.serve_empty -or -not $done.shields_up) {
        # The last resort: without a connection, nothing is reachable.
        $done.tailscale_turned_off = Repeat-Until {
            $reply = Invoke-Tool 'tailscale' 'status --json'
            $reply.text -and ($reply.text | ConvertFrom-Json).BackendState -eq 'Stopped'
        } { Invoke-Tool 'tailscale' 'down' }
    }
    return $done
}

function Test-Safe($Done) { return (($Done.serve_empty -and $Done.shields_up) -or $Done.tailscale_turned_off) }

# ----- Administrator parts -----

function Start-Administrator([string] $Name, [string] $More) {
    $arguments = Get-SelfArguments $Name "-Owner $(Get-OwnerSid) $More"
    $start = New-StartInfo $shell $arguments
    if ($DryRun) {
        $start.CreateNoWindow = $true
    } else {
        $start.UseShellExecute = $true
        $start.Verb = 'runas'
    }
    $script:admin = [Diagnostics.Process]::Start($start)
    while (-not $script:admin.WaitForExit(500)) {}
    return $script:admin.ExitCode
}

function Invoke-GatewayPart {
    if (-not $DryRun -and -not (Test-Administrator)) { throw 'This part needs administrator rights.' }
    if ((Get-OwnerSid) -ne $Owner) { throw 'Windows used another account. Choose your own account in the administrator question.' }
    # Reports are written here with administrator rights, so the place is fixed and is no link.
    if ([IO.Path]::GetFullPath($Run) -notmatch ('^' + [regex]::Escape($ResultFolder) + '\\run-[0-9-]+$')) { throw 'Unexpected report folder.' }
    for ($place = $Run; $place.Length -gt 3; $place = Split-Path -Parent $place) {
        if ((Get-Item -LiteralPath $place -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'The report folder is a link.' }
    }
    $qualification = Join-Path $PSScriptRoot 'Invoke-RemoteGatewayQualification.ps1'
    $base = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File"
    $before = Join-Path $installed 'verified.sha256'
    $before = if (Test-Path -LiteralPath $before) { [IO.File]::ReadAllText($before).Trim().ToLowerInvariant() } else { '' }
    $mode = if ($Stage) { "-Mode ReinstallAndProbe -StagePath `"$Stage`" -ManifestSha256 $Manifest" } else { '-Mode AdminProbe' }
    Say 'Updating and measuring the gateway. This takes a few minutes. Do not close this window.' Cyan
    $reply = Invoke-Tool 'powershell' "$base `"$qualification`" $mode -ProbeSha256 $Probe -ArtifactDir `"$Run`"" 900
    Save-Text (Join-Path $Run 'administrator.txt') $reply.text
    if ($reply.code -in 0, 2) { return 0 }
    Say $reply.text Yellow
    if (-not $Stage -or (Test-Path -LiteralPath (Join-Path $Run 'admin-reinstall-qualification.json'))) { return 1 }
    # The update itself failed, so the gateway from before comes back.
    foreach ($folder in Get-ChildItem -LiteralPath (Join-Path $project 'vendor') -Directory -Filter 'remote-gateway*') {
        $list = Join-Path $folder.FullName 'manifest.json'
        if (-not $before -or -not (Test-Path -LiteralPath $list)) { continue }
        if ((Get-FileHash -LiteralPath $list -Algorithm SHA256).Hash -ne $before) { continue }
        $null = Invoke-Tool 'powershell' "$base `"$(Join-Path $PSScriptRoot 'Remove-RemoteGateway.ps1')`"" 180
        $back = Invoke-Tool 'powershell' "$base `"$(Join-Path $PSScriptRoot 'Install-RemoteGateway.ps1')`" -StagePath `"$($folder.FullName)`" -ManifestSha256 $before" 300
        return $(if ($back.code -eq 0) { 3 } else { 4 })
    }
    return 4
}

# ADR-0017 rollback. Only when Codex attestation changed.
function Invoke-RollbackPart {
    if (-not $DryRun -and -not (Test-Administrator)) { throw 'This part needs administrator rights.' }
    if ((Get-OwnerSid) -ne $Owner) { throw 'Windows used another account.' }
    $failed = 0
    $reply = Invoke-Tool 'powershell' "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$(Join-Path $PSScriptRoot 'Remove-RemoteGateway.ps1')`"" 180
    if ($reply.code -ne 0) { $failed = 1 }
    foreach ($suffix in '', '-wal', '-shm', '-journal') {
        $file = Join-Path $project "data\assistant.db.remote.db$suffix"
        if (-not $DryRun -and (Test-Path -LiteralPath $file)) { Remove-Item -LiteralPath $file -Force }
    }
    $root = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
    foreach ($key in Get-ChildItem -LiteralPath $root) {
        if ([string]$key.GetValue('DisplayName') -ne 'Tailscale' -or [string]$key.GetValue('Publisher') -ne 'Tailscale Inc.') { continue }
        if ($key.PSChildName -notmatch '^\{[0-9A-F-]{36}\}$') { continue }
        $reply = Invoke-Tool 'msiexec' "/x $($key.PSChildName) /qn /norestart" 300
        if ($reply.code -notin 0, 1605, 1641, 3010) { $failed = 1 }
    }
    return $failed
}

# ----- The end part. It runs as its own process, so Ctrl+C in the test cannot stop it. -----

function Get-Check {
    foreach ($attempt in 1..3) {
        try {
            $found = (Invoke-Qual 'preflight').text | ConvertFrom-Json
            if ($found.codex_digest) { return $found }
        } catch {}
        Start-Sleep -Milliseconds $pause
    }
    return $null
}

function Test-Changed($Found, [string] $Before) { return ($null -ne $Found -and $Found.codex_digest -ne $Before) }

function Set-ClipboardText([string] $Text) {
    if ($DryRun) { return }
    try { Set-Clipboard -Value $Text } catch { Say 'The clipboard is in use. Copy the text by hand.' Yellow }
}

function Invoke-Finish {
    Say
    Say 'LAST PART. Everything is turned off now. Do not close this window.' Cyan
    # Nothing comes before this step, so no damaged file can stop it.
    $restored = Invoke-Restore
    $safe = Test-Safe $restored
    $danger = 'DANGER: turn Tailscale off now. Right-click its symbol next to the clock and choose Disconnect.'
    if (-not $safe) { Say; Say "  $danger" Red; Say }
    $problems = @()
    $state = $null
    try { $state = Read-Json (Join-Path $Run 'run.json') } catch {}
    if ($null -eq $state -or -not $state.PSObject.Properties['policy_shown']) {
        # After a power cut the file can be damaged. Then the policy counts as open.
        $state = New-Object PSObject -Property @{ policy_shown = $true; codex_before = $(if ($FailAt) { 'simulated digest' } else { $expectedCodex }); databases_before = $null; stopped_at = 'unknown'; reason = 'The notes of this run are damaged.' }
    }
    $result = [ordered]@{ outcome = 'FAILED'; dry_run = [bool]$DryRun; test = $state; restore = $restored }
    if (-not $result.restore.gateway_stopped) { $problems += 'The gateway service did not stop. Restart the laptop.' }
    if (-not $result.restore.serve_empty) { $problems += 'Tailscale Serve could not be confirmed empty.' }
    if (-not $result.restore.shields_up) { $problems += 'Shields Up could not be turned on.' }
    if (-not $safe) { $problems += $danger }
    Say "  Gateway stopped: $($result.restore.gateway_stopped). Serve empty: $($result.restore.serve_empty). Shields Up on: $($result.restore.shields_up)."

    $result.policy_closed = 'not opened'
    if ($state.policy_shown) {
        Set-ClipboardText $closed
        Say
        Say 'PASTE THE CLOSED POLICY NOW. It is in the clipboard.' Yellow
        Say "  1. Open $policyPage"
        Say '  2. Delete all the text there, paste, and press Save.'
        Say "  The text must be exactly: $closed" White
        Say '  Never save {} or an empty page. That would allow everything.'
        $result.policy_closed = $false
        $end = [DateTime]::UtcNow.AddSeconds($ownerSeconds)
        while ([DateTime]::UtcNow -lt $end) {
            if ($result.restore.tailscale_turned_off) { break }
            if ((Invoke-Qual 'empty' 30).code -eq 0) { $result.policy_closed = $true; break }
            Start-Sleep -Milliseconds $pause
        }
        if ($result.policy_closed) { Say '  The closed policy has arrived.' Green }
        else { $problems += "The closed policy was not confirmed. Paste $closed at $policyPage" }
    }
    # Until here, closing the window makes the guard open this part again.
    if ($safe -and (Test-Path -LiteralPath $marker)) { Remove-Item -LiteralPath $marker -Force }

    Say
    Say 'Checking Codex and the databases again.' Cyan
    $before = [string]$state.codex_before
    $found = Get-Check
    if (Test-Changed $found $before) { Start-Sleep -Milliseconds $pause; $found = Get-Check }
    $result.codex_after = if ($found) { [string]$found.codex_digest } else { 'could not be checked' }
    $result.databases_after = if ($found) { $found.databases } else { $null }
    $result.rollback = 'not needed'
    if ($null -eq $found) {
        $problems += 'Codex could not be checked. Do not use Codex or remote access before it was checked.'
    } elseif (Test-Changed $found $before) {
        $problems += 'The Codex attestation changed. Do not use Codex. Report this result.'
        Say 'The Codex attestation changed. The gateway and Tailscale are now removed.' Red
        Say 'Answer the administrator question with Yes.' Yellow
        try { $code = Start-Administrator 'Rollback' '' } catch { $code = 1 }
        $result.rollback = if ($code -eq 0) { 'done' } else { 'FAILED' }
        if ($code) { $problems += 'The removal is not complete. Uninstall Tailscale in Windows Settings, Apps, and run scripts\Remove-RemoteGateway.ps1 as administrator.' }
        $again = Get-Check
        $result.codex_after_rollback = if ($again) { [string]$again.codex_digest } else { 'could not be checked' }
    }
    if ($found -and $state.databases_before -and (ConvertTo-Json $found.databases) -ne (ConvertTo-Json $state.databases_before)) {
        $problems += 'A database file changed during the test. Report this result.'
    }

    foreach ($pair in @(@('live', 'live.json'), @('gateway', 'admin-reinstall-qualification.json'), @('gateway', 'admin-qualification.json'),
            @('account', 'account-probe-option1.json'), @('account', 'account-probe.json'), @('lifecycle', 'owner-lifecycle.json'))) {
        try {
            $content = Read-Json (Join-Path $Run $pair[1])
            if ($null -ne $content) { $result[$pair[0]] = $content }
        } catch { $problems += "The report $($pair[1]) could not be read." }
    }
    $log = Join-Path $Run 'simulated.log'
    if (Test-Path -LiteralPath $log) { $result.simulated_calls = @([IO.File]::ReadAllLines($log)) }
    if ($state.stopped_at) { $problems = @("The test stopped at: $($state.stopped_at). $($state.reason)") + $problems }
    $result.problems = $problems
    $decisions = @()
    try { if ($result.Contains('account')) { $decisions = @($result.account.check.Decisions | Select-Object -Unique) } } catch {}
    $result.owner_decisions = $decisions
    if (-not $problems.Count) {
        $result.outcome = $(if ($DryRun) { 'DRY RUN PASSED' } else { 'PASSED' }) + $(if ($decisions.Count) { ', OWNER DECISIONS NEEDED' })
    }
    $name = 'phone-test-' + $(if ($DryRun) { 'dry-run-' }) + (Split-Path -Leaf $Run).Substring(4) + '.json'
    $path = Join-Path $ResultFolder $name
    Save-Text $path (ConvertTo-Json $result -Depth 14)
    if ($safe) { Remove-Item -LiteralPath $Run -Recurse -Force -ErrorAction SilentlyContinue }
    Say
    Say "RESULT: $($result.outcome)" $(if ($problems.Count) { 'Red' } else { 'Green' })
    foreach ($text in $problems) { Say "  - $text" Yellow }
    if ($decisions.Count) {
        Say 'The gateway account could still use these ways out. You decide about them before Stage 3 (P4_STAGE2.md):' Yellow
        foreach ($text in $decisions) { Say "  - $text" Yellow }
    }
    Say "Result file: $path"
    return [int]($problems.Count -gt 0)
}

function Wait-Close {
    if ($DryRun) { return }
    try {
        while ([Console]::KeyAvailable) { $null = [Console]::ReadKey($true) }
        Say
        Say 'Press Enter to close.'
        while ([Console]::ReadKey($true).Key -ne 'Enter') {}
    } catch {}
}

function Enter-Lock([string] $Name, [int] $Milliseconds) {
    $mutex = New-Object Threading.Mutex($false, $Name)
    try { $got = $mutex.WaitOne($Milliseconds) } catch [Threading.AbandonedMutexException] { $got = $true }
    if (-not $got) { $mutex.Dispose(); return $null }
    return $mutex
}

# Waits in a hidden window of its own. If the test window is closed, it turns everything off.
function Invoke-Guard {
    try { (Get-Process -Id $Watch -ErrorAction Stop).WaitForExit() } catch {}
    $lock = Enter-Lock ($lockName + 'End') 900000
    try {
        if (-not (Test-Path -LiteralPath $marker) -or [IO.File]::ReadAllText($marker) -ne $Run) { return }
        $null = Invoke-Restore
    } finally {
        if ($lock) { $lock.ReleaseMutex() }
    }
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $shell, (Get-SelfArguments 'Finish' '-KeepOpen')
    if ($DryRun) { $start.UseShellExecute = $false; $start.CreateNoWindow = $true }
    $null = [Diagnostics.Process]::Start($start)
}

# ----- The test -----

function Enter-Step([string] $Name, [string] $Title) {
    $script:state.stopped_at = $Name
    Save-Run
    Say
    Say "STEP: $Title" Cyan
}

function Complete-Step([string] $Text = 'passed') {
    $script:state.steps[$script:state.stopped_at] = $Text
    $script:state.stopped_at = ''
    Save-Run
    Say "  $Text" Green
}

function Get-PhoneAddress {
    if ($DryRun) {
        if ($FailAt -eq 'Phone') { throw 'No phone address was typed.' }
        return '100.64.0.1'
    }
    while ($true) {
        $typed = (Read-Host "Type the phone's Tailscale address (four numbers, it starts with 100)").Trim()
        if ($typed -notmatch '^[0-9.]{7,15}$') { Say 'This is not an address.' Yellow; continue }
        $reply = Invoke-Qual "policy --phone $typed"
        if ($reply.code -eq 0) { return $typed }
        Say $reply.text Yellow
    }
}

function Invoke-Test {
    Enter-Step 'gateway' 'Update the gateway and measure its account (one administrator question)'
    $probeFile = Join-Path $PSScriptRoot 'remote_account_probe.py'
    $more = '-Probe ' + (Get-FileHash -LiteralPath $probeFile -Algorithm SHA256).Hash
    if (-not $script:state.gateway_was_current) {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $folder = Join-Path $project "vendor\remote-gateway-$stamp"
        $built = Invoke-Tool 'python' "`"$(Join-Path $PSScriptRoot 'build_remote_gateway.py')`" --output-dir `"$folder`"" 300
        if ($built.code -ne 0 -or $built.text -notmatch 'ManifestSha256 ([0-9a-f]{64})') { throw 'The gateway files could not be prepared.' }
        $more += " -Stage `"$folder`" -Manifest $($Matches[1])"
    }
    Say '  Answer the administrator question of Windows with Yes. A second window works for some minutes.' Yellow
    $code = Start-Administrator 'Gateway' $more
    if ($code -eq 3) { throw 'The update failed. The gateway from before is installed again.' }
    if ($code -ne 0) { throw 'The administrator part failed.' }
    Complete-Step

    Enter-Step 'lifecycle' 'Stage 1 checks with the updated gateway (about three minutes)'
    $script = Join-Path $PSScriptRoot 'Invoke-RemoteGatewayQualification.ps1'
    $reply = Invoke-Tool 'powershell' "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`" -Mode OwnerLifecycle -ArtifactDir `"$Run`"" 420
    if ($reply.code -ne 0) { Say $reply.text Yellow; throw 'The Stage 1 checks failed.' }
    Complete-Step

    Enter-Step 'policy' 'Add the phone and paste the policy'
    Say '  On the phone:'
    Say '    1. Turn off any other VPN app. Android allows only one VPN, and another one stops Tailscale.'
    Say '    2. Install Tailscale from the Play Store. Sign in with the same account as on this laptop.'
    Say '  On this laptop:'
    Say "    3. Open $machinesPage and approve the phone."
    Say "    4. Read the phone's address there. It starts with 100."
    # From here on, the hidden guard restores everything if this window is closed.
    Save-Text $marker $Run
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $shell, (Get-SelfArguments 'Guard' "-Watch $PID")
    $start.UseShellExecute = $true
    $start.WindowStyle = 'Hidden'
    $guard = [Diagnostics.Process]::Start($start)
    $phone = Get-PhoneAddress
    $policy = (Invoke-Qual "policy --phone $phone").text
    $script:state.policy_shown = $true
    Save-Run
    Set-ClipboardText $policy
    Say
    Say "    5. Open $policyPage" Yellow
    Say '    6. Delete all the text there, paste, and press Save. The text is in the clipboard:' Yellow
    Say $policy White
    Say '  Waiting until exactly this policy has arrived on this laptop.'
    $last = ''
    $end = [DateTime]::UtcNow.AddSeconds($ownerSeconds)
    while ($true) {
        $reply = Invoke-Qual "delivered --phone $phone" 30
        if ($reply.code -eq 0 -and $reply.text -eq 'ok') { break }
        if ($reply.text -ne $last) { $last = $reply.text; Say "  $last" }
        if ([DateTime]::UtcNow -gt $end) { throw "The policy was not confirmed. $last" }
        Start-Sleep -Milliseconds $pause
    }
    Complete-Step 'passed, only this phone and only TCP 443'

    Enter-Step 'shields' 'Turn Shields Up off'
    if ($guard.HasExited) { throw 'The guard is not running.' }
    # Checked once more, directly before.
    $reply = Invoke-Qual "delivered --phone $phone" 30
    if ($reply.code -ne 0 -or $reply.text -ne 'ok') { throw "The policy changed. $($reply.text)" }
    $reply = Invoke-Tool 'tailscale' 'set --shields-up=false'
    if ($reply.code -ne 0 -or -not (Test-ShieldsUp $false)) { throw 'Shields Up could not be turned off.' }
    Complete-Step

    Enter-Step 'live' 'Test with the phone (about 25 minutes)'
    $arguments = "`"$(Join-Path $PSScriptRoot 'remote_phone_qual.py')`" run --report `"$(Join-Path $Run 'live.json')`""
    if ($DryRun) {
        $code = (Invoke-Tool 'python' $arguments).code
        if ($FailAt -eq 'Hold') {
            $script:live = [Diagnostics.Process]::Start((New-StartInfo $shell '-NoProfile -Command "Start-Sleep 60"'))
            while (-not $script:live.WaitForExit(500)) {}
        }
    } else {
        $script:live = [Diagnostics.Process]::Start((New-StartInfo $programs.python $arguments))
        while (-not $script:live.WaitForExit(500)) {}
        $code = $script:live.ExitCode
    }
    if ($code -ne 0) { throw 'The live test did not pass.' }
    Complete-Step
}

function Invoke-Main {
    if (Test-Administrator) { throw 'Open a normal PowerShell window, not an administrator one.' }
    $null = New-Item -ItemType Directory -Path $ResultFolder -Force
    $only = Enter-Lock $lockName 0
    if (-not $only) { throw 'The test is already running in another window.' }
    if (Test-Path -LiteralPath $marker) {
        Say 'An earlier run was interrupted. Its end part runs first.' Yellow
        $script:Run = [IO.File]::ReadAllText($marker)
        if (-not $Run.StartsWith($ResultFolder + '\run-', [StringComparison]::OrdinalIgnoreCase)) { throw "Unexpected content in $marker" }
        if (Test-Path -LiteralPath (Join-Path $Run 'run.json')) {
            $script:ended = Start-End
        } else {
            if ($DryRun) { $null = New-Item -ItemType Directory -Path $Run -Force }
            if (-not (Test-Safe (Invoke-Restore))) { throw 'The earlier run could not be ended. Turn Tailscale off and report this.' }
            Remove-Item -LiteralPath $marker -Force
        }
        if (Test-Path -LiteralPath $marker) { throw 'The earlier run could not be ended. Turn Tailscale off and report this.' }
        Say 'The earlier run is ended. The new test starts.' Green
    }
    $script:Run = Join-Path $ResultFolder ('run-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $null = New-Item -ItemType Directory -Path $Run
    $script:state = [ordered]@{
        started = (Get-Date).ToUniversalTime().ToString('o'); steps = [ordered]@{}; stopped_at = ''; reason = 'Interrupted.'
        codex_before = ''; databases_before = $null; gateway_was_current = $false; policy_shown = $false
    }
    Say 'STEP: Read-only check. Nothing is changed.' Cyan
    if (-not $FailAt) { Assert-Tailscale }
    $found = $null
    $reply = Invoke-Qual 'preflight'
    try { $found = $reply.text | ConvertFrom-Json } catch {}
    if ($null -eq $found -or $reply.code -ne 0 -or @($found.problems).Count) {
        Say 'STOPPED. Nothing was changed.' Red
        if ($found) { foreach ($text in $found.problems) { Say "  - $text" Yellow } } else { Say "  $($reply.text)" Yellow }
        Remove-Item -LiteralPath $Run -Recurse -Force
        return 1
    }
    $script:state.codex_before = [string]$found.codex_digest
    $script:state.databases_before = $found.databases
    $script:state.gateway_was_current = [bool]$found.gateway_is_current
    $script:state.steps.check = 'passed'
    Save-Run
    Say '  passed' Green
    $script:ended = 1
    try {
        Invoke-Test
    } catch {
        $script:state.reason = [string]$_.Exception.Message
        Say "STOPPED: $($script:state.reason)" Red
        Save-Run
    } finally {
        # After Ctrl+C, only direct calls are safe here. The end part is a process of its own.
        if ($script:admin -and -not $script:admin.HasExited) { while (-not $script:admin.WaitForExit(500)) {} }
        if ($script:live -and -not $script:live.HasExited) {
            if (-not $script:live.WaitForExit(60000)) { try { $script:live.Kill() } catch {} }
        }
        $script:ended = Start-End
    }
    return $script:ended
}

function Start-End {
    $info = New-Object Diagnostics.ProcessStartInfo -ArgumentList $shell, (Get-SelfArguments 'Finish')
    $info.UseShellExecute = $false
    $info.WorkingDirectory = $project
    $process = [Diagnostics.Process]::Start($info)
    while (-not $process.WaitForExit(500)) {}
    return $process.ExitCode
}

$exit = 1
switch ($Part) {
    'Main' {
        try { $exit = Invoke-Main } catch { Say "STOPPED: $($_.Exception.Message)" Red }
        Wait-Close
    }
    'Gateway' {
        try { $exit = Invoke-GatewayPart } catch { Say $_.Exception.Message Red; if (-not $DryRun) { Start-Sleep 10 } }
    }
    'Rollback' {
        try { $exit = Invoke-RollbackPart } catch { Say $_.Exception.Message Red; if (-not $DryRun) { Start-Sleep 10 } }
    }
    'Guard' { Invoke-Guard; $exit = 0 }
    'Finish' {
        # Ctrl+C is only a key press now. It can no longer stop the end part.
        try { [Console]::TreatControlCAsInput = $true } catch {}
        $lock = Enter-Lock ($lockName + 'End') 900000
        # Another window may have finished this run while this one waited.
        if ($KeepOpen -and -not ((Test-Path -LiteralPath $marker) -and [IO.File]::ReadAllText($marker) -eq $Run)) { exit 0 }
        try { $exit = Invoke-Finish } catch { Say "STOPPED: $($_.Exception.Message)" Red } finally {
            if ($lock) { $lock.ReleaseMutex() }
            # In the guard's new window, the result would disappear with the window.
            if ($KeepOpen) { Wait-Close }
            try { [Console]::TreatControlCAsInput = $false } catch {}
        }
    }
}
exit $exit
