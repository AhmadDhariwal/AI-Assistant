# Session only. No profile edits.
$commands = @('lp','clp','hp','mp','ap-status','ap-stop','ap-setup','ap-doctor','ap-help')
$commands += @('ap-lp','ap-clp','ap-hp','ap-mp')
$available = @()
foreach ($name in $commands) {
    if (Get-Command -Name $name -ErrorAction SilentlyContinue) {
        Write-Warning "Preserving existing command $name. Use Studio.ps1 $name instead."
    } else { $available += $name }
}
function lp { & "$PSScriptRoot\Studio.ps1" lp @args }
function clp { & "$PSScriptRoot\Studio.ps1" clp @args }
function hp { & "$PSScriptRoot\Studio.ps1" hp @args }
function mp { & "$PSScriptRoot\Studio.ps1" mp @args }
function ap-lp { & "$PSScriptRoot\Studio.ps1" lp @args }
function ap-clp { & "$PSScriptRoot\Studio.ps1" clp @args }
function ap-hp { & "$PSScriptRoot\Studio.ps1" hp @args }
function ap-mp { & "$PSScriptRoot\Studio.ps1" mp @args }
function ap-status { & "$PSScriptRoot\Studio.ps1" ap-status @args }
function ap-stop { & "$PSScriptRoot\Studio.ps1" ap-stop }
function ap-setup { & "$PSScriptRoot\Studio.ps1" ap-setup }
function ap-doctor { & "$PSScriptRoot\Studio.ps1" ap-doctor @args }
function ap-help { & "$PSScriptRoot\Studio.ps1" ap-help }
Export-ModuleMember -Function $available
