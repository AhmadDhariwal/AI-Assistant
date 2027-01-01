#Requires -Version 5.1
<#
.SYNOPSIS
    Idempotent personal-laptop Phase 2 commissioning and verification workflow (ADR-0009).
.DESCRIPTION
    Supports non-elevated Preflight, Stage, and Verify modes plus administrator-only Install
    and Rollback modes for direct LPAC inference (PolicyVerifier + DirectQ25) and decoupled
    voice enrollment (whisper-cli.exe + ggml-tiny.en.bin + optional SapiHostNative.exe).
    Never reads .env secrets and never installs legacy Ollama WFP filters.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [ValidateSet('Preflight', 'Stage', 'Install', 'Verify', 'Rollback')]
    [string] $Mode = 'Preflight',
    [string] $ProjectRoot = '',
    [string] $StagingDir = '',
    [string] $OwnerCertificate = '',
    [string] $OwnerCertificateSha256 = '',
    [ValidateSet('qwen2.5:1.5b-instruct-q4_K_M', 'qwen3:0.6b-q4_K_M')]
    [string] $DirectModel = 'qwen2.5:1.5b-instruct-q4_K_M',
    [ValidateSet('ggml-tiny.en.bin', 'ggml-base.en.bin')]
    [string] $VoiceModel = 'ggml-tiny.en.bin',
    [switch] $IncludePlayback
)

$ErrorActionPreference = 'Stop'

$root = if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
} else {
    [System.IO.Path]::GetFullPath($ProjectRoot)
}
$python = Join-Path $root '.venv\Scripts\python.exe'
$vendor = Join-Path $root 'vendor'
$programData = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
$policyParent = Join-Path $programData 'AI-Assistant'
$policyRoot = Join-Path $policyParent 'Policy'
$defaultStaging = if ([string]::IsNullOrWhiteSpace($StagingDir)) {
    Join-Path $root 'commissioning-staging'
} else {
    [System.IO.Path]::GetFullPath($StagingDir)
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-PythonPresent {
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "Project virtual environment python.exe missing at $python. Run: uv sync --locked --offline --extra desktop-uia --extra voice-win"
    }
}

function Invoke-Preflight {
    Assert-PythonPresent
    & $python (Join-Path $root 'scripts\provision_runtime.py') --preflight
    if ($LASTEXITCODE -ne 0) {
        throw 'Provisioning preflight failed.'
    }
    $installedVerifier = Join-Path $policyRoot 'PolicyVerifier.exe'
    if (Test-Path -LiteralPath $installedVerifier -PathType Leaf) {
        [Console]::WriteLine("Installed PolicyVerifier.exe found at $installedVerifier")
    } else {
        [Console]::WriteLine("Protected PolicyVerifier.exe is not installed at $installedVerifier (expected on dev/non-commissioned hosts).")
    }
    [Console]::WriteLine('Note: Legacy Ollama WFP policy (Install-LocalIsolationPolicy.ps1) MUST NOT be installed.')
}

function Invoke-Stage {
    Assert-PythonPresent
    if (-not $PSCmdlet.ShouldProcess($defaultStaging, 'Build PolicyVerifier.exe and stage commissioning templates')) {
        return
    }
    if (!(Test-Path -LiteralPath $defaultStaging)) {
        [void](New-Item -ItemType Directory -Path $defaultStaging -Force)
    }
    $verifierBuildDir = Join-Path $defaultStaging 'verifier'
    & $python (Join-Path $root 'scripts\build_policy_verifier.py') --output-dir $verifierBuildDir
    if ($LASTEXITCODE -ne 0) {
        throw 'PolicyVerifier.exe build failed.'
    }
    $verifierExe = Join-Path $verifierBuildDir 'PolicyVerifier.exe'
    $verifierSha = (Get-FileHash -LiteralPath $verifierExe -Algorithm SHA256).Hash.ToLowerInvariant()
    $hostInfo = & $verifierExe --host-id-v1
    if ($LASTEXITCODE -ne 0) { throw 'PolicyVerifier.exe --host-id-v1 failed.' }

    $preflightJson = & $python (Join-Path $root 'scripts\provision_runtime.py') --preflight --json | ConvertFrom-Json
    $directArt = $preflightJson.artifacts.'direct-worker/DirectWorker.exe'
    $whisperArt = $preflightJson.artifacts.'whisper-cpp-v1.8.4-lpac/whisper-cli.exe'
    $voiceModelRel = "whisper-cpp-v1.8.4/$VoiceModel"
    $voiceModelArt = $preflightJson.artifacts.$voiceModelRel
    $sapiArt = $preflightJson.artifacts.'sapi-host-native/SapiHostNative.exe'

    $directTemplate = @{
        schema_note = 'Owner must inspect, bind exact stop_generation/owner_sha256/lpac_sid/modules/policy, and sign CMS decisions with owner.cer.'
        model = $DirectModel
        executable_sha256 = $directArt.sha256
        weights_sha256 = $preflightJson.models.$DirectModel.sha256
        configuration = 'Q25-v1/cpu2/ctx2048/greedy128'
    }
    $voiceTemplate = @{
        whisper_release = 'v1.8.4'
        artifact_directory = (Join-Path $vendor 'whisper-cpp-v1.8.4-lpac')
        model_directory = (Join-Path $vendor 'whisper-cpp-v1.8.4')
        executable_sha256 = $whisperArt.sha256
        dll_sha256 = @()
        model = $VoiceModel
        model_sha256 = $voiceModelArt.sha256
        cpu_threads = 2
        transcription_seconds = 20
        playback_seconds = 30
        sapi_host_executable = if ($IncludePlayback) { Join-Path $vendor 'sapi-host-native\SapiHostNative.exe' } else { $null }
        sapi_host_sha256 = if ($IncludePlayback) { $sapiArt.sha256 } else { $null }
    }
    $sums = @{
        host_id = ($hostInfo | ConvertFrom-Json).host
        policy_verifier = @{ path = $verifierExe; sha256 = $verifierSha }
        direct_worker_status = $directArt.status
        whisper_status = $whisperArt.status
        voice_model_status = $voiceModelArt.status
    }
    ($directTemplate | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $defaultStaging 'direct.json.template') -Encoding UTF8
    ($voiceTemplate | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $defaultStaging 'voice-enrollment.json.template') -Encoding UTF8
    ($sums | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $defaultStaging 'SHA256SUMS.json') -Encoding UTF8

    [Console]::WriteLine("Staged commissioning artifacts under: $defaultStaging")
    [Console]::WriteLine("PolicyVerifier.exe SHA-256: $verifierSha")
    [Console]::WriteLine('Next step (owner workstation): verify hashes, complete owner CMS .p7m signatures with owner.cer, then run -Mode Install as Administrator.')
}

function Invoke-Install {
    if (-not (Test-IsAdministrator)) {
        throw 'Mode Install requires a separately authorized Administrator console on the personal acceptance host.'
    }
    if ([string]::IsNullOrWhiteSpace($OwnerCertificate) -or $OwnerCertificateSha256 -cnotmatch '^[0-9a-fA-F]{64}$') {
        throw 'Provide -OwnerCertificate and -OwnerCertificateSha256 (64-hex) for Install.'
    }
    $verifierExe = Join-Path $defaultStaging 'verifier\PolicyVerifier.exe'
    if (!(Test-Path -LiteralPath $verifierExe -PathType Leaf)) {
        throw "Missing staged PolicyVerifier.exe at $verifierExe. Run -Mode Stage first."
    }
    $verifierSha = (Get-FileHash -LiteralPath $verifierExe -Algorithm SHA256).Hash
    if ($PSCmdlet.ShouldProcess($policyParent, 'Initialize protected ProgramData Policy directory and install staged artifacts')) {
        if (!(Test-Path -LiteralPath $policyParent)) {
            & (Join-Path $root 'scripts\Initialize-PolicyVerifier.ps1') `
                -Executable $verifierExe `
                -ExecutableSha256 $verifierSha `
                -OwnerCertificate $OwnerCertificate `
                -OwnerCertificateSha256 $OwnerCertificateSha256
        }
        $directQ25 = Join-Path $policyRoot 'DirectQ25'
        if (!(Test-Path -LiteralPath $directQ25)) {
            [void](New-Item -ItemType Directory -Path $directQ25 -Force)
        }
        [Console]::WriteLine("Protected policy directory initialized at $policyRoot. Place signed direct.json, DirectQ25 binaries, voice-enrollment.json, *.p7m decisions, and evidence/*.json under $policyRoot, then run -Mode Verify.")
    }
}

function Invoke-Verify {
    $installedVerifier = Join-Path $policyRoot 'PolicyVerifier.exe'
    if (!(Test-Path -LiteralPath $installedVerifier -PathType Leaf)) {
        throw "Installed PolicyVerifier.exe not found at $installedVerifier."
    }
    & $installedVerifier --host-id-v1
    if ($LASTEXITCODE -ne 0) { throw 'Installed PolicyVerifier host probe failed.' }
    & $installedVerifier --hash-file-v1 $installedVerifier
    if ($LASTEXITCODE -ne 0) { throw 'Installed PolicyVerifier self-hash failed.' }
    Invoke-Preflight
}

function Invoke-Rollback {
    if (-not (Test-IsAdministrator)) {
        throw 'Mode Rollback requires an Administrator console.'
    }
    if (Test-Path -LiteralPath $policyParent) {
        if ($PSCmdlet.ShouldProcess($policyParent, 'Remove protected ProgramData commissioning artifacts')) {
            Remove-Item -LiteralPath $policyParent -Recurse -Force
            [Console]::WriteLine("Removed $policyParent. User repository and SQLite database preserved.")
        }
    } else {
        [Console]::WriteLine("Nothing to roll back; $policyParent does not exist.")
    }
}

switch ($Mode) {
    'Preflight' { Invoke-Preflight }
    'Stage'     { Invoke-Stage }
    'Install'   { Invoke-Install }
    'Verify'    { Invoke-Verify }
    'Rollback'  { Invoke-Rollback }
}
