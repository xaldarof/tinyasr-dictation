"""System tray icon and menu."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from app.core.state import AppState
from app.ui import theme
from app.utils.paths import IS_MACOS


class Tray(QObject):
    open_requested = Signal()
    record_requested = Signal()
    settings_requested = Signal()
    models_requested = Signal()
    exit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons = {
            # macOS menu bar: a monochrome template icon that follows the light/dark menu bar while idle.
            AppState.IDLE: theme.menubar_icon() if IS_MACOS else theme.mic_icon(theme.ACCENT),
            AppState.RECORDING: theme.mic_icon(theme.RECORD),
            AppState.PROCESSING: theme.mic_icon(theme.ACCENT, dot=theme.PROCESS),
            AppState.RESULT: theme.mic_icon(theme.ACCENT, dot=theme.OK),
            AppState.ERROR: theme.mic_icon(theme.ACCENT, dot=theme.ERROR),
        }
        self.icon = QSystemTrayIcon(self._icons[AppState.IDLE])
        self.icon.setToolTip("TinyASR Dictation")
        menu = QMenu()
        self.open_action = QAction("Open window", menu)
        self.record_action = QAction("Start recording", menu)
        self.settings_action = QAction("Settings…", menu)
        self.models_action = QAction("Model management…", menu)
        self.exit_action = QAction("Quit TinyASR Dictation" if IS_MACOS else "Exit", menu)
        menu.addAction(self.open_action)
        menu.addAction(self.record_action)
        menu.addSeparator()
        menu.addAction(self.settings_action)
        menu.addAction(self.models_action)
        menu.addSeparator()
        menu.addAction(self.exit_action)
        self.menu = menu
        self.icon.setContextMenu(menu)
        self.open_action.triggered.connect(self.open_requested)
        self.record_action.triggered.connect(self.record_requested)
        self.settings_action.triggered.connect(self.settings_requested)
        self.models_action.triggered.connect(self.models_requested)
        self.exit_action.triggered.connect(self.exit_requested)
        self.icon.activated.connect(self._activated)

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def set_state(self, state: AppState, hotkey: str = "") -> None:
        self.icon.setIcon(self._icons[state])
        self.record_action.setText("Stop recording" if state == AppState.RECORDING else "Start recording")
        self.record_action.setEnabled(state != AppState.PROCESSING)
        tip = {AppState.RECORDING: "recording…", AppState.PROCESSING: "recognizing…"}.get(state, "ready")
        self.icon.setToolTip(f"TinyASR Dictation — {tip}" + (f"\n{hotkey} to dictate" if hotkey else ""))

    def notify(self, title: str, message: str, error: bool = False, ms: int = 4000) -> None:
        if self.icon.isVisible() and QSystemTrayIcon.supportsMessages():
            self.icon.showMessage(title, message,
                                  QSystemTrayIcon.Warning if error else QSystemTrayIcon.Information, ms)

    def _activated(self, reason) -> None:
        if IS_MACOS:  # a click on a menu bar icon opens its menu ("Open window" is the first entry)
            return
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_requested.emit()
