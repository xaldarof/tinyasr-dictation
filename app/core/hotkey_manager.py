"""System-wide hotkeys.

Backend 1 (preferred): ``RegisterHotKey`` — the documented Windows mechanism. Fails with
ERROR_HOTKEY_ALREADY_REGISTERED (1409) when Windows or another application owns the combination.

Backend 2 (fallback, optional): a ``WH_KEYBOARD_LL`` low-level keyboard hook for combinations that Windows itself
reserves. Verified on Windows 11: both requested defaults are reserved — Ctrl+Win+Space ("switch to the previous
input language") and Ctrl+Win+Enter ("Narrator on/off") — so RegisterHotKey cannot take them. The hook intercepts
the exact combination before the shell sees it (the key press is swallowed) and sends an unassigned mask key so the
Start menu does not open when Win is released. Injected input (e.g. our own Ctrl+V) is ignored by the hook.

Everything runs on one dedicated thread with its own Win32 message loop; triggers are reported via a callback.

macOS: ``app.core.hotkey_manager_mac`` (a Quartz event tap) provides ``HotkeyManager`` with the same interface.
Shortcut specs are shared: "Win" / "Cmd" both mean the Command key there, and "Alt" / "Opt" the Option key.
"""

from __future__ import annotations

import ctypes
import logging
import queue
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from app.utils.paths import IS_MACOS, IS_WINDOWS

if IS_WINDOWS:
    import ctypes.wintypes as W

    from app.utils import win32
    from app.utils.win32 import (
        MOD_NOREPEAT, WM_APP, WM_HOTKEY, WM_KEYDOWN, WM_KEYUP, WM_QUIT, WM_SYSKEYDOWN, WM_SYSKEYUP, user32,
    )

    _WM_CMD = WM_APP + 1
    _WM_HOOK_FIRE = WM_APP + 2

log = logging.getLogger(__name__)

# Modifier bits (the RegisterHotKey values; on macOS MOD_WIN is Command and MOD_ALT is Option).
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x1, 0x2, 0x4, 0x8

_MOD_NAMES = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
              "win": MOD_WIN, "windows": MOD_WIN, "meta": MOD_WIN, "super": MOD_WIN,
              "opt": MOD_ALT, "option": MOD_ALT, "cmd": MOD_WIN, "command": MOD_WIN,
              "⌃": MOD_CONTROL, "⌥": MOD_ALT, "⇧": MOD_SHIFT, "⌘": MOD_WIN}

_KEY_NAMES: dict[str, int] = {
    "space": 0x20, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "backspace": 0x08,
    "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21,
    "pageup": 0x21, "pgdn": 0x22, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "pause": 0x13, "scrolllock": 0x91, "capslock": 0x14, "printscreen": 0x2C, "apps": 0x5D, "menu": 0x5D,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD,
    "'": 0xDE,
}
for _i in range(1, 25):
    _KEY_NAMES[f"f{_i}"] = 0x6F + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    _KEY_NAMES[_c.lower()] = ord(_c)
for _i in range(10):
    _KEY_NAMES[f"num{_i}"] = 0x60 + _i

# Shortcuts the OS reserves (RegisterHotKey fails); used to explain conflicts to the user.
_WINDOWS_SYSTEM_SHORTCUTS: dict[tuple[int, int], str] = {
    (MOD_CONTROL | MOD_WIN, 0x20): "Windows: switch to the previous input language",
    (MOD_CONTROL | MOD_WIN, 0x0D): "Windows: turn Narrator on/off",
    (MOD_CONTROL | MOD_WIN, ord("V")): "Windows: sound output quick settings",
    (MOD_WIN, 0x20): "Windows: switch input language",
    (MOD_WIN, ord("V")): "Windows: clipboard history",
    (MOD_WIN, ord("H")): "Windows: voice typing",
    (MOD_WIN, ord("L")): "Windows: lock the PC (cannot be overridden)",
    (MOD_WIN, ord("D")): "Windows: show desktop",
    (MOD_WIN, ord("E")): "Windows: File Explorer",
    (MOD_WIN, ord("R")): "Windows: Run dialog",
    (MOD_ALT, 0x09): "Windows: switch windows (cannot be overridden)",
    (MOD_CONTROL | MOD_ALT, 0x2E): "Windows: security screen (cannot be overridden)",
}
_MACOS_SYSTEM_SHORTCUTS: dict[tuple[int, int], str] = {
    (MOD_WIN, 0x20): "macOS: Spotlight",
    (MOD_CONTROL, 0x20): "macOS: select the previous input source",
    (MOD_CONTROL | MOD_ALT, 0x20): "macOS: select the next input source",
    (MOD_CONTROL | MOD_WIN, 0x20): "macOS: Emoji & Symbols",
    (MOD_WIN | MOD_ALT, 0x20): "macOS: Finder search window",
    (MOD_WIN, 0x09): "macOS: switch apps (cannot be overridden)",
    (MOD_WIN, ord("Q")): "macOS: quit the app (cannot be overridden)",
    (MOD_CONTROL | MOD_WIN, ord("Q")): "macOS: lock the screen (cannot be overridden)",
    (MOD_WIN, ord("V")): "macOS: paste",
    (MOD_WIN, ord("C")): "macOS: copy",
    (MOD_WIN, ord("X")): "macOS: cut",
}
if IS_MACOS:
    KNOWN_SYSTEM_SHORTCUTS = _MACOS_SYSTEM_SHORTCUTS
    UNOVERRIDABLE = {(MOD_WIN, 0x09), (MOD_WIN, ord("Q")), (MOD_CONTROL | MOD_WIN, ord("Q")), (MOD_WIN, ord("V")),
                     (MOD_WIN, ord("C")), (MOD_WIN, ord("X"))}
else:
    KNOWN_SYSTEM_SHORTCUTS = _WINDOWS_SYSTEM_SHORTCUTS
    UNOVERRIDABLE = {(MOD_WIN, ord("L")), (MOD_ALT, 0x09), (MOD_CONTROL | MOD_ALT, 0x2E)}


class HotkeyParseError(ValueError):
    pass


@dataclass(frozen=True)
class Hotkey:
    mods: int
    vk: int
    text: str

    @property
    def key(self) -> tuple[int, int]:
        return (self.mods, self.vk)


def parse_hotkey(spec: str) -> Hotkey:
    parts = [p.strip() for p in spec.replace(" ", "").split("+")] if spec else []
    # "Ctrl++" style: a trailing empty part means the "+" key itself — not supported, keep the error clear.
    if not parts or any(p == "" for p in parts):
        raise HotkeyParseError(f"Invalid shortcut: “{spec}”")
    mods, key = 0, None
    for p in parts:
        lp = p.lower()
        if lp in _MOD_NAMES:
            mods |= _MOD_NAMES[lp]
        elif lp in _KEY_NAMES:
            if key is not None:
                raise HotkeyParseError(f"Shortcut “{spec}” has more than one non-modifier key")
            key = _KEY_NAMES[lp]
        else:
            raise HotkeyParseError(f"Unknown key “{p}” in shortcut “{spec}”")
    if key is None:
        raise HotkeyParseError(f"Shortcut “{spec}” needs a non-modifier key")
    return Hotkey(mods, key, format_hotkey(mods, key))


def format_hotkey(mods: int, vk: int, mac: bool = IS_MACOS) -> str:
    names = []
    if mods & MOD_CONTROL:
        names.append("Ctrl")
    if mods & MOD_ALT:
        names.append("Opt" if mac else "Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    if mods & MOD_WIN:
        names.append("Cmd" if mac else "Win")
    rev = {0x20: "Space", 0x0D: "Enter", 0x1B: "Esc", 0x09: "Tab", 0x08: "Backspace", 0x2D: "Insert",
           0x2E: "Delete", 0x24: "Home", 0x23: "End", 0x21: "PgUp", 0x22: "PgDn", 0x25: "Left", 0x26: "Up",
           0x27: "Right", 0x28: "Down", 0x13: "Pause"}
    if vk in rev:
        names.append(rev[vk])
    elif 0x70 <= vk <= 0x87:
        names.append(f"F{vk - 0x6F}")
    elif 0x60 <= vk <= 0x69:
        names.append(f"Num{vk - 0x60}")
    elif 0x30 <= vk <= 0x5A:
        names.append(chr(vk))
    else:
        inv = {v: k for k, v in _KEY_NAMES.items() if len(k) == 1}
        names.append(inv.get(vk, f"VK{vk:02X}"))
    return "+".join(names)


@dataclass
class BindingStatus:
    action: str
    hotkey: Optional[Hotkey]
    ok: bool
    backend: str = ""     # "native" | "hook" | ""
    message: str = ""     # explanation shown to the user (conflicts, overrides)


class HotkeyManagerBase:
    """Shared by the Windows and macOS backends (subclasses implement register / unregister / close)."""

    def register(self, action: str, spec: str, force_hook: bool = False) -> BindingStatus:
        raise NotImplementedError

    def unregister_all(self) -> None:
        raise NotImplementedError

    def set_bindings(self, bindings: dict[str, str]) -> list[BindingStatus]:
        """Replace all bindings. Duplicates are reported as conflicts."""
        self.unregister_all()
        statuses, seen = [], {}
        for action, spec in bindings.items():
            try:
                hk = parse_hotkey(spec)
            except HotkeyParseError as e:
                statuses.append(BindingStatus(action, None, False, message=str(e)))
                continue
            if hk.key in seen:
                statuses.append(BindingStatus(action, hk, False,
                                              message=f"{hk.text} is already used for “{seen[hk.key]}”"))
                continue
            seen[hk.key] = action
            statuses.append(self.register(action, spec))
        return statuses


class Win32HotkeyManager(HotkeyManagerBase):
    def __init__(self, on_trigger: Callable[[str], None], allow_hook: bool = True, hook_ignores_injected: bool = True):
        self.on_trigger = on_trigger
        self.allow_hook = allow_hook
        self.hook_ignores_injected = hook_ignores_injected
        self._cmds: "queue.Queue[tuple]" = queue.Queue()
        self._tid = 0
        self._ready = threading.Event()
        self._ids: dict[int, str] = {}                     # native hotkey id -> action
        self._native: dict[str, int] = {}                  # action -> id
        self._hooked: dict[str, Hotkey] = {}               # action -> hotkey handled by the LL hook
        self._actions: list[str] = []                      # index <-> action for hook messages
        self._swallowed: set[int] = set()                  # vks whose key-up must also be swallowed
        self._hook = None
        self._hook_proc = win32.HOOKPROC(self._ll_proc)    # keep a reference: must outlive the hook
        self._next_id = 1
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("Hotkey thread failed to start")

    # ---------- public API (any thread; synchronous) ----------
    def register(self, action: str, spec: str, force_hook: bool = False) -> BindingStatus:
        return self._call("register", action, spec, force_hook)

    def unregister(self, action: str) -> None:
        self._call("unregister", action)

    def unregister_all(self) -> None:
        self._call("unregister_all")

    def close(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(timeout=3)
            self._tid = 0

    # ---------- thread internals ----------
    def _call(self, *cmd):
        done = threading.Event()
        box: list = []
        self._cmds.put((cmd, box, done))
        user32.PostThreadMessageW(self._tid, _WM_CMD, 0, 0)
        if not done.wait(5):
            raise RuntimeError("Hotkey thread did not respond")
        if box and isinstance(box[0], BaseException):
            raise box[0]
        return box[0] if box else None

    def _run(self) -> None:
        msg = W.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, win32.PM_NOREMOVE)  # create the message queue
        self._tid = win32.kernel32.GetCurrentThreadId()
        self._ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    action = self._ids.get(int(msg.wParam))
                    if action:
                        self._emit(action)
                elif msg.message == _WM_HOOK_FIRE:
                    idx = int(msg.wParam)
                    if 0 <= idx < len(self._actions):
                        self._emit(self._actions[idx])
                elif msg.message == _WM_CMD:
                    self._drain_commands()
        finally:
            self._do_unregister_all()

    def _emit(self, action: str) -> None:
        try:
            self.on_trigger(action)
        except Exception:
            log.exception("Hotkey handler for %s failed", action)

    def _drain_commands(self) -> None:
        while True:
            try:
                cmd, box, done = self._cmds.get_nowait()
            except queue.Empty:
                return
            try:
                name, *args = cmd
                if name == "register":
                    box.append(self._do_register(*args))
                elif name == "unregister":
                    self._do_unregister(*args)
                elif name == "unregister_all":
                    self._do_unregister_all()
            except BaseException as e:  # deliver to caller
                box.append(e)
            finally:
                done.set()

    def _do_register(self, action: str, spec: str, force_hook: bool) -> BindingStatus:
        self._do_unregister(action)
        try:
            hk = parse_hotkey(spec)
        except HotkeyParseError as e:
            return BindingStatus(action, None, False, message=str(e))
        system_use = KNOWN_SYSTEM_SHORTCUTS.get(hk.key)
        if hk.key in UNOVERRIDABLE:
            return BindingStatus(action, hk, False, message=f"{hk.text} is reserved ({system_use}).")
        if not force_hook:
            hid = self._next_id
            self._next_id += 1
            if user32.RegisterHotKey(None, hid, hk.mods | MOD_NOREPEAT, hk.vk):
                self._ids[hid] = action
                self._native[action] = hid
                log.info("Hotkey %s -> %s (RegisterHotKey)", hk.text, action)
                return BindingStatus(action, hk, True, "native")
            err = ctypes.get_last_error()
            owner = system_use or "another application or Windows"
            if not self.allow_hook:
                return BindingStatus(action, hk, False, message=(
                    f"{hk.text} is already in use by {owner} (error {err}). Choose another shortcut, or enable "
                    "“Override shortcuts reserved by Windows” in Settings."))
            note = f"{hk.text} is reserved by {owner}; TinyASR Dictation intercepts it while running."
        else:
            note = f"{hk.text} handled by the keyboard hook."
        if not self._ensure_hook():
            return BindingStatus(action, hk, False, message=f"{hk.text}: could not install keyboard hook "
                                                            f"(error {ctypes.get_last_error()}).")
        self._hooked[action] = hk
        if action not in self._actions:
            self._actions.append(action)
        log.info("Hotkey %s -> %s (keyboard hook). %s", hk.text, action, note)
        return BindingStatus(action, hk, True, "hook", note)

    def _do_unregister(self, action: str) -> None:
        hid = self._native.pop(action, None)
        if hid is not None:
            user32.UnregisterHotKey(None, hid)
            self._ids.pop(hid, None)
        self._hooked.pop(action, None)
        if not self._hooked:
            self._remove_hook()

    def _do_unregister_all(self) -> None:
        for action in list(self._native) + list(self._hooked):
            self._do_unregister(action)

    def _ensure_hook(self) -> bool:
        if self._hook:
            return True
        self._hook = user32.SetWindowsHookExW(win32.WH_KEYBOARD_LL, self._hook_proc,
                                              win32.kernel32.GetModuleHandleW(None), 0)
        return bool(self._hook)

    def _remove_hook(self) -> None:
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None
            self._swallowed.clear()

    def _ll_proc(self, code: int, wparam: int, lparam: int) -> int:
        # Keep this fast: Windows silently removes slow low-level hooks.
        try:
            if code == 0 and self._hooked:
                kb = ctypes.cast(lparam, ctypes.POINTER(win32.KBDLLHOOKSTRUCT)).contents
                injected = bool(kb.flags & win32.LLKHF_INJECTED)
                if not (injected and self.hook_ignores_injected):
                    vk = kb.vkCode
                    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        if vk in self._swallowed:
                            return 1  # auto-repeat of a swallowed key
                        mods = win32.current_modifiers()
                        for action, hk in self._hooked.items():
                            if hk.vk == vk and hk.mods == mods:
                                self._swallowed.add(vk)
                                if mods & MOD_WIN:
                                    win32.send_mask_key()  # prevent the Start menu on Win release
                                user32.PostThreadMessageW(self._tid, _WM_HOOK_FIRE, self._actions.index(action), 0)
                                return 1
                    elif wparam in (WM_KEYUP, WM_SYSKEYUP) and vk in self._swallowed:
                        self._swallowed.discard(vk)
                        return 1
        except Exception:  # never propagate into Windows
            log.exception("Keyboard hook error")
        return user32.CallNextHookEx(None, code, wparam, lparam)


if IS_MACOS:
    from app.core.hotkey_manager_mac import MacHotkeyManager as HotkeyManager  # noqa: E402,F401
else:
    HotkeyManager = Win32HotkeyManager
