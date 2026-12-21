"""Filesystem locations.

User data lives under %LOCALAPPDATA%\\TinyASRDictation on Windows and ~/Library/Application Support/TinyASRDictation
on macOS.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "TinyASR Dictation"
APP_ID = "TinyASRDictation"
BUNDLE_ID = "uz.tinyasr.dictation"  # macOS bundle identifier / LaunchAgent label

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

# Native engine file name per platform.
LIBRARY_NAME = "tinyasr.dll" if IS_WINDOWS else ("libtinyasr.dylib" if IS_MACOS else "libtinyasr.so")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory that contains the ``app`` package resources (source tree or PyInstaller bundle)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        exe_dir = Path(sys.executable).parent
        if IS_MACOS and exe_dir.name == "MacOS":  # .app bundle: resources live in Contents/Resources
            return exe_dir.parent / "Resources"
        return exe_dir
    return Path(__file__).resolve().parents[2]


def native_dir() -> Path:
    return resource_root() / "app" / "engine" / "native"


def dll_path() -> Path:
    override = os.environ.get("TINYASR_DLL")
    return Path(override) if override else native_dir() / LIBRARY_NAME


def bundled_models_dir() -> Path:
    """Models shipped with the app (read-only)."""
    return resource_root() / "app" / "engine" / "models"


def user_data_dir() -> Path:
    override = os.environ.get("TINYASR_DICTATION_HOME")
    if override:
        base = Path(override)
    elif IS_MACOS:
        base = Path.home() / "Library" / "Application Support" / APP_ID
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_ID
    base.mkdir(parents=True, exist_ok=True)
    return base


def user_models_dir() -> Path:
    d = user_data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    d = (Path.home() / "Library" / "Logs" / APP_ID) if IS_MACOS and "TINYASR_DICTATION_HOME" not in os.environ \
        else user_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_path() -> Path:
    return user_data_dir() / "config.json"


def debug_audio_dir() -> Path:
    d = user_data_dir() / "debug_audio"
    d.mkdir(parents=True, exist_ok=True)
    return d
