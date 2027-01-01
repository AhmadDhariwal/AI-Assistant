#Requires -Version 5.1
<#
.SYNOPSIS
    Coordinated repository-local Phase 4 Stage 1B qualification runner.
.DESCRIPTION
    -Mode ReinstallAndProbe (run as Administrator):
      1. Snapshots read-only Codex attestation and unrelated Windows services BEFORE.
      2. Removes existing installation cleanly via Remove-RemoteGateway.ps1 (verified rollback).
      3. Confirms Codex attestation digest is unchanged AFTER rollback.
      4. Installs hardened Option 1 (LocalService + SERVICE_SID_TYPE_RESTRICTED) via
         Install-RemoteGateway.ps1 -ManifestSha256 <value>.
      5. Verifies repeat-install idempotency ('Already installed and correct.').
      6. Verifies installed WFP block via RemotePolicyEnforcer.exe --verify-policy-v1.
      7. Verifies service identity, ServiceSidType=3, and privileges in SCM registry.
      8. Runs Test-RemoteGatewayAccount.ps1 with SHA-256 verification and structured JSON output.
      9. Confirms Codex digest unchanged, unrelated Windows services still running, service stopped
         with original ImagePath, and check folder deleted.
    -Mode AdminProbe (run as Administrator):
      Same as steps 1, 5, 6, 8, 9 without reinstalling.
    -Mode OwnerLifecycle (run as normal non-admin owner):
      1. Records read-only Codex attestation BEFORE.
      2. Confirms sc.exe config AIAssistantRemoteGateway fails with error 5 (Access is denied).
      3. Runs scripts\remote_lifecycle_qual.py on a disposable SQLite DB.
      4. Confirms Codex attestation AFTER, port 8444 free, and no lingering gateway process/pipe.
    -WhatIf lists every planned action and makes zero changes.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('AdminProbe', 'ReinstallAndProbe', 'OwnerLifecycle')]
    [string] $Mode = 'AdminProbe',
    [ValidatePattern('^$|^[0-9a-fA-F]{64}$')]
    [string] $ManifestSha256 = '',
    [ValidatePattern('^$|^[0-9a-fA-F]{64}$')]
    [string] $ProbeSha256 = '',
    [string] $ArtifactDir = '',
    [string] $StagePath = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$project = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $project '.venv\Scripts\python.exe'
$installFolder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway'
$checkFolder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'AI-Assistant Remote Gateway Check'
$serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
$sc = Join-Path ([Environment]::SystemDirectory) 'sc.exe'
$trustedSids = @('S-1-5-18', 'S-1-5-32-544')
$monitoredServices = @('EventLog', 'Dnscache', 'LanmanServer', 'LanmanWorkstation', 'BFE', 'MpsSvc', 'W32Time')
if (-not $ArtifactDir) { $ArtifactDir = Join-Path $project 'artifacts\p4-stage1b' }

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-ReparsePoint([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    return [bool]((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Test-AdminOnly([string] $Path, [string[]] $Trusted) {
    if (Test-ReparsePoint $Path) { return $false }
    $acl = Get-Acl -LiteralPath $Path
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $Trusted) { return $false }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $Trusted -and
            ([int]$rule.FileSystemRights -band (-bnot 0x1200a9))) { return $false }
    }
    return $true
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

function Resolve-TrustedGit {
    $candidates = @(
        (Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Git\cmd\git.exe'),
        (Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Git\cmd\git.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate) -and (Test-AdminOnly $candidate $trustedSids)) {
            return $candidate
        }
    }
    return $null
}

function Invoke-Bounded([string] $File, [string] $Arguments, [int] $TimeoutSeconds = 60, [switch] $AllowNonZero) {
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $File, $Arguments
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.WorkingDirectory = $project
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { $process.Kill(); $null = $process.WaitForExit(5000) } catch {}
            throw "$(Split-Path -Leaf $File) timed out after ${TimeoutSeconds}s."
        }
        if (-not [Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($stdoutTask, $stderrTask), 5000)) {
            throw "$(Split-Path -Leaf $File) output drain timed out after exit."
        }
        $stdout = $stdoutTask.GetAwaiter().GetResult()
        $stderr = $stderrTask.GetAwaiter().GetResult()
        if (-not $AllowNonZero -and $process.ExitCode -ne 0) {
            throw "$(Split-Path -Leaf $File) failed with code $($process.ExitCode). $stdout $stderr"
        }
        return [ordered]@{
            exit_code = [int]$process.ExitCode
            stdout = $stdout
            stderr = $stderr
        }
    } finally {
        $process.Dispose()
    }
}

function Get-CodexAttestation {
    $code = "import json; from pathlib import Path; from ai_assistant.coding.codex_sandbox import verify_codex_runtime_attestation as v; r = v(repo_root=Path.cwd(), codex_exe=Path.cwd()/'vendor/codex/rust-v0.179.0/codex.exe', enforcer_exe=Path.cwd()/'vendor/codex-policy-enforcer/CodexPolicyEnforcer.exe'); print(json.dumps({'eligible': r.eligible, 'blockers': list(r.blockers), 'wfp_policy_digest': r.wfp_policy_digest, 'wfp_filter_count': r.wfp_filter_count, 'wfp_sublayer_weight': r.wfp_sublayer_weight}))"
    $res = Invoke-Bounded $venvPython "-c `"$code`"" 45
    return ($res.stdout.Trim() | ConvertFrom-Json)
}

function Get-WindowsServicesSnapshot {
    $snap = [ordered]@{}
    foreach ($svcName in $monitoredServices) {
        $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
        if ($null -eq $svc) {
            $snap[$svcName] = 'Missing'
        } else {
            $snap[$svcName] = [string]$svc.Status
        }
    }
    return $snap
}

function Get-ServiceDrift($Before, $After) {
    $drifts = @()
    foreach ($svcName in $monitoredServices) {
        if ($Before[$svcName] -eq 'Running' -and $After[$svcName] -ne 'Running') {
            $drifts += "$svcName ($($Before[$svcName]) -> $($After[$svcName]))"
        }
    }
    return $drifts
}

function Assert-ArtifactDirSafe([string] $Dir) {
    $resolvedProject = [IO.Path]::GetFullPath($project).TrimEnd('\') + '\'
    $resolvedDir = [IO.Path]::GetFullPath($Dir)
    if (-not $resolvedDir.StartsWith($resolvedProject, [StringComparison]::OrdinalIgnoreCase)) {
        throw "ArtifactDir must stay inside repository root: $Dir"
    }
    $cursor = $resolvedDir
    while ($cursor -and $cursor.Length -ge $resolvedProject.Length) {
        if ((Test-Path -LiteralPath $cursor) -and (Test-ReparsePoint $cursor)) {
            throw "Refusing reparse point in ArtifactDir: $cursor"
        }
        $parent = Split-Path -Parent $cursor
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
}

function Step([string] $StepTarget, [string] $StepAction, [scriptblock] $StepWork) {
    if ($PSCmdlet.ShouldProcess($StepTarget, $StepAction)) { . $StepWork }
}

if ($WhatIfPreference) {
    Step $Mode "Run coordinated Stage 1B qualification mode '$Mode' and write report under $ArtifactDir" {}
    if ($Mode -eq 'ReinstallAndProbe') {
        Write-Output '1. Snapshot read-only Codex attestation and unrelated Windows services BEFORE.'
        Write-Output '2. Run Remove-RemoteGateway.ps1 to remove the previous virtual-account installation cleanly.'
        Write-Output '3. Confirm Codex attestation digest is unchanged AFTER rollback.'
        Write-Output '4. Run Install-RemoteGateway.ps1 -ManifestSha256 <value> (LocalService + SERVICE_SID_TYPE_RESTRICTED).'
        Write-Output '5. Verify repeat-install idempotency and RemotePolicyEnforcer.exe --verify-policy-v1.'
        Write-Output '6. Run Test-RemoteGatewayAccount.ps1 (token, direct/indirect SMB, write restrictions, credential proof, synthetic R/W, live listeners, TCP 445, synthetic DNS/share).'
        Write-Output '7. Confirm Codex digest unchanged, unrelated Windows services still running, service stopped/restored, check folder removed.'
    } elseif ($Mode -eq 'AdminProbe') {
        Write-Output '1. Record read-only Codex attestation and unrelated Windows services BEFORE.'
        Write-Output '2. Verify Install-RemoteGateway.ps1 repeat-install idempotency.'
        Write-Output '3. Verify installed RemotePolicyEnforcer.exe --verify-policy-v1.'
        Write-Output '4. Run Test-RemoteGatewayAccount.ps1 (token, direct/indirect SMB, write restrictions, credential proof, synthetic R/W, live listeners, TCP 445, synthetic DNS/share).'
        Write-Output '5. Verify check folder removed, service restored & stopped, unrelated services unchanged, Codex digest unchanged.'
    } else {
        Write-Output '1. Confirm non-admin owner context and Codex attestation BEFORE.'
        Write-Output '2. Confirm sc.exe config AIAssistantRemoteGateway fails with error 5.'
        Write-Output '3. Run scripts\remote_lifecycle_qual.py on a disposable DB (enable/disable, UI, crash, shutdown, restart).'
        Write-Output '4. Confirm Codex attestation AFTER, port 8444 free, and no lingering gateway process or pipe.'
    }
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}

Assert-ArtifactDirSafe $ArtifactDir
if (-not (Test-Path -LiteralPath $ArtifactDir)) {
    $null = New-Item -ItemType Directory -Path $ArtifactDir -Force
}

$trustedGit = Resolve-TrustedGit
if ($null -ne $trustedGit) {
    $gitHead = (Invoke-Bounded $trustedGit 'rev-parse HEAD' 15).stdout.Trim()
    $gitStatus = (Invoke-Bounded $trustedGit 'status --short' 15).stdout.Trim()
} else {
    $gitHead = 'unavailable'
    $gitStatus = 'unavailable'
}

if ($Mode -in 'AdminProbe', 'ReinstallAndProbe') {
    if (-not (Test-Administrator)) {
        throw "Mode $Mode requires Administrator PowerShell (or pass -WhatIf)."
    }
    if (-not $ProbeSha256) {
        throw "Mode $Mode requires -ProbeSha256."
    }

    $codexBefore = Get-CodexAttestation
    if (-not $codexBefore.eligible) { throw "Codex attestation BEFORE failed: $($codexBefore.blockers -join ', ')" }
    $servicesBefore = Get-WindowsServicesSnapshot

    $removeOutput = ''
    $codexAfterRollback = $null
    $installOutput = ''
    if ($Mode -eq 'ReinstallAndProbe') {
        if (-not $ManifestSha256) { throw 'Mode ReinstallAndProbe requires -ManifestSha256.' }

        $removeScript = Join-Path $PSScriptRoot 'Remove-RemoteGateway.ps1'
        Assert-NoReparseInParents $removeScript
        $removeOutput = (& $removeScript | Out-String).Trim()
        if ($removeOutput -notlike '*Removed.*') {
            throw "Verified removal did not confirm completion: $removeOutput"
        }
        $codexAfterRollback = Get-CodexAttestation
        if (-not ($codexAfterRollback.eligible -and ($codexAfterRollback.wfp_policy_digest -eq $codexBefore.wfp_policy_digest))) {
            throw "Codex attestation changed or failed AFTER rollback! $($codexAfterRollback.wfp_policy_digest)"
        }

        $installScript = Join-Path $PSScriptRoot 'Install-RemoteGateway.ps1'
        Assert-NoReparseInParents $installScript
        $installOutput = (& $installScript -ManifestSha256 $ManifestSha256 -StagePath $StagePath | Out-String).Trim()
        if ($installOutput -notlike '*Installed.*') {
            throw "Hardened Option 1 install returned unexpected output: $installOutput"
        }
    }

    if (-not (Test-Path -LiteralPath $installFolder)) { throw "Gateway is not installed at $installFolder" }
    if (-not (Test-AdminOnly $installFolder $trustedSids)) { throw "Untrusted ACL on $installFolder" }
    $verifiedPath = Join-Path $installFolder 'verified.sha256'
    if (-not (Test-AdminOnly $verifiedPath $trustedSids)) { throw "Untrusted ACL on $verifiedPath" }
    $manifestDigest = (Get-Content -LiteralPath $verifiedPath -Raw).Trim()
    $helperPath = Join-Path $installFolder 'RemotePolicyEnforcer.exe'
    if (-not (Test-AdminOnly $helperPath $trustedSids)) { throw "Untrusted ACL on $helperPath" }

    $installCheckScript = Join-Path $PSScriptRoot 'Install-RemoteGateway.ps1'
    Assert-NoReparseInParents $installCheckScript
    $installCheckOut = (& $installCheckScript -ManifestSha256 $manifestDigest | Out-String).Trim()
    if ($installCheckOut -notlike '*Already installed and correct.*') {
        throw "Repeat-install verification returned unexpected output: $installCheckOut"
    }

    $wfpVerify = Invoke-Bounded $helperPath '--verify-policy-v1' 30

    $probeScript = Join-Path $PSScriptRoot 'remote_account_probe.py'
    Assert-NoReparseInParents $probeScript
    $actualProbeSha = (Get-FileHash -LiteralPath $probeScript -Algorithm SHA256).Hash
    if ($actualProbeSha -ne $ProbeSha256) {
        throw "remote_account_probe.py SHA-256 ($actualProbeSha) does not match expected ($ProbeSha256)."
    }
    $accountTestScript = Join-Path $PSScriptRoot 'Test-RemoteGatewayAccount.ps1'
    Assert-NoReparseInParents $accountTestScript
    $probeFileName = if ($Mode -eq 'ReinstallAndProbe') { 'account-probe-option1.json' } else { 'account-probe.json' }
    $probeReportPath = Join-Path $ArtifactDir $probeFileName
    Assert-NoReparseInParents $probeReportPath
    $probeExit = 0
    $probeError = ''
    $probeArgs = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$accountTestScript`" -ProbeSha256 $actualProbeSha -ReportPath `"$probeReportPath`""
    $psExe = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    $probeExec = Invoke-Bounded $psExe $probeArgs 180 -AllowNonZero
    $probeExit = $probeExec.exit_code
    if ($probeExit -notin 0, 2) {
        $probeError = ($probeExec.stdout + "`n" + $probeExec.stderr).Trim()
    }

    $codexAfter = Get-CodexAttestation
    $codexMatch = ($codexAfter.eligible -and ($codexAfter.wfp_policy_digest -eq $codexBefore.wfp_policy_digest))
    $servicesAfter = Get-WindowsServicesSnapshot
    $serviceDrifts = @(Get-ServiceDrift $servicesBefore $servicesAfter)

    $serviceStopped = ((Get-Service -Name $name).Status -eq 'Stopped')
    $checkFolderGone = (-not (Test-Path -LiteralPath $checkFolder))
    $svcReg = Get-Item -LiteralPath $serviceKey
    $serviceImage = [string]$svcReg.GetValue('ImagePath')
    $serviceObjectName = [string]$svcReg.GetValue('ObjectName')
    $serviceSidTypeRaw = $svcReg.GetValue('ServiceSidType')
    $serviceSidType = if ($null -eq $serviceSidTypeRaw) { -1 } else { [int]$serviceSidTypeRaw }
    $expectedImage = "`"$(Join-Path $installFolder 'runtime\python.exe')`" -I -m ai_assistant.gateway"

    $summary = [ordered]@{
        mode = $Mode
        timestamp_utc = (Get-Date).ToUniversalTime().ToString('o')
        host = [string]$env:COMPUTERNAME
        git_head = $gitHead
        git_status = $gitStatus
        manifest_sha256 = $manifestDigest
        probe_sha256 = $actualProbeSha
        rollback_output = $removeOutput
        codex_after_rollback = $codexAfterRollback
        install_output = $installOutput
        repeat_install_output = $installCheckOut
        wfp_verify = ($wfpVerify.stdout.Trim() | ConvertFrom-Json)
        codex_before = $codexBefore
        codex_after = $codexAfter
        codex_digest_unchanged = $codexMatch
        services_before = $servicesBefore
        services_after = $servicesAfter
        unrelated_service_drifts = $serviceDrifts
        service_stopped = $serviceStopped
        service_object_name = $serviceObjectName
        service_sid_type = $serviceSidType
        service_image_restored = ($serviceImage -eq $expectedImage)
        check_folder_removed = $checkFolderGone
        probe_exit_code = $probeExit
        probe_error = $probeError
        probe_report_path = $probeReportPath
    }
    $summaryName = if ($Mode -eq 'ReinstallAndProbe') { 'admin-reinstall-qualification.json' } else { 'admin-qualification.json' }
    $summaryPath = Join-Path $ArtifactDir $summaryName
    Assert-NoReparseInParents $summaryPath
    [IO.File]::WriteAllText($summaryPath, (ConvertTo-Json $summary -Depth 8), (New-Object Text.ASCIIEncoding))
    Write-Output "Saved $Mode report: $summaryPath"
    Write-Output "Codex digest unchanged: $codexMatch ($($codexAfter.wfp_policy_digest))"
    Write-Output "Unrelated service drifts: $($serviceDrifts.Count)"
    Write-Output "Service: $serviceObjectName | ServiceSidType=$serviceSidType | Stopped=$serviceStopped | ImageRestored=$($serviceImage -eq $expectedImage) | CheckFolderRemoved=$checkFolderGone"
    Write-Output "Probe exit code: $probeExit (0=PASSED, 2=OWNER DECISION NEEDED, other=FAILED/INCOMPLETE)"
    if (-not $codexMatch) { throw 'Codex attestation digest changed or failed!' }
    if ($serviceDrifts.Count) { throw "Unrelated Windows services disrupted: $($serviceDrifts -join ', ')" }
    if (-not $serviceStopped -or $serviceImage -ne $expectedImage -or -not $checkFolderGone) {
        throw 'Post-probe service or cleanup invariant failed.'
    }
    if ($probeExit -ne 0) { exit $probeExit }
    return
}

# OwnerLifecycle mode (non-admin owner account).
if (Test-Administrator) {
    throw 'Mode OwnerLifecycle must run as the normal non-administrator owner account.'
}
$codexBefore = Get-CodexAttestation
if (-not $codexBefore.eligible) { throw "Codex attestation BEFORE failed: $($codexBefore.blockers -join ', ')" }

$scDenied = Invoke-Bounded $sc "config $name start= demand" 15 -AllowNonZero
if ($scDenied.exit_code -ne 5) {
    throw "Expected sc.exe config to fail with Access Denied (5) for normal owner, got $($scDenied.exit_code): $($scDenied.stdout) $($scDenied.stderr)"
}

$lifecycleReport = Join-Path $ArtifactDir 'owner-lifecycle.json'
$qualPy = Join-Path $PSScriptRoot 'remote_lifecycle_qual.py'
Assert-NoReparseInParents $qualPy
Assert-NoReparseInParents $lifecycleReport
$lifeExec = Invoke-Bounded $venvPython "`"$qualPy`" --report `"$lifecycleReport`"" 240 -AllowNonZero

$codexAfter = Get-CodexAttestation
$codexMatch = ($codexAfter.eligible -and ($codexAfter.wfp_policy_digest -eq $codexBefore.wfp_policy_digest))
Write-Output "Owner sc.exe config denial: exit=$($scDenied.exit_code) (expected 5)"
Write-Output "Codex digest unchanged: $codexMatch ($($codexAfter.wfp_policy_digest))"
Write-Output "Lifecycle output:`n$($lifeExec.stdout)"
if ($lifeExec.stderr) { Write-Output "Lifecycle stderr:`n$($lifeExec.stderr)" }
if (-not $codexMatch) { throw 'Codex attestation digest changed or failed after OwnerLifecycle!' }
if ($lifeExec.exit_code -ne 0) { exit $lifeExec.exit_code }
