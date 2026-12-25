#Requires -Version 5.1
<#
.SYNOPSIS
    Dedicated, reversible Windows AppContainer & WFP commissioning for OpenAI Codex CLI (P3-04B).
.DESCRIPTION
    Supports non-elevated Plan mode and Administrator-only Preflight (read-only), Install, Verify,
    and Rollback modes strictly scoped to AI.Assistant.Codex (Provider ...5711, Sublayer ...5712,
    reviewed weight range 0xFF00..0xFFFE). Never modifies NFSDK, Tessera, Phase 2 WFP policies,
    unrelated Firewall rules, .env, or assistant.db.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [ValidateSet('Plan', 'Preflight', 'Install', 'Verify', 'Rollback')]
    [string] $Mode = 'Plan',
    [ValidateRange(49152, 65535)]
    [int] $BrokerPort = 49871,
    [ValidateRange(0, 65534)]
    [int] $SublayerWeight = 0,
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
$hostPolicyPath = Join-Path $root 'data\codex-wfp-host-policy.json'

function Assert-ReviewedWeight([int] $Weight) {
    if ($Weight -lt 65280 -or $Weight -gt 65534) {
        throw "Invalid -SublayerWeight $Weight. Provide an explicit reviewed weight in 65280..65534 (0xFF00..0xFFFE); 0xFFFF is reserved."
    }
    return $Weight
}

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
        $planWeight = if ($SublayerWeight -gt 0) { Assert-ReviewedWeight $SublayerWeight } else { 65532 }
        $planWeightHex = '0x{0:x4}' -f $planWeight
        Write-Output "=== Codex P3-04B Isolation Plan (Non-Elevated) ==="
        Write-Output "Profile:       AI.Assistant.Codex"
        Write-Output "Codex SID:     $codexSid"
        Write-Output "Owner SID:     $ownerSidValue"
        Write-Output "Broker Port:   127.0.0.1:$BrokerPort (SO_EXCLUSIVEADDRUSE)"
        Write-Output "Target Weight: $planWeight ($planWeightHex, reviewed range 0xFF00..0xFFFE)"
        Write-Output "Enforcer:      $enforcer ($enfSha)"
        Write-Output "Codex Binary:  $codexExe"
        if ($enfSha -ne 'NOT_BUILT') {
            & $enforcer --describe-plan-v1 --codex-sid $codexSid --broker-port $BrokerPort --owner-sid $ownerSidValue --sublayer-weight $planWeight
        }
        Write-Output "Preflight cmd (Read-Only Administrator PowerShell):"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Preflight -BrokerPort $BrokerPort -SublayerWeight $planWeight -OwnerSid $ownerSidValue -EnforcerSha256 $enfSha"
        Write-Output "Install cmd (Administrator PowerShell, after Preflight confirms suitability):"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Install -BrokerPort $BrokerPort -SublayerWeight $planWeight -OwnerSid $ownerSidValue -EnforcerSha256 $enfSha"
        Write-Output "Verify cmd:"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Verify -BrokerPort $BrokerPort -SublayerWeight $planWeight -EnforcerSha256 $enfSha"
        Write-Output "Rollback cmd (Administrator PowerShell):"
        Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Rollback -BrokerPort $BrokerPort -EnforcerSha256 $enfSha"
    }
    'Preflight' {
        if (-not (Test-IsAdmin)) { throw 'Mode Preflight requires an Administrator PowerShell console (read-only BFE enumeration).' }
        $enfSha = Assert-PinnedEnforcer
        $targetWeight = if ($SublayerWeight -gt 0) { Assert-ReviewedWeight $SublayerWeight } else { 65532 }
        $preflightOut = & $enforcer --preflight-v1 --sublayer-weight $targetWeight
        $pfRc = $LASTEXITCODE
        Write-Output $preflightOut
        if ($pfRc -eq 0) {
            Write-Output "PREFLIGHT_OK weight=$targetWeight (0x$('{0:x4}' -f $targetWeight)) suitable=true"
            Write-Output "Reviewed Install cmd:"
            Write-Output "  .\scripts\Commission-CodexIsolation.ps1 -Mode Install -BrokerPort $BrokerPort -SublayerWeight $targetWeight -OwnerSid $ownerSidValue -EnforcerSha256 $enfSha"
            exit 0
        }
        if ($pfRc -eq 3) {
            $pfObj = $preflightOut | ConvertFrom-Json
            $rec = $pfObj.recommended_weight
            Write-Output "PREFLIGHT_CONFLICT weight=$targetWeight recommended=$rec ($($pfObj.recommended_weight_hex)) suitable=$($pfObj.recommended_suitable)"
            exit 3
        }
        throw "CodexPolicyEnforcer --preflight-v1 failed (rc=$pfRc)."
    }
    'Install' {
        if (-not (Test-IsAdmin)) { throw 'Mode Install requires an Administrator PowerShell console.' }
        $enfSha = Assert-PinnedEnforcer
        $targetWeight = Assert-ReviewedWeight $SublayerWeight
        $targetWeightHex = '0x{0:x4}' -f $targetWeight
        if (-not (Test-Path -LiteralPath $artifacts)) { New-Item -ItemType Directory -Path $artifacts | Out-Null }
        $preXml = Join-Path $artifacts 'codex-wfp-prechange.xml'
        $snapshotXml = if (Test-Path -LiteralPath $preXml -PathType Leaf) {
            Join-Path $artifacts 'codex-wfp-prechange-retry.xml'
        } else {
            $preXml
        }
        if ($PSCmdlet.ShouldProcess("AI.Assistant.Codex ($codexSid) / WFP ...5711 weight=$targetWeight($targetWeightHex)", 'Install dedicated reversible Codex WFP policy and LoopbackExempt')) {
            # Portable read-only pre-install conflict check BEFORE mutating any host state.
            $preflightOut = & $enforcer --preflight-v1 --sublayer-weight $targetWeight
            $pfRc = $LASTEXITCODE
            if ($pfRc -ne 0) {
                Write-Output $preflightOut
                throw "Pre-install WFP conflict check denied weight=$targetWeight ($targetWeightHex) (rc=$pfRc). No host changes were made."
            }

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
                & $enforcer --install-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort --owner-sid $ownerSidValue --sublayer-weight $targetWeight
                if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --install-policy-v1 failed.' }

                $verifyOut = & $enforcer --verify-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort --sublayer-weight $targetWeight
                if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --verify-policy-v1 failed.' }
                Write-Output $verifyOut
                $verifyObj = $verifyOut | ConvertFrom-Json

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

                # Record host-approved configuration bound to policy digest and enforcer hash.
                $dataDir = Split-Path -Parent $hostPolicyPath
                if (-not (Test-Path -LiteralPath $dataDir)) { New-Item -ItemType Directory -Path $dataDir | Out-Null }
                $policyRecord = [ordered]@{
                    schema_version = 1
                    approved_sublayer_weight = [int]$verifyObj.sublayer_weight
                    broker_port = [int]$BrokerPort
                    appcontainer_sid = $codexSid
                    enforcer_sha256 = $enfSha
                    policy_digest = [string]$verifyObj.policy_digest
                    installed_at = [DateTime]::UtcNow.ToString('o')
                }
                $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
                [System.IO.File]::WriteAllText($hostPolicyPath, ($policyRecord | ConvertTo-Json -Depth 4), $utf8NoBom)
            } catch {
                $installErr = $_
                CheckNetIsolation.exe LoopbackExempt -d "-p=$codexSid" 2>$null | Out-Null
                if (Test-Path -LiteralPath $hostPolicyPath) { Remove-Item -LiteralPath $hostPolicyPath -Force -ErrorAction SilentlyContinue }
                & $enforcer --remove-policy-v1 2>$null | Out-Null
                throw $installErr
            }

            Write-Output "INSTALLED_AND_VERIFIED sha256=$enfSha weight=$targetWeight($targetWeightHex) owner_sid=$ownerSidValue codex_sid=$codexSid host_policy=$hostPolicyPath prechange_xml=$preXml snapshot_xml=$snapshotXml"
        }
    }
    'Verify' {
        $targetWeight = if ($SublayerWeight -gt 0) {
            Assert-ReviewedWeight $SublayerWeight
        } elseif (Test-Path -LiteralPath $hostPolicyPath -PathType Leaf) {
            $hp = Get-Content -LiteralPath $hostPolicyPath -Raw | ConvertFrom-Json
            Assert-ReviewedWeight ([int]$hp.approved_sublayer_weight)
        } else {
            throw "Specify -SublayerWeight (65280..65534) or install policy to create $hostPolicyPath."
        }
        & $enforcer --verify-policy-v1 --codex-sid $codexSid --broker-port $BrokerPort --sublayer-weight $targetWeight
        if ($LASTEXITCODE -ne 0) { throw 'Codex WFP policy verification failed.' }
    }
    'Rollback' {
        if (-not (Test-IsAdmin)) { throw 'Mode Rollback requires an Administrator PowerShell console.' }
        [void](Assert-PinnedEnforcer)
        if ($PSCmdlet.ShouldProcess("AI.Assistant.Codex ($codexSid) / WFP ...5711", 'Remove dedicated Codex WFP policy, LoopbackExempt, ACL, host policy, and profile')) {
            & $enforcer --remove-policy-v1
            if ($LASTEXITCODE -ne 0) { throw 'CodexPolicyEnforcer --remove-policy-v1 failed.' }

            CheckNetIsolation.exe LoopbackExempt -d "-p=$codexSid" | Out-Null
            if (Test-Path -LiteralPath $hostPolicyPath) { Remove-Item -LiteralPath $hostPolicyPath -Force -ErrorAction SilentlyContinue }
            $codexDir = Split-Path -Parent $codexExe
            if (Test-Path -LiteralPath $codexExe) { icacls.exe $codexExe /remove "*${codexSid}" | Out-Null }
            if (Test-Path -LiteralPath $codexDir) { icacls.exe $codexDir /remove "*${codexSid}" | Out-Null }

            $delHr = & $python -c "from ai_assistant.coding.codex_sandbox import delete_codex_appcontainer_profile; print(delete_codex_appcontainer_profile())"
            if ($LASTEXITCODE -ne 0) { throw "delete_codex_appcontainer_profile failed ($delHr)." }
            Write-Output "ROLLBACK_COMPLETE delete_hr=$delHr"
        }
    }
}
