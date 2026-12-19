<#
.SYNOPSIS
  Builds the upstream TinyASR engine (github.com/dkaraush/tinyasr) as a Windows x64 DLL with its C API.

.DESCRIPTION
  * Fetches the upstream sources at a pinned commit into third_party\tinyasr (models are NOT cloned).
  * Builds the unmodified crate as a cdylib:  cargo rustc --release --features c-api --crate-type cdylib
    (upstream Cargo.toml only declares rlib/staticlib; the #[no_mangle] C functions are exported from the cdylib).
  * Links the C runtime statically (+crt-static) so no Visual C++ redistributable is needed.
  * Copies tinyasr.dll to app\engine\native and checks that every function in include\tinyasr.h is exported.

  Requirements: Rust (stable, x86_64-pc-windows-msvc) and Visual Studio Build Tools (MSVC linker), git.
  SIMD kernels (AVX2 / AVX-512 / AVX-VNNI) are selected at runtime, so the generic x64 build is fast everywhere.
#>
param(
    [string]$Commit = "fcb04d3b46fde69a6f73461a75567f94d613f0f9",
    [switch]$Clean
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Src = Join-Path $Root "third_party\tinyasr"
$Out = Join-Path $Root "app\engine\native"

foreach ($tool in "git", "cargo") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool not found in PATH" }
}

if (-not (Test-Path (Join-Path $Src ".git"))) {
    Write-Host "Cloning TinyASR sources (without models)..."
    git clone --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr $Src
    if ($LASTEXITCODE) { throw "git clone failed" }
    git -C $Src sparse-checkout set --no-cone "/*" "!/models/*" "!/web/*" "!/benchmark.html"
}
git -C $Src fetch --depth 1 origin $Commit
if ($LASTEXITCODE) { throw "git fetch of $Commit failed" }
git -C $Src checkout --force $Commit
if ($LASTEXITCODE) { throw "git checkout failed" }
Write-Host "TinyASR source at $(git -C $Src rev-parse HEAD)"

Push-Location $Src
try {
    if ($Clean) { cargo clean }
    $env:RUSTFLAGS = "-C target-feature=+crt-static"
    cargo rustc --release --features c-api --lib --crate-type cdylib
    if ($LASTEXITCODE) { throw "cargo build failed" }
} finally {
    Remove-Item Env:RUSTFLAGS -ErrorAction SilentlyContinue
    Pop-Location
}

New-Item -ItemType Directory -Force $Out | Out-Null
Copy-Item (Join-Path $Src "target\release\tinyasr.dll") $Out -Force
Copy-Item (Join-Path $Src "include\tinyasr.h") $Out -Force
Copy-Item (Join-Path $Src "LICENSE") (Join-Path $Out "TINYASR_LICENSE.txt") -Force
Write-Host "Copied tinyasr.dll to $Out"

# Verify exports against the header.
$header = Get-Content (Join-Path $Src "include\tinyasr.h") -Raw
$expected = [regex]::Matches($header, "\b(tinyasr_[a-z_]+)\s*\(") | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$dumpbin = $null
if (Test-Path $vswhere) {
    $vs = & $vswhere -latest -products * -property installationPath
    if ($vs) { $dumpbin = Get-ChildItem -Path $vs -Recurse -Filter dumpbin.exe -ErrorAction SilentlyContinue | Where-Object FullName -Match "Hostx64\\x64" | Select-Object -First 1 }
}
if ($dumpbin) {
    $exports = & $dumpbin.FullName /exports (Join-Path $Out "tinyasr.dll")
    $missing = $expected | Where-Object { -not ($exports -match "\b$_\b") }
    if ($missing) { throw "DLL is missing exports: $($missing -join ', ')" }
    $deps = & $dumpbin.FullName /dependents (Join-Path $Out "tinyasr.dll")
    if ($deps -match "VCRUNTIME") { Write-Warning "DLL depends on the VC++ runtime (crt-static not applied)" }
    Write-Host "All $($expected.Count) C API functions exported."
} else {
    Write-Host "dumpbin not found; skipping export check."
}
