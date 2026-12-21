"""Settings dialog."""

from __future__ import annotations

import copy
import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from app.config import LANGUAGE_LABELS, Config
from app.core import audio_recorder
from app.core.hotkey_manager import HotkeyParseError, parse_hotkey
from app.ui import theme
from app.utils import paths

if paths.IS_MACOS:
    HOTKEY_PRESETS = {
        "toggle_record": ["Ctrl+Opt+Space", "Ctrl+Shift+Space", "Opt+Space", "Cmd+Shift+D", "F5", "F13"],
        "insert": ["Ctrl+Opt+Enter", "Ctrl+Shift+Enter", "Opt+Enter", "Cmd+Shift+I", "F6", "F14"],
        "cancel": ["Esc", "Ctrl+Opt+Esc", "Ctrl+Opt+X"],
    }
else:
    HOTKEY_PRESETS = {
        "toggle_record": ["Ctrl+Win+Space", "Ctrl+Alt+Space", "Ctrl+Shift+Space", "Ctrl+Alt+D", "F9", "Pause"],
        "insert": ["Ctrl+Win+Enter", "Ctrl+Alt+Enter", "Ctrl+Shift+Enter", "Ctrl+Alt+I", "F10"],
        "cancel": ["Esc", "Ctrl+Alt+Esc", "Ctrl+Alt+X"],
    }
ACTION_LABELS = {"toggle_record": "Start / stop recording", "insert": "Insert recognized text",
                 "cancel": "Cancel (while recording)"}


class SettingsWindow(QDialog):
    saved = Signal(object)  # Config

    def __init__(self, config: Config, languages: list[str], hotkey_notes: dict[str, str] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("TinyASR Dictation — Settings")
        self.setWindowIcon(theme.mic_icon())
        self.setMinimumWidth(520)
        self.cfg = copy.deepcopy(config)
        tabs = QTabWidget()

        # ---- General ----
        g = QWidget()
        gf = QFormLayout(g)
        self.language = QComboBox()
        for code in (languages or ["uz-Latn", "uz-Cyrl", "uz-Latin-Russian", "en"]) + ["auto"]:
            self.language.addItem(LANGUAGE_LABELS.get(code, code), code)
        self.language.setCurrentIndex(max(0, self.language.findData(self.cfg.language)))
        system = "macOS" if paths.IS_MACOS else "Windows"
        self.start_with_windows = QCheckBox(f"Start TinyASR Dictation when I sign in to {system}")
        self.start_with_windows.setChecked(self.cfg.start_with_windows)
        if not paths.is_frozen():
            build = ".app" if paths.IS_MACOS else ".exe"
            self.start_with_windows.setToolTip(f"Applies to the installed {build} build only (not when run from "
                                               "source).")
        self.show_on_start = QCheckBox("Show the dictation window on start")
        self.show_on_start.setChecked(self.cfg.show_window_on_start)
        gf.addRow("Language:", self.language)
        gf.addRow(self.start_with_windows)
        gf.addRow(self.show_on_start)
        tabs.addTab(g, "General")

        # ---- Recognition ----
        r = QWidget()
        rf = QFormLayout(r)
        self.standard_latin = QCheckBox("Standard Uzbek Latin spelling (ö ğ ş ç → oʻ gʻ sh ch)")
        self.standard_latin.setChecked(self.cfg.standard_latin)
        self.apostrophe = QComboBox()
        self.apostrophe.addItem("o'  (ASCII apostrophe)", "ascii")
        self.apostrophe.addItem("oʻ  (official ʻ U+02BB)", "okina")
        self.apostrophe.setCurrentIndex(max(0, self.apostrophe.findData(self.cfg.apostrophe)))
        self.paragraphs = QCheckBox("Split long dictations into paragraphs (tinypar model)")
        self.paragraphs.setChecked(self.cfg.paragraphs)
        self.beam = QSpinBox()
        self.beam.setRange(1, 8)
        self.beam.setValue(self.cfg.beam)
        self.beam.setToolTip("Beam width of the full-context pass. 1 = fastest (greedy), 4 = default (more accurate)")
        self.threads = QSpinBox()
        self.threads.setRange(0, max(1, os.cpu_count() or 1))
        self.threads.setSpecialValueText(f"Automatic ({self.cfg.effective_threads()})" if self.cfg.threads == 0
                                         else "Automatic")
        self.threads.setValue(self.cfg.threads)
        rf.addRow(self.standard_latin)
        rf.addRow("Apostrophe:", self.apostrophe)
        rf.addRow(self.paragraphs)
        rf.addRow("Beam width:", self.beam)
        rf.addRow("CPU threads:", self.threads)
        tabs.addTab(r, "Recognition")

        # ---- Audio ----
        a = QWidget()
        af = QFormLayout(a)
        self.device = QComboBox()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self._fill_devices)
        drow = QHBoxLayout()
        drow.addWidget(self.device, 1)
        drow.addWidget(refresh)
        self.device_msg = QLabel()
        self.device_msg.setObjectName("Muted")
        self.max_seconds = QSpinBox()
        self.max_seconds.setRange(5, 900)
        self.max_seconds.setSuffix(" s")
        self.max_seconds.setValue(self.cfg.max_record_seconds)
        self.auto_stop = QDoubleSpinBox()
        self.auto_stop.setRange(0, 10)
        self.auto_stop.setSingleStep(0.5)
        self.auto_stop.setSuffix(" s")
        self.auto_stop.setSpecialValueText("Off")
        self.auto_stop.setValue(self.cfg.auto_stop_silence_seconds)
        af.addRow("Microphone:", drow)
        af.addRow("", self.device_msg)
        af.addRow("Maximum recording:", self.max_seconds)
        af.addRow("Auto-stop after silence:", self.auto_stop)
        tabs.addTab(a, "Audio")
        self._fill_devices()

        # ---- Hotkeys ----
        h = QWidget()
        hl = QVBoxLayout(h)
        hf = QFormLayout()
        self.hotkey_edits: dict[str, QComboBox] = {}
        notes = hotkey_notes or {}
        for action in ("toggle_record", "insert", "cancel"):
            box = QComboBox()
            box.setEditable(True)
            box.addItems(HOTKEY_PRESETS[action])
            box.setCurrentText(getattr(self.cfg.hotkeys, action))
            self.hotkey_edits[action] = box
            hf.addRow(ACTION_LABELS[action] + ":", box)
            if notes.get(action):
                n = QLabel(notes[action])
                n.setWordWrap(True)
                n.setObjectName("Muted")
                hf.addRow("", n)
        self.allow_override = QCheckBox("Override shortcuts reserved by Windows (uses a keyboard hook)")
        self.allow_override.setChecked(self.cfg.allow_reserved_hotkey_override)
        self.allow_override.setToolTip("Ctrl+Win+Space (input language) and Ctrl+Win+Enter (Narrator) are reserved by "
                                       "Windows. With this option, TinyASR Dictation takes them over while it runs.")
        if paths.IS_MACOS:
            self.allow_override.setVisible(False)  # macOS: every shortcut goes through the event tap
            hint = QLabel("Type a shortcut such as Ctrl+Opt+Space, or pick one from the list. "
                          "Modifiers: Ctrl, Opt, Shift, Cmd. Global shortcuts need the Accessibility permission "
                          "(System Settings → Privacy & Security → Accessibility).")
        else:
            hint = QLabel("Type a shortcut such as Ctrl+Alt+Space, or pick one from the list. "
                          "Modifiers: Ctrl, Alt, Shift, Win.")
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        self.hotkey_error = QLabel()
        self.hotkey_error.setStyleSheet(f"color: {theme.ERROR};")
        self.hotkey_error.setWordWrap(True)
        hl.addLayout(hf)
        hl.addWidget(self.allow_override)
        hl.addWidget(hint)
        hl.addWidget(self.hotkey_error)
        hl.addStretch(1)
        tabs.addTab(h, "Hotkeys")

        # ---- Privacy & advanced ----
        p = QWidget()
        pf = QFormLayout(p)
        self.restore_clipboard = QCheckBox("Restore my previous clipboard text after inserting")
        self.restore_clipboard.setChecked(self.cfg.restore_clipboard)
        self.debug_audio = QCheckBox("Save recordings for debugging (off by default; stored locally only)")
        self.debug_audio.setChecked(self.cfg.save_debug_audio)
        self.log_level = QComboBox()
        self.log_level.addItems(["INFO", "DEBUG", "WARNING"])
        self.log_level.setCurrentText(self.cfg.log_level)
        open_logs = QPushButton("Open data folder")
        open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.user_data_dir()))))
        privacy = QLabel("TinyASR Dictation works fully offline: no cloud services, no telemetry, no audio uploads. "
                         "Network access is used only when you download models.")
        privacy.setWordWrap(True)
        privacy.setObjectName("Muted")
        pf.addRow(self.restore_clipboard)
        pf.addRow(self.debug_audio)
        pf.addRow("Log level:", self.log_level)
        pf.addRow(open_logs)
        pf.addRow(privacy)
        tabs.addTab(p, "Privacy")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    def _fill_devices(self) -> None:
        self.device.clear()
        self.device.addItem("System default microphone", "")
        try:
            devs = audio_recorder.list_input_devices()
            for d in devs:
                self.device.addItem(d.name + ("  (default)" if d.is_default else ""), d.name)
            self.device_msg.setText("" if devs else "No microphone detected.")
        except audio_recorder.AudioError as e:
            self.device_msg.setText(str(e))
        idx = self.device.findData(self.cfg.input_device)
        if idx < 0 and self.cfg.input_device:
            self.device.addItem(f"{self.cfg.input_device} (not connected)", self.cfg.input_device)
            idx = self.device.count() - 1
        self.device.setCurrentIndex(max(0, idx))

    def _save(self) -> None:
        specs = {}
        for action, box in self.hotkey_edits.items():
            try:
                specs[action] = parse_hotkey(box.currentText()).text
            except HotkeyParseError as e:
                self.hotkey_error.setText(f"{ACTION_LABELS[action]}: {e}")
                return
        if len({parse_hotkey(s).key for s in specs.values()}) < len(specs):
            self.hotkey_error.setText("Each action needs a different shortcut.")
            return
        c = self.cfg
        c.language = self.language.currentData()
        c.start_with_windows = self.start_with_windows.isChecked()
        c.show_window_on_start = self.show_on_start.isChecked()
        c.standard_latin = self.standard_latin.isChecked()
        c.apostrophe = self.apostrophe.currentData()
        c.paragraphs = self.paragraphs.isChecked()
        c.beam = self.beam.value()
        c.threads = self.threads.value()
        c.input_device = self.device.currentData() or ""
        c.max_record_seconds = self.max_seconds.value()
        c.auto_stop_silence_seconds = float(self.auto_stop.value())
        c.allow_reserved_hotkey_override = self.allow_override.isChecked()
        c.restore_clipboard = self.restore_clipboard.isChecked()
        c.save_debug_audio = self.debug_audio.isChecked()
        c.log_level = self.log_level.currentText()
        for action, spec in specs.items():
            setattr(c.hotkeys, action, spec)
        self.saved.emit(c)
        self.accept()
