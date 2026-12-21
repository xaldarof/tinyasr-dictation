import csv
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Isolate user data (config, logs, downloaded models) from the real profile.
os.environ.setdefault("TINYASR_DICTATION_HOME", tempfile.mkdtemp(prefix="tinyasr-test-"))

DATA = ROOT / "tests" / "data"


def _references() -> dict[str, str]:
    p = DATA / "fleurs_uz_dev.tsv"
    if not p.is_file():
        return {}
    with open(p, encoding="utf-8") as f:
        return {r[1]: r[2] for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE) if len(r) > 2}


REFERENCES = _references()
SAMPLES = sorted(p.name for p in DATA.glob("*.wav") if p.name in REFERENCES)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    yield app


def pump(app, seconds: float = 0.1):
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


def wait_until(app, cond, timeout: float = 5.0) -> bool:
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents() if app else None
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture(scope="session", autouse=True)
def _preserve_user_clipboard():
    """Tests write to the clipboard; put the user's text back afterwards."""
    from app.utils.system import api as win32

    try:
        saved = win32.get_clipboard_text()
    except Exception:
        saved = None
    yield
    if saved is not None:
        try:
            win32.set_clipboard_text(saved, exclude_from_history=True)
        except Exception:
            pass


# Tests that inject keystrokes or move keyboard focus. Skip them while you are using the PC:
#   set TINYASR_SKIP_DESKTOP_TESTS=1
desktop = pytest.mark.skipif(os.environ.get("TINYASR_SKIP_DESKTOP_TESTS") == "1",
                             reason="desktop-interactive test skipped (TINYASR_SKIP_DESKTOP_TESTS=1)")

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows-only")
macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only")


def accessibility_trusted() -> bool:
    """macOS: may this process post key events / install an event tap? Always True elsewhere."""
    if sys.platform != "darwin":
        return True
    from app.utils import macos

    return macos.accessibility_trusted()


# macOS tests that post key events need the Accessibility permission for the terminal / Python running pytest.
needs_accessibility = pytest.mark.skipif(
    not accessibility_trusted(),
    reason="needs Accessibility permission (System Settings → Privacy & Security → Accessibility) for this terminal")
