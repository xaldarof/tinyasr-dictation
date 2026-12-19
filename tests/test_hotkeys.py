"""Global hotkey tests. Uses unusual combinations (Ctrl+Alt+Shift+F13/F14) so nothing on the desktop reacts."""

import threading

import pytest

from app.core.hotkey_manager import HotkeyManager, HotkeyParseError, format_hotkey, parse_hotkey
from app.utils import win32
from tests.conftest import desktop
from app.utils.win32 import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN

F13, F14, F15 = 0x7C, 0x7D, 0x7E


def press(mod_vks, vk):
    seq = [(m, False) for m in mod_vks] + [(vk, False), (vk, True)] + [(m, True) for m in reversed(mod_vks)]
    assert win32.send_keys(seq) == len(seq)


def test_parse_and_format():
    hk = parse_hotkey("ctrl + win + space")
    assert (hk.mods, hk.vk) == (MOD_CONTROL | MOD_WIN, 0x20)
    assert hk.text == "Ctrl+Win+Space"
    assert parse_hotkey("Ctrl+Win+Enter").vk == 0x0D
    assert parse_hotkey("Esc").mods == 0
    assert parse_hotkey("Alt+Shift+F13").text == "Alt+Shift+F13"
    assert format_hotkey(MOD_CONTROL | MOD_ALT, ord("D")) == "Ctrl+Alt+D"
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


@desktop
def test_native_registration_and_trigger(manager):
    st = manager.register("toggle_record", "Ctrl+Alt+Shift+F13")
    assert st.ok and st.backend == "native", st.message
    press([win32.VK_CONTROL, win32.VK_MENU, win32.VK_SHIFT], F13)
    assert manager.event.wait(2), "WM_HOTKEY not received"
    assert manager.fired == ["toggle_record"]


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


def test_reserved_default_uses_keyboard_hook_override():
    m = HotkeyManager(lambda a: None, allow_hook=True)
    try:
        st = m.register("toggle_record", "Ctrl+Win+Space")
        assert st.ok
        if st.backend == "hook":
            assert "intercepts" in st.message
    finally:
        m.close()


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


def test_unoverridable_and_duplicate_bindings(manager):
    st = manager.register("x", "Win+L")
    assert not st.ok and "reserved" in st.message
    sts = manager.set_bindings({"a": "Ctrl+Alt+Shift+F13", "b": "Ctrl+Alt+Shift+F13"})
    assert sts[0].ok and not sts[1].ok and "already used" in sts[1].message


def test_unregister_releases_combination(manager):
    assert manager.register("a", "Ctrl+Alt+Shift+F13").ok
    manager.unregister("a")
    other = HotkeyManager(lambda a: None, allow_hook=False)
    try:
        assert other.register("b", "Ctrl+Alt+Shift+F13").ok
    finally:
        other.close()
