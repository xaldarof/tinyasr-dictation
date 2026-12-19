"""Desktop end-to-end smoke test of the real app (takes ~25 s; do not touch the keyboard/mouse while it runs).

    .venv\\Scripts\\python scripts\\e2e_smoke.py            # from source
    .venv\\Scripts\\python scripts\\e2e_smoke.py --exe      # the packaged dist\\TinyASRDictation\\TinyASRDictation.exe

What it does:
1. Starts TinyASR Dictation with an isolated data folder, hotkeys Ctrl+Alt+Shift+F13 (record) / F14 (insert) and
   a real Uzbek WAV as the "microphone" (--input-wav), so the run is reproducible.
2. Starts a separate process with a text box ("Telegram stand-in") that already contains a draft and has focus.
3. Presses the global hotkeys with SendInput: start recording → check focus stayed → stop (auto-insert) → insert
   (must be a no-op).
4. Checks that the recognized Uzbek text was appended to the draft in the other process and that no Enter was sent.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.utils import win32  # noqa: E402

WAV = ROOT / "tests" / "data" / "10002654614769396659.wav"
F13, F14 = 0x7C, 0x7D
TARGET = textwrap.dedent("""
    import sys
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from PySide6.QtCore import QTimer
    app = QApplication([])
    e = QPlainTextEdit(); e.setWindowTitle("E2E target (Telegram stand-in)"); e.resize(700, 250)
    e.setPlainText("Draft: "); e.moveCursor(e.textCursor().MoveOperation.End)
    e.show(); e.raise_(); e.activateWindow(); e.setFocus()
    t = QTimer(); t.timeout.connect(lambda: open(sys.argv[1], "w", encoding="utf-8").write(e.toPlainText())); t.start(100)
    app.exec()
""")


def press(vk: int) -> None:
    mods = [win32.VK_CONTROL, win32.VK_MENU, win32.VK_SHIFT]
    win32.send_keys([(m, False) for m in mods] + [(vk, False), (vk, True)] + [(m, True) for m in reversed(mods)])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", action="store_true", help="test the packaged executable")
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="tinyasr-e2e-"))
    home = work / "home"
    home.mkdir()
    (home / "config.json").write_text(json.dumps({
        "hotkeys": {"toggle_record": "Ctrl+Alt+Shift+F13", "insert": "Ctrl+Alt+Shift+F14", "cancel": "Ctrl+Alt+X"},
        "show_window_on_start": False, "start_with_windows": False, "language": "uz-Latn"}), encoding="utf-8")
    env = dict(os.environ, TINYASR_DICTATION_HOME=str(home))
    cmd = ([str(ROOT / "dist" / "TinyASRDictation" / "TinyASRDictation.exe")] if args.exe
           else [sys.executable, "-m", "app.main"]) + ["--input-wav", str(WAV)]
    out = work / "target.txt"
    (work / "target.py").write_text(TARGET, encoding="utf-8")
    app = subprocess.Popen(cmd, cwd=ROOT, env=env)
    tgt = None
    try:
        time.sleep(4)
        tgt = subprocess.Popen([sys.executable, str(work / "target.py"), str(out)])
        time.sleep(3)
        fg = win32.window_title(win32.foreground_window())
        if "E2E target" not in fg:
            print(f"FAIL: the target window is not in the foreground (foreground: {fg!r}). Close fullscreen apps.")
            return 1
        press(F13); print("recording (live)…"); time.sleep(1.5)
        fg = win32.window_title(win32.foreground_window())
        if "E2E target" not in fg:
            print(f"FAIL: the overlay took focus from the target window (foreground: {fg!r})")
            return 1
        time.sleep(9.5)
        press(F13); print("stopping: the text is inserted automatically…"); time.sleep(3)
        press(F14); time.sleep(1)  # the insert hotkey must not paste a second time
        text = out.read_text(encoding="utf-8")
        print("Target text:", text)
        ok = text.startswith("Draft: ") and text.count("medal") == 2 and "\n" not in text
        print("PASS" if ok else "FAIL")
        if not ok:
            print((home / "logs" / "tinyasr-dictation.log").read_text(encoding="utf-8")[-3000:])
        return 0 if ok else 1
    finally:
        for p in (tgt, app):
            if p:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
