#Requires -Version 5.1
# DeepSeek uses the verified EnvFile and explicit per-turn cloud selection/consent.
# -Offline does not load cloud credentials; local/cloud authorization stays separate.
[CmdletBinding()]
param(
    [ValidateRange(2, 120)]
    [int] $StartupTimeoutSeconds = 30,
    [string] $EnvFile = '',
    [string] $WorkerPath = '',
    [switch] $DirectProduction,
    [switch] $Offline,
    [switch] $Hybrid,
    [string] $DatabaseUrl = 'sqlite:///./data/assistant.db',
    [string] $ProjectRoot = '',
    [ValidateSet('legacy', 'angular')]
    [string] $UiFrontend = 'angular',
    [switch] $LocalVoice,
    [Threading.EventWaitHandle] $StudioStop,
    [switch] $NoBrowser
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Net.Http

$launcherRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $launcherRoot '.venv\Scripts\python.exe'
$loopback = 'http://127.0.0.1:8000/'

class LiveLauncherError : System.Exception {
    LiveLauncherError([string] $message) : base($message) {}
}

function Resolve-ProjectRootPath {
    param([string] $Candidate)
    if ($Candidate -eq '') {
        return [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
    }
    if ($Candidate -cnotmatch '^[A-Za-z]:[\\/][^\\/]' -or
        $Candidate -match '(^|[\\/])\.{1,2}($|[\\/])' -or
        !(Test-Path -LiteralPath $Candidate -PathType Container)) {
        throw [LiveLauncherError]::new('Project root must be an existing absolute directory path.')
    }
    return $Candidate
}

function Test-CiBlocked {
    $ciVal = [Environment]::GetEnvironmentVariable('CI')
    $appEnv = [Environment]::GetEnvironmentVariable('APP_ENV')
    if ($null -ne $ciVal) {
        $norm = $ciVal.Trim().ToLowerInvariant()
        if ($norm -ne '' -and $norm -notin @('0', 'false', 'no')) {
            return $true
        }
    }
    if ($null -ne $appEnv -and $appEnv.Trim().ToLowerInvariant() -eq 'ci') {
        return $true
    }
    return $false
}

function New-OwnerToken {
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

function Assert-ValidOwnerToken {
    param([string] $Token)
    if (
        [string]::IsNullOrEmpty($Token) -or
        $Token.Length -lt 43 -or
        $Token.Length -gt 4096 -or
        ($Token.Length % 4) -eq 1 -or
        $Token -cnotmatch '^[A-Za-z0-9_-]{43,}$'
    ) {
        throw [LiveLauncherError]::new('Owner credential failed encoding validation.')
    }
    $padded = $Token.Replace('-', '+').Replace('_', '/')
    $remainder = $padded.Length % 4
    if ($remainder -gt 0) {
        $padded += ('=' * (4 - $remainder))
    }
    $decoded = $null
    try {
        $decoded = [Convert]::FromBase64String($padded)
        $canonical = [Convert]::ToBase64String($decoded).TrimEnd('=').Replace('+', '-').Replace('/', '_')
        if ($decoded.Length -lt 32 -or $canonical -cne $Token) {
            throw [LiveLauncherError]::new('Owner credential failed encoding validation.')
        }
    } catch [LiveLauncherError] {
        throw
    } catch {
        throw [LiveLauncherError]::new('Owner credential failed encoding validation.')
    } finally {
        if ($null -ne $decoded) {
            [Array]::Clear($decoded, 0, $decoded.Length)
        }
    }
}

function Format-WindowsArgument {
    param([string] $Value)
    if ($null -eq $Value) {
        throw [LiveLauncherError]::new('Invalid null child process argument.')
    }
    if ($Value.IndexOf([char]0) -ge 0) {
        throw [LiveLauncherError]::new('Invalid child process argument.')
    }
    if ($Value.Length -gt 0 -and $Value -cmatch '^[A-Za-z0-9_./:\\=-]+$') {
        return $Value
    }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    foreach ($ch in $Value.ToCharArray()) {
        if ($ch -eq '\') {
            $backslashes++
        } elseif ($ch -eq '"') {
            [void]$sb.Append('\', $backslashes * 2 + 1)
            [void]$sb.Append('"')
            $backslashes = 0
        } else {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes)
                $backslashes = 0
            }
            [void]$sb.Append($ch)
        }
    }
    if ($backslashes -gt 0) {
        [void]$sb.Append('\', $backslashes * 2)
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Test-TransientHttpError {
    param([System.Exception] $Exception)
    $queue = New-Object System.Collections.Generic.Queue[System.Exception]
    $queue.Enqueue($Exception)
    while ($queue.Count -gt 0) {
        $current = $queue.Dequeue()
        if ($null -eq $current) { continue }
        $fullName = $current.GetType().FullName
        if ($fullName -in @(
            'System.Net.Http.HttpRequestException',
            'System.Threading.Tasks.TaskCanceledException',
            'System.OperationCanceledException'
        )) {
            return $true
        }
        if ($null -ne $current.InnerException) {
            $queue.Enqueue($current.InnerException)
        }
        if ($current -is [System.AggregateException]) {
            foreach ($inner in $current.InnerExceptions) {
                $queue.Enqueue($inner)
            }
        }
    }
    return $false
}

function Stop-ProcessTreeOnly {
    param([System.Diagnostics.Process] $Target)
    if ($null -eq $Target) { return }
    try {
        if ($Target.HasExited) { return }
    } catch {
        return
    }
    $killTreeMethod = [System.Diagnostics.Process].GetMethod('Kill', [type[]]@([bool]))
    if ($null -ne $killTreeMethod) {
        try {
            $Target.Kill($true)
        } catch {
            # Process may have exited concurrently.
        }
    } else {
        $taskkill = Join-Path ([Environment]::GetFolderPath('System')) 'taskkill.exe'
        if (Test-Path -LiteralPath $taskkill -PathType Leaf) {
            $tkInfo = [System.Diagnostics.ProcessStartInfo]::new($taskkill)
            $tkInfo.Arguments = "/PID $($Target.Id) /T /F"
            $tkInfo.UseShellExecute = $false
            $tkInfo.CreateNoWindow = $true
            $tkInfo.RedirectStandardOutput = $true
            $tkInfo.RedirectStandardError = $true
            $tk = $null
            try {
                $tk = [System.Diagnostics.Process]::Start($tkInfo)
                if ($null -ne $tk) {
                    [void]$tk.StandardOutput.ReadToEndAsync()
                    [void]$tk.StandardError.ReadToEndAsync()
                    [void]$tk.WaitForExit(5000)
                }
            } catch {
                # Fall through to direct Kill fallback.
            } finally {
                if ($null -ne $tk) { $tk.Dispose() }
            }
        }
        try {
            if (!$Target.HasExited) { $Target.Kill() }
        } catch {
            # Process may have exited concurrently.
        }
    }
    try {
        [void]$Target.WaitForExit(2000)
    } catch {
        # Best-effort wait.
    }
}

function Stop-AssistantProcessTree {
    param(
        [System.Diagnostics.Process] $Process,
        [int] $ListenerPid = 0,
        [Nullable[DateTime]] $MinStartTime = $null
    )
    Stop-ProcessTreeOnly -Target $Process
    if ($ListenerPid -gt 0 -and ($null -eq $Process -or $ListenerPid -ne $Process.Id)) {
        $orphan = $null
        try {
            $orphan = [System.Diagnostics.Process]::GetProcessById($ListenerPid)
            if (!$orphan.HasExited) {
                $sameRun = $true
                if ($null -ne $MinStartTime) {
                    $sameRun = $orphan.StartTime -ge $MinStartTime.Value.AddSeconds(-2)
                }
                if ($sameRun) {
                    Stop-ProcessTreeOnly -Target $orphan
                }
            }
        } catch {
            # Listener already exited or PID no longer exists.
        } finally {
            if ($null -ne $orphan) { $orphan.Dispose() }
        }
    }
}

function Start-AssistantChild {
    param(
        [string] $Action,
        [string] $OwnerToken,
        [string] $ResolvedEnvFile,
        [string] $ResolvedDatabaseUrl
    )
    Assert-ValidOwnerToken -Token $OwnerToken
    $info = [System.Diagnostics.ProcessStartInfo]::new($python)
    $info.WorkingDirectory = Split-Path -Parent $PSScriptRoot
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.Environment.Clear()
    foreach ($name in 'SystemRoot', 'WINDIR', 'TEMP', 'TMP') {
        $setting = [Environment]::GetEnvironmentVariable($name)
        if ($setting) { $info.Environment[$name] = $setting }
    }
    $info.Environment['NO_PROXY'] = '*'
    $info.Environment['LOCAL_API_TOKEN'] = $OwnerToken
    $childArgs = New-Object 'System.Collections.Generic.List[string]'
    foreach ($argument in '-I', '-B', '-m', 'ai_assistant.api', $Action) {
        $childArgs.Add($argument)
    }
    if ($Action -eq 'serve') {
        $info.RedirectStandardInput = $true
        if ($LocalVoice) { $childArgs.Add('--local-voice') }
        if ($DirectProduction) {
            $childArgs.Add('--direct-production')
        } elseif ($WorkerPath) {
            $childArgs.Add('--direct-worker')
            $childArgs.Add($WorkerPath)
        }
        if ($Hybrid) { $childArgs.Add('--hybrid') }
        if (!$Offline) {
            $childArgs.Add('--env-file')
            $childArgs.Add($ResolvedEnvFile)
        }
        foreach ($extra in @(
            '--unified-chat',
            '--project-root', $launcherRoot,
            '--database-url', $ResolvedDatabaseUrl,
            '--ui-frontend', $UiFrontend,
            '--shutdown-on-stdin'
        )) {
            $childArgs.Add($extra)
        }
    }
    if ($null -ne $info.PSObject.Properties['ArgumentList']) {
        foreach ($argItem in $childArgs) {
            $info.ArgumentList.Add($argItem)
        }
    } else {
        $quoted = foreach ($argItem in $childArgs) {
            Format-WindowsArgument -Value $argItem
        }
        $info.Arguments = ($quoted -join ' ')
    }
    return [System.Diagnostics.Process]::Start($info)
}

function Get-CompletedTaskText {
    param($Task)
    if ($null -eq $Task) { return '' }
    try {
        if ($Task.Wait(1000) -and $Task.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) {
            return $Task.Result
        }
    } catch {
        # Return empty string if task faulted or was canceled.
    }
    return ''
}

function Wait-AssistantReady {
    param(
        [System.Diagnostics.Process] $Process,
        $ServerErrors,
        [ref] $ListenerPidRef
    )
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $readyLine = $Process.StandardOutput.ReadLineAsync()
    if (!$readyLine.Wait([TimeSpan]::FromSeconds($StartupTimeoutSeconds))) {
        throw [LiveLauncherError]::new('Timed out waiting for the Unified assistant listener to start.')
    }
    if ($readyLine.Result -cnotmatch '^server_ready ([1-9][0-9]{0,9})$') {
        [void]$Process.WaitForExit(1000)
        $errText = Get-CompletedTaskText -Task $ServerErrors
        if ($errText -cmatch '(?m)^(PORT_IN_USE|LISTENER_UNAVAILABLE)\r?$') {
            throw [LiveLauncherError]::new(
                'Port 8000 is occupied or unavailable. Check the existing listener and retry.'
            )
        }
        if ($errText -cmatch '(?m)^STORAGE_SECURITY_FAILED\r?$') {
            $detail = ''
            if ($errText -cmatch '(?m)^STORAGE_DETAIL:\s*(.{1,240}?)\r?$') { $detail = " Detail: $($Matches[1])" }
            throw [LiveLauncherError]::new(
                "Durable ledger NTFS or storage boundary checks failed. Verify data directory ACLs.$detail"
            )
        }
        if ($errText -cmatch '(?m)^INVALID_SERVER_CONFIGURATION\r?$') {
            $detail = ''
            if ($errText -cmatch '(?m)^CONFIG_DETAIL:\s*(.{1,240}?)\r?$') { $detail = " Detail: $($Matches[1])" }
            throw [LiveLauncherError]::new(
                "Unified configuration failed validation. Check the worker and storage settings. For cloud, verify .env permissions and provider credentials or start with -Offline.$detail"
            )
        }
        throw [LiveLauncherError]::new('The Unified assistant exited or failed before it was ready.')
    }
    $listenerPid = [int]$Matches[1]
    $ListenerPidRef.Value = $listenerPid

    $handler = [System.Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $handler.AllowAutoRedirect = $false
    $http = [System.Net.Http.HttpClient]::new($handler)
    $http.Timeout = [TimeSpan]::FromSeconds(1)
    try {
        while ($timer.Elapsed.TotalSeconds -lt $StartupTimeoutSeconds) {
            if ($Process.HasExited) {
                throw [LiveLauncherError]::new('The Unified assistant exited before its health check passed.')
            }
            $request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Get, $loopback + 'health')
            $request.Headers.Host = '127.0.0.1:8000'
            try {
                $reply = $http.SendAsync($request).GetAwaiter().GetResult()
                try {
                    $body = $reply.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                    if ([int]$reply.StatusCode -eq 200 -and $body -ceq '{"status":"ok"}') {
                        if ($Process.HasExited) { break }
                        return $listenerPid
                    }
                } finally {
                    $reply.Dispose()
                }
            } catch {
                if (!(Test-TransientHttpError -Exception $_.Exception)) {
                    throw
                }
            } finally {
                $request.Dispose()
            }
            Start-Sleep -Milliseconds 100
        }
    } finally {
        $http.Dispose()
    }
    throw [LiveLauncherError]::new('The Unified assistant health check did not complete before the deadline.')
}

function Get-AssistantPairingCode {
    param([System.Diagnostics.Process] $Server, [string] $OwnerToken)
    if ($Server.HasExited) { throw [LiveLauncherError]::new('The Unified assistant has exited.') }
    $pair = Start-AssistantChild -Action 'pair' -OwnerToken $OwnerToken -ResolvedEnvFile '' -ResolvedDatabaseUrl ''
    try {
        $output = $pair.StandardOutput.ReadToEndAsync()
        $errors = $pair.StandardError.ReadToEndAsync()
        if (!$pair.WaitForExit(12 * 1000)) {
            Stop-AssistantProcessTree -Process $pair
            throw [LiveLauncherError]::new('Timed out requesting a pairing code.')
        }
        if ($Server.HasExited) { throw [LiveLauncherError]::new('The Unified assistant has exited.') }
        $code = (Get-CompletedTaskText -Task $output).Trim()
        if ($pair.ExitCode -ne 0 -or $code -cnotmatch '^[A-Za-z0-9_-]{22}$') {
            $diagnostic = (Get-CompletedTaskText -Task $errors).Trim()
            if ($diagnostic -cmatch '^Pairing request rejected \(HTTP [1-5][0-9]{2}(?: [A-Z_]{1,32})?(?:, request ID [0-9a-f-]{36})?\)\.$') {
                throw [LiveLauncherError]::new($diagnostic)
            }
            throw [LiveLauncherError]::new('The Unified assistant could not issue a pairing code.')
        }
        return $code
    } finally {
        $pair.Dispose()
    }
}

$server = $null
$serverReady = $false
$listenerPid = 0
$serverStartTime = [DateTime]::Now
$launcherExit = 0
$ownerToken = $null
try {
    if (Test-CiBlocked) {
        throw [LiveLauncherError]::new('Live browser chat is disabled in CI environments.')
    }
    if ($Hybrid -and $Offline) {
        throw [LiveLauncherError]::new('-Hybrid cannot be combined with -Offline.')
    }
    $launcherRoot = Resolve-ProjectRootPath -Candidate $ProjectRoot
    if ($DirectProduction -and $WorkerPath) {
        throw [LiveLauncherError]::new('-DirectProduction cannot be combined with -WorkerPath.')
    }
    if (!$DirectProduction -and !$WorkerPath) {
        $candidate = Join-Path $launcherRoot 'vendor\direct-worker\DirectWorker.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $WorkerPath = $candidate }
    }
    if ($WorkerPath -and (![IO.Path]::IsPathRooted($WorkerPath) -or
        !(Test-Path -LiteralPath $WorkerPath -PathType Leaf))) {
        throw [LiveLauncherError]::new('Direct worker requires an existing absolute file path.')
    }
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        throw [LiveLauncherError]::new('The existing project Python executable is unavailable. Run .\scripts\Setup-AIAssistant.ps1 -Mode Plan to inspect prerequisites.')
    }
    $resolvedEnvFile = if ([string]::IsNullOrWhiteSpace($EnvFile)) {
        Join-Path $launcherRoot '.env'
    } else {
        $EnvFile
    }
    if ($Offline -and ($EnvFile -or (!$WorkerPath -and !$DirectProduction))) {
        throw [LiveLauncherError]::new('Offline Unified requires a direct worker or -DirectProduction and excludes -EnvFile.')
    }
    if (!$Offline -and (![System.IO.Path]::IsPathRooted($resolvedEnvFile) -or !(Test-Path -LiteralPath $resolvedEnvFile -PathType Leaf))) {
        throw [LiveLauncherError]::new('Trusted .env missing or invalid. Use -Offline for local models only.')
    }
    if ($DatabaseUrl -cin @(':memory:', 'sqlite:///:memory:')) {
        throw [LiveLauncherError]::new('Live browser chat requires a durable SQLite database file.')
    }
    $ownerToken = New-OwnerToken
    Assert-ValidOwnerToken -Token $ownerToken
    $serverStartTime = [DateTime]::Now
    $server = Start-AssistantChild `
        -Action 'serve' `
        -OwnerToken $ownerToken `
        -ResolvedEnvFile $resolvedEnvFile `
        -ResolvedDatabaseUrl $DatabaseUrl
    $serverErrors = $server.StandardError.ReadToEndAsync()
    $listenerPidRef = [ref]$listenerPid
    $listenerPid = Wait-AssistantReady -Process $server -ServerErrors $serverErrors -ListenerPidRef $listenerPidRef
    $serverReady = $true
    [Console]::WriteLine("Unified assistant ready at $loopback (server PID $listenerPid).")
    if ($Offline) {
        [Console]::WriteLine('Mode: Offline direct evaluation. Cloud configuration excluded.')
    } else {
        [Console]::WriteLine('Mode: Unified. Cloud requires ENABLE_LIVE_CHAT=true, valid configuration, consent and budget.')
    }
    if (!$StudioStop) {
        $code = Get-AssistantPairingCode -Server $server -OwnerToken $ownerToken
    }
    $pairingIssuedAt = [DateTimeOffset]::UtcNow
    if (!$NoBrowser) {
        try { Start-Process $loopback }
        catch { [Console]::WriteLine("Open $loopback in your browser.") }
    }
    if (!$StudioStop) { [Console]::WriteLine("One-use pairing code (60 seconds): $code") }
    $code = $null
    [Console]::WriteLine('Type pair for a fresh code or stop for clean shutdown.')
    while (!$server.HasExited) {
        if ($StudioStop) {
            $command = & (Join-Path $PSScriptRoot 'Read-StudioCommand.ps1') -Signal $StudioStop -Server $server
        } elseif ([Console]::IsInputRedirected) {
            $command = [Console]::ReadLine()
            if ($null -eq $command) { break }
        } else {
            $command = Read-Host 'UnifiedAssistant'
        }
        if ($null -eq $command) { break }
        $normalized = $command.Trim().ToLowerInvariant()
        if ($normalized -eq 'stop') { break }
        if ($normalized -eq 'pair') {
            if (([DateTimeOffset]::UtcNow - $pairingIssuedAt).TotalSeconds -ge 60) {
                [Console]::WriteLine('Previous pairing code expired. Issuing a fresh code.')
            }
            try {
                $code = Get-AssistantPairingCode -Server $server -OwnerToken $ownerToken
                $pairingIssuedAt = [DateTimeOffset]::UtcNow
                [Console]::WriteLine("One-use pairing code (60 seconds): $code")
                $code = $null
            } catch [LiveLauncherError] {
                [Console]::Error.WriteLine($_.Exception.Message)
            }
        }
    }
    if ($server.HasExited) {
        throw [LiveLauncherError]::new('The Unified assistant exited. Run the launcher again to restart.')
    }
} catch [LiveLauncherError] {
    [Console]::Error.WriteLine($_.Exception.Message)
    $launcherExit = 1
} catch {
    [Console]::Error.WriteLine('The Unified assistant launcher could not complete the operation.')
    $launcherExit = 1
} finally {
    $ownerToken = $null
    if ($null -ne $server) {
        try {
            if (!$server.HasExited) {
                try {
                    $server.StandardInput.Close()
                } catch {
                    # Ignore already-closed stdin pipe.
                }
                $waitMs = if ($serverReady) { 9000 } else { 1500 }
                if (!$server.WaitForExit($waitMs)) {
                    Stop-AssistantProcessTree -Process $server -ListenerPid $listenerPid -MinStartTime $serverStartTime
                    [Console]::Error.WriteLine('Graceful shutdown timed out. The launcher stopped its child.')
                    $launcherExit = 1
                } elseif ($server.ExitCode -ne 0) {
                    $launcherExit = 1
                }
            }
            if ($listenerPid -gt 0 -and $listenerPid -ne $server.Id) {
                $orphan = $null
                try {
                    $orphan = [System.Diagnostics.Process]::GetProcessById($listenerPid)
                    if (!$orphan.HasExited -and $orphan.StartTime -ge $serverStartTime.AddSeconds(-2)) {
                        if (!$orphan.WaitForExit(2000)) {
                            Stop-AssistantProcessTree -Process $orphan -ListenerPid $listenerPid -MinStartTime $serverStartTime
                            [Console]::Error.WriteLine('Orphan listener process detected during shutdown and terminated.')
                            $launcherExit = 1
                        }
                    }
                } catch {
                    # Listener already exited.
                } finally {
                    if ($null -ne $orphan) { $orphan.Dispose() }
                }
            }
            if ($launcherExit -eq 0 -and $serverReady) {
                [Console]::WriteLine('Unified assistant stopped.')
            }
        } catch {
            [Console]::Error.WriteLine('The launcher could not confirm that its server stopped.')
            $launcherExit = 1
        } finally {
            $server.Dispose()
        }
    }
}
exit $launcherExit
