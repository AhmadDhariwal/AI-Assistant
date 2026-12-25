#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Enforcer,
    [Parameter(Mandatory)] [ValidatePattern('^[a-fA-F0-9]{64}$')] [string] $EnforcerSha256,
    [ValidatePattern('^$|^S-1-5-21-[0-9-]+$')] [string] $OwnerSid = ''
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Use a separately authorized administrator console to remove WFP isolation policy.'
}

$item = Get-Item -LiteralPath $Enforcer
if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    $item.Name -cne 'PolicyEnforcer.exe' -or
    (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -ine $EnforcerSha256) {
    throw 'The reviewed PolicyEnforcer.exe hash did not match.'
}

if ($OwnerSid) {
    & $item.FullName --remove-policy-v1 --owner-sid $OwnerSid
} else {
    & $item.FullName --remove-policy-v1
}
if ($LASTEXITCODE -ne 0) {
    throw "PolicyEnforcer.exe failed with exit code $LASTEXITCODE."
}
