<#
.SYNOPSIS
  Builds the SpriteForge MCP MSI and its SHA256SUMS.txt.

.DESCRIPTION
  1. Installs the locked runtime dependencies and PyInstaller into build\venv (separate from the
     development .venv, so a running development tray does not block the build).
  2. Freezes spriteforge.exe, spriteforgew.exe and spriteforge-tray.exe into
     build\dist\SpriteForgeMCP with packaging\spriteforge.spec.
  3. Builds dist\release\SpriteForge-<version>-windows-x64.msi with WiX Toolset
     (packaging\SpriteForge.wxs) and writes dist\release\SHA256SUMS.txt.

  WiX Toolset 7 requires its EULA to be accepted once by the user (`wix eula accept wix7`);
  this script never accepts it.

.PARAMETER Version
  MSI version. Defaults to spriteforge_mcp.__version__. A different version is refused unless
  -AllowVersionMismatch is given (only for installer tests): the updater compares release tags
  with __version__, so a release must ship the version it claims.
#>
param(
    [string]$Version = '',
    [switch]$AllowVersionMismatch,
    # Installer tests only: reuse build\dist\SpriteForgeMCP from the previous run.
    [switch]$ReuseFrozen
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path -Parent $PSScriptRoot
$buildVenv = Join-Path $root 'build\venv'
$frozen = Join-Path $root 'build\dist\SpriteForgeMCP'
$release = Join-Path $root 'dist\release'

$init = Get-Content -LiteralPath (Join-Path $root 'src\spriteforge_mcp\__init__.py') -Raw
if ($init -notmatch '__version__\s*=\s*"([^"]+)"') { throw '__version__ was not found' }
$appVersion = $Matches[1]
if (-not $Version) { $Version = $appVersion }
if ($Version -notmatch '^\d{1,3}\.\d{1,3}\.\d{1,5}(\.\d{1,5})?$') {
    throw "Version '$Version' is not an MSI version (major.minor.build[.revision])"
}
if ($Version -ne $appVersion -and -not $AllowVersionMismatch) {
    throw "Version $Version differs from __version__ $appVersion"
}

Push-Location $root
try {
    if (-not $ReuseFrozen) {
        $env:UV_PROJECT_ENVIRONMENT = $buildVenv
        uv sync --frozen --no-dev --group build --no-editable
        if ($LASTEXITCODE) { throw 'uv sync failed' }
        Remove-Item Env:UV_PROJECT_ENVIRONMENT

        & (Join-Path $buildVenv 'Scripts\pyinstaller.exe') --noconfirm --clean `
            --distpath (Join-Path $root 'build\dist') --workpath (Join-Path $root 'build\work') `
            (Join-Path $root 'packaging\spriteforge.spec')
        if ($LASTEXITCODE) { throw 'PyInstaller failed' }
    }
    foreach ($name in 'spriteforge.exe', 'spriteforgew.exe', 'spriteforge-tray.exe') {
        if (-not (Test-Path -LiteralPath (Join-Path $frozen $name))) { throw "$name was not built" }
    }

    New-Item -ItemType Directory -Force $release | Out-Null
    $msiName = "SpriteForge-$Version-windows-x64.msi"
    $msi = Join-Path $release $msiName
    wix build -arch x64 -d "Version=$Version" -bindpath "App=$frozen" `
        -o $msi (Join-Path $root 'packaging\SpriteForge.wxs')
    if ($LASTEXITCODE) { throw 'wix build failed (has the WiX EULA been accepted?)' }
    Remove-Item -LiteralPath ([IO.Path]::ChangeExtension($msi, '.wixpdb')) -ErrorAction SilentlyContinue

    $stream = [IO.File]::OpenRead($msi)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        $hash = -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') })
    } finally {
        $stream.Dispose()
    }
    $sums = Join-Path $release 'SHA256SUMS.txt'
    [IO.File]::WriteAllText($sums, "$hash  $msiName`n", [Text.UTF8Encoding]::new($false))
    [pscustomobject]@{ msi = $msi; sha256 = $hash; sums = $sums }
} finally {
    Pop-Location
}