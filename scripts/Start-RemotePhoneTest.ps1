#Requires -Version 5.1
<#
.SYNOPSIS
    The owner's one-run test of remote access with the real phone (Phase 4, Stages 2 to 6).
.DESCRIPTION
    Run it in a normal PowerShell window, not as administrator:

        powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1

    The code decides which stage is tested: the script reads ENABLED_STAGE and runs the steps of that
    stage. It never turns a stage on. Stage 5 works only inside this test, with invented data and
    invented keys in a disposable folder. The ordinary Studio stays at Stage 4 (ADR-0017). With it, the
    page is installed on the phone as an app (Stage 6), and removed at the end.

    Order: read-only check, gateway update and measurements (one administrator question), Stage 1
    checks with the updated gateway, phone and policy, Shields Up off, live test, and then always:
    remote off, Serve confirmed empty, Shields Up on, policy back to {"acls": []}, Codex check.

    The end part runs after an error, after Ctrl+C and after the window was closed. A second run
    first finishes what an interrupted run left behind, and also a closed policy that was not
    confirmed yet. Only the phone's address is typed by hand.

    -Continue is the short run. It takes some steps from an earlier real run of the last 7 days, and
    only if the gateway, the phone page, the remote code and the form of the policy are proven to be
    the same. In Stage 2 these are the 10-minute stream and the screen lock. In Stage 5 it is only the
    one result that the owner has allowed, and its steps D to O. Everything else runs again. Without
    the proof, the script says so and all steps run. The result names each step that was used again.

    -DryRun does the real read-only check and only lists every change.
    -DryRun -FailAt <step> simulates everything, with a failure at that step. None is a complete
    run. GatewayCurrent is a complete run in which the gateway needs no update. -SimulatedStage
    chooses the stage of such a run.
#>
[CmdletBinding()]
param(
    [switch] $DryRun,
    [switch] $Continue,
    [ValidateSet('', 'None', 'GatewayCurrent', 'Preflight', 'Build', 'Administrator', 'Lifecycle', 'Phone', 'Policy',
        'PolicyChanged', 'ShieldsOff', 'ShieldsOffUnclear', 'Live', 'Hold', 'GatewayStop', 'ServeEmpty',
        'ShieldsOn', 'Unsafe', 'PolicyBack', 'CodexAfter', 'CodexUnknown', 'Rollback', 'Databases',
        'EarlierRefused', 'EarlierChanged')]
    [string] $FailAt = '',
    [string] $ResultFolder = '',
    [ValidateSet(2, 3, 4, 5)]
    [int] $SimulatedStage = 2,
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
    [switch] $KeepOpen,
    [switch] $Later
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
if ($PSBoundParameters.ContainsKey('SimulatedStage') -and -not $FailAt) { throw '-SimulatedStage needs -DryRun and -FailAt.' }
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
    if ($FailAt) { $text += " -FailAt $FailAt -SimulatedStage $SimulatedStage" }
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
    if ($DryRun -and ($FailAt -or $Arguments -notmatch 'remote_phone_qual\.py" (preflight|policy|earlier)')) { return Invoke-Simulated $Tool $Arguments }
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

function Save-Simulated([string] $Name, $Content) { Save-Text (Join-Path $Run $Name) (ConvertTo-Json $Content -Depth 6) }

function Invoke-Simulated([string] $Tool, [string] $Arguments) {
    $file = Join-Path $Run 'simulated.json'
    $sim = Read-Json $file
    if ($null -eq $sim) {
        $sim = New-Object PSObject -Property @{ shields = $true; serve = $false; gateway = $false; up = $true; policy = 'closed'; checks = 0 }
    }
    $line = "$Tool $Arguments".Replace($project, '.').Replace($Run, '<run>').Replace($ResultFolder, '<results>') -replace '--phone \S+', '--phone <phone>'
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
                stage = $SimulatedStage; problems = $problems; codex_digest = $digest; gateway_is_current = $FailAt -eq 'GatewayCurrent'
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
        $code = [int]($FailAt -eq 'PolicyBack' -or -not $sim.up)
        $text = if (-not $sim.up) { 'Tailscale did not answer.' } elseif ($code) { 'still open' } else { 'ok' }
        if (-not $code) { $sim.policy = 'closed' }
        $sim.up = $true  # The owner connects it again.
    } elseif ($line -match 'remote_phone_qual\.py" earlier') {
        $newest = Get-ChildItem -LiteralPath $ResultFolder -Filter 'phone-test-*.json' | Sort-Object Name | Select-Object -Last 1
        $code = [int]($FailAt -eq 'EarlierRefused' -or -not $newest -or $SimulatedStage -notin 2, 5)
        $text = ConvertTo-Json $(if ($code) { @{ file = ''; sha256 = ''; compared = @(); used_again = @(); problems = @('Simulated reason.') } } else {
                @{ file = $newest.Name; sha256 = (Get-FileHash -LiteralPath $newest.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                    compared = @('Simulated comparison.'); used_again = @('simulated_step'); problems = @() }
            })
    } elseif ($line -match 'remote_phone_qual\.py" run') {
        $sim.serve = $sim.gateway = $FailAt -in 'Live', 'Hold', 'GatewayStop', 'ServeEmpty'
        $code = [int]($FailAt -eq 'Live')
        $live = @{ outcome = $(if ($code) { 'FAILED: simulated' } else { 'passed' }) }
        if ($line -match '--earlier-sha256 ([0-9a-f]{64})') {
            $live.earlier_run = @{ file = $script:state.earlier.file; sha256 = $Matches[1]; used_again = @('simulated_step') }
            $live.simulated_left_out = 'NOT RUN AGAIN: passed in simulated.json'
            if ($FailAt -eq 'EarlierChanged') { [IO.File]::AppendAllText((Join-Path $ResultFolder $script:state.earlier.file), ' ') }
        }
        Save-Simulated 'live.json' $live
    } elseif ($line -match 'build_remote_gateway') {
        $code = [int]($FailAt -eq 'Build')
        $text = 'ManifestSha256 ' + ('a' * 64)
    } elseif ($line -match '-Mode (ReinstallAndProbe|AdminProbe)') {
        $mode = $Matches[1]
        $code = if ($FailAt -eq 'Administrator') { 1 } else { 2 }
        if ($code -eq 2) {
            $names = Get-ReportNames ($mode -eq 'AdminProbe')
            Save-Simulated $names.account @{
                service_restored_verified = $true
                check = @{ Outcome = 'OWNER DECISION NEEDED'; Failures = @(); Decisions = @('Simulated decision.') }
            }
            Save-Simulated $names.gateway @{
                mode = $mode; codex_digest_unchanged = $true; unrelated_service_drifts = @(); service_stopped = $true
                service_image_restored = $true; check_folder_removed = $true; probe_exit_code = $code; probe_error = ''
            }
        }
    } elseif ($line -match '-Mode OwnerLifecycle') {
        $code = [int]($FailAt -eq 'Lifecycle')
        Save-Simulated 'owner-lifecycle.json' @{ passed = -not $code; checks = @{ simulated = $true } }
    } elseif ($line -match 'Remove-RemoteGateway') {
        $code = [int]($FailAt -eq 'Rollback')
        $text = 'Removed.'
    } elseif ($line -match '^msiexec /x') {
        $sim | Add-Member -NotePropertyName gone -NotePropertyValue $true -Force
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

# After the Codex rollback, Tailscale is not installed any more. Then nothing is reachable.
function Test-TailscaleGone {
    if ($DryRun) {
        $sim = Read-Json (Join-Path $Run 'simulated.json')
        return [bool]($sim -and $sim.PSObject.Properties['gone'] -and $sim.gone)
    }
    return (-not (Test-Path -LiteralPath $tailscale) -and -not (Get-Service -Name 'Tailscale' -ErrorAction SilentlyContinue))
}

# Each step runs also when an earlier one failed.
function Invoke-Restore {
    $done = [ordered]@{ gateway_stopped = $false; serve_empty = $false; shields_up = $false; tailscale_turned_off = $false; tailscale_removed = $false }
    $done.gateway_stopped = Repeat-Until { Test-GatewayStopped } { Invoke-Tool 'sc' "stop $service" }
    $done.tailscale_removed = Test-TailscaleGone
    if ($done.tailscale_removed) { return $done }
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

function Test-Safe($Done) { return (($Done.serve_empty -and $Done.shields_up) -or $Done.tailscale_turned_off -or $Done.tailscale_removed) }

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
    $vendor = Join-Path $project 'vendor'
    $before = Join-Path $installed 'verified.sha256'
    if ($DryRun) {
        # A simulation must not depend on what this laptop has installed.
        $vendor = Join-Path $Run 'vendor'
        $before = Join-Path $Run 'verified.sha256'
        $null = New-Item -ItemType Directory -Path (Join-Path $vendor 'remote-gateway') -Force
        $list = Join-Path $vendor 'remote-gateway\manifest.json'
        Save-Text $list 'simulated'
        Save-Text $before (Get-FileHash -LiteralPath $list -Algorithm SHA256).Hash
    }
    $before = if (Test-Path -LiteralPath $before) { [IO.File]::ReadAllText($before).Trim().ToLowerInvariant() } else { '' }
    $mode = if ($Stage) { "-Mode ReinstallAndProbe -StagePath `"$Stage`" -ManifestSha256 $Manifest" } else { '-Mode AdminProbe' }
    Say 'Updating and measuring the gateway. This takes a few minutes. Do not close this window.' Cyan
    $reply = Invoke-Tool 'powershell' "$base `"$qualification`" $mode -ProbeSha256 $Probe -ArtifactDir `"$Run`"" 900
    Save-Text (Join-Path $Run 'administrator.txt') $reply.text
    if ($reply.code -in 0, 2) { return 0 }
    Say $reply.text Yellow
    if (-not $Stage -or (Test-Path -LiteralPath (Join-Path $Run 'admin-reinstall-qualification.json'))) { return 1 }
    # The update itself failed, so the gateway from before comes back.
    foreach ($folder in Get-ChildItem -LiteralPath $vendor -Directory -Filter 'remote-gateway*') {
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

# The four reports that a pass needs. The mode that ran decides about two of the names.
function Get-ReportNames([bool] $GatewayWasCurrent) {
    $kind = if ($GatewayWasCurrent) { @('account-probe.json', 'admin-qualification.json') }
    else { @('account-probe-option1.json', 'admin-reinstall-qualification.json') }
    return [ordered]@{ live = 'live.json'; lifecycle = 'owner-lifecycle.json'; account = $kind[0]; gateway = $kind[1] }
}

# Why a report is not a good result, or nothing. A field that is not there throws.
function Test-Report([string] $Kind, $Content, [bool] $GatewayWasCurrent) {
    $wrong = @(switch ($Kind) {
        'live' { if ($Content.outcome -isnot [string] -or $Content.outcome -cne 'passed') { "outcome '$($Content.outcome)'" } }
        'lifecycle' {
            if ($Content.passed -isnot [bool] -or -not $Content.passed) { 'passed' }
            if (-not @($Content.checks.PSObject.Properties).Count) { 'checks' }
        }
        'account' {
            if ($Content.check.Outcome -notin 'PASSED', 'OWNER DECISION NEEDED') { "Outcome '$($Content.check.Outcome)'" }
            if (@($Content.check.Failures).Count) { 'Failures' }
            # Decisions that nobody would see must not count as good.
            if (($Content.check.Outcome -eq 'PASSED') -eq [bool]@($Content.check.Decisions).Count) { 'Decisions' }
            if ($Content.service_restored_verified -isnot [bool] -or -not $Content.service_restored_verified) { 'service_restored_verified' }
        }
        'gateway' {
            if ($Content.mode -cne $(if ($GatewayWasCurrent) { 'AdminProbe' } else { 'ReinstallAndProbe' })) { 'mode' }
            foreach ($name in 'codex_digest_unchanged', 'service_stopped', 'service_image_restored', 'check_folder_removed') {
                if ($Content.$name -isnot [bool] -or -not $Content.$name) { $name }
            }
            if ("$($Content.probe_exit_code)" -notmatch '^[02]$') { 'probe_exit_code' }
            if ($Content.probe_error) { 'probe_error' }
            if (@($Content.unrelated_service_drifts).Count) { 'unrelated_service_drifts' }
        }
    })
    return ($wrong -join ', ')
}

# Why the steps that a short run took from an earlier result do not count, or nothing.
function Test-Earlier($Live, $Chosen) {
    if ($null -eq $Live -or -not $Live.PSObject.Properties['earlier_run']) { return '' }
    $used = $Live.earlier_run
    if ($null -eq $Chosen -or $used.file -cne $Chosen.file -or $used.sha256 -cne $Chosen.sha256) {
        return 'the live test used another earlier result than the one chosen at the start.'
    }
    if ($used.file -cnotmatch '^phone-test-[0-9]{8}-[0-9]{6}\.json$') { return 'the earlier result has an unexpected name.' }
    $file = Join-Path $ResultFolder $used.file
    if (-not (Test-Path -LiteralPath $file)) { return 'the earlier result is gone.' }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $used.sha256) { return 'the earlier result has changed.' }
    return ''
}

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
    $names = 'policy_shown', 'gateway_was_current', 'codex_before', 'databases_before', 'stopped_at', 'reason'
    if ($null -eq $state -or @($names | Where-Object { -not $state.PSObject.Properties[$_] }).Count) {
        # After a power cut the file can be damaged. Then the policy counts as open.
        $current = Test-Path -LiteralPath (Join-Path $Run 'admin-qualification.json')
        $state = New-Object PSObject -Property @{ policy_shown = $true; gateway_was_current = $current; codex_before = $(if ($FailAt) { 'simulated digest' } else { $expectedCodex }); databases_before = $null; stopped_at = 'unknown'; reason = 'The notes of this run are damaged.' }
    }
    $result = [ordered]@{ outcome = 'FAILED'; dry_run = [bool]$DryRun; test = $state; restore = $restored }
    if (-not $result.restore.gateway_stopped) { $problems += 'The gateway service did not stop. Restart the laptop.' }
    if (-not $result.restore.serve_empty -and -not $restored.tailscale_removed) { $problems += 'Tailscale Serve could not be confirmed empty.' }
    if (-not $result.restore.shields_up -and -not $restored.tailscale_removed) { $problems += 'Shields Up could not be turned on.' }
    if (-not $safe) { $problems += $danger }
    Say "  Gateway stopped: $($result.restore.gateway_stopped). Serve empty: $($result.restore.serve_empty). Shields Up on: $($result.restore.shields_up)."

    $result.policy_closed = 'not opened'
    if ($state.policy_shown -and $restored.tailscale_removed) {
        # Nothing here can show the policy. The read-only check of a later run would refuse an open one.
        $result.policy_closed = 'Tailscale is not installed'
        $problems += "Tailscale is not installed. Save $closed at $policyPage before you install it again."
    } elseif ($state.policy_shown) {
        Set-ClipboardText $closed
        Say
        Say 'PASTE THE CLOSED POLICY NOW. It is in the clipboard.' Yellow
        Say "  1. Open $policyPage"
        Say '  2. Delete all the text there, paste, and press Save.'
        Say "  The text must be exactly: $closed" White
        Say '  Never save {} or an empty page. That would allow everything.'
        $result.policy_closed = $false
        $told = $false
        $end = [DateTime]::UtcNow.AddSeconds($ownerSeconds)
        while ([DateTime]::UtcNow -lt $end) {
            if ($result.restore.tailscale_turned_off) { break }
            $reply = Invoke-Qual 'empty' 30
            if ($reply.code -eq 0) { $result.policy_closed = $true; break }
            if ($reply.text -ne 'still open' -and -not $told) {
                $told = $true
                if ($restored.serve_empty -and $restored.shields_up) {
                    Say '  Tailscale does not answer. If it is disconnected, connect it: right-click its symbol next to the clock.' Yellow
                    Say '  This is safe now, because Serve is empty and Shields Up is on.' Yellow
                } else { Say "  $danger Leave it off." Red }
            }
            Start-Sleep -Milliseconds $pause
        }
        if ($result.policy_closed) { Say '  The closed policy has arrived.' Green }
        else { $problems += "The closed policy was not confirmed. Paste $closed at $policyPage, save it, and start this script again. It checks this first." }
    }
    # Until here, closing the window makes the guard open this part again. Without a closed policy
    # the marker stays, so the next run comes back to this step before it does anything else.
    $ended = $safe -and $result.policy_closed -ne $false
    if ($ended -and (Test-Path -LiteralPath $marker)) { Remove-Item -LiteralPath $marker -Force }

    Say
    Say 'Checking Codex and the databases again.' Cyan
    $before = [string]$state.codex_before
    $found = Get-Check
    if (Test-Changed $found $before) { Start-Sleep -Milliseconds $pause; $found = Get-Check }
    $result.codex_after = if ($found) { [string]$found.codex_digest } else { 'could not be checked' }
    # When the next run comes back to this end part, normal use has changed the databases since then.
    $first = $state.PSObject.Properties['databases_at_first_end']
    $databases = if ($first) { $first.Value } elseif ($found) { $found.databases } else { $null }
    $result.databases_after = $databases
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
    if ($databases -and $state.databases_before -and (ConvertTo-Json $databases) -ne (ConvertTo-Json $state.databases_before)) {
        $problems += 'A database file changed during the test. Report this result.'
    } elseif ($state.databases_before -and -not $databases) {
        $problems += 'The databases could not be compared.'
    }

    $names = Get-ReportNames ([bool]$state.gateway_was_current)
    $missing = @()
    foreach ($kind in $names.Keys) {
        $file = Join-Path $Run $names[$kind]
        if (-not (Test-Path -LiteralPath $file)) { $missing += $names[$kind]; continue }
        try { $content = Read-Json $file } catch { $problems += "The report $($names[$kind]) could not be read."; continue }
        $result[$kind] = $content
        try { $wrong = Test-Report $kind $content ([bool]$state.gateway_was_current) } catch { $problems += "The report $($names[$kind]) is incomplete."; continue }
        if ($wrong) { $problems += "The report $($names[$kind]) is not a pass: $wrong" }
    }
    if ($missing.Count) { $problems += "Missing reports: $($missing -join ', ')" }
    $chosen = if ($state.PSObject.Properties['earlier']) { $state.earlier } else { $null }
    try { $wrong = Test-Earlier $result['live'] $chosen } catch { $wrong = 'it could not be checked.' }
    if ($wrong) { $problems += "The short run does not count: $wrong" }
    elseif ($result['live'] -and $result['live'].PSObject.Properties['earlier_run']) { $result.earlier_run = $result['live'].earlier_run }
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
    # A later end part never replaces the first result.
    if (Test-Path -LiteralPath $path) { $path = $path -replace '\.json$', '-end.json' }
    Save-Text $path (ConvertTo-Json $result -Depth 14)
    if ($ended) {
        Remove-Item -LiteralPath $Run -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        # The next run comes back to this end part. What was found now stays: this run is not a pass any more.
        $state | Add-Member -NotePropertyName databases_at_first_end -NotePropertyValue $databases -Force
        # Tells the guard and the next run whether everything else is off.
        $state | Add-Member -NotePropertyName only_policy_left -NotePropertyValue ([bool]$safe) -Force
        if (-not $state.stopped_at) { $state.stopped_at = 'end'; $state.reason = 'The end part was not complete the first time.' }
        Save-Text (Join-Path $Run 'run.json') (ConvertTo-Json $state -Depth 12)
    }
    Say
    Say "RESULT: $($result.outcome)" $(if ($problems.Count) { 'Red' } else { 'Green' })
    foreach ($text in $problems) { Say "  - $text" Yellow }
    if ($result.Contains('earlier_run') -and $result.earlier_run.PSObject.Properties['used_again']) {
        Say "SHORT RUN: these steps did not run again. They are from $($result.earlier_run.file):" Yellow
        Say "  $(@($result.earlier_run.used_again) -join ', ')" Yellow
        foreach ($step in $result.live.PSObject.Properties) {
            if ("$($step.Value)" -like 'NOT RUN AGAIN:*') { Say "  $($step.Name): $($step.Value)" Yellow }
        }
    }
    if ($decisions.Count) {
        Say 'The gateway account could still use these ways out. Compare them with your decision in P4_STAGE2.md:' Yellow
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
function Test-OnlyPolicyLeft {
    try { return [bool](Read-Json (Join-Path $Run 'run.json')).only_policy_left } catch { return $false }
}

function Invoke-Guard {
    try { (Get-Process -Id $Watch -ErrorAction Stop).WaitForExit() } catch {}
    $lock = Enter-Lock ($lockName + 'End') 900000
    try {
        if (-not (Test-Path -LiteralPath $marker) -or [IO.File]::ReadAllText($marker) -ne $Run) { return }
        # The end part has run and told the owner what to paste. The next run asks again.
        if (Test-OnlyPolicyLeft) { return }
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

# Key presses from before the question, and a key that is held down, are no answer to it.
function Clear-Keys {
    try {
        while ([Console]::KeyAvailable) {
            while ([Console]::KeyAvailable) { $null = [Console]::ReadKey($true) }
            Start-Sleep -Milliseconds 200
        }
    } catch {}  # No keyboard, for example in a test.
}

function Get-PhoneAddress {
    if ($DryRun) {
        if ($FailAt -eq 'Phone') { throw 'No phone address was typed.' }
        return '100.64.0.1'
    }
    # Kept only on this laptop, in a folder that Git ignores. It is never part of a result.
    $file = Join-Path $ResultFolder 'last-phone-address.txt'
    $last = ''
    try { $last = [IO.File]::ReadAllText($file).Trim() } catch {}
    $example = if ($last -match '^100(\.[0-9]{1,3}){3}$') { "Last time it was $last" } else { 'For example 100.101.102.103' }
    while ($true) {
        Clear-Keys
        $typed = "$(Read-Host "Type the phone's Tailscale address and press Enter. $example")".Trim()
        if (-not $typed) {
            if ([Console]::IsInputRedirected) { throw 'No phone address was typed.' }
            Say 'Nothing was typed. Type the four numbers with the dots between them.' Yellow
            continue
        }
        if ($typed -notmatch '^[0-9.]{7,15}$') { Say 'This is not an address.' Yellow; continue }
        $reply = Invoke-Qual "policy --phone $typed"
        if ($reply.code -eq 0) {
            try { Save-Text $file $typed } catch {}
            return $typed
        }
        Say $reply.text Yellow
    }
}

# The short run. remote_phone_qual.py makes every proof. Without one, all steps run.
function Select-Earlier {
    $reasons = @('The earlier results could not be read.')
    try {
        $reply = Invoke-Qual "earlier --folder `"$ResultFolder`""
        $found = $reply.text | ConvertFrom-Json
        $reasons = @($found.problems)
        if ($reply.code -eq 0 -and $found.file -and $found.sha256 -match '^[0-9a-f]{64}$' -and -not $reasons.Count) {
            $script:state.earlier = $found
            Save-Run
            Say '  SHORT RUN. Some steps are taken from this earlier run, and all others run again:' Green
            Say "    $($found.file)" White
            Say "    SHA-256 $($found.sha256)"
            foreach ($text in $found.compared) { Say "    - $text" }
            Say "    Used again: $(@($found.used_again) -join ', ')"
            return
        }
    } catch {}
    Say '  The short run is not possible. All steps run.' Yellow
    foreach ($text in $reasons) { Say "    - $text" Yellow }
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
    $script:state.port_evidence = $(if ($script:state.stage -eq 2) {
            'Directly before and after step F, the laptop measures six ports: which program listens on which address, port ' +
            'forwarding, and the packet rules. During it, the laptop watches for any connection from the phone. ' +
            'Ports 8000, 8444 and 11434 are also opened on the phone in step F. Ports 445, 139 and 49871 are not: '
        } else { 'Stage 2 opened ports 8000, 8444 and 11434 on the phone. Ports 445, 139 and 49871 were not: ' }) +
        'the evidence for them is the packet rules that arrived on this laptop. The command "delivered" checked them twice: ' +
        'one Android phone, only TCP, only port 443. A page would prove nothing for 139 (Chrome refuses it itself) and ' +
        '445 (Windows resets a web request even when the port is open). Tailscale''s own ping can still work. ' +
        'It is not a TCP connection to a program.'
    $reply = Invoke-Tool 'tailscale' 'set --shields-up=false'
    if ($reply.code -ne 0 -or -not (Test-ShieldsUp $false)) { throw 'Shields Up could not be turned off.' }
    Complete-Step

    $earlier = $script:state.earlier
    $minutes = if ($earlier -and $script:state.stage -eq 5) { 15 } elseif ($earlier) { 10 } elseif ($script:state.stage -eq 5) { 45 } else { 25 }
    Enter-Step 'live' "Stage $($script:state.stage) test with the phone (about $minutes minutes)"
    $arguments = "`"$(Join-Path $PSScriptRoot 'remote_phone_qual.py')`" run --phone $phone --report `"$(Join-Path $Run 'live.json')`""
    if ($earlier) { $arguments += " --folder `"$ResultFolder`" --earlier-sha256 $($earlier.sha256)" }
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
        Say 'An earlier run was interrupted, or its closed policy was not confirmed. Its end part runs first.' Yellow
        $script:Run = [IO.File]::ReadAllText($marker)
        if ($Run -notmatch ('^' + [regex]::Escape($ResultFolder) + '\\run-[0-9-]+$')) {
            # Damaged, for example by a power cut. Then nothing is known about the earlier run, and
            # its policy counts as open.
            $script:Run = Join-Path $ResultFolder ('run-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
            Save-Text $marker $Run
        }
        if ((Start-End '-Later') -eq 5) { throw 'Another window is still ending the earlier run. Follow the text there, then start this script again.' }
        if (Test-Path -LiteralPath $marker) {
            if (-not (Test-OnlyPolicyLeft)) { throw 'The earlier run could not be ended. Turn Tailscale off and report this.' }
            Say 'The new test did not start, because the closed policy of the earlier run is not confirmed.' Yellow
            Say "  1. Open $policyPage" Yellow
            Say "  2. Delete all the text there, paste exactly $closed and press Save." Yellow
            Say '  3. Start this script again. It then goes on normally.' Yellow
            throw 'The closed policy is not confirmed.'
        }
        Say 'The earlier run is ended. The new test starts.' Green
    }
    $script:Run = Join-Path $ResultFolder ('run-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $null = New-Item -ItemType Directory -Path $Run
    $script:state = [ordered]@{
        started = (Get-Date).ToUniversalTime().ToString('o'); steps = [ordered]@{}; stopped_at = ''; reason = 'Interrupted.'
        codex_before = ''; databases_before = $null; gateway_was_current = $false; policy_shown = $false; stage = 0; earlier = $null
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
    $script:state.stage = [int]$found.stage
    $script:state.codex_before = [string]$found.codex_digest
    $script:state.databases_before = $found.databases
    $script:state.gateway_was_current = [bool]$found.gateway_is_current
    $script:state.steps.check = 'passed'
    Save-Run
    Say '  passed' Green
    Say "  The code has Stage $($script:state.stage) turned on. This is the phone test of Stage $($script:state.stage)." White
    if ($script:state.stage -eq 5) {
        Say '  Stage 5 works only in this test, with invented data and invented keys. Nothing is paid.'
        Say '  Your ordinary Studio stays at Stage 4.'
        Say '  It also tests the app on the phone (Stage 6): you install it at the start and remove it at the end.'
    }
    if ($Continue) { Select-Earlier }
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
            # Stage 5 also proves that its folder and its programs are gone.
            if (-not $script:live.WaitForExit(120000)) { try { $script:live.Kill() } catch {} }
        }
        $script:ended = Start-End
    }
    return $script:ended
}

function Start-End([string] $More = '') {
    $info = New-Object Diagnostics.ProcessStartInfo -ArgumentList $shell, (Get-SelfArguments 'Finish' $More)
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
        $lock = Enter-Lock ($lockName + 'End') 0
        if (-not $lock) {
            Say 'Another window is ending this run. Waiting for it.' Yellow
            $lock = Enter-Lock ($lockName + 'End') $(if ($DryRun) { 20000 } else { 900000 })
            if (-not $lock -and $Later) { exit 5 }
        }
        # Another window may have finished this run while this one waited.
        if (($KeepOpen -or $Later) -and -not ((Test-Path -LiteralPath $marker) -and [IO.File]::ReadAllText($marker) -eq $Run)) { exit 0 }
        try { $null = New-Item -ItemType Directory -Path $Run -Force; $exit = Invoke-Finish } catch { Say "STOPPED: $($_.Exception.Message)" Red } finally {
            if ($lock) { $lock.ReleaseMutex() }
            # In the guard's new window, the result would disappear with the window.
            if ($KeepOpen) { Wait-Close }
            try { [Console]::TreatControlCAsInput = $false } catch {}
        }
    }
}
exit $exit
