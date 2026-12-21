"""Start at sign-in.

* Windows: HKCU\\...\\Run (per-user, no admin rights).
* macOS: a LaunchAgent in ~/Library/LaunchAgents (per-user, no admin rights).

Only the packaged app registers itself; running from source never touches the registry / LaunchAgents.
"""

from __future__ import annotations

import logging
import os
import plistlib
import sys
from pathlib import Path

from app.utils import paths

log = logging.getLogger(__name__)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = paths.APP_ID


def command() -> str:
    return f'"{sys.executable}" --background'


# ---------------------------------------------------------------- macOS
def launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{paths.BUNDLE_ID}.plist"


def _program_arguments() -> list[str]:
    exe = Path(sys.executable)
    app_bundle = next((p for p in exe.parents if p.suffix == ".app"), None)
    if app_bundle is not None:
        # "open" starts it as a normal app (correct permissions identity, no second instance).
        return ["/usr/bin/open", "-a", str(app_bundle), "--args", "--background"]
    return [str(exe), "--background"]


def _mac_is_enabled() -> bool:
    return launch_agent_path().is_file()


def _mac_apply(enabled: bool) -> None:
    path = launch_agent_path()
    try:
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {"Label": paths.BUNDLE_ID, "ProgramArguments": _program_arguments(), "RunAtLoad": True,
                    "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"}
            tmp = path.with_suffix(".tmp")
            with open(tmp, "wb") as f:
                plistlib.dump(data, f)
            os.replace(tmp, path)
        elif path.exists():
            path.unlink()
    except OSError as e:
        log.warning("Could not update autostart: %s", e)


# ---------------------------------------------------------------- Windows
def _win_is_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE)
            return bool(v)
    except OSError:
        return False


def _win_apply(enabled: bool) -> None:
    import winreg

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


# ---------------------------------------------------------------- public API
def is_enabled() -> bool:
    return _mac_is_enabled() if paths.IS_MACOS else _win_is_enabled()


def apply(enabled: bool) -> None:
    """Only the packaged app registers itself; running from source never touches the system."""
    if not paths.is_frozen():
        log.debug("Autostart not applied when running from source")
        return
    (_mac_apply if paths.IS_MACOS else _win_apply)(enabled)
