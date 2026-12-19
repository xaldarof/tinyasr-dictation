<#
.SYNOPSIS
  Builds the Windows installer dist\TinyASRDictation-Setup-<version>-x64.exe with Inno Setup 6.

.DESCRIPTION
  Requires the PyInstaller build (dist\TinyASRDictation) from scripts\build_windows.ps1 (run it first, or pass -Build).
  Inno Setup: winget install JRSoftware.InnoSetup --scope user
#>
param([switch]$Build)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if ($Build -or -not (Test-Path "dist\TinyASRDictation\TinyASRDictation.exe")) {
    & (Join-Path $PSScriptRoot "build_windows.ps1") -SkipNative
}
if (-not (Test-Path "build\icon.ico")) { throw "build\icon.ico missing - run scripts\build_windows.ps1" }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it: winget install JRSoftware.InnoSetup --scope user" }

$version = (& ".venv\Scripts\python.exe" -c "import app; print(app.__version__)").Trim()
& $iscc "/DAppVersion=$version" "installer\TinyASRDictation.iss"
if ($LASTEXITCODE) { throw "ISCC failed" }
$setup = Get-Item "dist\TinyASRDictation-Setup-$version-x64.exe"
Write-Host "Installer: $($setup.FullName) ($([math]::Round($setup.Length / 1MB, 1)) MB)"
