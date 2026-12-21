"""macOS system APIs used by the app (PyObjC: Quartz, AppKit, ApplicationServices).

Counterpart of ``app.utils.win32``, with the same function names where the concepts match, so that
``app.core.text_inserter`` works on both platforms:

* "windows" are identified by the **process id** of the frontmost application (macOS activates apps, not windows);
* the clipboard is ``NSPasteboard``; text that should stay out of clipboard managers is marked with the
  ``org.nspasteboard.ConcealedType`` / ``TransientType`` conventions (the equivalent of Windows' history exclusion);
* key presses are posted with ``CGEventPost``. Posting events and the global hotkey event tap both need the
  **Accessibility** permission (System Settings → Privacy & Security → Accessibility).
"""

from __future__ import annotations

import os
import sys
import time

if sys.platform != "darwin":  # pragma: no cover
    raise ImportError("app.utils.macos requires macOS")

import AppKit  # noqa: E402
import Quartz  # noqa: E402
from ApplicationServices import (  # noqa: E402
    AXIsProcessTrusted, AXIsProcessTrustedWithOptions, AXUIElementCopyAttributeValue, AXUIElementCreateSystemWide,
    AXUIElementGetPid, kAXErrorSuccess, kAXFocusedApplicationAttribute, kAXTrustedCheckOptionPrompt,
)

# ---- virtual key codes (Carbon kVK_*) ----
VK_COMMAND, VK_SHIFT, VK_OPTION, VK_CONTROL_KEY = 0x37, 0x38, 0x3A, 0x3B
VK_RIGHT_COMMAND, VK_RIGHT_SHIFT, VK_RIGHT_OPTION, VK_RIGHT_CONTROL = 0x36, 0x3C, 0x3D, 0x3E
VK_V = 0x09
VK_RETURN, VK_KEYPAD_ENTER = 0x24, 0x4C
# The paste shortcut is Cmd+V on macOS. ``VK_CONTROL`` is the "primary shortcut modifier" for code shared with
# Windows (where it is Ctrl).
VK_CONTROL = VK_COMMAND

# ---- modifier flags ----
FLAG_SHIFT = Quartz.kCGEventFlagMaskShift
FLAG_CONTROL = Quartz.kCGEventFlagMaskControl
FLAG_OPTION = Quartz.kCGEventFlagMaskAlternate
FLAG_COMMAND = Quartz.kCGEventFlagMaskCommand
FLAGS_MODIFIERS = FLAG_SHIFT | FLAG_CONTROL | FLAG_OPTION | FLAG_COMMAND
_MODIFIER_FLAGS = {VK_COMMAND: FLAG_COMMAND, VK_RIGHT_COMMAND: FLAG_COMMAND, VK_SHIFT: FLAG_SHIFT,
                   VK_RIGHT_SHIFT: FLAG_SHIFT, VK_OPTION: FLAG_OPTION, VK_RIGHT_OPTION: FLAG_OPTION,
                   VK_CONTROL_KEY: FLAG_CONTROL, VK_RIGHT_CONTROL: FLAG_CONTROL}

# Marks events that this app posts, so the hotkey event tap can ignore them (like LLKHF_INJECTED on Windows).
INJECTED_MARK = 0x54494E59  # "TINY"

_CONCEALED = "org.nspasteboard.ConcealedType"
_TRANSIENT = "org.nspasteboard.TransientType"


class ClipboardError(RuntimeError):
    pass


# ---- permissions ----
def accessibility_trusted(prompt: bool = False) -> bool:
    """True if this process may post key events and install an active event tap.

    With ``prompt``, macOS shows its "allow accessibility" dialog (once per launch) if permission is missing.
    """
    if prompt:
        return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}))
    return bool(AXIsProcessTrusted())


def open_accessibility_settings() -> None:
    url = AppKit.NSURL.URLWithString_(
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")
    AppKit.NSWorkspace.sharedWorkspace().openURL_(url)


def open_microphone_settings() -> None:
    url = AppKit.NSURL.URLWithString_("x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone")
    AppKit.NSWorkspace.sharedWorkspace().openURL_(url)


def set_accessory_app() -> None:
    """Run as a menu-bar app: no Dock icon, no menu bar of its own, and showing a window does not activate it."""
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)


# ---- keyboard ----
def current_flags() -> int:
    return int(Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)) & FLAGS_MODIFIERS


def wait_modifiers_released(timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if current_flags() == 0:
            return True
        time.sleep(0.015)
    return current_flags() == 0


def send_keys(seq: list[tuple[int, bool]]) -> int:
    """Post (keycode, is_up) events. Modifier keys in the sequence set the flags of the keys that follow
    (Cmd down, V down, V up, Cmd up → Cmd+V). Returns the number of events posted."""
    if not accessibility_trusted():
        return 0
    # A private source state: the physical modifier keys don't leak into the events; flags are set explicitly.
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    flags = 0
    sent = 0
    for code, up in seq:
        mod = _MODIFIER_FLAGS.get(code)
        if mod:
            flags = (flags & ~mod) if up else (flags | mod)
        ev = Quartz.CGEventCreateKeyboardEvent(src, code, not up)
        if ev is None:
            break
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, INJECTED_MARK)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        sent += 1
        time.sleep(0.004)
    return sent


# ---- applications ("windows") ----
def _running_app(pid: int):
    return AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None


def foreground_window() -> int:
    """PID of the application that has keyboard focus (0 if unknown)."""
    # The Accessibility API is accurate from any thread; NSWorkspace is only updated on the main run loop.
    if AXIsProcessTrusted():
        err, app = AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), kAXFocusedApplicationAttribute, None)
        if err == kAXErrorSuccess and app is not None:
            err, pid = AXUIElementGetPid(app, None)
            if err == kAXErrorSuccess and pid:
                return int(pid)
    front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return int(front.processIdentifier()) if front is not None else 0


def window_pid(handle: int) -> int:
    return handle


def is_window(handle: int) -> bool:
    app = _running_app(handle)
    return app is not None and not app.isTerminated()


def window_title(handle: int) -> str:
    app = _running_app(handle)
    return str(app.localizedName() or "") if app is not None else ""


def window_class(handle: int) -> str:
    app = _running_app(handle)
    return str(app.bundleIdentifier() or "") if app is not None else ""


def process_image(pid: int) -> str:
    app = _running_app(pid)
    if app is None:
        return ""
    url = app.bundleURL() or app.executableURL()
    return str(url.path()) if url is not None else ""


def focus_window(handle: int, timeout: float = 1.0) -> bool:
    """Activate the application and wait until it has keyboard focus."""
    if foreground_window() == handle:
        return True
    app = _running_app(handle)
    if app is None:
        return False
    opts = AppKit.NSApplicationActivateIgnoringOtherApps if hasattr(AppKit, "NSApplicationActivateIgnoringOtherApps") \
        else 0
    app.activateWithOptions_(opts)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if foreground_window() == handle:
            return True
        time.sleep(0.02)
    return foreground_window() == handle


# ---- clipboard ----
def get_clipboard_text() -> str | None:
    try:
        pb = AppKit.NSPasteboard.generalPasteboard()
        s = pb.stringForType_(AppKit.NSPasteboardTypeString)
        return None if s is None else str(s)
    except Exception as e:  # pragma: no cover
        raise ClipboardError(str(e)) from e


def set_clipboard_text(text: str, exclude_from_history: bool = True) -> None:
    try:
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()
        types = [AppKit.NSPasteboardTypeString]
        if exclude_from_history:
            types += [_CONCEALED, _TRANSIENT]
        pb.declareTypes_owner_(types, None)
        if not pb.setString_forType_(text, AppKit.NSPasteboardTypeString):
            raise ClipboardError("NSPasteboard refused the text")
        if exclude_from_history:
            pb.setString_forType_("", _CONCEALED)
            pb.setString_forType_("", _TRANSIENT)
    except ClipboardError:
        raise
    except Exception as e:  # pragma: no cover
        raise ClipboardError(str(e)) from e


# ---- overlay window ----
def _ns_window(win_id: int):
    import objc

    view = objc.objc_object(c_void_p=win_id)  # QWidget.winId() is an NSView* on macOS
    return view.window()


def set_overlay_style(win_id: int, click_through: bool) -> None:
    """Float above other apps (also full-screen ones and on every Space); optionally let clicks pass through."""
    w = _ns_window(win_id)
    if w is None:
        return
    w.setIgnoresMouseEvents_(bool(click_through))
    w.setLevel_(AppKit.NSStatusWindowLevel)
    w.setHidesOnDeactivate_(False)
    w.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                             | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                             | AppKit.NSWindowCollectionBehaviorStationary
                             | AppKit.NSWindowCollectionBehaviorIgnoresCycle)


def own_pid() -> int:
    return os.getpid()
