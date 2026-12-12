# Windows PowerShell 5.1. Called by release.py from a clean snapshot.
param(
    [Parameter(Mandatory)][ValidateSet('Initialize', 'Sign', 'Smoke')][string]$Action,
    [Parameter(Mandatory)][string]$PublicKey,
    [string]$Directory, [string]$Version, [string]$SmokeRoot
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
Add-Type -AssemblyName System.IO.Compression
$utf8 = New-Object Text.UTF8Encoding($false, $true)
function Write-NewFile([string]$Path, [byte[]]$Bytes) {
    $file = [IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
    try { $file.Write($Bytes, 0, $Bytes.Length) } finally { $file.Dispose() }
}

if ($Action -ne 'Initialize') {
    $package = Join-Path $Directory "CodexRoster-$Version.zip"
    $manifest = Join-Path $Directory 'latest.json'
    $expected = $utf8.GetString([IO.File]::ReadAllBytes($PublicKey)).Trim()
}
if ($Action -eq 'Smoke') {
    # Load the app built from this commit, never execute code from the archive under test.
    $app = Join-Path $PSScriptRoot "..\release\v$Version\CodexRoster.exe"
    $type = [Reflection.Assembly]::LoadFrom($app).GetType('CodexAccountSwitcher.RosterUpdate', $true)
    $flags = [Reflection.BindingFlags]'Static,NonPublic'
    $embedded = $type.GetField('PublicKey', $flags).GetValue($null)
    $current = $type.GetField('Current', $flags).GetValue($null)
    if ($embedded.Trim() -cne $expected -or $current.ToString() -cne $Version) { throw 'Wrong app resources' }
    $json = $utf8.GetString([IO.File]::ReadAllBytes($manifest))
    $update = $type.GetMethod('Verify', $flags).Invoke($null, @($json, $embedded, [version]'0.0.0'))
    if ($update.GetType().GetField('Target', 'Instance,NonPublic').GetValue($update).ToString() -cne $Version) {
        throw 'Wrong manifest version'
    }
    $file = [IO.File]::OpenRead($package)
    try { $type.GetMethod('Install', [Reflection.BindingFlags]'Instance,NonPublic').Invoke($update, @($file, $SmokeRoot)) }
    finally { $file.Dispose() }
    $installed = Join-Path $SmokeRoot "versions\$Version"
    if ([IO.File]::ReadAllText((Join-Path $SmokeRoot 'current.txt')) -cne $Version -or
        [IO.File]::ReadAllText((Join-Path $installed 'RosterVersion.txt')) -cne $Version) { throw 'Wrong installed version' }
    Write-Output "Verified and installed v$Version in temporary storage."
    return
}

$local = [Environment]::GetFolderPath('LocalApplicationData')
if (![IO.Path]::IsPathRooted($local)) { throw 'Missing local application data' }
$vault = Join-Path $local 'CodexRosterPublisher'
$private = Join-Path $vault 'signing.dpapi'
$parameters = New-Object Security.Cryptography.CspParameters(24)
$parameters.Flags = [Security.Cryptography.CspProviderFlags]::CreateEphemeralKey
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$rsa = New-Object Security.Cryptography.RSACryptoServiceProvider(3072, $parameters)
$rsa.PersistKeyInCsp = $false
try {
    if ($Action -eq 'Initialize') {
        if ((Test-Path -LiteralPath $PublicKey) -or (Test-Path -LiteralPath $vault)) {
            throw 'Publisher directory or public key already exists. Refusing to rotate.'
        }
        New-Item -ItemType Directory -Path $vault | Out-Null
        $blob = $rsa.ExportCspBlob($true)
        try { Write-NewFile $private ([Security.Cryptography.ProtectedData]::Protect($blob, $null, $scope)) }
        finally { [Array]::Clear($blob, 0, $blob.Length) }
        Write-NewFile $PublicKey ($utf8.GetBytes($rsa.ToXmlString($false)))
        return
    }
    $blob = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($private), $null, $scope)
    try { $rsa.ImportCspBlob($blob) } finally { [Array]::Clear($blob, 0, $blob.Length) }
    if ($rsa.PublicOnly -or $rsa.KeySize -lt 3072 -or $rsa.ToXmlString($false) -cne $expected) {
        throw 'Publisher key does not match committed public key'
    }
    $sha = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant()
    $size = (Get-Item -LiteralPath $package).Length
    $data = $utf8.GetBytes("$Version`n$sha`n$size")
    $signature = $rsa.SignData($data, [Security.Cryptography.HashAlgorithmName]::SHA256,
                               [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $json = [ordered]@{ version=$Version; sha256=$sha; size=$size; signature=[Convert]::ToBase64String($signature) } |
        ConvertTo-Json -Compress
    Write-NewFile $manifest ($utf8.GetBytes($json))
} finally { $rsa.Dispose() }
