#Requires -Version 5.1
# Portable, permission-gated, hardware-aware setup entry point for Windows 11 x64.
# Defaults to read-only -Mode Plan. Never silently downloads, elevates, or modifies .env/DB.
[CmdletBinding()]
param(
    [ValidateSet('Plan', 'Install')]
    [string] $Mode = 'Plan',
    [string] $ProjectRoot = '',
    [string[]] $Capabilities = @('core'),
    [switch] $Offline,
    [string] $ApprovedKit = '',
    [switch] $ApprovePlan,
    [switch] $SkipSmokeTest,
    [switch] $Json
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$AllowedCapabilities = @('core', 'cloud', 'local', 'voice', 'browser', 'coding-agent', 'frontend')

function Resolve-CheckoutRoot {
    param([string] $Candidate)
    if ([string]::IsNullOrWhiteSpace($Candidate)) {
        return [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
    }
    if ($Candidate -cnotmatch '^[A-Za-z]:[\\/][^\\/]' -or
        $Candidate -match '(^|[\\/])\.{1,2}($|[\\/])' -or
        !(Test-Path -LiteralPath $Candidate -PathType Container)) {
        throw 'ProjectRoot must be an existing absolute local directory path.'
    }
    return [System.IO.Path]::GetFullPath($Candidate)
}

function Normalize-Capabilities {
    param([string[]] $Raw)
    $result = New-Object System.Collections.Generic.List[string]
    [void]$result.Add('core')
    foreach ($entry in $Raw) {
        if ([string]::IsNullOrWhiteSpace($entry)) { continue }
        foreach ($part in ($entry -split ',')) {
            $norm = $part.Trim().ToLowerInvariant()
            if ($norm -eq '') { continue }
            if ($norm -notin $AllowedCapabilities) {
                throw "Unsupported capability '$norm'. Valid: $($AllowedCapabilities -join ', ')."
            }
            if (-not $result.Contains($norm)) {
                [void]$result.Add($norm)
            }
        }
    }
    return ,$result.ToArray()
}

function Test-Windows11X64 {
    $isWin = $env:OS -eq 'Windows_NT'
    $is64 = [Environment]::Is64BitOperatingSystem
    $arch = [string]$env:PROCESSOR_ARCHITECTURE
    $build = 0
    try {
        $build = [Environment]::OSVersion.Version.Build
    } catch {
        $build = 0
    }
    return [pscustomobject]@{
        IsWindows = $isWin
        Is64Bit   = $is64
        Arch      = $arch
        Build     = $build
        Supported = ($isWin -and $is64 -and ($arch -ieq 'AMD64') -and ($build -ge 22000))
    }
}

function Get-CommandVersion {
    param([string] $Name)
    $cmd = Get-Command -Name $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $cmd) { return $null }
    try {
        $output = & $cmd.Source --version 2>&1 | Select-Object -First 1
        return [string]$output
    } catch {
        return $cmd.Source
    }
}

function New-EphemeralOwnerToken {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
        return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    } finally {
        [Array]::Clear($bytes, 0, $bytes.Length)
        $rng.Dispose()
    }
}

function Test-DirectoryWritable {
    param([string] $DirPath)
    if (!(Test-Path -LiteralPath $DirPath -PathType Container)) { return $false }
    $probe = Join-Path $DirPath ('.setup-probe-' + [Guid]::NewGuid().ToString('N'))
    try {
        [System.IO.File]::WriteAllText($probe, 'ok')
        return $true
    } catch {
        return $false
    } finally {
        if (Test-Path -LiteralPath $probe) {
            Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-SmokeTest {
    param([string] $VenvPython, [string] $Root)
    $token = New-EphemeralOwnerToken
    $prevToken = [Environment]::GetEnvironmentVariable('LOCAL_API_TOKEN', 'Process')
    $prevEnv = [Environment]::GetEnvironmentVariable('APP_ENV', 'Process')
    $prevDb = [Environment]::GetEnvironmentVariable('DATABASE_URL', 'Process')
    try {
        [Environment]::SetEnvironmentVariable('LOCAL_API_TOKEN', $token, 'Process')
        [Environment]::SetEnvironmentVariable('APP_ENV', 'test', 'Process')
        [Environment]::SetEnvironmentVariable('DATABASE_URL', ':memory:', 'Process')
        Push-Location -LiteralPath $Root
        try {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $output = & $VenvPython -I -B -m ai_assistant 2>&1
                $smokeExit = $LASTEXITCODE
            } finally {
                $ErrorActionPreference = $prevEap
            }
            if ($smokeExit -ne 0) {
                throw "Readiness smoke test failed (exit $smokeExit)."
            }
            return [pscustomobject]@{ Passed = $true; Output = ($output -join "`n") }
        } finally {
            Pop-Location
        }
    } finally {
        [Environment]::SetEnvironmentVariable('LOCAL_API_TOKEN', $prevToken, 'Process')
        [Environment]::SetEnvironmentVariable('APP_ENV', $prevEnv, 'Process')
        [Environment]::SetEnvironmentVariable('DATABASE_URL', $prevDb, 'Process')
        $token = $null
    }
}

$resolvedRoot = Resolve-CheckoutRoot -Candidate $ProjectRoot
$caps = Normalize-Capabilities -Raw $Capabilities
$capArg = ($caps -join ',')
$osInfo = Test-Windows11X64
$venvPython = Join-Path $resolvedRoot '.venv\Scripts\python.exe'
$hasVenv = Test-Path -LiteralPath $venvPython -PathType Leaf
$hasPyproject = Test-Path -LiteralPath (Join-Path $resolvedRoot 'pyproject.toml') -PathType Leaf
$hasLock = Test-Path -LiteralPath (Join-Path $resolvedRoot 'uv.lock') -PathType Leaf
$uvVersion = Get-CommandVersion -Name 'uv'
$gitVersion = Get-CommandVersion -Name 'git'
$pyVersion = Get-CommandVersion -Name 'python'
$writable = Test-DirectoryWritable -DirPath $resolvedRoot

# Delegate to the Python provisioning engine when .venv is already available.
if ($hasVenv) {
    $pyArgs = @('-m', 'ai_assistant.runtime.provisioning', '--mode', 'plan', '--project-root', $resolvedRoot, '--capabilities', $capArg)
    if ($Offline) { $pyArgs += '--offline' }
    if (![string]::IsNullOrWhiteSpace($ApprovedKit)) { $pyArgs += @('--approved-kit', $ApprovedKit) }
    $planJson = & $venvPython @pyArgs '--json'
    $planExit = $LASTEXITCODE
    if ($Mode -eq 'Plan') {
        if ($Json) {
            [Console]::WriteLine(($planJson -join "`n"))
        } else {
            & $venvPython @pyArgs | Write-Host
        }
        exit $planExit
    }
    $planObj = ($planJson -join "`n") | ConvertFrom-Json
    if ($planObj.blocked_reasons.Count -gt 0) {
        [Console]::Error.WriteLine('Setup is blocked:')
        foreach ($r in $planObj.blocked_reasons) {
            [Console]::Error.WriteLine("  ! $r")
        }
        exit 1
    }
    if (-not $Json) {
        & $venvPython @pyArgs | Write-Host
    }
    if ($planObj.changes_required -gt 0 -and -not $ApprovePlan) {
        $answer = Read-Host 'Approve these setup changes? Type Yes to proceed'
        if ($answer -cne 'Yes') {
            [Console]::WriteLine('Setup cancelled by user; no changes were made.')
            exit 0
        }
    }
    $installArgs = @('-m', 'ai_assistant.runtime.provisioning', '--mode', 'install', '--project-root', $resolvedRoot, '--capabilities', $capArg, '--approve-plan')
    if ($Offline) { $installArgs += '--offline' }
    if (![string]::IsNullOrWhiteSpace($ApprovedKit)) { $installArgs += @('--approved-kit', $ApprovedKit) }
    if ($Json) { $installArgs += '--json' }
    & $venvPython @installArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if (-not $SkipSmokeTest) {
        $smoke = Invoke-SmokeTest -VenvPython $venvPython -Root $resolvedRoot
        if (-not $Json) { [Console]::WriteLine("Readiness smoke test passed: $($smoke.Passed)") }
    }
    exit 0
}

# Fresh-checkout path (no .venv yet): perform native PowerShell preflight.
$blocked = New-Object System.Collections.Generic.List[string]
if (-not $osInfo.Supported) {
    [void]$blocked.Add("Unsupported host OS/architecture (Windows 11 x64 required; detected build=$($osInfo.Build), arch=$($osInfo.Arch)).")
}
if (-not ($hasPyproject -and $hasLock)) {
    [void]$blocked.Add('Missing pyproject.toml and/or uv.lock in checkout directory.')
}
if (-not $writable) {
    [void]$blocked.Add("Insufficient write permission in project root: $resolvedRoot")
}
if ($null -eq $uvVersion) {
    [void]$blocked.Add('uv CLI is not installed. Install official uv before running -Mode Install.')
}

$driveRoot = [System.IO.Path]::GetPathRoot($resolvedRoot)
$freeMb = 0
try {
    $driveInfo = New-Object System.IO.DriveInfo($driveRoot)
    $freeMb = [int]($driveInfo.AvailableFreeSpace / 1MB)
} catch {
    $freeMb = 0
}
$estDownloadMb = if ($Offline) { 0 } else { 120 + $(if ($caps -contains 'voice') { 15 } else { 0 }) }
$estDiskMb = 280 + $(if ($caps -contains 'voice') { 25 } else { 0 })
if ($freeMb -gt 0 -and $freeMb -lt ($estDiskMb + 256)) {
    [void]$blocked.Add("Insufficient disk space on $driveRoot ($freeMb MiB free; need at least $($estDiskMb + 256) MiB).")
}

$freshPlan = [ordered]@{
    project_root          = $resolvedRoot
    supported_host        = $osInfo.Supported
    os_build              = $osInfo.Build
    architecture          = $osInfo.Arch
    selected_capabilities = $caps
    uv_version            = $uvVersion
    python_version        = $pyVersion
    git_version           = $gitVersion
    venv_present          = $false
    free_disk_mb          = $freeMb
    estimated_download_mb = $estDownloadMb
    estimated_disk_mb     = $estDiskMb
    requires_admin        = $false
    blocked_reasons       = @($blocked.ToArray())
    changes_required      = 2
    launch_commands       = [ordered]@{
        offline = ".\scripts\Start-LocalAssistant.ps1 -ProjectRoot `"$resolvedRoot`" -DatabaseUrl sqlite:///./data/assistant.db"
        live    = ".\scripts\Start-LiveAssistant.ps1 -EnvFile `"$resolvedRoot\.env`""
        hybrid  = ".\scripts\Start-UnifiedAssistant.ps1 -EnvFile `"$resolvedRoot\.env`""
    }
}

if ($Mode -eq 'Plan') {
    if ($Json) {
        [Console]::WriteLine(($freshPlan | ConvertTo-Json -Depth 6))
    } else {
        Write-Host '=== AI-Assistant Fresh-Checkout Setup Plan ==='
        Write-Host "Project root: $resolvedRoot"
        Write-Host "Host: Windows build=$($osInfo.Build) arch=$($osInfo.Arch) supported=$($osInfo.Supported)"
        Write-Host "Capabilities: $capArg"
        Write-Host "uv: $(if ($uvVersion) { $uvVersion } else { 'MISSING' }) | python: $(if ($pyVersion) { $pyVersion } else { 'MISSING (uv can provision)' }) | git: $(if ($gitVersion) { $gitVersion } else { 'optional' })"
        Write-Host "Est. download: $estDownloadMb MB | Est. disk: $estDiskMb MB | Elevation required: False"
        Write-Host 'Steps:'
        Write-Host '  [install] venv-sync: Create .venv and run uv sync --locked'
        Write-Host '  [create_dir] dirs: Initialize data, data\backups, workspace, workspace\demo-project, logs, artifacts'
        if ($blocked.Count -gt 0) {
            Write-Host 'Blocked reasons:'
            foreach ($r in $blocked) { Write-Host "  ! $r" }
        }
    }
    exit $(if ($blocked.Count -gt 0) { 1 } else { 0 })
}

if ($blocked.Count -gt 0) {
    [Console]::Error.WriteLine('Setup is blocked:')
    foreach ($r in $blocked) { [Console]::Error.WriteLine("  ! $r") }
    exit 1
}

if (-not $ApprovePlan) {
    $answer = Read-Host "Create .venv (~$estDownloadMb MB download, ~$estDiskMb MB disk) and safe directories in '$resolvedRoot'? Type Yes to proceed"
    if ($answer -cne 'Yes') {
        [Console]::WriteLine('Setup cancelled by user; no changes were made.')
        exit 0
    }
}

$syncArgs = @('sync', '--locked')
if ($Offline) { $syncArgs += '--offline' }
if ($caps -contains 'voice') { $syncArgs += @('--extra', 'desktop-uia', '--extra', 'voice-win') }

Push-Location -LiteralPath $resolvedRoot
try {
    & uv @syncArgs
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed (exit $LASTEXITCODE)." }
} finally {
    Pop-Location
}

foreach ($rel in @('data', 'data\backups', 'workspace', 'workspace\demo-project', 'logs', 'artifacts')) {
    $dir = Join-Path $resolvedRoot $rel
    if (!(Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}
if ($caps -contains 'cloud') {
    $credDir = Join-Path $resolvedRoot 'credentials'
    if (!(Test-Path -LiteralPath $credDir -PathType Container)) {
        New-Item -ItemType Directory -Path $credDir -Force | Out-Null
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & icacls $credDir /inheritance:r /grant:r "*$($sid):(OI)(CI)F" | Out-Null
    }
}

if (-not $SkipSmokeTest) {
    $smoke = Invoke-SmokeTest -VenvPython $venvPython -Root $resolvedRoot
    if (-not $Json) { [Console]::WriteLine("Readiness smoke test passed: $($smoke.Passed)") }
}
[Console]::WriteLine('Setup complete. Launch commands:')
[Console]::WriteLine("  Offline: $($freshPlan.launch_commands.offline)")
[Console]::WriteLine("  Live:    $($freshPlan.launch_commands.live)")
[Console]::WriteLine("  Hybrid:  $($freshPlan.launch_commands.hybrid)")
exit 0
