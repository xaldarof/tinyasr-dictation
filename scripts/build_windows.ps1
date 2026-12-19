<#
.SYNOPSIS
  One-shot build of the standalone Windows x64 application (dist\TinyASRDictation\TinyASRDictation.exe).

.DESCRIPTION
  1. Creates .venv and installs Python dependencies (requirements.txt).
  2. Builds the native TinyASR DLL (scripts\build_native.ps1) unless -SkipNative.
  3. Downloads + verifies the Uzbek model files into app\engine\models unless -NoModels
     (bundled models make the .exe work offline right after unzip; without them the app offers a one-time download).
  4. Runs the automated tests unless -SkipTests.
  5. Packages with PyInstaller (one-folder build: starts faster than one-file) and zips the result.

  The target computer does not need Python, Rust or the VC++ runtime.
#>
param(
    [switch]$SkipNative,
    [switch]$NoModels,
    [switch]$SkipTests,
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# 1. Python environment
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & $Python -m venv .venv
    if ($LASTEXITCODE) { throw "venv creation failed" }
}
$Py = Join-Path $Root ".venv\Scripts\python.exe"
& $Py -m pip install --upgrade pip --quiet
& $Py -m pip install -r requirements.txt --quiet
if ($LASTEXITCODE) { throw "pip install failed" }

# 2. Native engine
if (-not $SkipNative -or -not (Test-Path "app\engine\native\tinyasr.dll")) {
    & (Join-Path $PSScriptRoot "build_native.ps1")
}

# 3. Models
if (-not $NoModels) {
    & $Py scripts\download_models.py
    if ($LASTEXITCODE) { throw "model download failed" }
}

# 4. Tests
if (-not $SkipTests) {
    & $Py -m pytest -q tests
    if ($LASTEXITCODE) { throw "tests failed" }
}

# 5. Icon + PyInstaller
New-Item -ItemType Directory -Force build | Out-Null
& $Py -c "import sys; sys.path.insert(0, '.'); from PySide6.QtWidgets import QApplication; a = QApplication([]); from app.ui.theme import mic_icon; mic_icon(size=256).pixmap(256, 256).save('build/icon.ico', 'ICO')"
if ($LASTEXITCODE) { throw "icon generation failed" }

# --specpath build: PyInstaller resolves relative paths against the spec folder, so use absolute paths.
$addData = @(
    "--add-binary", "$Root\app\engine\native\tinyasr.dll;app\engine\native",
    "--add-data", "$Root\app\engine\native\TINYASR_LICENSE.txt;app\engine\native",
    "--add-data", "$Root\LICENSE;.",
    "--add-data", "$Root\THIRD_PARTY_LICENSES.md;."
)
$models = Get-ChildItem app\engine\models -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in ".tzf", ".onnx", ".tpar" }
foreach ($m in $models) { $addData += @("--add-data", "$($m.FullName);app\engine\models") }

& $Py -m PyInstaller --noconfirm --clean --windowed --name TinyASRDictation --icon "$Root\build\icon.ico" `
    --distpath "$Root\dist" --workpath "$Root\build\pyinstaller" --specpath "$Root\build" `
    --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtMultimedia `
    @addData "$Root\app\main.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$Exe = Join-Path $Root "dist\TinyASRDictation\TinyASRDictation.exe"
if (-not (Test-Path $Exe)) { throw "Executable not produced" }

# Smoke test of the frozen app: offline recognition of a real Uzbek WAV through the bundled engine.
$wav = Get-ChildItem tests\data\*.wav | Select-Object -First 1
if ($wav -and $models) {
    $txt = Join-Path $Root "build\smoke.txt"
    $proc = Start-Process -FilePath $Exe -ArgumentList @("--transcribe", "`"$($wav.FullName)`"", "--output", "`"$txt`"") -Wait -PassThru
    $out = Get-Content $txt -Raw -Encoding UTF8
    Write-Host "Frozen smoke test (exit $($proc.ExitCode)): $out"
    if ($proc.ExitCode -ne 0) { throw "frozen executable failed to transcribe" }
}

$zip = Join-Path $Root "dist\TinyASRDictation-win-x64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist\TinyASRDictation\*" -DestinationPath $zip
Write-Host "Built $Exe"
Write-Host "Distributable: $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)"
