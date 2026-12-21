"""Clipboard + insertion tests, including a real end-to-end paste into a separate top-level window."""

import os
import sys

import pytest

from app.core.text_inserter import PASTE_SEQUENCE, TargetWindow, TextInserter, capture_target
from app.utils.system import api as win32
from app.utils.text_utils import postprocess, to_standard_uzbek_latin
from tests.conftest import desktop, needs_accessibility, pump, wait_until

SAMPLES = [
    "Salom! Oʻzbekiston, gʻalaba, oʻqituvchi — so'z",           # Uzbek Latin (okina + ascii)
    "Ассалому алайкум! Ўзбекистон, ғалаба, қўшиқ, ҳаёт",          # Uzbek Cyrillic
    "Привет, как дела? Съешь ещё этих мягких французских булок",  # Russian
    "Mixed: salom, привет 👋 — 100%",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_clipboard_unicode_roundtrip(text):
    win32.set_clipboard_text(text)
    assert win32.get_clipboard_text() == text


def test_paste_sequence_never_contains_enter():
    vks = [vk for vk, _ in PASTE_SEQUENCE]
    assert 0x0D not in vks
    assert 0x24 not in vks and 0x4C not in vks  # macOS Return / keypad Enter
    assert vks == [win32.VK_CONTROL, win32.VK_V, win32.VK_V, win32.VK_CONTROL]


def test_insert_into_closed_window_keeps_text_on_clipboard():
    res = TextInserter(restore_clipboard=False).insert("matn", TargetWindow(0x7FFFFFF0, "gone", "gone.exe"))
    assert not res.ok and res.clipboard_only
    assert win32.get_clipboard_text() == "matn"


def test_insert_without_target():
    res = TextInserter(restore_clipboard=False).insert("matn", None)
    assert not res.ok and res.clipboard_only


def test_uzbek_latin_normalization():
    assert to_standard_uzbek_latin("bor-yöği bölgani kötarila şoh çiroq") == \
        "bor-yo'g'i bo'lgani ko'tarila shoh chiroq"
    assert to_standard_uzbek_latin("Öğil Şahar Çiroq ŞAHAR", "okina") == "Oʻgʻil Shahar Chiroq SHAHAR"
    assert postprocess(" kötarila ", "uz-Latn") == "ko'tarila"
    assert postprocess("kötarila", "uz-Cyrl") == "kötarila"       # untouched for other scripts
    assert postprocess("kötarila", "uz-Latn", standard_latin=False) == "kötarila"


# ---------------- end-to-end on the real desktop ----------------
@desktop
@needs_accessibility
@pytest.mark.parametrize("text", SAMPLES)
def test_end_to_end_paste_into_other_window(qapp, text):
    """Target = a real top-level Qt window. Steps: focus elsewhere → insert → text appears, no newline (no Enter)."""
    from PySide6.QtWidgets import QPlainTextEdit

    editor = QPlainTextEdit()
    editor.setWindowTitle("TinyASR insertion target")
    editor.resize(400, 200)
    editor.show()
    editor.activateWindow()
    editor.raise_()
    editor.setFocus()
    pump(qapp, 0.3)
    # Windows targets a window handle; macOS targets the frontmost application (this process).
    handle = os.getpid() if sys.platform == "darwin" else int(editor.winId())
    target = TargetWindow(handle, editor.windowTitle(), "python.exe")
    assert target.exists()

    win32.set_clipboard_text("previous clipboard")
    inserter = TextInserter(restore_clipboard=True, restore_delay=0.3)
    import threading
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", inserter.insert(text, target)))
    t.start()
    while t.is_alive():
        pump(qapp, 0.02)
    res = box["r"]
    if not res.ok and "did not allow switching" in res.message:
        editor.close()
        pytest.skip("foreground switch blocked (non-interactive session)")
    assert res.ok, res.message
    assert wait_until(qapp, lambda: editor.toPlainText() == text, 3), repr(editor.toPlainText())
    assert "\n" not in editor.toPlainText()  # Enter was never pressed
    # previous clipboard text restored after the paste
    assert wait_until(qapp, lambda: win32.get_clipboard_text() == "previous clipboard", 3)
    editor.close()


@desktop
def test_capture_target_ignores_own_process(qapp):
    from PySide6.QtWidgets import QWidget

    w = QWidget()
    w.show()
    w.activateWindow()
    pump(qapp, 0.2)
    if win32.window_pid(win32.foreground_window()) == os.getpid():
        assert capture_target() is None
    w.close()
