#Requires -Version 7.2
[CmdletBinding()]
param(
    [ValidateRange(2, 120)]
    [int] $StartupTimeoutSeconds = 30,
    [switch] $NoBrowser
)

$ErrorActionPreference = 'Stop'
$launcherRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $launcherRoot '.venv\Scripts\python.exe'
$loopback = 'http://127.0.0.1:8000/'

class LocalLauncherError : System.Exception {
    LocalLauncherError([string] $message) : base($message) {}
}

function Start-AssistantChild {
    param([string] $Action, [string] $OwnerToken)
    $info = [System.Diagnostics.ProcessStartInfo]::new($python)
    $info.WorkingDirectory = $launcherRoot
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.Environment.Clear()
    foreach ($name in 'SystemRoot', 'WINDIR', 'TEMP', 'TMP') {
        $setting = [Environment]::GetEnvironmentVariable($name)
        if ($setting) { $info.Environment[$name] = $setting }
    }
    $info.Environment['LOCAL_API_TOKEN'] = $OwnerToken
    foreach ($argument in '-I', '-B', '-m', 'ai_assistant.api', $Action) {
        $info.ArgumentList.Add($argument)
    }
    if ($Action -eq 'serve') {
        $info.RedirectStandardInput = $true
        $info.Environment['APP_ENV'] = 'test'
        $info.Environment['DATABASE_URL'] = ':memory:'
        $info.Environment['DEFAULT_MODEL_PROVIDER'] = 'mock'
        $info.ArgumentList.Add('--shutdown-on-stdin')
    }
    [System.Diagnostics.Process]::Start($info)
}

function Wait-AssistantReady {
    param([System.Diagnostics.Process] $Process, $ServerErrors)
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $readyLine = $Process.StandardOutput.ReadLineAsync()
    if (!$readyLine.Wait([TimeSpan]::FromSeconds($StartupTimeoutSeconds))) {
        throw [LocalLauncherError]::new('Timed out waiting for the assistant listener to start.')
    }
    if ($readyLine.Result -cnotmatch '^server_ready ([1-9][0-9]{0,9})$') {
        if ($Process.WaitForExit(1000) -and
            $ServerErrors.Result -cmatch '(?m)^(PORT_IN_USE|LISTENER_UNAVAILABLE)\r?$') {
            throw [LocalLauncherError]::new(
                'Port 8000 is occupied or unavailable. Check the existing listener and retry.'
            )
        }
        throw [LocalLauncherError]::new('The assistant exited or failed before it was ready.')
    }
    $listenerPid = $Matches[1]
    $handler = [System.Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $handler.AllowAutoRedirect = $false
    $http = [System.Net.Http.HttpClient]::new($handler)
    $http.Timeout = [TimeSpan]::FromSeconds(1)
    try {
        while ($timer.Elapsed.TotalSeconds -lt $StartupTimeoutSeconds) {
            if ($Process.HasExited) {
                throw [LocalLauncherError]::new('The assistant exited before its health check passed.')
            }
            try {
                $request = [System.Net.Http.HttpRequestMessage]::new('GET', $loopback + 'health')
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
                } finally {
                    $request.Dispose()
                }
            } catch [System.Net.Http.HttpRequestException], [System.OperationCanceledException] {
                # The child still has the remainder of the readiness deadline.
            }
            Start-Sleep -Milliseconds 100
        }
    } finally {
        $http.Dispose()
    }
    throw [LocalLauncherError]::new('The assistant health check did not complete before the deadline.')
}

function Get-AssistantPairingCode {
    param([System.Diagnostics.Process] $Server, [string] $OwnerToken)
    if ($Server.HasExited) { throw [LocalLauncherError]::new('The assistant has exited.') }
    $pair = Start-AssistantChild -Action 'pair' -OwnerToken $OwnerToken
    try {
        $output = $pair.StandardOutput.ReadToEndAsync()
        $errors = $pair.StandardError.ReadToEndAsync()
        if (!$pair.WaitForExit(12 * 1000)) {
            $pair.Kill($true)
            $pair.WaitForExit(1000) | Out-Null
            throw [LocalLauncherError]::new('Timed out requesting a pairing code.')
        }
        if ($Server.HasExited) { throw [LocalLauncherError]::new('The assistant has exited.') }
        $code = $output.Result.Trim()
        if ($pair.ExitCode -ne 0 -or $code -cnotmatch '^[A-Za-z0-9_-]{22}$') {
            $diagnostic = $errors.Result.Trim()
            if ($diagnostic -cmatch '^Pairing request rejected \(HTTP [1-5][0-9]{2}(?: [A-Z_]{1,32})?(?:, request ID [0-9a-f-]{36})?\)\.$') {
                throw [LocalLauncherError]::new($diagnostic)
            }
            throw [LocalLauncherError]::new('The assistant could not issue a pairing code.')
        }
        return $code
    } finally {
        $pair.Dispose()
    }
}

$server = $null
$launcherExit = 0
try {
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        throw [LocalLauncherError]::new('The existing project Python executable is unavailable.')
    }
    $ownerToken = [Convert]::ToBase64String(
        [System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
    ).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    $server = Start-AssistantChild -Action 'serve' -OwnerToken $ownerToken
    $serverErrors = $server.StandardError.ReadToEndAsync()
    $listenerPid = Wait-AssistantReady -Process $server -ServerErrors $serverErrors
    Write-Host "Assistant ready at $loopback (server PID $listenerPid)."
    $code = Get-AssistantPairingCode -Server $server -OwnerToken $ownerToken
    if (!$NoBrowser) {
        try { Start-Process $loopback }
        catch { Write-Host "Open $loopback in your browser." }
    }
    [Console]::WriteLine("One-use pairing code (60 seconds): $code")
    $code = $null
    Write-Host 'Type pair for a fresh code or stop for clean shutdown.'
    while (!$server.HasExited) {
        $command = Read-Host 'Assistant'
        if ($null -eq $command -or $command -eq 'stop') { break }
        if ($command -eq 'pair') {
            try {
                $code = Get-AssistantPairingCode -Server $server -OwnerToken $ownerToken
                [Console]::WriteLine("One-use pairing code (60 seconds): $code")
                $code = $null
            } catch [LocalLauncherError] {
                [Console]::Error.WriteLine($_.Exception.Message)
            }
        }
    }
    if ($server.HasExited) {
        throw [LocalLauncherError]::new('The assistant exited. Run the launcher again to restart.')
    }
} catch [LocalLauncherError] {
    [Console]::Error.WriteLine($_.Exception.Message)
    $launcherExit = 1
} catch {
    [Console]::Error.WriteLine('The assistant launcher could not complete the operation.')
    $launcherExit = 1
} finally {
    $ownerToken = $null
    if ($null -ne $server) {
        try {
            if (!$server.HasExited) {
                $server.StandardInput.Close()
                if (!$server.WaitForExit(9000)) {
                    $server.Kill($true)
                    $server.WaitForExit(2000) | Out-Null
                    [Console]::Error.WriteLine('Graceful shutdown timed out. The launcher stopped its child.')
                    $launcherExit = 1
                } elseif ($server.ExitCode -ne 0) {
                    $launcherExit = 1
                } else {
                    Write-Host 'Assistant stopped.'
                }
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
