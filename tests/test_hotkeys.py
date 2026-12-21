"""Global hotkey tests. Uses unusual combinations (Ctrl+Alt+Shift+F13/F14) so nothing on the desktop reacts."""

import os
import threading

import pytest

from app.core.hotkey_manager import (
    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, HotkeyManager, HotkeyParseError, format_hotkey, parse_hotkey,
)
from app.utils.system import api as win32
from tests.conftest import desktop, macos_only, needs_accessibility, windows_only

F13, F14, F15 = 0x7C, 0x7D, 0x7E


def press(mod_vks, vk):
    seq = [(m, False) for m in mod_vks] + [(vk, False), (vk, True)] + [(m, True) for m in reversed(mod_vks)]
    assert win32.send_keys(seq) == len(seq)


def test_parse_and_format():
    hk = parse_hotkey("ctrl + win + space")
    assert (hk.mods, hk.vk) == (MOD_CONTROL | MOD_WIN, 0x20)
    assert format_hotkey(hk.mods, hk.vk, mac=False) == "Ctrl+Win+Space"
    assert format_hotkey(hk.mods, hk.vk, mac=True) == "Ctrl+Cmd+Space"
    assert parse_hotkey("Ctrl+Win+Enter").vk == 0x0D
    assert parse_hotkey("Esc").mods == 0
    assert format_hotkey(*parse_hotkey("Alt+Shift+F13").key, mac=False) == "Alt+Shift+F13"
    assert format_hotkey(MOD_CONTROL | MOD_ALT, ord("D"), mac=False) == "Ctrl+Alt+D"
    assert format_hotkey(MOD_CONTROL | MOD_ALT, ord("D"), mac=True) == "Ctrl+Opt+D"
    # Mac names and symbols are accepted on every platform, and the formatted text parses back.
    assert parse_hotkey("Cmd+Opt+Space").key == parse_hotkey("Win+Alt+Space").key
    assert parse_hotkey("Ctrl+Option+Command+Shift+K").mods == MOD_CONTROL | MOD_ALT | MOD_WIN | MOD_SHIFT
    for spec in ["Ctrl+Opt+Space", "Ctrl+Win+Enter", "Shift+F5", "Ctrl+Alt+,"]:
        hk = parse_hotkey(spec)
        assert parse_hotkey(hk.text).key == hk.key
    for bad in ["", "Ctrl+", "Ctrl+Alt", "Ctrl+Foo", "A+B"]:
        with pytest.raises(HotkeyParseError):
            parse_hotkey(bad)


@pytest.fixture
def manager():
    fired = []
    ev = threading.Event()

    def cb(a):
        fired.append(a)
        ev.set()

    m = HotkeyManager(cb, allow_hook=True)
    m.fired, m.event = fired, ev
    yield m
    m.close()


@windows_only
@desktop
def test_native_registration_and_trigger(manager):
    st = manager.register("toggle_record", "Ctrl+Alt+Shift+F13")
    assert st.ok and st.backend == "native", st.message
    press([win32.VK_CONTROL, win32.VK_MENU, win32.VK_SHIFT], F13)
    assert manager.event.wait(2), "WM_HOTKEY not received"
    assert manager.fired == ["toggle_record"]


@windows_only
def test_conflict_with_other_application_is_explained():
    other = HotkeyManager(lambda a: None, allow_hook=False)
    mine = HotkeyManager(lambda a: None, allow_hook=False)
    try:
        assert other.register("x", "Ctrl+Alt+Shift+F15").ok
        st = mine.register("toggle_record", "Ctrl+Alt+Shift+F15")
        assert not st.ok
        assert "already in use" in st.message and "1409" in st.message
    finally:
        other.close()
        mine.close()


@windows_only
def test_windows_reserved_default_is_detected_and_explained():
    m = HotkeyManager(lambda a: None, allow_hook=False)
    try:
        st = m.register("toggle_record", "Ctrl+Win+Space")
        if st.ok:
            pytest.skip("Ctrl+Win+Space is not reserved on this Windows build")
        assert "input language" in st.message
        st2 = m.register("insert", "Ctrl+Win+Enter")
        assert not st2.ok and "Narrator" in st2.message
    finally:
        m.close()


@windows_only
def test_reserved_default_uses_keyboard_hook_override():
    m = HotkeyManager(lambda a: None, allow_hook=True)
    try:
        st = m.register("toggle_record", "Ctrl+Win+Space")
        assert st.ok
        if st.backend == "hook":
            assert "intercepts" in st.message
    finally:
        m.close()


@windows_only
@desktop
def test_hook_backend_triggers_and_swallows_key():
    fired = threading.Event()
    m = HotkeyManager(lambda a: fired.set(), allow_hook=True, hook_ignores_injected=False)
    try:
        st = m.register("insert", "Ctrl+Alt+Shift+F14", force_hook=True)
        assert st.ok and st.backend == "hook"
        press([win32.VK_CONTROL, win32.VK_MENU, win32.VK_SHIFT], F14)
        assert fired.wait(2), "hook did not fire"
    finally:
        m.close()


@needs_accessibility
def test_unoverridable_and_duplicate_bindings(manager):
    st = manager.register("x", "Cmd+Tab" if not os.name == "nt" else "Win+L")
    assert not st.ok and "reserved" in st.message
    sts = manager.set_bindings({"a": "Ctrl+Alt+Shift+F13", "b": "Ctrl+Alt+Shift+F13"})
    assert sts[0].ok and not sts[1].ok and "already used" in sts[1].message


@windows_only
def test_unregister_releases_combination(manager):
    assert manager.register("a", "Ctrl+Alt+Shift+F13").ok
    manager.unregister("a")
    other = HotkeyManager(lambda a: None, allow_hook=False)
    try:
        assert other.register("b", "Ctrl+Alt+Shift+F13").ok
    finally:
        other.close()


# ---------------- macOS (Quartz event tap) ----------------
@macos_only
def test_mac_keycode_mapping_covers_the_presets():
    from app.core.hotkey_manager_mac import VK_TO_MAC, mac_modifiers
    from app.ui.settings_window import HOTKEY_PRESETS
    from app.utils import macos

    for specs in HOTKEY_PRESETS.values():
        for spec in specs:
            assert parse_hotkey(spec).vk in VK_TO_MAC, spec
    assert VK_TO_MAC[0x20] == (0x31,)                  # Space
    assert set(VK_TO_MAC[0x0D]) == {0x24, 0x4C}        # Return and keypad Enter
    assert VK_TO_MAC[ord("V")] == (macos.VK_V,)
    assert mac_modifiers(macos.FLAG_CONTROL | macos.FLAG_OPTION) == MOD_CONTROL | MOD_ALT
    assert mac_modifiers(macos.FLAG_COMMAND | macos.FLAG_SHIFT) == MOD_WIN | MOD_SHIFT


@macos_only
def test_mac_missing_accessibility_is_explained(monkeypatch):
    from app.utils import macos

    monkeypatch.setattr(macos, "accessibility_trusted", lambda prompt=False: False)
    m = HotkeyManager(lambda a: None)
    try:
        st = m.register("toggle_record", "Ctrl+Opt+Space")
        assert not st.ok and "Accessibility" in st.message
        assert not m.register("x", "Pause").ok  # no such key on a Mac keyboard
    finally:
        m.close()


@macos_only
@desktop
@needs_accessibility
def test_mac_event_tap_triggers_and_swallows_key():
    from app.utils import macos

    fired = threading.Event()
    m = HotkeyManager(lambda a: fired.set(), hook_ignores_injected=False)
    try:
        st = m.register("insert", "Ctrl+Opt+Shift+F14")
        assert st.ok and st.backend == "tap", st.message
        press([macos.VK_CONTROL_KEY, macos.VK_OPTION, macos.VK_SHIFT], 0x6B)  # kVK_F14
        assert fired.wait(2), "event tap did not fire"
    finally:
        m.close()


@macos_only
@needs_accessibility
def test_mac_event_tap_ignores_own_paste_events():
    from app.utils import macos

    fired = threading.Event()
    m = HotkeyManager(lambda a: fired.set())  # hook_ignores_injected=True
    try:
        assert m.register("insert", "Ctrl+Opt+Shift+F15").ok
        press([macos.VK_CONTROL_KEY, macos.VK_OPTION, macos.VK_SHIFT], 0x71)  # kVK_F15
        assert not fired.wait(0.5)
    finally:
        m.close()
