"""Start with Windows via HKCU\\...\\Run (per-user, no admin rights)."""

from __future__ import annotations

import logging
import sys
import winreg

from app.utils import paths

log = logging.getLogger(__name__)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = paths.APP_ID


def command() -> str:
    return f'"{sys.executable}" --background'


def is_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE)
            return bool(v)
    except OSError:
        return False


def apply(enabled: bool) -> None:
    """Only the packaged .exe registers itself; running from source never touches the registry."""
    if not paths.is_frozen():
        log.debug("Autostart not applied when running from source")
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
            else:
                try:
                    winreg.DeleteValue(k, VALUE)
                except FileNotFoundError:
                    pass
    except OSError as e:
        log.warning("Could not update autostart: %s", e)
