#!/usr/bin/env bash
# Builds TinyASR Dictation for macOS (Apple Silicon by default):
#   venv + dependencies → native engine (libtinyasr.dylib) → models → tests → PyInstaller .app → smoke test → .zip/.dmg
#
# Output: dist/TinyASR Dictation.app, dist/TinyASRDictation-macos-<arch>.zip and (if hdiutil works) a .dmg
#
# Usage: scripts/build_macos.sh [--skip-native] [--no-models] [--skip-tests] [--python python3.11]
#
# The app is signed ad hoc (no Apple Developer ID). Gatekeeper therefore asks for confirmation on first launch on
# another Mac (right-click → Open), and macOS treats every rebuild as a new app for the Accessibility permission.
set -euo pipefail

SKIP_NATIVE=0; NO_MODELS=0; SKIP_TESTS=0; PYTHON="${PYTHON:-}"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-native) SKIP_NATIVE=1 ;;
        --no-models) NO_MODELS=1 ;;
        --skip-tests) SKIP_TESTS=1 ;;
        --python) PYTHON="$2"; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
    shift
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
ARCH="$(uname -m)"
APP_NAME="TinyASR Dictation"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' app/__init__.py)"
VERSION="${VERSION:-1.0.0}"

# 1. Python venv + dependencies (Python 3.11+)
if [[ -z "$PYTHON" ]]; then
    for c in python3.13 python3.12 python3.11 python3; do
        if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
            PYTHON="$c"; break
        fi
    done
fi
[[ -n "$PYTHON" ]] || { echo "Python 3.11+ not found (brew install python@3.12)" >&2; exit 1; }
[[ -x .venv/bin/python ]] || "$PYTHON" -m venv .venv
PY="$ROOT/.venv/bin/python"
"$PY" -m pip install --upgrade pip --quiet
"$PY" -m pip install -r requirements.txt --quiet

# 2. Native engine
if [[ $SKIP_NATIVE == 0 || ! -f app/engine/native/libtinyasr.dylib ]]; then
    scripts/build_native.sh
fi

# 3. Models
if [[ $NO_MODELS == 0 ]]; then
    "$PY" scripts/download_models.py
fi

# 4. Tests (desktop-interactive ones skip themselves without the Accessibility permission)
if [[ $SKIP_TESTS == 0 ]]; then
    "$PY" -m pytest -q tests
fi

# 5. Icon (.icns) from the app's own drawing code
mkdir -p build/icon.iconset
"$PY" - <<'EOF'
import sys
sys.path.insert(0, ".")
from PySide6.QtWidgets import QApplication
app = QApplication([])
from app.ui.theme import mic_icon
for size in (16, 32, 64, 128, 256, 512):
    for scale in (1, 2):
        px = size * scale
        name = f"icon_{size}x{size}" + ("@2x" if scale == 2 else "") + ".png"
        mic_icon(size=px).pixmap(px, px).save(f"build/icon.iconset/{name}", "PNG")
EOF
iconutil -c icns build/icon.iconset -o build/icon.icns

# 6. PyInstaller .app bundle
add_data=(
    --add-binary "$ROOT/app/engine/native/libtinyasr.dylib:app/engine/native"
    --add-data "$ROOT/app/engine/native/TINYASR_LICENSE.txt:app/engine/native"
    --add-data "$ROOT/LICENSE:."
    --add-data "$ROOT/THIRD_PARTY_LICENSES.md:."
)
shopt -s nullglob
models=(app/engine/models/*.tzf app/engine/models/*.onnx app/engine/models/*.tpar)
for m in "${models[@]}"; do add_data+=(--add-data "$ROOT/$m:app/engine/models"); done

rm -rf "dist/$APP_NAME.app"
"$PY" -m PyInstaller --noconfirm --clean --windowed --name "$APP_NAME" --icon "$ROOT/build/icon.icns" \
    --osx-bundle-identifier uz.tinyasr.dictation --target-arch "$ARCH" \
    --distpath "$ROOT/dist" --workpath "$ROOT/build/pyinstaller" --specpath "$ROOT/build" \
    --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQml \
    --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtMultimedia \
    --hidden-import app.core.hotkey_manager_mac --hidden-import app.utils.macos \
    "${add_data[@]}" "$ROOT/app/main.py"

APP="$ROOT/dist/$APP_NAME.app"
PLIST="$APP/Contents/Info.plist"
[[ -d "$APP" ]] || { echo "App bundle not produced" >&2; exit 1; }

# Menu bar app (no Dock icon), microphone usage text, version.
plutil -replace LSUIElement -bool true "$PLIST"
plutil -replace LSMinimumSystemVersion -string "11.0" "$PLIST"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$PLIST"
plutil -replace CFBundleVersion -string "$VERSION" "$PLIST"
plutil -replace NSMicrophoneUsageDescription -string \
    "TinyASR Dictation listens to your voice while you dictate. Speech is recognized on this Mac; audio never leaves it." \
    "$PLIST"
plutil -replace NSHumanReadableCopyright -string "GPL-3.0-or-later" "$PLIST"

# Re-sign after editing Info.plist (ad hoc; Apple Silicon refuses to run unsigned code).
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

# 7. Smoke test of the frozen app: offline recognition of a real Uzbek WAV through the bundled engine.
wav=(tests/data/*.wav)
if [[ ${#wav[@]} -gt 0 && ${#models[@]} -gt 0 ]]; then
    out="$ROOT/build/smoke.txt"
    rm -f "$out"
    "$APP/Contents/MacOS/$APP_NAME" --transcribe "$ROOT/${wav[0]}" --output "$out"
    echo "Frozen smoke test: $(cat "$out")"
fi

# 8. Archives
ZIP="$ROOT/dist/TinyASRDictation-macos-$ARCH.zip"
rm -f "$ZIP"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"
echo "Built $APP"
echo "Distributable: $ZIP ($(du -h "$ZIP" | cut -f1))"

DMG="$ROOT/dist/TinyASRDictation-$VERSION-macos-$ARCH.dmg"
rm -f "$DMG"
STAGE="$ROOT/build/dmg"
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
if hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null; then
    echo "Disk image: $DMG ($(du -h "$DMG" | cut -f1))"
else
    echo "hdiutil failed; skipping the .dmg" >&2
fi
