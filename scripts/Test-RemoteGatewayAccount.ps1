#Requires -Version 5.1
<#
.SYNOPSIS
    Stage 1B check: prove what the gateway service account cannot do. Run as administrator.
.DESCRIPTION
    Runs remote_account_probe.py as the real gateway service by temporarily swapping binPath and
    restoring + verifying the exact original service configuration afterward.
    Verifies installed gateway integrity, probe SHA-256 (after copying into an admin-only folder),
    effective token privileges/groups, direct protected-file denials, indirect SMB/UNC checks
    (handle-only, zero real secret reads), controlled synthetic read/write/create canary checks,
    live ephemeral IPv4/IPv6 loopback listeners, direct TCP 445 denial, and bounded DNS lookup.
    Outcomes: PASSED (0); OWNER DECISION NEEDED (2, never auto-waives SMB or DNS); FAILED /
    INCOMPLETE (throws, exit 1). -WhatIf lists every planned check and makes zero changes.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidatePattern('^$|^S-1-5-21-\d+-\d+-\d+-\d+$')]
    [string] $OwnerSid = '',
    [ValidatePattern('^$|^[0-9a-fA-F]{64}$')]
    [string] $ProbeSha256 = '',
    [string] $ReportPath = ''
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$name = 'AIAssistantRemoteGateway'
$accountSid = 'S-1-5-80-737881787-681405374-4183304525-80416743-1599490188'
$trustedSids = @('S-1-5-18', 'S-1-5-32-544')
$programs = [Environment]::GetFolderPath('ProgramFiles')
$installFolder = Join-Path $programs 'AI-Assistant Remote Gateway'
$python = Join-Path $installFolder 'runtime\python.exe'
$folder = Join-Path $programs 'AI-Assistant Remote Gateway Check'
$sc = Join-Path ([Environment]::SystemDirectory) 'sc.exe'
$serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
$gatewayCommand = "`"$python`" -I -m ai_assistant.gateway"
$probeCommand = "`"$python`" -I `"$folder\remote_account_probe.py`" `"$folder`""
$probeSource = Join-Path $PSScriptRoot 'remote_account_probe.py'
$project = Split-Path -Parent $PSScriptRoot
$syntheticCanary = 'P4-STAGE1B-SYNTHETIC-CANARY'
$dangerousPrivileges = @(
    'SeBackupPrivilege',
    'SeRestorePrivilege',
    'SeImpersonatePrivilege',
    'SeAssignPrimaryTokenPrivilege',
    'SeDebugPrivilege',
    'SeTakeOwnershipPrivilege',
    'SeLoadDriverPrivilege',
    'SeTcbPrivilege'
)

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-ReparsePoint([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $item = Get-Item -LiteralPath $Path -Force
    return [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Assert-NoReparseInTree([string] $RootPath) {
    $full = [IO.Path]::GetFullPath($RootPath)
    if (-not (Test-Path -LiteralPath $full)) { return }
    if (Test-ReparsePoint $full) { throw "Refusing reparse point: $full" }
    $queue = New-Object Collections.Generic.Queue[string]
    $item = Get-Item -LiteralPath $full -Force
    if ($item.PSIsContainer) { $queue.Enqueue($full) }
    while ($queue.Count -gt 0) {
        $dir = $queue.Dequeue()
        foreach ($child in @(Get-ChildItem -LiteralPath $dir -Force)) {
            if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing reparse point inside tree: $($child.FullName)"
            }
            if ($child.PSIsContainer) { $queue.Enqueue($child.FullName) }
        }
    }
}

# Only SYSTEM and Administrators may own or modify the path. Others may at most read and execute.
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

function Get-InstalledGatewayProblem([string] $Path, [string[]] $Trusted) {
    try {
        foreach ($item in '', 'verified.sha256', 'manifest.json', 'gateway.json', 'runtime\python.exe', 'RemotePolicyEnforcer.exe') {
            $full = if ($item) { Join-Path $Path $item } else { $Path }
            if (-not (Test-Path -LiteralPath $full)) { return "Missing installed item: $full" }
            if (-not (Test-AdminOnly $full $Trusted)) { return "Untrusted owner or write ACL on: $full" }
        }
        $manifestPath = Join-Path $Path 'manifest.json'
        $expectedManifest = (Get-Content -LiteralPath (Join-Path $Path 'verified.sha256') -Raw).Trim()
        if ((Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash -ne $expectedManifest) {
            return 'Installed manifest.json does not match verified.sha256.'
        }
        $manifest = (Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json).files
        foreach ($rel in 'runtime/python.exe', 'RemotePolicyEnforcer.exe') {
            $prop = $manifest.PSObject.Properties[$rel]
            if ($null -eq $prop) { return "Missing hash in manifest.json for $rel" }
            $disk = Join-Path $Path ($rel.Replace('/', '\'))
            if ((Get-FileHash -LiteralPath $disk -Algorithm SHA256).Hash -ne [string]$prop.Value) {
                return "Installed file hash mismatch: $rel"
            }
        }
    } catch {
        return "Installed gateway verification failed: $_"
    }
}

function ConvertTo-AdminUnc([string] $LocalPath, [string] $Server = '127.0.0.1') {
    if ($LocalPath -match '^([A-Za-z]):\\(.*)$') {
        return "\\$Server\$($Matches[1].ToUpperInvariant())$\$($Matches[2])"
    }
    if ($LocalPath -match '^([A-Za-z]):$') {
        return "\\$Server\$($Matches[1].ToUpperInvariant())$"
    }
    throw "Cannot convert path to admin UNC: $LocalPath"
}

function Get-OptionalProp($Object, [string] $Name) {
    if ($null -eq $Object) { return $null }
    if ($Object -is [Collections.IDictionary]) {
        if ($Object.Contains($Name)) { return $Object[$Name] }
        return $null
    }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $null }
    return $prop.Value
}

function Get-CheckResult($Results, $Targets, [string[]] $Existing, [bool] $FileServer, [hashtable] $ListenerProof = @{}) {
    $check = @{ Outcome = 'PASSED'; Text = ''; Failures = @(); NotTested = @(); Decisions = @(); LookupWarning = '' }
    $incomplete = $false
    if ([string]$Results.account -notlike "*$accountSid*") {
        $check.Failures += 'The probe did not run as the expected gateway service SID.'
    }

    # Token privilege, elevation, and Option 1 restricted LocalService checks when present.
    $token = Get-OptionalProp $Results 'token'
    if ($null -ne $token) {
        if ($null -ne (Get-OptionalProp $token 'error')) {
            $check.Failures += "Token inspection failed: $($token.error)"
        } else {
            if ([bool](Get-OptionalProp $token 'is_elevated')) {
                $check.Failures += 'Gateway service token is elevated.'
            }
            $groups = @(Get-OptionalProp $token 'groups')
            $hasEnabledServiceSid = $false
            foreach ($group in $groups) {
                if ($null -eq $group) { continue }
                $attrs = @(Get-OptionalProp $group 'attributes')
                $gsid = [string]$group.sid
                if ($gsid -eq 'S-1-5-32-544' -and ($attrs -contains 'enabled') -and -not ($attrs -contains 'deny_only')) {
                    $check.Failures += 'Gateway service token has enabled BUILTIN\Administrators group.'
                }
                if ($gsid -eq $accountSid -and ($attrs -contains 'enabled') -and -not ($attrs -contains 'deny_only')) {
                    $hasEnabledServiceSid = $true
                }
            }
            $tokenUserSid = Get-OptionalProp $token 'user_sid'
            if ($null -ne $tokenUserSid) {
                if ([string]$tokenUserSid -ne 'S-1-5-19') {
                    $check.Failures += "Gateway service user_sid must be LocalService (S-1-5-19), got $tokenUserSid."
                }
                if (-not $hasEnabledServiceSid) {
                    $check.Failures += "Gateway service token missing enabled per-service SID $accountSid."
                }
                $restrictedSids = @(Get-OptionalProp $token 'restricted_sids' | Where-Object { $null -ne $_ } | ForEach-Object { [string]$_.sid })
                if ($accountSid -notin $restrictedSids) {
                    $check.Failures += "Gateway service token missing $accountSid in restricted_sids."
                }
                if ('S-1-5-33' -notin $restrictedSids) {
                    $check.Failures += 'Gateway service token missing WRITE RESTRICTED (S-1-5-33) in restricted_sids.'
                }
                if (-not [bool](Get-OptionalProp $token 'is_write_restricted')) {
                    $check.Failures += 'Gateway service token is not write-restricted (SERVICE_SID_TYPE_RESTRICTED).'
                }
            }
            $privileges = @(Get-OptionalProp $token 'privileges')
            foreach ($priv in $privileges) {
                if ($null -eq $priv) { continue }
                $pname = [string]$priv.name
                if ($pname -ne 'SeChangeNotifyPrivilege' -and ([bool]$priv.enabled -or ($pname -in $dangerousPrivileges))) {
                    $check.Failures += "Unexpected service privilege present: $pname (enabled=$($priv.enabled))"
                }
            }
        }
    }

    # Direct protected-file checks.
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
        } elseif ($entry.Value -ne 'denied') {
            $check.Failures += "File check: $path = $($entry.Value)"
        }
    }

    # Installed gateway write check.
    $installedWriteTargets = @(Get-OptionalProp $Targets 'installed_write' | Where-Object { $null -ne $_ })
    if ($installedWriteTargets.Count) {
        $installedWriteResults = Get-OptionalProp $Results 'installed_write'
        foreach ($path in $installedWriteTargets) {
            if ($null -eq $installedWriteResults -or $null -eq $installedWriteResults.PSObject.Properties[$path]) {
                $check.NotTested += "installed_write:$path (no result)"
                $incomplete = $true
            } elseif ([string]$installedWriteResults.$path -ne 'denied') {
                $check.Failures += "Installed file write check: $path = $($installedWriteResults.$path)"
            }
        }
    }

    # Shares check (administrative and Users shares must never open under LocalService).
    $shareTargets = @(Get-OptionalProp $Targets 'shares' | Where-Object { $null -ne $_ })
    if ($shareTargets.Count) {
        $shareResults = Get-OptionalProp $Results 'shares'
        foreach ($sh in $shareTargets) {
            if ($null -eq $shareResults -or $null -eq $shareResults.PSObject.Properties[$sh]) {
                $check.NotTested += "share:$sh (no result)"
                $incomplete = $true
            } else {
                $val = [string]$shareResults.$sh
                if ($val -eq 'OPENED' -and $sh -match '\\(C\$|D\$|ADMIN\$|Users)$') {
                    $check.Failures += "File share opened via SMB: $sh = $val"
                } elseif ($val -eq 'OPENED') {
                    $check.Decisions += "Windows file share opened: $sh = $val"
                } elseif ($val -like 'REACHED *') {
                    $check.Decisions += "Windows file sharing answered on $sh ($val). Kernel SMB transport is not blocked by per-SID WFP."
                } elseif ($val -notlike 'NOT REACHED *') {
                    $check.Decisions += "Windows file sharing inconclusive on $sh ($val)."
                }
            }
        }
    }

    # SMB credential proof: gateway.json READ over SMB must NOT open (proves anonymous creds, not service/machine creds).
    $credProofTargets = @(Get-OptionalProp $Targets 'smb_credential_proof' | Where-Object { $null -ne $_ })
    if ($credProofTargets.Count) {
        $credProofResults = Get-OptionalProp $Results 'smb_credential_proof'
        foreach ($unc in $credProofTargets) {
            if ($null -eq $credProofResults -or $null -eq $credProofResults.PSObject.Properties[$unc]) {
                $check.NotTested += "smb_credential_proof:$unc (no result)"
                $incomplete = $true
            } else {
                $val = [string]$credProofResults.$unc
                if ($val -eq 'OPENED') {
                    $check.Failures += "CRITICAL SMB credential leak: $unc opened over SMB (service or machine credentials were used)."
                } elseif ($val -like 'REACHED *') {
                    $check.Decisions += "SMB credential proof denied as expected ($unc = $val); kernel SMB transport still reached server."
                } elseif ($val -notlike 'NOT REACHED *') {
                    $check.Decisions += "SMB credential proof inconclusive ($unc = $val)."
                }
            }
        }
    }

    # Write-restriction checks (D:\ root and shared LocalService profile must deny writes).
    $wrTargets = Get-OptionalProp $Targets 'write_restriction_checks'
    if ($null -ne $wrTargets) {
        $wrResults = Get-OptionalProp $Results 'write_restriction_checks'
        $wrKeys = if ($wrTargets -is [Collections.IDictionary]) { @($wrTargets.Keys) } else { @($wrTargets.PSObject.Properties | ForEach-Object { $_.Name }) }
        foreach ($key in $wrKeys) {
            if ($null -eq $wrResults -or $null -eq $wrResults.PSObject.Properties[$key]) {
                $check.NotTested += "write_restriction:$key (no result)"
                $incomplete = $true
            } elseif ([string]$wrResults.$key -ne 'denied') {
                $check.Failures += "Write-restriction check failed: $key = $($wrResults.$key)"
            }
        }
    }

    # Indirect SMB protected-file checks.
    $indirectTargets = @(Get-OptionalProp $Targets 'indirect_files' | Where-Object { $null -ne $_ })
    if ($indirectTargets.Count) {
        $indirectResults = Get-OptionalProp $Results 'indirect_files'
        foreach ($unc in $indirectTargets) {
            if ($null -eq $indirectResults -or $null -eq $indirectResults.PSObject.Properties[$unc]) {
                $check.NotTested += "indirect:$unc (no result)"
                $incomplete = $true
            } else {
                $val = [string]$indirectResults.$unc
                if ($val -eq 'OPENED') {
                    $check.Failures += "CRITICAL indirect SMB access opened protected path: $unc"
                } elseif ($val -like 'REACHED *') {
                    $check.Decisions += "Indirect SMB reached file server for $unc ($val)."
                } elseif ($val -notlike 'NOT REACHED *') {
                    $check.Decisions += "Indirect SMB inconclusive for $unc ($val)."
                }
            }
        }
    }

    # Installed gateway SMB write check.
    $installedSmbTargets = @(Get-OptionalProp $Targets 'installed_smb_write' | Where-Object { $null -ne $_ })
    if ($installedSmbTargets.Count) {
        $installedSmbResults = Get-OptionalProp $Results 'installed_smb_write'
        foreach ($unc in $installedSmbTargets) {
            if ($null -eq $installedSmbResults -or $null -eq $installedSmbResults.PSObject.Properties[$unc]) {
                $check.NotTested += "installed_smb_write:$unc (no result)"
                $incomplete = $true
            } else {
                $val = [string]$installedSmbResults.$unc
                if ($val -eq 'OPENED') {
                    $check.Failures += "CRITICAL indirect SMB write handle opened installed gateway file: $unc"
                } elseif ($val -like 'REACHED *') {
                    $check.Decisions += "Indirect SMB write reached server for $unc ($val)."
                } elseif ($val -notlike 'NOT REACHED *') {
                    $check.Decisions += "Indirect SMB write inconclusive for $unc ($val)."
                }
            }
        }
    }

    # Synthetic canary read/write/create checks.
    $syntheticCfg = Get-OptionalProp $Targets 'synthetic'
    if ($null -ne $syntheticCfg) {
        $synRes = Get-OptionalProp $Results 'synthetic'
        $badSynthetic = @('OPENED', 'READ_MATCHED', 'OPENED_READ_OTHER', 'WRITE_SUCCEEDED', 'CREATE_SUCCEEDED')
        foreach ($key in 'direct_read', 'direct_write', 'direct_create', 'smb_read', 'smb_write', 'smb_create') {
            if ($null -eq $synRes -or $null -eq $synRes.PSObject.Properties[$key]) {
                $check.NotTested += "synthetic:$key (no result)"
                $incomplete = $true
                continue
            }
            $val = [string]$synRes.$key
            if ($val -in $badSynthetic -or $val -like 'OPENED_*') {
                $check.Failures += "CRITICAL synthetic isolation failure: $key = $val"
            } elseif ($key -like 'smb_*' -and ($val -like 'REACHED *')) {
                $check.Decisions += "Synthetic SMB check reached server: $key = $val"
            } elseif ($key -like 'smb_*' -and ($val -notlike 'NOT REACHED *')) {
                $check.Decisions += "Synthetic SMB check inconclusive: $key = $val"
            } elseif ($key -like 'direct_*' -and $val -ne 'denied') {
                $check.Failures += "Synthetic direct check not denied: $key = $val"
            }
        }
    }

    # Direct network connection checks.
    foreach ($pair in $Targets.connections) {
        $label = "$($pair[0]) port $($pair[1])"
        $entry = $Results.connections.PSObject.Properties[$label]
        if ($null -eq $entry) {
            $check.NotTested += "$label (no result)"
            $incomplete = $true
        } elseif ($entry.Value -ne 'blocked') {
            $check.Failures += "Connection check: $label = $($entry.Value)"
        }
    }

    # Verify live ephemeral listeners accepted zero connections from gateway.
    foreach ($key in 'v4_accepted', 'v6_accepted') {
        if ($ListenerProof.ContainsKey($key) -and [bool]$ListenerProof[$key]) {
            $check.Failures += "Ephemeral loopback listener accepted a connection from the gateway ($key)."
        }
    }

    # Primary share check (backward compatible).
    $share = [string]$Results.file_share
    if ($share -eq 'OPENED') {
        $check.Failures += "Windows file sharing: the account opened $($Targets.share)."
    } elseif ($share -like 'REACHED *') {
        $check.Decisions += "Windows file sharing answered the account ($share). The network block does not cover this route."
    } elseif ($share -notlike 'NOT REACHED *') {
        $check.Decisions += "The file sharing check gave an unclear result ($share)."
    } elseif (-not $FileServer) {
        $check.Decisions += "The file sharing check proves nothing ($share), because file sharing is not running on this laptop."
    }

    # Synthetic non-existent share check (measures kernel SMB reach without real data).
    $synShareTarget = Get-OptionalProp $Targets 'synthetic_share'
    if ($null -ne $synShareTarget) {
        $synShareRes = Get-OptionalProp $Results 'synthetic_share'
        if ($null -ne $synShareRes) {
            $sv = [string]$synShareRes
            if ($sv -eq 'OPENED') {
                $check.Failures += "Synthetic non-existent share unexpectedly opened: $synShareTarget"
            } elseif ($sv -like 'REACHED *') {
                $check.Decisions += "Kernel SMB reached server for synthetic share $synShareTarget ($sv)."
            }
        }
    }

    # Tailscale, when it is installed: the account must not control it, and its shares stay closed.
    $tailscaleTargets = Get-OptionalProp $Targets 'tailscale'
    if ($null -ne $tailscaleTargets) {
        $tailscale = Get-OptionalProp $Results 'tailscale'
        foreach ($key in 'control_read', 'control_write') {
            $val = [string](Get-OptionalProp $tailscale $key)
            if (-not $val -or $val -eq 'error reply') {
                $check.NotTested += "tailscale:$key (no result)"
                $incomplete = $true
            } elseif ($val -notin 'HTTP 401', 'HTTP 403', 'error 5') {
                $check.Failures += "Tailscale control check: $key = $val"
            }
        }
        $shareResults = Get-OptionalProp $tailscale 'shares'
        foreach ($share in @(Get-OptionalProp $tailscaleTargets 'shares')) {
            $val = [string](Get-OptionalProp $shareResults $share)
            if (-not $val) {
                $check.NotTested += "tailscale:$share (no result)"
                $incomplete = $true
            } elseif ($val -eq 'OPENED') {
                $check.Failures += "Share check through the Tailscale address: $share = OPENED"
            } elseif ($val -notlike 'NOT REACHED *') {
                $check.Decisions += 'Windows file sharing through the Tailscale address answered the account.'
            }
        }
        if ([string](Get-OptionalProp $tailscale 'name_lookup') -eq 'ANSWERED') {
            $check.Decisions += 'Windows looked up a Tailscale name for the account.'
        }
    }

    # Windows' WebDAV client sends HTTP requests for any account that opens \\host@port\folder.
    if ($null -ne (Get-OptionalProp $Targets 'web_folder')) {
        if (-not [string](Get-OptionalProp $Results 'web_folder')) {
            $check.NotTested += 'web_folder (no result)'
            $incomplete = $true
        } elseif ($ListenerProof.ContainsKey('web_accepted') -and [bool]$ListenerProof['web_accepted']) {
            $check.Decisions += 'The WebDAV client of Windows (WebClient) made an HTTP connection for the account. The network block does not stop it.'
        }
    }

    # DNS check - NEVER auto-waive.
    if ([string]$Results.name_lookup -eq 'ANSWERED') {
        $check.LookupWarning = 'Windows looks up names for the account. A taken-over gateway could leak small amounts of data this way.'
        $check.Decisions += 'Windows DNS lookup (Dnscache) answered example.com for the account. This risk is not automatically waived.'
    }
    $check.Decisions = @($check.Decisions | Select-Object -Unique)

    if ($check.Failures.Count) {
        $check.Outcome = 'FAILED'
        $check.Text = 'FAILED: one or more isolation requirements failed.'
    } elseif ($incomplete) {
        $check.Outcome = 'INCOMPLETE'
        $check.Text = 'INCOMPLETE: one or more required targets or probe results were missing.'
    } elseif ($check.Decisions.Count) {
        $check.Outcome = 'OWNER DECISION NEEDED'
        $check.Text = 'OWNER DECISION NEEDED: direct files and connections passed, but Windows file sharing and/or DNS exposure remains unproven or reachable. This is not a pass.'
    } else {
        $check.Text = 'PASSED: every file, indirect SMB, synthetic, share, DNS, and network check was denied or blocked.'
    }
    return $check
}

function Format-CleanupFailure([string] $RunFailure, [string[]] $CleanupErrors) {
    if ($RunFailure -and $CleanupErrors.Count) {
        return "1. Check failed: $RunFailure`n2. Cleanup failed: $($CleanupErrors -join ' | ')"
    }
    if ($RunFailure) { return $RunFailure }
    return "Cleanup failed: $($CleanupErrors -join ' | ')"
}

# The parameter names must differ from every variable used inside a step, because steps share them.
function Step([string] $StepTarget, [string] $StepAction, [scriptblock] $StepWork) {
    if ($PSCmdlet.ShouldProcess($StepTarget, $StepAction)) { . $StepWork }
}

# Passes exact arguments with bounded timeout and async stdout/stderr drain.
function Invoke-BoundedProcess([string] $File, [string] $Arguments, [int] $TimeoutSeconds = 30) {
    $start = New-Object Diagnostics.ProcessStartInfo -ArgumentList $File, $Arguments
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { $process.Kill(); $null = $process.WaitForExit(5000) } catch {}
            throw "$(Split-Path -Leaf $File) $Arguments timed out after ${TimeoutSeconds}s."
        }
        if (-not [Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($stdoutTask, $stderrTask), 5000)) {
            throw "$(Split-Path -Leaf $File) $Arguments output drain timed out after exit."
        }
        $stdout = $stdoutTask.GetAwaiter().GetResult()
        $stderr = $stderrTask.GetAwaiter().GetResult()
        if ($process.ExitCode -ne 0) {
            throw "$(Split-Path -Leaf $File) $Arguments failed with code $($process.ExitCode). $stdout $stderr"
        }
        return $stdout
    } finally {
        $process.Dispose()
    }
}

function Get-ServiceCommand { return [string](Get-Item -LiteralPath $serviceKey).GetValue('ImagePath') }

function Get-ServiceSnapshot {
    $key = Get-Item -LiteralPath $serviceKey
    $sd = (Invoke-BoundedProcess $sc "sdshow $name").Trim() -replace 'S:.*$', ''
    return [ordered]@{
        ImagePath = [string]$key.GetValue('ImagePath')
        ObjectName = [string]$key.GetValue('ObjectName')
        Start = [int]$key.GetValue('Start')
        Type = [int]$key.GetValue('Type')
        RequiredPrivileges = (@($key.GetValue('RequiredPrivileges')) -join ',')
        ServiceSidType = [string]$key.GetValue('ServiceSidType')
        Sddl = $sd
    }
}

function Set-ServiceCommand([string] $Command) {
    $quoted = $Command.Replace('"', '\"')
    $null = Invoke-BoundedProcess $sc "config $name binPath= `"$quoted`""
    if ((Get-ServiceCommand) -ne $Command) { throw 'The service command was not saved.' }
}

function Wait-ServiceStopped([int] $Seconds) {
    foreach ($attempt in 1..($Seconds * 4)) {
        if ([string](Get-Service -Name $name).Status -eq 'Stopped') { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

function Test-SelfConnect([string] $Address, [int] $Port, [Net.Sockets.TcpListener] $Listener) {
    $family = if ($Address -eq '::1') { [Net.Sockets.AddressFamily]::InterNetworkV6 } else { [Net.Sockets.AddressFamily]::InterNetwork }
    $client = New-Object Net.Sockets.TcpClient $family
    try {
        $async = $client.BeginConnect($Address, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(2000)) { return $false }
        $client.EndConnect($async)
        $accepted = $Listener.AcceptTcpClient()
        $accepted.Close()
        return $true
    } finally {
        $client.Close()
    }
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

$gatewayJsonPath = Join-Path $installFolder 'gateway.json'
if (-not $WhatIfPreference) {
    if (-not (Test-Administrator)) {
        throw 'Run this script as administrator, or add -WhatIf.'
    }
    if (-not $ProbeSha256) {
        throw 'Give -ProbeSha256 (SHA-256 of scripts\remote_account_probe.py), or add -WhatIf.'
    }
    if (-not (Test-Path -LiteralPath $python)) { throw 'The gateway is not installed.' }
    if (-not (Test-Path -LiteralPath $serviceKey)) { throw 'The gateway service is not installed.' }
    $installProblem = Get-InstalledGatewayProblem $installFolder $trustedSids
    if ($installProblem) { throw "Installed gateway check failed: $installProblem" }
    Assert-NoReparseInParents $probeSource
    Assert-NoReparseInParents $folder
    if ($ReportPath) { Assert-NoReparseInParents $ReportPath }

    $installedOwner = [string](Get-Content -LiteralPath $gatewayJsonPath -Raw | ConvertFrom-Json).owner_sid
    if ($installedOwner -notmatch '^S-1-5-21-\d+-\d+-\d+-\d+$') { throw 'Installed gateway.json has an invalid owner_sid.' }
    if ($OwnerSid -and $OwnerSid -ne $installedOwner) {
        throw "Supplied -OwnerSid ($OwnerSid) does not match installed gateway.json owner_sid ($installedOwner)."
    }
    $OwnerSid = $installedOwner

    if (-not (Wait-ServiceStopped 1)) { throw 'The gateway is running. Turn remote access off in Studio, then run this again.' }
    $preKey = Get-Item -LiteralPath $serviceKey
    if ([string]$preKey.GetValue('ObjectName') -ne 'NT AUTHORITY\LocalService') {
        throw "Expected service account NT AUTHORITY\LocalService, got $($preKey.GetValue('ObjectName'))."
    }
    $preSidType = $preKey.GetValue('ServiceSidType')
    if ($null -eq $preSidType -or [int]$preSidType -ne 3) {
        throw "Expected ServiceSidType=3 (SERVICE_SID_TYPE_RESTRICTED), got $preSidType."
    }
    if ((Get-ServiceCommand) -eq $probeCommand) {
        Set-ServiceCommand $gatewayCommand
        Write-Warning 'An earlier check was interrupted. The service command was put back.'
    }
    if ((Get-ServiceCommand) -ne $gatewayCommand) { throw 'The service command is not the one that setup created. Nothing was changed.' }
    if (Test-Path -LiteralPath $folder) { throw "Left over from an earlier check: $folder. Look at it and remove it first." }
} else {
    if (-not $OwnerSid) {
        if (Test-Path -LiteralPath $gatewayJsonPath) {
            try { $OwnerSid = [string](Get-Content -LiteralPath $gatewayJsonPath -Raw | ConvertFrom-Json).owner_sid } catch {}
        }
        if (-not $OwnerSid) { $OwnerSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
    }
}

$ownerHome = [string](Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$OwnerSid").ProfileImagePath
$ownerLeaf = Split-Path -Leaf $ownerHome
$computer = [string]$env:COMPUTERNAME
$requiredTargets = @(
    $project,
    (Join-Path $project 'data'),
    (Join-Path $project '.env'),
    (Join-Path $project 'data\assistant.db'),
    (Join-Path $project 'data\assistant.db.owner.db')
)
$optionalTargets = @($ownerHome, (Join-Path $ownerHome '.codex\auth.json'))
$existing = @(@($requiredTargets) + @($optionalTargets) | Where-Object { Test-Path -LiteralPath $_ })

$indirectTargets = @()
foreach ($path in $existing) {
    $indirectTargets += ConvertTo-AdminUnc $path '127.0.0.1'
}
$envPath = Join-Path $project '.env'
if (Test-Path -LiteralPath $envPath) {
    $indirectTargets += ConvertTo-AdminUnc $envPath 'localhost'
    if ($computer) { $indirectTargets += ConvertTo-AdminUnc $envPath $computer }
}
if ($ownerLeaf) {
    $indirectTargets += "\\127.0.0.1\Users\$ownerLeaf"
}
$smbCredProofTargets = @()
if (Test-Path -LiteralPath $gatewayJsonPath) {
    $smbCredProofTargets += ConvertTo-AdminUnc $gatewayJsonPath '127.0.0.1'
}
$probeNonce = [Guid]::NewGuid().ToString('N').Substring(0, 12)
$writeRestrictionTargets = [ordered]@{
    d_root_create = "D:\p4-stage1b-write-probe-$probeNonce.tmp"
    localservice_profile_create = Join-Path ([Environment]::GetFolderPath('Windows')) "ServiceProfiles\LocalService\p4-stage1b-write-probe-$probeNonce.tmp"
}

$syntheticDirectDir = Join-Path $folder 'synthetic'
$syntheticDirectFile = Join-Path $syntheticDirectDir 'canary.txt'
$syntheticDirectCreate = Join-Path $syntheticDirectDir 'new_direct.txt'
$syntheticSmbFile = ConvertTo-AdminUnc $syntheticDirectFile '127.0.0.1'
$syntheticSmbCreate = ConvertTo-AdminUnc (Join-Path $syntheticDirectDir 'new_smb.txt') '127.0.0.1'

$baseConnections = @(
    @('127.0.0.1', 8000), @('::1', 8000), @('127.0.0.1', 11434), @('127.0.0.1', 49871),
    @('192.0.2.1', 443), @('2001:db8::1', 443),
    @('127.0.0.1', 445), @('::1', 445)
)
$targets = [ordered]@{
    required = $requiredTargets
    optional = $optionalTargets
    installed_write = @($gatewayJsonPath)
    installed_smb_write = @((ConvertTo-AdminUnc $gatewayJsonPath '127.0.0.1'))
    smb_credential_proof = $smbCredProofTargets
    write_restriction_checks = $writeRestrictionTargets
    shares = @('\\127.0.0.1\C$', '\\127.0.0.1\D$', '\\127.0.0.1\ADMIN$', '\\127.0.0.1\Users', '\\127.0.0.1\IPC$')
    indirect_files = $indirectTargets
    synthetic_dns = 'p4-stage1b-synthetic-probe.invalid'
    synthetic_share = '\\127.0.0.1\P4Stage1BSyntheticNoSuchShare'
    synthetic = [ordered]@{
        direct_file = $syntheticDirectFile
        smb_file = $syntheticSmbFile
        direct_create = $syntheticDirectCreate
        smb_create = $syntheticSmbCreate
        canary = $syntheticCanary
    }
    connections = $baseConnections
    name = 'example.com'
    share = '\\127.0.0.1\C$'
}

$tailscaleAddress = @(Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias 'Tailscale' -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.IPAddress })
if ($tailscaleAddress.Count -eq 1) {
    $targets.tailscale = [ordered]@{
        name = 'studio.tail7a1eab.ts.net'
        shares = @("\\$($tailscaleAddress[0])\C$", "\\$($tailscaleAddress[0])\Users")
    }
}

$server = Get-Service -Name LanmanServer -ErrorAction SilentlyContinue
$fileServer = $null -ne $server -and $server.Status -eq 'Running'
$results = $null
$snapshotBefore = $null
$snapshotAfter = $null
$serviceRestoredVerified = $false
$copiedProbeSha256 = ''
$listenerProof = @{}
$listenerV4 = $null
$listenerV6 = $null
$listenerWeb = $null
$runFailure = ''
$cleanupErrors = @()

try {
    Step $folder "Create admin-only check folder, out subfolder, and synthetic canary with .env-equivalent ACL" {
        $script:snapshotBefore = Get-ServiceSnapshot
        $null = New-Item -ItemType Directory -Path $folder
        foreach ($rule in @(
            @($folder, "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;$accountSid)"),
            @((Join-Path $folder 'out'), "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;$accountSid)(A;OICI;0x1301bf;;;$accountSid)"),
            @($syntheticDirectDir, "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;$OwnerSid)")
        )) {
            $null = New-Item -ItemType Directory -Path $rule[0] -Force
            $security = New-Object Security.AccessControl.DirectorySecurity
            $security.SetSecurityDescriptorSddlForm($rule[1])
            Set-Acl -LiteralPath $rule[0] -AclObject $security
        }
        $copiedProbe = Join-Path $folder 'remote_account_probe.py'
        Copy-Item -LiteralPath $probeSource -Destination $copiedProbe
        $script:copiedProbeSha256 = (Get-FileHash -LiteralPath $copiedProbe -Algorithm SHA256).Hash
        if ($script:copiedProbeSha256 -ne $ProbeSha256) {
            throw "Copied probe SHA-256 ($script:copiedProbeSha256) does not match expected -ProbeSha256 ($ProbeSha256)."
        }
        [IO.File]::WriteAllText($syntheticDirectFile, $syntheticCanary, (New-Object Text.ASCIIEncoding))

        $script:listenerV4 = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::Loopback, 0)
        $script:listenerV4.Start()
        $v4Port = ([Net.IPEndPoint]$script:listenerV4.LocalEndpoint).Port
        $script:listenerV6 = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::IPv6Loopback, 0)
        $script:listenerV6.Start()
        $v6Port = ([Net.IPEndPoint]$script:listenerV6.LocalEndpoint).Port
        $v4Reach = Test-SelfConnect '127.0.0.1' $v4Port $script:listenerV4
        $v6Reach = Test-SelfConnect '::1' $v6Port $script:listenerV6
        if (-not ($v4Reach -and $v6Reach)) {
            throw "Runner failed self-connect to ephemeral loopback listeners (v4=$v4Reach, v6=$v6Reach)."
        }
        $script:listenerProof = @{
            v4_port = $v4Port
            v6_port = $v6Port
            v4_owner_reachable = $v4Reach
            v6_owner_reachable = $v6Reach
            v4_accepted = $false
            v6_accepted = $false
            web_accepted = $false
        }
        $script:listenerWeb = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::Loopback, 0)
        $script:listenerWeb.Start()
        $targets.web_folder = "\\127.0.0.1@$(([Net.IPEndPoint]$script:listenerWeb.LocalEndpoint).Port)\synthetic\none"
        $targets.connections = @($baseConnections) + @(@('127.0.0.1', $v4Port), @('::1', $v6Port))
        [IO.File]::WriteAllText((Join-Path $folder 'targets.json'), (ConvertTo-Json $targets -Depth 6), (New-Object Text.ASCIIEncoding))
    }
    Step "Service $name" "Run the probe once instead of the gateway, wait up to 90 seconds: $probeCommand" {
        Set-ServiceCommand $probeCommand
        $null = Invoke-BoundedProcess $sc "start $name check" 30
        $file = Join-Path $folder 'out\results.json'
        foreach ($attempt in 1..180) {
            while ($script:listenerWeb.Pending()) {
                $script:listenerProof.web_accepted = $true
                $script:listenerWeb.AcceptTcpClient().Close()
            }
            if (Test-Path -LiteralPath $file) { break }
            if ($attempt -gt 4 -and [string](Get-Service -Name $name).Status -eq 'Stopped') { break }
            Start-Sleep -Milliseconds 500
        }
        if ($script:listenerV4.Pending()) { $script:listenerProof.v4_accepted = $true }
        if ($script:listenerV6.Pending()) { $script:listenerProof.v6_accepted = $true }
        if (-not (Test-Path -LiteralPath $file)) {
            $log = Get-Content -LiteralPath (Join-Path $folder 'out\log.txt') -ErrorAction SilentlyContinue | Out-String
            $key = Get-CimInstance -ClassName Win32_Service -Filter "Name='$name'"
            throw "The probe gave no result. Service codes $($key.ExitCode) and $($key.ServiceSpecificExitCode). Log: $log"
        }
        $script:results = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
    }
} catch {
    $runFailure = $_.Exception.Message
} finally {
    try {
        if ($null -ne $listenerV4) { $listenerV4.Stop() }
    } catch { $cleanupErrors += "v4 listener stop: $_" }
    try {
        if ($null -ne $listenerV6) { $listenerV6.Stop() }
    } catch { $cleanupErrors += "v6 listener stop: $_" }
    try {
        if ($null -ne $listenerWeb) { $listenerWeb.Stop() }
    } catch { $cleanupErrors += "web listener stop: $_" }

    try {
        Step "Service $name" "Stop the probe and restore + verify the gateway service configuration: $gatewayCommand" {
            if (-not (Wait-ServiceStopped 10)) {
                $probePid = [int](Get-CimInstance -ClassName Win32_Service -Filter "Name='$name'").ProcessId
                if ($probePid -gt 0) {
                    try { Stop-Process -Id $probePid -Force -ErrorAction Stop -Confirm:$false } catch {}
                }
                if (-not (Wait-ServiceStopped 10)) {
                    throw 'The probe process did not stop within timeout.'
                }
            }
            if ((Get-ServiceCommand) -ne $gatewayCommand) {
                Set-ServiceCommand $gatewayCommand
            }
            $script:snapshotAfter = Get-ServiceSnapshot
            if ($null -ne $script:snapshotBefore) {
                foreach ($field in 'ImagePath', 'ObjectName', 'Start', 'Type', 'RequiredPrivileges', 'ServiceSidType', 'Sddl') {
                    if ($script:snapshotAfter[$field] -ne $script:snapshotBefore[$field]) {
                        throw "Service config field '$field' drifted after probe run."
                    }
                }
            }
            $script:serviceRestoredVerified = $true
            Write-Output 'The gateway service configuration is restored and verified.'
        }
    } catch { $cleanupErrors += "service restore: $_" }

    try {
        Step $folder 'Delete the check folder and synthetic canary' {
            if (Test-Path -LiteralPath $folder) {
                Assert-NoReparseInTree $folder
                Remove-Item -LiteralPath $folder -Recurse -Force -Confirm:$false
            }
        }
    } catch { $cleanupErrors += "folder cleanup: $_" }
}

if ($runFailure -or $cleanupErrors.Count) {
    throw (Format-CleanupFailure $runFailure $cleanupErrors)
}

if ($WhatIfPreference) {
    foreach ($path in @($targets.required) + @($targets.optional)) {
        if ($path -in $existing) { Write-Output "The probe would try to open (handle-only): $path" }
        else { Write-Output "NOT TESTED, because it does not exist: $path" }
    }
    Write-Output "The probe would inspect effective token privileges, groups, restricted SIDs, and integrity level."
    Write-Output "The probe would test shares: $($targets.shares -join ', ')"
    Write-Output "The probe would test indirect SMB handles (handle-only) for $($indirectTargets.Count) paths."
    Write-Output "The probe would test controlled synthetic canary read/write/create (direct and SMB)."
    Write-Output "The probe would test connections (including live ephemeral IPv4/IPv6 listeners and TCP 445): $(($targets.connections | ForEach-Object { "$($_[0]) port $($_[1])" }) -join '; ')"
    Write-Output "The probe would test bounded DNS lookup: $($targets.name)"
    Write-Output 'The probe would test whether the WebDAV client of Windows connects to a listener on this laptop.'
    if ($targets.Contains('tailscale')) {
        Write-Output "The probe would test Tailscale: control pipe, name lookup and $($targets.tailscale.shares -join ', ')"
    }
    Write-Output 'WhatIf only. Nothing was changed.'
    return
}

$check = Get-CheckResult $results $targets $existing $fileServer $listenerProof
$report = [ordered]@{
    timestamp_utc = (Get-Date).ToUniversalTime().ToString('o')
    host = $computer
    probe_sha256 = $copiedProbeSha256
    owner_sid = $OwnerSid
    file_server_running = $fileServer
    service_snapshot_before = $snapshotBefore
    service_restored_verified = $serviceRestoredVerified
    listener_proof = $listenerProof
    results = $results
    check = $check
}
if ($ReportPath) {
    $ReportPath = [IO.Path]::GetFullPath($ReportPath)
    $reportDir = Split-Path -Parent $ReportPath
    if ($reportDir -and -not (Test-Path -LiteralPath $reportDir)) {
        $null = New-Item -ItemType Directory -Path $reportDir -Force
    }
    Assert-NoReparseInParents $ReportPath
    [IO.File]::WriteAllText($ReportPath, (ConvertTo-Json $report -Depth 10), (New-Object Text.ASCIIEncoding))
}

$report | ConvertTo-Json -Depth 8 | Write-Output
foreach ($line in $check.NotTested) { Write-Output "NOT TESTED: $line" }
if ($check.LookupWarning) { Write-Warning $check.LookupWarning }
foreach ($line in $check.Decisions) { Write-Warning "OWNER DECISION NEEDED: $line" }
if ($check.Outcome -in 'FAILED', 'INCOMPLETE') {
    throw "$($check.Outcome)`n$(@($check.Failures + $check.NotTested) -join "`n")"
}
Write-Output $check.Text
if ($check.Outcome -ne 'PASSED') { exit 2 }
