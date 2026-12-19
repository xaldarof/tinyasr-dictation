"""Minimal ctypes bindings for the Windows APIs used by the app (no pywin32 dependency)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import os
import time

if os.name != "nt":  # pragma: no cover - the app is Windows-only
    raise ImportError("app.utils.win32 requires Windows")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

# ---- constants ----
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WH_KEYBOARD_LL = 13
LLKHF_INJECTED = 0x10
PM_NOREMOVE = 0
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x2
KEYEVENTF_UNICODE = 0x4
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C
VK_LSHIFT, VK_RSHIFT, VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU = 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5
VK_V = 0x56
VK_MASK = 0xE8  # unassigned VK: "masks" a Win key release so the Start menu does not open
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


# ---- structures ----
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)

# ---- prototypes ----
_protos = {
    user32: {
        "RegisterHotKey": ([W.HWND, ctypes.c_int, W.UINT, W.UINT], W.BOOL),
        "UnregisterHotKey": ([W.HWND, ctypes.c_int], W.BOOL),
        "GetMessageW": ([ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], W.BOOL),
        "PeekMessageW": ([ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT], W.BOOL),
        "PostThreadMessageW": ([W.DWORD, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        "SetWindowsHookExW": ([ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD], W.HHOOK),
        "UnhookWindowsHookEx": ([W.HHOOK], W.BOOL),
        "CallNextHookEx": ([W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM], LRESULT),
        "GetAsyncKeyState": ([ctypes.c_int], W.SHORT),
        "SendInput": ([W.UINT, ctypes.POINTER(INPUT), ctypes.c_int], W.UINT),
        "GetForegroundWindow": ([], W.HWND),
        "SetForegroundWindow": ([W.HWND], W.BOOL),
        "BringWindowToTop": ([W.HWND], W.BOOL),
        "IsWindow": ([W.HWND], W.BOOL),
        "IsWindowVisible": ([W.HWND], W.BOOL),
        "IsIconic": ([W.HWND], W.BOOL),
        "ShowWindow": ([W.HWND, ctypes.c_int], W.BOOL),
        "GetWindowThreadProcessId": ([W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
        "AttachThreadInput": ([W.DWORD, W.DWORD, W.BOOL], W.BOOL),
        "GetWindowTextW": ([W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
        "GetWindowTextLengthW": ([W.HWND], ctypes.c_int),
        "GetClassNameW": ([W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
        "GetAncestor": ([W.HWND, W.UINT], W.HWND),
        "GetGUIThreadInfo": ([W.DWORD, ctypes.POINTER(GUITHREADINFO)], W.BOOL),
        "OpenClipboard": ([W.HWND], W.BOOL),
        "CloseClipboard": ([], W.BOOL),
        "EmptyClipboard": ([], W.BOOL),
        "GetClipboardData": ([W.UINT], W.HANDLE),
        "SetClipboardData": ([W.UINT, W.HANDLE], W.HANDLE),
        "IsClipboardFormatAvailable": ([W.UINT], W.BOOL),
        "RegisterClipboardFormatW": ([W.LPCWSTR], W.UINT),
        "CountClipboardFormats": ([], ctypes.c_int),
        "GetClipboardSequenceNumber": ([], W.DWORD),
    },
    kernel32: {
        "GetCurrentThreadId": ([], W.DWORD),
        "GetModuleHandleW": ([W.LPCWSTR], W.HMODULE),
        "GlobalAlloc": ([W.UINT, ctypes.c_size_t], W.HGLOBAL),
        "GlobalLock": ([W.HGLOBAL], W.LPVOID),
        "GlobalUnlock": ([W.HGLOBAL], W.BOOL),
        "GlobalFree": ([W.HGLOBAL], W.HGLOBAL),
        "GlobalSize": ([W.HGLOBAL], ctypes.c_size_t),
        "OpenProcess": ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
        "CloseHandle": ([W.HANDLE], W.BOOL),
        "QueryFullProcessImageNameW": ([W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)], W.BOOL),
    },
}
for _dll, _fns in _protos.items():
    for _name, (_args, _res) in _fns.items():
        _f = getattr(_dll, _name)
        _f.argtypes = _args
        _f.restype = _res

assert ctypes.sizeof(INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


# ---- keyboard ----
def key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def current_modifiers() -> int:
    m = 0
    if key_down(VK_CONTROL):
        m |= MOD_CONTROL
    if key_down(VK_MENU):
        m |= MOD_ALT
    if key_down(VK_SHIFT):
        m |= MOD_SHIFT
    if key_down(VK_LWIN) or key_down(VK_RWIN):
        m |= MOD_WIN
    return m


def _key_input(vk: int, up: bool = False, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags | (KEYEVENTF_KEYUP if up else 0), time=0, dwExtraInfo=0)
    return inp


def send_keys(seq: list[tuple[int, bool]]) -> int:
    """Send (vk, is_up) events in one SendInput call. Returns the number of events inserted."""
    arr = (INPUT * len(seq))(*[_key_input(vk, up) for vk, up in seq])
    n = user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))
    return int(n)


def send_mask_key() -> None:
    send_keys([(VK_MASK, False), (VK_MASK, True)])


def wait_modifiers_released(timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if current_modifiers() == 0:
            return True
        time.sleep(0.015)
    return current_modifiers() == 0


# ---- windows ----
def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


def is_window(hwnd: int) -> bool:
    return bool(hwnd) and bool(user32.IsWindow(hwnd))


def window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd: int) -> int:
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def process_image(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = W.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def focus_window(hwnd: int, timeout: float = 1.0) -> bool:
    """Bring hwnd to the foreground. Uses AttachThreadInput to satisfy the foreground-lock rules."""
    if not is_window(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if foreground_window() == hwnd:
        return True
    cur = kernel32.GetCurrentThreadId()
    fg = foreground_window()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached = []
    try:
        for tid in {fg_tid, tgt_tid}:
            if tid and tid != cur and user32.AttachThreadInput(cur, tid, True):
                attached.append(tid)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        for tid in attached:
            user32.AttachThreadInput(cur, tid, False)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if foreground_window() == hwnd:
            return True
        time.sleep(0.01)
    # Last resort: a mask key press gives this process "last input" rights, then retry.
    send_mask_key()
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.05)
    return foreground_window() == hwnd


# ---- clipboard ----
class ClipboardError(RuntimeError):
    pass


class _Clipboard:
    def __init__(self, retries: int = 20, delay: float = 0.025):
        self.retries, self.delay = retries, delay

    def __enter__(self):
        for _ in range(self.retries):
            if user32.OpenClipboard(None):
                return self
            time.sleep(self.delay)
        raise ClipboardError("The clipboard is locked by another application")

    def __exit__(self, *exc):
        user32.CloseClipboard()


def get_clipboard_text() -> str | None:
    with _Clipboard():
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)


def clipboard_has_non_text() -> bool:
    """True if the clipboard holds data we could not restore after a paste (e.g. an image or files)."""
    with _Clipboard():
        n = user32.CountClipboardFormats()
        text_like = sum(1 for f in (CF_UNICODETEXT, 1, 7, 16) if user32.IsClipboardFormatAvailable(f))  # text, oem, locale
        return n > text_like and not user32.IsClipboardFormatAvailable(CF_UNICODETEXT)


def _alloc_global(data: bytes) -> int:
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        raise ClipboardError("GlobalAlloc failed")
    p = kernel32.GlobalLock(h)
    if not p:
        kernel32.GlobalFree(h)
        raise ClipboardError("GlobalLock failed")
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    return h


def set_clipboard_text(text: str, exclude_from_history: bool = True) -> None:
    data = text.encode("utf-16-le") + b"\x00\x00"
    with _Clipboard():
        if not user32.EmptyClipboard():
            raise ClipboardError(f"EmptyClipboard failed (error {ctypes.get_last_error()})")
        h = _alloc_global(data)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            raise ClipboardError(f"SetClipboardData failed (error {ctypes.get_last_error()})")
        if exclude_from_history:
            # Keep dictated text out of Win+V clipboard history and cloud clipboard sync.
            for fmt_name, payload in (("ExcludeClipboardContentFromMonitorProcessing", b"\x00"),
                                      ("CanIncludeInClipboardHistory", b"\x00\x00\x00\x00"),
                                      ("CanUploadToCloudClipboard", b"\x00\x00\x00\x00")):
                fmt = user32.RegisterClipboardFormatW(fmt_name)
                if fmt:
                    hh = _alloc_global(payload)
                    if not user32.SetClipboardData(fmt, hh):
                        kernel32.GlobalFree(hh)


# ---- overlay windows ----
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
HWND_TOPMOST = -1

_GetWindowLongPtrW = user32.GetWindowLongPtrW
_GetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int]
_GetWindowLongPtrW.restype = ctypes.c_ssize_t
_SetWindowLongPtrW = user32.SetWindowLongPtrW
_SetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int, ctypes.c_ssize_t]
_SetWindowLongPtrW.restype = ctypes.c_ssize_t
_SetWindowPos = user32.SetWindowPos
_SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
_SetWindowPos.restype = W.BOOL


def ex_style(hwnd: int) -> int:
    return int(_GetWindowLongPtrW(hwnd, GWL_EXSTYLE))


def set_overlay_style(hwnd: int, click_through: bool) -> None:
    """Make hwnd a passive overlay: topmost, never activated (clicks don't take focus from the app you type in), not in
    the taskbar or Alt+Tab. With click_through, mouse input goes to the window underneath as if the overlay was not
    there."""
    if not hwnd:
        return
    style = ex_style(hwnd)
    new = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW
    # Click-through needs a layered window: Qt already makes it layered for WA_TranslucentBackground. (Adding
    # WS_EX_LAYERED ourselves without layered attributes would make the window invisible.)
    new = new | WS_EX_TRANSPARENT if click_through and style & WS_EX_LAYERED else new & ~WS_EX_TRANSPARENT
    if new != style:
        _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new)
    _SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                  SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_FRAMECHANGED)
