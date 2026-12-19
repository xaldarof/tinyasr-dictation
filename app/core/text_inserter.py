"""Insert text into the window that was active when dictation started.

Workflow: remember the target window → (user reviews text) → restore focus to the target → put the text on the
clipboard as CF_UNICODETEXT → wait until the user has released all modifier keys → send Ctrl+V → optionally restore
the previous clipboard text.

Enter is NEVER sent: the user always sends the message themselves. No Telegram APIs are used.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

from app.utils import win32

log = logging.getLogger(__name__)

# Key sequence used for pasting. Asserted by tests: it must never contain Enter (0x0D).
PASTE_SEQUENCE = [(win32.VK_CONTROL, False), (win32.VK_V, False), (win32.VK_V, True), (win32.VK_CONTROL, True)]
assert all(vk != 0x0D for vk, _ in PASTE_SEQUENCE)


@dataclass
class TargetWindow:
    hwnd: int
    title: str
    process: str

    @property
    def app_name(self) -> str:
        name = os.path.basename(self.process) if self.process else ""
        return name or self.title or f"window {self.hwnd:#x}"

    def exists(self) -> bool:
        return win32.is_window(self.hwnd)


@dataclass
class InsertResult:
    ok: bool
    message: str
    clipboard_only: bool = False  # text is on the clipboard; the user can paste manually


def capture_target(exclude_pids: Optional[set[int]] = None) -> Optional[TargetWindow]:
    """Remember the currently focused top-level window (ignoring our own process)."""
    hwnd = win32.foreground_window()
    if not hwnd:
        return None
    pid = win32.window_pid(hwnd)
    if pid in (exclude_pids or {os.getpid()}):
        return None
    if win32.window_class(hwnd) in ("Shell_TrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow"):
        return None  # taskbar / desktop / start menu are not text targets
    return TargetWindow(hwnd, win32.window_title(hwnd), win32.process_image(pid))


class TextInserter:
    def __init__(self, restore_clipboard: bool = True, restore_delay: float = 0.6, exclude_from_history: bool = True):
        self.restore_clipboard = restore_clipboard
        self.restore_delay = restore_delay
        self.exclude_from_history = exclude_from_history
        self._lock = threading.Lock()

    def copy(self, text: str) -> InsertResult:
        try:
            win32.set_clipboard_text(text, exclude_from_history=False)
            return InsertResult(True, "Copied to clipboard")
        except win32.ClipboardError as e:
            return InsertResult(False, f"Clipboard error: {e}")

    def insert(self, text: str, target: Optional[TargetWindow]) -> InsertResult:
        """Blocking (≈100–700 ms). Call from a worker thread, not the GUI thread."""
        if not text:
            return InsertResult(False, "Nothing to insert")
        with self._lock:
            return self._insert(text, target)

    def _insert(self, text: str, target: Optional[TargetWindow]) -> InsertResult:
        previous: Optional[str] = None
        can_restore = False
        if self.restore_clipboard:
            try:
                previous = win32.get_clipboard_text()
                can_restore = previous is not None
            except win32.ClipboardError:
                log.debug("Could not read the previous clipboard", exc_info=True)

        try:
            win32.set_clipboard_text(text, exclude_from_history=self.exclude_from_history)
        except win32.ClipboardError as e:
            return InsertResult(False, f"Clipboard failure: {e}")

        if target is None:
            return InsertResult(False, "No target window was captured. The text is on the clipboard — click where "
                                       "you want it and press Ctrl+V.", clipboard_only=True)
        if not target.exists():
            return InsertResult(False, f"The target window ({target.app_name}) is no longer available. The text is "
                                       "on the clipboard — paste it with Ctrl+V.", clipboard_only=True)
        if not win32.focus_window(target.hwnd):
            return InsertResult(False, f"Windows did not allow switching to {target.app_name}. The text is on the "
                                       "clipboard — click the input field and press Ctrl+V.", clipboard_only=True)

        # A hotkey such as Ctrl+Win+Enter may still be held: Win+Ctrl+V would trigger something else.
        if not win32.wait_modifiers_released(2.0):
            return InsertResult(False, "Modifier keys are still held down. The text is on the clipboard — release "
                                       "the keys and press Ctrl+V.", clipboard_only=True)
        time.sleep(0.03)  # let the target finish activation
        sent = win32.send_keys(PASTE_SEQUENCE)
        if sent != len(PASTE_SEQUENCE):
            return InsertResult(False, f"Windows blocked simulated input to {target.app_name} (is it running as "
                                       "administrator?). The text is on the clipboard — press Ctrl+V.",
                                clipboard_only=True)
        log.info("Pasted %d chars into %s", len(text), target.app_name)

        if can_restore and previous is not None:
            def restore():
                time.sleep(self.restore_delay)  # the target reads the clipboard asynchronously
                try:
                    win32.set_clipboard_text(previous, exclude_from_history=True)
                except win32.ClipboardError:
                    log.debug("Clipboard restore failed", exc_info=True)
            threading.Thread(target=restore, name="clipboard-restore", daemon=True).start()
        return InsertResult(True, f"Inserted into {target.app_name}. Press Enter there to send.")
