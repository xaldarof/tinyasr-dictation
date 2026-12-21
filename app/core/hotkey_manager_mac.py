"""System-wide hotkeys on macOS: a Quartz event tap (``CGEventTapCreate``).

The tap sees every key press in the login session before applications do. When a press matches a bound shortcut
exactly, it is swallowed (so the frontmost app never sees it, and shortcuts that macOS itself uses, such as
Ctrl+Opt+Space for the input source, can be taken over) and the action is reported via the callback.

An active event tap needs the **Accessibility** permission (System Settings → Privacy & Security → Accessibility).
Without it registration fails with an explanation; it is retried on each registration, so granting the permission
and re-applying the settings is enough (no restart needed).

Events posted by this app (its own Cmd+V) carry ``macos.INJECTED_MARK`` and are ignored. The tap runs on a dedicated
thread with its own CFRunLoop. Specs use the Windows virtual-key codes of ``hotkey_manager``; they are mapped to
macOS key codes here.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

import Quartz

from app.core.hotkey_manager import (
    KNOWN_SYSTEM_SHORTCUTS, MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, UNOVERRIDABLE, BindingStatus, Hotkey,
    HotkeyManagerBase, HotkeyParseError, parse_hotkey,
)
from app.utils import macos

log = logging.getLogger(__name__)

# Windows virtual-key code → macOS key code(s) (Carbon kVK_*, ANSI layout positions).
_LETTERS = {"A": 0x00, "S": 0x01, "D": 0x02, "F": 0x03, "H": 0x04, "G": 0x05, "Z": 0x06, "X": 0x07, "C": 0x08,
            "V": 0x09, "B": 0x0B, "Q": 0x0C, "W": 0x0D, "E": 0x0E, "R": 0x0F, "Y": 0x10, "T": 0x11, "O": 0x1F,
            "U": 0x20, "I": 0x22, "P": 0x23, "L": 0x25, "J": 0x26, "K": 0x28, "N": 0x2D, "M": 0x2E}
_DIGITS = {"1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "9": 0x19, "7": 0x1A, "8": 0x1C,
           "0": 0x1D}
_F_KEYS = [0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F, 0x69, 0x6B, 0x71, 0x6A, 0x40,
           0x4F, 0x50, 0x5A]  # F1..F20
_KEYPAD = [0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5B, 0x5C]  # keypad 0..9

VK_TO_MAC: dict[int, tuple[int, ...]] = {
    0x20: (0x31,),          # Space
    0x0D: (0x24, 0x4C),     # Return, keypad Enter
    0x1B: (0x35,),          # Esc
    0x09: (0x30,),          # Tab
    0x08: (0x33,),          # Backspace (Delete)
    0x2E: (0x75,),          # Delete (forward delete)
    0x2D: (0x72,),          # Insert -> Help
    0x24: (0x73,), 0x23: (0x77,), 0x21: (0x74,), 0x22: (0x79,),          # Home End PgUp PgDn
    0x25: (0x7B,), 0x26: (0x7E,), 0x27: (0x7C,), 0x28: (0x7D,),          # Left Up Right Down
    0xBA: (0x29,), 0xBB: (0x18,), 0xBC: (0x2B,), 0xBD: (0x1B,), 0xBE: (0x2F,), 0xBF: (0x2C,),  # ; = , - . /
    0xC0: (0x32,), 0xDB: (0x21,), 0xDC: (0x2A,), 0xDD: (0x1E,), 0xDE: (0x27,),                 # ` [ \\ ] '
}
VK_TO_MAC.update({ord(c): (k,) for c, k in _LETTERS.items()})
VK_TO_MAC.update({ord(c): (k,) for c, k in _DIGITS.items()})
VK_TO_MAC.update({0x70 + i: (k,) for i, k in enumerate(_F_KEYS)})
VK_TO_MAC.update({0x60 + i: (k,) for i, k in enumerate(_KEYPAD)})

_KEY_EVENTS = (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp)


def mac_modifiers(flags: int) -> int:
    m = 0
    if flags & macos.FLAG_CONTROL:
        m |= MOD_CONTROL
    if flags & macos.FLAG_OPTION:
        m |= MOD_ALT
    if flags & macos.FLAG_SHIFT:
        m |= MOD_SHIFT
    if flags & macos.FLAG_COMMAND:
        m |= MOD_WIN
    return m


class MacHotkeyManager(HotkeyManagerBase):
    """Same interface as ``Win32HotkeyManager``. ``allow_hook`` is accepted for compatibility: on macOS every
    shortcut goes through the event tap."""

    def __init__(self, on_trigger: Callable[[str], None], allow_hook: bool = True, hook_ignores_injected: bool = True):
        self.on_trigger = on_trigger
        self.allow_hook = allow_hook
        self.hook_ignores_injected = hook_ignores_injected
        self._lock = threading.Lock()
        self._bindings: dict[str, Hotkey] = {}                 # action -> hotkey
        self._lookup: dict[tuple[int, int], str] = {}          # (mods, mac keycode) -> action
        self._swallowed: set[int] = set()                      # keycodes whose key-up must also be swallowed
        self._tap = None
        self._loop = None
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()
        self._callback = self._tap_proc                        # keep a reference for the C callback

    # ---------- public API (any thread) ----------
    def register(self, action: str, spec: str, force_hook: bool = False) -> BindingStatus:
        self.unregister(action)
        try:
            hk = parse_hotkey(spec)
        except HotkeyParseError as e:
            return BindingStatus(action, None, False, message=str(e))
        system_use = KNOWN_SYSTEM_SHORTCUTS.get(hk.key)
        if hk.key in UNOVERRIDABLE:
            return BindingStatus(action, hk, False, message=f"{hk.text} is reserved ({system_use}).")
        codes = VK_TO_MAC.get(hk.vk)
        if not codes:
            return BindingStatus(action, hk, False, message=f"{hk.text}: this key does not exist on a Mac keyboard.")
        if not self._ensure_tap():
            return BindingStatus(action, hk, False, message=(
                f"{hk.text}: TinyASR Dictation needs the Accessibility permission for global shortcuts. Allow it in "
                "System Settings → Privacy & Security → Accessibility, then press OK in Settings."))
        with self._lock:
            self._bindings[action] = hk
            for code in codes:
                self._lookup[(hk.mods, code)] = action
        note = f"{hk.text} is normally used by {system_use}; TinyASR Dictation takes it over while it runs." \
            if system_use else ""
        log.info("Hotkey %s -> %s (event tap)", hk.text, action)
        return BindingStatus(action, hk, True, "tap", note)

    def unregister(self, action: str) -> None:
        with self._lock:
            self._bindings.pop(action, None)
            self._lookup = {k: a for k, a in self._lookup.items() if a != action}

    def unregister_all(self) -> None:
        with self._lock:
            self._bindings.clear()
            self._lookup.clear()
            self._swallowed.clear()

    def close(self) -> None:
        self.unregister_all()
        if self._tap is not None:
            Quartz.CGEventTapEnable(self._tap, False)
        if self._loop is not None:
            Quartz.CFRunLoopStop(self._loop)
        if self._thread is not None:
            self._thread.join(timeout=3)
        self._tap = self._loop = self._thread = None

    # ---------- event tap ----------
    def _ensure_tap(self) -> bool:
        if self._tap is not None:
            return True
        if not macos.accessibility_trusted():
            return False
        mask = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp))
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionDefault, mask, self._callback, None)
        if tap is None:
            log.warning("CGEventTapCreate failed (Accessibility permission missing?)")
            return False
        self._tap = tap
        self._started.clear()
        self._thread = threading.Thread(target=self._run, args=(tap,), name="hotkeys", daemon=True)
        self._thread.start()
        if not self._started.wait(5):
            raise RuntimeError("Hotkey thread failed to start")
        return True

    def _run(self, tap) -> None:
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._loop, source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self._started.set()
        Quartz.CFRunLoopRun()

    def _tap_proc(self, proxy, etype, event, refcon):
        # Keep this fast: macOS disables taps that block the event stream.
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if self._tap is not None:
                    Quartz.CGEventTapEnable(self._tap, True)
                    log.info("Event tap re-enabled after %s", "timeout" if etype ==
                             Quartz.kCGEventTapDisabledByTimeout else "user input")
                return event
            if etype not in _KEY_EVENTS or not self._lookup:
                return event
            if self.hook_ignores_injected and Quartz.CGEventGetIntegerValueField(
                    event, Quartz.kCGEventSourceUserData) == macos.INJECTED_MARK:
                return event
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if etype == Quartz.kCGEventKeyUp:
                if code in self._swallowed:
                    self._swallowed.discard(code)
                    return None
                return event
            if code in self._swallowed:  # auto-repeat of a swallowed key
                return None
            action = self._lookup.get((mac_modifiers(Quartz.CGEventGetFlags(event)), code))
            if action is None:
                return event
            self._swallowed.add(code)
            if not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                self._emit(action)
            return None
        except Exception:  # never propagate into the event system
            log.exception("Event tap error")
            return event

    def _emit(self, action: str) -> None:
        try:
            self.on_trigger(action)
        except Exception:
            log.exception("Hotkey handler for %s failed", action)
