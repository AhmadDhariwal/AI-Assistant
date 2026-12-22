#Requires -Version 5.1
<#
.SYNOPSIS
    Dedicated, reversible Windows AppContainer & WFP commissioning for OpenAI Codex CLI (P3-04B).
.DESCRIPTION
    Supports non-elevated Plan mode and Administrator-only Install, Verify, and Rollback modes
    strictly scoped to AI.Assistant.Codex (Provider ...5711, Sublayer ...5712, weight 0xFFFE).
    Never modifies Phase 2 WFP policies, unrelated Firewall rules, .env, or assistant.db.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [ValidateSet('Plan', 'Install', 'Verify', 'Rollback')]
    [string] $Mode = 'Plan',
    [ValidateRange(49152, 65535)]
    [int] $BrokerPort = 49871,
    [string] $EnforcerSha256 = '',
    [ValidatePattern('^$|^S-1-5-21-[0-9-]+$')]
    [string] $OwnerSid = '',
    [string] $ProjectRoot = ''
)

$ErrorActionPreference = 'Stop'

$root = if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
} else {
    [System.IO.Path]::GetFullPath($ProjectRoot)
}
$python = Join-Path $root '.venv\Scripts\python.exe'
$enforcer = Join-Path $root 'vendor\codex-policy-enforcer\CodexPolicyEnforcer.exe'
$codexExe = Join-Path $root 'vendor\codex\rust-v0.179.0\codex.exe'
$artifacts = Join-Path $root 'artifacts'

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = [Security.Principal.WindowsPrincipal]::new($id)
    return $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-OwnerSidValue {
    if (-not [string]::IsNullOrWhiteSpace($OwnerSid)) {
        return $OwnerSid
    }
    return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
}

function Get-CodexSid {
    $sid = & $python -c "from ai_assistant.coding.codex_sandbox import derive_codex_appcontainer_sid; print(derive_codex_appcontainer_sid())"
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($sid)) {
        throw 'Failed to derive deterministic AI.Assistant.Codex AppContainer SID.'
    }
    return $sid.Trim()
}

function Assert-PinnedEnforcer {
    if ($EnforcerSha256 -cnotmatch '^[a-fA-F0-9]{64}$') {
        throw 'Provide -EnforcerSha256 (64-hex SHA-256) matching the reviewed CodexPolicyEnforcer.exe.'
    }
    $item = Get-Item -LiteralPath $enforcer
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Invalid enforcer path: $enforcer"
    }
    $actual = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash
    if ($actual -ine $EnforcerSha256) {
        throw "CodexPolicyEnforcer.exe SHA-256 mismatch (actual=$actual)."
    }
    return $actual.ToLowerInvariant()
}

$ownerSidValue = Get-OwnerSidValue
$codexSid = Get-CodexSid

switch ($Mode) {
    'Plan' {
        $enfSha = if (Test-Path -LiteralPath $enforcer -PathType Leaf) {
            (Get-FileHash -LiteralPath $enforcer -Algorithm SHA256).Hash.ToLowerInvariant()
        } else {
            'NOT_BUILT'
        }
        Write-Output "=== Codex P3-04B Isolation Plan (Non-Elevated) ==="
        Write-Output "Profile:       AI.Assistant.Codex"
        Write-Output "Codex SID:     $codexSid"
        Write-Output "Owner SID:     $ownerSidValue"
        Write-Output "Broker Port:   127.0.0.1:$BrokerPort (SO_EXCLUSIVEADDRUSE)"
        Write-Output "Enforcer:      $enforcer ($enfSha)"
        Write-Output "Codex Binary:  $codexExe"
        if ($enfSha -ne 'NOT_BUILT') {
            & $enforcer --describe-plan-v1 --codex-sid $codexSid --broker-port $BrokerPort --owner-sid $ownerSidValue
        }
        Write-Output "Install cmd (Administrator PowerShell):"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Install -BrokerPort $BrokerPort -OwnerSid $ownerSidValue -EnforcerSha256 $enfSha"
        Write-Output "Verify cmd:"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Verify -BrokerPort $BrokerPort -EnforcerSha256 $enfSha"
        Write-Output "Rollback cmd (Administrator PowerShell):"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Rollback -BrokerPort $BrokerPort -EnforcerSha256 $enfSha"
    }
    'Install' {
        if (-not (Test-IsAdmin)) { throw 'Mode Install requires an Administrator PowerShell console.' }
        $enfSha = Assert-PinnedEnforcer
        if (-not (Test-Path -LiteralPath $artifacts)) { New-Item -ItemType Directory -Path $artifacts | Out-Null }
        $preXml = Join-Path $artifacts 'codex-wfp-prechange.xml'
        $snapshotXml = if (Test-Path -LiteralPath $preXml -PathType Leaf) {
            Join-Path $artifacts 'codex-wfp-prechange-retry.xml'
        } else {
            $preXml
        }
        if ($PSCmdlet.ShouldProcess("AI.Assistant.Codex ($codexSid) / WFP ...5711", 'Install dedicated reversible Codex WFP policy and LoopbackExempt')) {
            # Close any stale loopback exemption first so we never sit in a permissive partial state.
            CheckNetIsolation.exe LoopbackExempt -d "-p=$codexSid" 2>$null | Out-Null
            $global:LASTEXITCODE = 0

            # Capture pre-change WFP state (preserve original codex-wfp-prechange.xml if already recorded).
            netsh.exe wfp show state "file=$snapshotXml" | Out-Null
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $snapshotXml -PathType Leaf)) {
                throw "Failed to record pre-change WFP state to $snapshotXml."
            }

            # Ensure persistent AI.Assistant.Codex AppContainer profile exists (idempotent).
            $createdSid = & $python -c "from ai_assistant.coding.codex_sandbox import ensure_codex_appcontainer_profile; print(ensure_codex_appcontainer_profile())"
            if ($LASTEXITCODE -ne 0 -or $createdSid.Trim() -ne $codexSid) {
                throw "ensure_codex_appcontainer_profile failed (got=$createdSid)."
            }

            try {
                # Fail-closed order: install and verify WFP policy BEFORE granting ACLs or LoopbackExempt.
                & $enforcer --install-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort --owner-sid $ownerSidValue
                if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --install-policy-v1 failed.' }

                & $enforcer --verify-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort
                if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --verify-policy-v1 failed.' }

                & $enforcer --probe-dynamic-evaporation-v1 --codex-sid $codexSid --broker-port $BrokerPort
                if ($LASTEXITCODE -ne 0) { throw 'Dynamic session evaporation probe failed.' }

                # Grant RX strictly to codex.exe and traverse on its parent directory.
                $codexDir = Split-Path -Parent $codexExe
                icacls.exe $codexDir /grant "*${codexSid}:(RX)" | Out-Null
                if ($LASTEXITCODE -ne 0) { throw 'icacls RX grant failed on codex directory.' }
                icacls.exe $codexExe /grant "*${codexSid}:(RX)" | Out-Null
                if ($LASTEXITCODE -ne 0) { throw 'icacls RX grant failed on codex.exe.' }

                # Narrow loopback exemption (WFP blocks all ports except 127.0.0.1:<BrokerPort>).
                CheckNetIsolation.exe LoopbackExempt -a "-p=$codexSid" | Out-Null
                if ($LASTEXITCODE -ne 0) { throw 'CheckNetIsolation LoopbackExempt -a failed.' }
            } catch {
                $installErr = $_
                CheckNetIsolation.exe LoopbackExempt -d "-p=$codexSid" 2>$null | Out-Null
                & $enforcer --remove-policy-v1 2>$null | Out-Null
                throw $installErr
            }

            Write-Output "INSTALLED_AND_VERIFIED sha256=$enfSha owner_sid=$ownerSidValue codex_sid=$codexSid prechange_xml=$preXml snapshot_xml=$snapshotXml"
        }
    }
    'Verify' {
        & $enforcer --verify-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort
        if ($LASTEXITCODE -ne 0) { throw 'Codex WFP policy verification failed.' }
    }
    'Rollback' {
        if (-not (Test-IsAdmin)) { throw 'Mode Rollback requires an Administrator PowerShell console.' }
        [void](Assert-PinnedEnforcer)
        if ($PSCmdlet.ShouldProcess("AI.Assistant.Codex ($codexSid) / WFP ...5711", 'Remove dedicated Codex WFP policy, LoopbackExempt, ACL, and profile')) {
            & $enforcer --remove-policy-v1
            if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --remove-policy-v1 failed.' }

            CheckNetIsolation.exe LoopbackExempt -d "-p=$codexSid" | Out-Null
            $codexDir = Split-Path -Parent $codexExe
            if (Test-Path -LiteralPath $codexExe) { icacls.exe $codexExe /remove "*${codexSid}" | Out-Null }
            if (Test-Path -LiteralPath $codexDir) { icacls.exe $codexDir /remove "*${codexSid}" | Out-Null }

            $delHr = & $python -c "from ai_assistant.coding.codex_sandbox import delete_codex_appcontainer_profile; print(delete_codex_appcontainer_profile())"
            if ($LASTEXITCODE -ne 0) { throw "delete_codex_appcontainer_profile failed ($delHr)." }
            Write-Output "ROLLBACK_COMPLETE delete_hr=$delHr"
        }
    }
}
