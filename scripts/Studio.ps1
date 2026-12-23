#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('lp','clp','hp','mp','ap-help','ap-stop','ap-status','ap-setup','ap-doctor')]
    [string]$Command = 'ap-help',
    [string]$DatabaseUrl = '',
    [switch]$NoBrowser,
    [switch]$Models,
    [switch]$PlanOnly
)
$ErrorActionPreference = 'Stop'
$mode = $Command.ToLowerInvariant()
$routes = @{
    lp  = 'Start-DirectAssistant.ps1'
    clp = 'Start-LiveAssistant.ps1'
    hp  = 'Start-UnifiedAssistant.ps1'
    mp  = 'Start-LocalAssistant.ps1'
}
if ($mode -eq 'ap-help') {
    'lp local Direct (commissioned only) | clp cloud | hp explicit hybrid profile | mp offline mock'
    'ap-status application and model mode | ap-stop graceful stop | ap-setup read-only plan | ap-doctor diagnostics | ap-help'
    'Use pair or stop at the launcher prompt. No automatic model fallback.'
    return
}
if ($mode -eq 'ap-setup') {
    & (Join-Path $PSScriptRoot 'Setup-AIAssistant.ps1') -Mode Plan
    return
}
if ($mode -eq 'ap-doctor') {
    $root = Split-Path -Parent $PSScriptRoot
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $py -PathType Leaf)) {
        throw 'The existing project Python executable is unavailable. Run .\scripts\Setup-AIAssistant.ps1 -Mode Plan.'
    }
    $docArgs = @('-I', '-B', '-m', 'ai_assistant.runtime.doctor', '--project-root', $root)
    if ($DatabaseUrl) { $docArgs += @('--database-url', $DatabaseUrl) }
    & $py @docArgs
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    return
}
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = "Local\AI-Assistant-Studio-$sid"
if ($mode -in 'ap-stop','ap-status') {
    foreach ($key in $routes.Keys) {
        try { $signal = [Threading.EventWaitHandle]::OpenExisting("$name-$key") }
        catch [Threading.WaitHandleCannotBeOpenedException] { continue }
        try {
            if ($mode -eq 'ap-stop') {
                [void]$signal.Set()
                'Graceful stop requested. Check ap-status after shutdown.'
            } else {
                $modelLabels = @{lp='Direct (gated)';clp='Cloud (consent required)';hp='Hybrid (explicit selection)';mp='Mock only'}
                $state = 'starting or unavailable'
                try {
                    $request = [Net.HttpWebRequest]::Create('http://127.0.0.1:8000/health')
                    $request.Proxy = $null
                    $request.AllowAutoRedirect = $false
                    $request.Timeout = 1500
                    $reply = $request.GetResponse()
                    try { if ($reply.StatusCode -eq 200) { $state = 'online' } }
                    finally { $reply.Dispose() }
                } catch { $state = 'unavailable' }
                "Studio $key $state. Models: $($modelLabels[$key]). Use ap-status -Models for authenticated availability."
                if ($Models -and !$NoBrowser -and $state -eq 'online') {
                    Start-Process 'http://127.0.0.1:8000/settings#models'
                }
            }
        } finally { $signal.Dispose() }
        return
    }
    'No managed Studio instance. Standalone launchers accept stop in their own terminal.'
    return
}
$options = @{NoBrowser=$NoBrowser; UiFrontend='angular'}
if ($mode -eq 'mp') { $options.DatabaseUrl = 'sqlite:///./data/studio-mock.db' }
if ($DatabaseUrl) { $options.DatabaseUrl = $DatabaseUrl }
if ($mode -eq 'lp') { $options.Production = $true }
if ($mode -eq 'hp') { $options.Hybrid = $true }
$scriptPath = Join-Path $PSScriptRoot $routes[$mode]
if ($PlanOnly) {
    [pscustomobject]@{Launcher=$scriptPath; Options=$options}
    return
}
$created = $false
$guard = [Threading.EventWaitHandle]::new($false,'ManualReset',$name,[ref]$created)
try {
    if (!$created) { throw 'Studio is already starting or running. Use ap-status.' }
    $signal = [Threading.EventWaitHandle]::new($false,'ManualReset',"$name-$mode",[ref]$created)
    try {
        if (!$created) { throw 'Studio signal already exists.' }
        & $scriptPath @options -StudioStop $signal
        if ($LASTEXITCODE) { throw "Studio launcher exited with code $LASTEXITCODE." }
    } finally { $signal.Dispose() }
} finally { $guard.Dispose() }
