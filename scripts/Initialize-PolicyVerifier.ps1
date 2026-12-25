#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Executable,
    [Parameter(Mandatory)] [ValidatePattern('^[a-fA-F0-9]{64}$')] [string] $ExecutableSha256,
    [Parameter(Mandatory)] [string] $OwnerCertificate,
    [Parameter(Mandatory)] [ValidatePattern('^[a-fA-F0-9]{64}$')] [string] $OwnerCertificateSha256
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Use a separately authorized administrator console on the personal acceptance host.'
}

$programData = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
$parent = Join-Path $programData 'AI-Assistant'
$policy = Join-Path $parent 'Policy'
if ((Get-Item -LiteralPath $programData).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The known ProgramData directory cannot be enrolled through a reparse point.'
}
if (Test-Path -LiteralPath $parent) {
    throw 'The enrollment directory already exists. Preserve it and use the reviewed upgrade procedure.'
}

$build = Get-Item -LiteralPath $Executable
$owner = Get-Item -LiteralPath $OwnerCertificate
if ($build.PSIsContainer -or $owner.PSIsContainer -or
    ($build.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    ($owner.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    $build.Name -cne 'PolicyVerifier.exe' -or $owner.Extension -ine '.cer' -or
    (Get-FileHash -LiteralPath $build.FullName -Algorithm SHA256).Hash -ine $ExecutableSha256 -or
    (Get-FileHash -LiteralPath $owner.FullName -Algorithm SHA256).Hash -ine $OwnerCertificateSha256) {
    throw 'The reviewed build or public certificate hash did not match.'
}
$cert = [Security.Cryptography.X509Certificates.X509Certificate2]::new($owner.FullName)
try {
    if ($cert.HasPrivateKey) { throw 'Supply only the public owner certificate.' }
} finally {
    $cert.Dispose()
}

$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
$inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
$admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$acl.SetOwner($admins)
foreach ($sid in @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-32-545')) {
    $rights = if ($sid -eq 'S-1-5-32-545') { 'ReadAndExecute' } else { 'FullControl' }
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        [Security.Principal.SecurityIdentifier]::new($sid),
        [Security.AccessControl.FileSystemRights]$rights,
        $inherit,
        [Security.AccessControl.PropagationFlags]::None,
        [Security.AccessControl.AccessControlType]::Allow
    )
    $acl.AddAccessRule($rule)
}

function Assert-ProtectedDirectory {
    param([string] $Path)
    $item = Get-Item -LiteralPath $Path
    $current = Get-Acl -LiteralPath $Path
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $current.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne 'S-1-5-32-544') {
        throw 'The new enrollment directory has an untrusted owner or path.'
    }
    $readOnly = [int][Security.AccessControl.FileSystemRights]'ReadAndExecute, Synchronize'
    foreach ($rule in $current.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq [Security.AccessControl.AccessControlType]::Allow -and
            $rule.IdentityReference.Value -cnotin @('S-1-5-18', 'S-1-5-32-544') -and
            ([int]$rule.FileSystemRights -band (-bnot $readOnly))) {
            throw 'The new enrollment directory grants non-administrator write access.'
        }
    }
}

# Windows PowerShell 5.1 exposes the .NET Framework create-with-security-descriptor overload.
[void][IO.Directory]::CreateDirectory($parent, $acl)
Assert-ProtectedDirectory -Path $parent
[void][IO.Directory]::CreateDirectory($policy, $acl)
Assert-ProtectedDirectory -Path $policy
[void][IO.Directory]::CreateDirectory((Join-Path $policy 'evidence'), $acl)
Assert-ProtectedDirectory -Path (Join-Path $policy 'evidence')
$target = Join-Path $policy 'PolicyVerifier.exe'
$certificateTarget = Join-Path $policy 'owner.cer'
[IO.File]::Copy($build.FullName, $target, $false)
[IO.File]::Copy($owner.FullName, $certificateTarget, $false)
foreach ($file in @($target, $certificateTarget)) {
    $fileAcl = Get-Acl -LiteralPath $file
    $fileAcl.SetOwner($admins)
    Set-Acl -LiteralPath $file -AclObject $fileAcl
}
if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ine $ExecutableSha256 -or
    (Get-FileHash -LiteralPath $certificateTarget -Algorithm SHA256).Hash -ine $OwnerCertificateSha256) {
    throw 'The installed hash did not match. Leave runtime disabled and quarantine the package.'
}
Get-Acl -LiteralPath $parent, $policy, $target, $certificateTarget |
    Select-Object Path, Owner, AccessToString
