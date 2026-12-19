"""Download and verify the TinyASR Uzbek model files from the official upstream repository.

    python scripts/download_models.py                 # into app/engine/models (bundled into the .exe)
    python scripts/download_models.py --user          # into %LOCALAPPDATA%\\TinyASRDictation\\models
    python scripts/download_models.py --verify        # only verify what is installed
    python scripts/download_models.py --import-dir D:\\usb\\models   # offline: install from local files

Sources are pinned to a commit of github.com/dkaraush/tinyasr and verified with SHA-256 (compressed + decompressed).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import model_manager  # noqa: E402
from app.utils import paths  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", action="store_true", help="install into the per-user models folder")
    ap.add_argument("--dest", type=Path, help="install into this folder")
    ap.add_argument("--verify", action="store_true", help="verify installed models and exit")
    ap.add_argument("--import-dir", type=Path, help="install from local .gz / decompressed files (offline)")
    ap.add_argument("--no-optional", action="store_true", help="skip optional models (tinypar)")
    args = ap.parse_args()

    if args.verify:
        bad = 0
        for key in model_manager.CATALOG:
            ok, msg = model_manager.verify(key)
            print(("OK   " if ok else "FAIL ") + msg)
            bad += (not ok) and model_manager.CATALOG[key].required
        return 1 if bad else 0

    dest = args.dest or (paths.user_models_dir() if args.user else paths.bundled_models_dir())
    dest.mkdir(parents=True, exist_ok=True)
    keys = [k for k, m in model_manager.CATALOG.items() if m.required or not args.no_optional]
    print(f"Upstream: {model_manager.UPSTREAM_REPO} @ {model_manager.UPSTREAM_COMMIT}\nDestination: {dest}")
    for key in keys:
        m = model_manager.CATALOG[key]
        target = dest / m.filename
        if target.is_file() and model_manager.sha256_file(target) == m.sha256:
            print(f"  {m.filename}: already installed and verified")
            continue
        if args.import_dir:
            src = next((p for p in (args.import_dir / (m.filename + ".gz"), args.import_dir / m.filename)
                        if p.is_file()), None)
            if src is None:
                print(f"  {m.filename}: not found in {args.import_dir}", file=sys.stderr)
                return 1
            model_manager.import_file(key, src, dest)
            print(f"  {m.filename}: imported from {src}")
            continue

        last = [-1]

        def progress(name, done, total):
            pct = int(done * 100 / max(1, total))
            if pct != last[0] and pct % 5 == 0:
                last[0] = pct
                print(f"\r  {name}: {pct:3d}% ({done / 1e6:.1f}/{total / 1e6:.1f} MB)", end="", flush=True)

        model_manager.download(key, progress, dest_dir=dest)
        print(f"\r  {m.filename}: downloaded and verified ({m.size / 1e6:.1f} MB)        ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
