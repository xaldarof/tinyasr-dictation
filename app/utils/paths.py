"""Filesystem locations. Everything user-specific lives under %LOCALAPPDATA%\\TinyASRDictation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "TinyASR Dictation"
APP_ID = "TinyASRDictation"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory that contains the ``app`` package resources (source tree or PyInstaller bundle)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def native_dir() -> Path:
    return resource_root() / "app" / "engine" / "native"


def dll_path() -> Path:
    override = os.environ.get("TINYASR_DLL")
    return Path(override) if override else native_dir() / "tinyasr.dll"


def bundled_models_dir() -> Path:
    """Models shipped with the app (read-only)."""
    return resource_root() / "app" / "engine" / "models"


def user_data_dir() -> Path:
    override = os.environ.get("TINYASR_DICTATION_HOME")
    if override:
        base = Path(override)
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_ID
    base.mkdir(parents=True, exist_ok=True)
    return base


def user_models_dir() -> Path:
    d = user_data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    d = user_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_path() -> Path:
    return user_data_dir() / "config.json"


def debug_audio_dir() -> Path:
    d = user_data_dir() / "debug_audio"
    d.mkdir(parents=True, exist_ok=True)
    return d
