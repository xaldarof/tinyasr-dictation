"""User configuration persisted as JSON in the user data folder (see ``app.utils.paths.user_data_dir``)."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from app.utils import paths

log = logging.getLogger(__name__)

# Language codes exactly as the upstream uz.tzf model names them (tinyasr_lang), verified at runtime.
LANGUAGE_LABELS = {
    "uz-Latn": "Oʻzbekcha (lotin)",
    "uz-Cyrl": "Ўзбекча (кирилл)",
    "uz-Latin-Russian": "Oʻzbekcha + русский (aralash)",
    "en": "English",
    "auto": "Auto (all model languages, slower)",
}


# macOS: Ctrl+Cmd+Space opens Emoji & Symbols, so the Mac defaults use Ctrl+Opt (the event tap takes them over
# from the "next input source" shortcut, which most people never use).
DEFAULT_TOGGLE = "Ctrl+Opt+Space" if paths.IS_MACOS else "Ctrl+Win+Space"
DEFAULT_INSERT = "Ctrl+Opt+Enter" if paths.IS_MACOS else "Ctrl+Win+Enter"


@dataclass
class Hotkeys:
    toggle_record: str = DEFAULT_TOGGLE
    insert: str = DEFAULT_INSERT
    cancel: str = "Esc"  # only active globally while recording; in the result window via a local shortcut


def _apple_performance_cores() -> int:
    """Performance cores of an Apple Silicon Mac (M1: 4, M1 Pro/Max: 8 ...); 0 if unknown."""
    try:
        import subprocess

        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True,
                             timeout=2)
        return int(out.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


@dataclass
class Config:
    language: str = "uz-Latn"
    model: str = "uz"
    standard_latin: bool = True       # ö ğ ş ç -> oʻ gʻ sh ch
    apostrophe: str = "ascii"         # "ascii" (o') or "okina" (oʻ)
    paragraphs: bool = False          # use tinypar to insert line breaks in long dictations
    beam: int = 4                     # full-context beam width (1 = greedy, fastest)
    threads: int = 0                  # 0 = automatic
    input_device: str = ""            # device name; "" = system default
    max_record_seconds: int = 120
    auto_stop_silence_seconds: float = 0.0  # 0 = disabled
    restore_clipboard: bool = True
    allow_reserved_hotkey_override: bool = True  # keyboard hook for combos Windows reserves (e.g. Ctrl+Win+Space)
    start_with_windows: bool = True
    show_window_on_start: bool = True
    save_debug_audio: bool = False    # raw audio is NOT stored unless the user enables this
    log_level: str = "INFO"
    window_pos: list[int] = field(default_factory=list)
    hotkeys: Hotkeys = field(default_factory=Hotkeys)

    def effective_threads(self) -> int:
        if self.threads > 0:
            return self.threads
        # The engine docs: use the cores of the fastest cluster. Hybrid Intel CPUs: stay within P-cores.
        if paths.IS_MACOS:
            perf = _apple_performance_cores()
            if perf:
                return max(1, min(4, perf))
        return max(1, min(4, (os.cpu_count() or 2) // 2))

    # -- persistence --
    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or paths.config_path()
        cfg = cls()
        if not path.is_file():
            return cfg
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))  # tolerate a BOM (e.g. Notepad, PowerShell 5)
        except (OSError, ValueError) as e:
            log.warning("Ignoring unreadable config %s: %s", path, e)
            return cfg
        names = {f.name for f in fields(cls)}
        for k, v in data.items():
            if k == "hotkeys" and isinstance(v, dict):
                hk_names = {f.name for f in fields(Hotkeys)}
                cfg.hotkeys = Hotkeys(**{a: b for a, b in v.items() if a in hk_names and isinstance(b, str)})
            elif k in names:
                default = getattr(cfg, k)
                if isinstance(default, bool):
                    v = bool(v)
                elif isinstance(default, int) and not isinstance(v, bool):
                    v = int(v)
                elif isinstance(default, float):
                    v = float(v)
                setattr(cfg, k, v)
        return cfg

    def save(self, path: Path | None = None) -> None:
        path = path or paths.config_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
