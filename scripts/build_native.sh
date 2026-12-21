#!/usr/bin/env bash
# Builds the upstream TinyASR engine (github.com/dkaraush/tinyasr) as a macOS dylib with its C API.
#
#  * Fetches the upstream sources at a pinned commit into third_party/tinyasr (models are NOT cloned).
#  * Builds the unmodified crate as a cdylib: cargo rustc --release --features c-api --crate-type cdylib
#  * Sets the install name to @rpath/libtinyasr.dylib so it can be relocated into an .app bundle.
#  * Copies libtinyasr.dylib to app/engine/native and checks that every function in include/tinyasr.h is exported.
#
# Requirements: Rust (stable), Xcode Command Line Tools, git.
# On Apple Silicon (M1/M2/M3/M4) the engine uses NEON, with sdot / i8mm kernels selected at runtime.
#
# Usage: scripts/build_native.sh [--clean] [--arch arm64|x86_64|universal] [--commit SHA]
set -euo pipefail

COMMIT="fcb04d3b46fde69a6f73461a75567f94d613f0f9"
CLEAN=0
ARCH="$(uname -m)"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --clean) CLEAN=1 ;;
        --arch) ARCH="$2"; shift ;;
        --commit) COMMIT="$2"; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
    shift
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/third_party/tinyasr"
OUT="$ROOT/app/engine/native"
LIB="libtinyasr.dylib"

for tool in git cargo rustup; do
    command -v "$tool" >/dev/null || { echo "$tool not found in PATH" >&2; exit 1; }
done

if [[ ! -d "$SRC/.git" ]]; then
    echo "Cloning TinyASR sources (without models)..."
    git clone --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr "$SRC"
    git -C "$SRC" sparse-checkout set --no-cone "/*" "!/models/*" "!/web/*" "!/benchmark.html"
fi
git -C "$SRC" fetch --depth 1 origin "$COMMIT"
git -C "$SRC" checkout --force "$COMMIT"
echo "TinyASR source at $(git -C "$SRC" rev-parse HEAD)"

# Minimum macOS version of the dylib (Big Sur: the first release for Apple Silicon).
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-11.0}"

build_target() {  # $1 = rust target triple
    rustup target add "$1" >/dev/null
    (cd "$SRC" && cargo rustc --release --target "$1" --features c-api --lib --crate-type cdylib)
}

cd "$SRC"
[[ $CLEAN == 1 ]] && cargo clean
mkdir -p "$OUT"
case "$ARCH" in
    arm64|aarch64)
        build_target aarch64-apple-darwin
        cp "target/aarch64-apple-darwin/release/$LIB" "$OUT/$LIB" ;;
    x86_64)
        build_target x86_64-apple-darwin
        cp "target/x86_64-apple-darwin/release/$LIB" "$OUT/$LIB" ;;
    universal)
        build_target aarch64-apple-darwin
        build_target x86_64-apple-darwin
        lipo -create -output "$OUT/$LIB" \
            "target/aarch64-apple-darwin/release/$LIB" "target/x86_64-apple-darwin/release/$LIB" ;;
    *) echo "unsupported --arch $ARCH" >&2; exit 2 ;;
esac
cd "$ROOT"

install_name_tool -id "@rpath/$LIB" "$OUT/$LIB"
codesign --force --sign - "$OUT/$LIB" 2>/dev/null || true   # ad-hoc signature (required on Apple Silicon)
cp "$SRC/include/tinyasr.h" "$OUT/"
cp "$SRC/LICENSE" "$OUT/TINYASR_LICENSE.txt"
echo "Copied $LIB ($(lipo -archs "$OUT/$LIB")) to $OUT"

# Verify exports against the header.
expected=$(grep -oE '\btinyasr_[a-z_]+[[:space:]]*\(' "$SRC/include/tinyasr.h" | tr -d '( ' | sort -u)
exports=$(nm -gU "$OUT/$LIB" | awk '{print $3}' | sed 's/^_//')
missing=()
for f in $expected; do
    grep -qx "$f" <<<"$exports" || missing+=("$f")
done
if [[ ${#missing[@]} -gt 0 ]]; then
    echo "dylib is missing exports: ${missing[*]}" >&2
    exit 1
fi
echo "All $(wc -w <<<"$expected" | tr -d ' ') C API functions exported."
