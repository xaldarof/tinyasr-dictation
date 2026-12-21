"""Application controller: wires hotkeys, audio, recognition, insertion and the UI together.

Threading model
* GUI thread: this controller and all widgets.
* hotkeys thread: Win32 message loop (RegisterHotKey / keyboard hook), or on macOS a CFRunLoop with a Quartz event
  tap → ``_sig_hotkey`` (queued signal).
* PortAudio thread: audio callback → recorder buffers + live session queue; recorder events → ``_sig_recorder_event``.
* asr-worker thread: model loading + live session + inference → ``_sig_live`` / ``_sig_recognized`` / ``_sig_error`` /
  ``_sig_loaded``.

Flow: hotkey → record while the overlay shows the text live → hotkey again → the session's final text is pasted into
the window that had focus (the overlay never takes focus).
* short-lived insert thread: focus switch + clipboard + Ctrl+V (Cmd+V on macOS) → ``_sig_inserted``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import Config
from app.core import model_manager
from app.core.audio_recorder import AudioError, AudioRecorder, WavFileRecorder
from app.core.hotkey_manager import BindingStatus, HotkeyManager
from app.core.speech_recognizer import LiveText, Recognition, RecognizerOptions, SpeechRecognizer
from app.core.state import AppState, StateMachine
from app.core.text_inserter import InsertResult, TargetWindow, TextInserter, capture_target
from app.ui.floating_window import FloatingWindow
from app.ui.model_window import ModelWindow
from app.ui.settings_window import SettingsWindow
from app.ui.tray import Tray
from app.utils import autostart, paths
from app.utils.audio_utils import write_wav

log = logging.getLogger(__name__)

MIN_AUDIO_SECONDS = 0.3
HIDE_AFTER_MESSAGE_MS = 2500


class Application(QObject):
    _sig_hotkey = Signal(str)
    _sig_recorder_event = Signal(str, str)
    _sig_recognized = Signal(object)
    _sig_live = Signal(object)
    _sig_error = Signal(str)
    _sig_loaded = Signal(object)  # error str or None
    _sig_inserted = Signal(object)

    def __init__(self, qapp: QApplication, config: Config, background: bool = False,
                 input_wav: Optional[str] = None):
        super().__init__()
        self.qapp = qapp
        self.config = config
        self.sm = StateMachine()
        self.target: Optional[TargetWindow] = None
        self.hotkey_status: dict[str, BindingStatus] = {}
        self._settings: Optional[SettingsWindow] = None
        self._models: Optional[ModelWindow] = None
        self._quitting = False
        self._inserting = False

        self.window = FloatingWindow()
        self.tray = Tray(self)
        self.recorder = WavFileRecorder(input_wav) if input_wav else AudioRecorder()
        self.inserter = TextInserter(restore_clipboard=config.restore_clipboard)
        self.recognizer = SpeechRecognizer(self._recognizer_options())
        self.hotkeys = HotkeyManager(self._sig_hotkey.emit, allow_hook=config.allow_reserved_hotkey_override)

        # macOS: global hotkeys and pasting need the Accessibility permission. While it is missing, check every
        # 2 s and register the hotkeys as soon as the user grants it (no restart needed).
        self._ax_timer = QTimer(self)
        self._ax_timer.setInterval(2000)
        self._ax_timer.timeout.connect(self._check_accessibility)
        self._ax_prompted = False

        self._meter = QTimer(self)
        self._meter.setInterval(50)
        self._meter.timeout.connect(self._update_meter)

        self._connect()
        self._apply_hotkeys()
        self.window.set_languages(["uz-Latn", "uz-Cyrl", "uz-Latin-Russian", "en"], config.language)
        self._set_state(AppState.IDLE)
        self.tray.show()
        autostart.apply(config.start_with_windows)

        if model_manager.missing_required():
            self._set_state(AppState.ERROR, "The Uzbek speech model is not installed. Open Model management to "
                                            "download it (one-time setup).")
            QTimer.singleShot(300, lambda: self.show_models(first_run=True))
        else:
            self.recognizer.load(self._sig_loaded.emit)
        if config.show_window_on_start and not background:
            self.window.show_near_cursor_or_saved(config.window_pos)

    # ------------------------------------------------------------------ wiring
    def _connect(self) -> None:
        self._sig_hotkey.connect(self._on_hotkey)
        self._sig_recorder_event.connect(self._on_recorder_event)
        self._sig_recognized.connect(self._on_recognized)
        self._sig_live.connect(self._on_live)
        self._sig_error.connect(self._on_recognition_error)
        self._sig_loaded.connect(self._on_loaded)
        self._sig_inserted.connect(self._on_inserted)
        w = self.window
        w.record_clicked.connect(self.toggle_recording)
        w.settings_clicked.connect(self.show_settings)
        w.language_changed.connect(self._on_language_changed)
        w.moved.connect(self._on_window_moved)
        t = self.tray
        t.open_requested.connect(lambda: self.window.show_near_cursor_or_saved(self.config.window_pos))
        t.record_requested.connect(self.toggle_recording)
        t.settings_requested.connect(self.show_settings)
        t.models_requested.connect(self.show_models)
        t.exit_requested.connect(self.quit)

    def _recognizer_options(self) -> RecognizerOptions:
        c = self.config
        return RecognizerOptions(language=c.language, beam=c.beam, threads=c.effective_threads(),
                                 paragraphs=c.paragraphs, standard_latin=c.standard_latin, apostrophe=c.apostrophe)

    def _apply_hotkeys(self) -> None:
        self.hotkeys.allow_hook = self.config.allow_reserved_hotkey_override
        hk = self.config.hotkeys
        statuses = self.hotkeys.set_bindings({"toggle_record": hk.toggle_record, "insert": hk.insert})
        self.hotkey_status = {s.action: s for s in statuses}
        problems = [s.message for s in statuses if not s.ok]
        overrides = [s.message for s in statuses if s.ok and s.backend == "hook"]
        for m in overrides:
            log.info(m)
        if problems and paths.IS_MACOS and not self._accessibility_ok():
            self.tray.notify("Allow Accessibility access",
                             "TinyASR Dictation needs it for global shortcuts and for typing the text. Open System "
                             "Settings → Privacy & Security → Accessibility and turn on TinyASR Dictation.",
                             error=True, ms=10000)
            log.warning("Accessibility permission missing: hotkeys and pasting are disabled until it is granted")
            self._ax_timer.start()
        elif problems:
            self.tray.notify("Hotkey conflict", "\n".join(problems), error=True, ms=8000)
            log.warning("Hotkey problems: %s", problems)
        toggle = self.hotkey_status.get("toggle_record")
        insert = self.hotkey_status.get("insert")
        self.window.set_hotkey_hints(toggle.hotkey.text if toggle and toggle.ok else "",
                                     insert.hotkey.text if insert and insert.ok else "")
        if self.sm.state == AppState.RECORDING:
            self._enable_cancel_hotkey(True)

    def _accessibility_ok(self) -> bool:
        from app.utils import macos

        trusted = macos.accessibility_trusted(prompt=not self._ax_prompted)  # system dialog once per launch
        self._ax_prompted = True
        return trusted

    def _check_accessibility(self) -> None:
        from app.utils import macos

        if macos.accessibility_trusted():
            self._ax_timer.stop()
            log.info("Accessibility permission granted; registering hotkeys")
            self._apply_hotkeys()
            toggle = self.hotkey_status.get("toggle_record")
            if toggle and toggle.ok:
                self.tray.notify("Ready", f"Press {toggle.hotkey.text} to dictate.")

    def _enable_cancel_hotkey(self, on: bool) -> None:
        # Esc is registered globally only while recording, so it never steals Esc from other apps otherwise.
        try:
            if on:
                st = self.hotkeys.register("cancel", self.config.hotkeys.cancel)
                if not st.ok:
                    log.warning("Cancel hotkey unavailable: %s", st.message)
            else:
                self.hotkeys.unregister("cancel")
        except RuntimeError:
            log.exception("Cancel hotkey update failed")

    # ------------------------------------------------------------------ state
    def _set_state(self, state: AppState, message: str = "") -> None:
        if state != self.sm.state:
            self.sm.to(state)
        self.window.set_state(state, message)
        toggle = self.hotkey_status.get("toggle_record")
        self.tray.set_state(state, toggle.hotkey.text if toggle and toggle.ok else "")

    # ------------------------------------------------------------------ hotkeys
    def _on_hotkey(self, action: str) -> None:
        log.info("Hotkey: %s (state=%s)", action, self.sm.state.value)
        if action == "toggle_record":
            self.toggle_recording()
        elif action == "insert":
            if self.sm.state == AppState.RECORDING:
                self.stop_recording()  # the result is inserted as soon as it is final
            elif self.sm.can_insert and self.window.text():
                self.insert()
        elif action == "cancel":
            self.cancel()

    # ------------------------------------------------------------------ recording
    def toggle_recording(self) -> None:
        if self.sm.state == AppState.RECORDING:
            self.stop_recording()
        elif self.sm.can_start_recording:
            self.start_recording()
        else:
            log.info("Busy (%s) — toggle ignored", self.sm.state.value)

    def start_recording(self) -> None:
        if model_manager.missing_required():
            self._set_state(AppState.ERROR, "Missing model: download the Uzbek model in Model management first.")
            self.window.show_near_cursor_or_saved(self.config.window_pos)
            self.show_models(first_run=True)
            return
        # Remember where the text should go *before* our window appears.
        new_target = capture_target()
        if new_target is not None:
            self.target = new_target
        self.recognizer.start_stream(self._sig_live.emit)
        try:
            dev = self.recorder.start(self.config.input_device, self.config.max_record_seconds,
                                      self.config.auto_stop_silence_seconds, self._sig_recorder_event.emit,
                                      on_audio=self.recognizer.feed)
        except AudioError as e:
            self.recognizer.cancel()
            log.warning("Cannot start recording: %s", e)
            self._set_state(AppState.ERROR, str(e))
            self.window.show_near_cursor_or_saved(self.config.window_pos)
            return
        self.window.set_text("")
        self.window.set_target(self.target.app_name if self.target else "")
        self._set_state(AppState.RECORDING, " ".join(self.recorder.warnings))
        log.info("Dictating from %s", dev.name)
        self._enable_cancel_hotkey(True)
        self._rec_started = time.monotonic()
        self._meter.start()
        self.window.show_near_cursor_or_saved(self.config.window_pos)

    def stop_recording(self, note: str = "") -> None:
        if self.sm.state != AppState.RECORDING:
            return
        self._meter.stop()
        self._enable_cancel_hotkey(False)
        audio = self.recorder.stop()
        warnings = list(self.recorder.warnings)
        seconds = audio.size / 16000
        if self.config.save_debug_audio and audio.size:
            p = paths.debug_audio_dir() / time.strftime("rec-%Y%m%d-%H%M%S.wav")
            write_wav(p, audio)
            log.info("Debug audio saved to %s", p)
        if seconds < MIN_AUDIO_SECONDS:
            self.recognizer.cancel()
            self._set_state(AppState.IDLE, "Too short — nothing to recognize.")
            self.window.hide_later(HIDE_AFTER_MESSAGE_MS)
            return
        msg = " ".join([note] + warnings).strip()
        self._set_state(AppState.PROCESSING, msg)
        self.window.set_duration(seconds)
        self.recognizer.finish_stream(audio, self._sig_recognized.emit, self._sig_error.emit)

    def _update_meter(self) -> None:
        self.window.set_level(self.recorder.level)
        self.window.set_duration(self.recorder.duration)

    def _on_recorder_event(self, kind: str, message: str) -> None:
        if self.sm.state != AppState.RECORDING:
            return
        log.info("Recorder event: %s", kind)
        if kind == "device_lost":
            note = "⚠ The microphone was disconnected — recognizing what was recorded."
            self.tray.notify("Microphone disconnected", message, error=True)
        elif kind == "max_duration":
            note = f"Maximum recording length ({self.config.max_record_seconds} s) reached."
        else:
            note = ""
        self.stop_recording(note)

    # ------------------------------------------------------------------ recognition
    def _on_live(self, live: LiveText) -> None:
        if self.sm.state in (AppState.RECORDING, AppState.PROCESSING):
            self.window.set_live(live.committed, live.partial)

    def _on_loaded(self, err: Optional[str]) -> None:
        if err:
            log.error("Model load failed: %s", err)
            self._set_state(AppState.ERROR, err)
            self.tray.notify("TinyASR initialization failed", err, error=True)
            return
        self.window.set_languages(self.recognizer.languages, self.config.language)
        if self.sm.state == AppState.ERROR and not self.window.text():
            self._set_state(AppState.IDLE)

    def _on_recognized(self, rec: Recognition) -> None:
        if self.sm.state != AppState.PROCESSING:
            return  # cancelled meanwhile
        text = rec.text
        self.window.set_text(text)
        if not text:
            self._set_state(AppState.RESULT, "No speech recognized — try speaking closer to the mic.")
            self.window.hide_later(HIDE_AFTER_MESSAGE_MS)
            return
        log.info("%.1f s recognized, final %.2f s after stop", rec.raw.audio_seconds, rec.raw.elapsed_seconds)
        self._set_state(AppState.RESULT)
        self.insert()

    def _on_recognition_error(self, message: str) -> None:
        if self.sm.state != AppState.PROCESSING:
            return
        self._set_state(AppState.ERROR, message)
        self.tray.notify("Recognition failed", message, error=True)

    # ------------------------------------------------------------------ insert / copy / cancel
    def insert(self) -> None:
        text = self.window.text()
        if not text or self._inserting or not self.sm.can_insert:
            return
        self._inserting = True
        self.window.hide()  # let focus return to the target window
        QApplication.processEvents()
        target = self.target

        def work():
            try:
                res = self.inserter.insert(text, target)
            except Exception as e:  # pragma: no cover - defensive
                log.exception("Insert failed")
                res = InsertResult(False, f"Insert failed: {e}")
            self._sig_inserted.emit(res)

        threading.Thread(target=work, name="insert", daemon=True).start()

    def _on_inserted(self, res: InsertResult) -> None:
        self._inserting = False
        if res.ok:
            self.window.set_text("")
            self._set_state(AppState.IDLE)
            return
        log.warning("Insert: %s", res.message)
        self._set_state(AppState.ERROR if not res.clipboard_only else AppState.RESULT, res.message)
        self.window.show_near_cursor_or_saved(self.config.window_pos)
        self.window.hide_later(3 * HIDE_AFTER_MESSAGE_MS)
        self.tray.notify("Text not inserted", res.message, error=True)

    def copy(self) -> None:
        text = self.window.text()
        if text:
            res = self.inserter.copy(text)
            self.window.show_message(res.message)

    def cancel(self) -> None:
        st = self.sm.state
        log.info("Cancel requested in state %s", st.value)
        if st == AppState.RECORDING:
            self._meter.stop()
            self._enable_cancel_hotkey(False)
            self.recorder.cancel()
            self.recognizer.cancel()
            self._set_state(AppState.IDLE, "Cancelled.")
            self.window.hide_later(800)
        elif st == AppState.PROCESSING:
            self.recognizer.cancel()
            self._set_state(AppState.IDLE, "Cancelled.")
            self.window.hide_later(800)
        else:
            self.window.set_text("")
            self._set_state(AppState.IDLE)
            self.window.hide()

    # ------------------------------------------------------------------ settings / models
    def _on_language_changed(self, code: str) -> None:
        if code != self.config.language:
            self.config.language = code
            self.config.save()
            self.recognizer.update_options(self._recognizer_options(), self._sig_loaded.emit)

    def _on_window_moved(self, x: int, y: int) -> None:
        self.config.window_pos = [x, y]
        self.config.save()

    def show_settings(self) -> None:
        if self._settings and self._settings.isVisible():
            self._settings.raise_()
            self._settings.activateWindow()
            return
        notes = {a: s.message for a, s in self.hotkey_status.items() if s.message}
        self._settings = SettingsWindow(self.config, self.recognizer.languages, notes)
        self._settings.saved.connect(self._apply_settings)
        self._settings.show()
        self._settings.activateWindow()

    def _apply_settings(self, cfg: Config) -> None:
        old = self.config
        self.config = cfg
        cfg.save()
        from app.utils.logging import setup_logging
        setup_logging(cfg.log_level)
        self.inserter.restore_clipboard = cfg.restore_clipboard
        self.recognizer.update_options(self._recognizer_options(), self._sig_loaded.emit)
        self.window.set_languages(self.recognizer.languages or ["uz-Latn", "uz-Cyrl", "uz-Latin-Russian", "en"],
                                  cfg.language)
        if (old.hotkeys != cfg.hotkeys or old.allow_reserved_hotkey_override != cfg.allow_reserved_hotkey_override):
            self._apply_hotkeys()
            bad = [s.message for s in self.hotkey_status.values() if not s.ok]
            if bad:
                QMessageBox.warning(None, "Hotkey conflict", "\n".join(bad))
        autostart.apply(cfg.start_with_windows)

    def show_models(self, first_run: bool = False) -> None:
        if self._models and self._models.isVisible():
            self._models.raise_()
            self._models.activateWindow()
            return
        self._models = ModelWindow(first_run=first_run)
        self._models.models_changed.connect(lambda: self.recognizer.load(self._sig_loaded.emit))
        self._models.show()
        self._models.activateWindow()

    # ------------------------------------------------------------------ lifetime
    def show_window(self) -> None:
        self.window.show_near_cursor_or_saved(self.config.window_pos)

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        log.info("Exiting")
        try:
            if self.sm.state == AppState.RECORDING:
                self.recorder.cancel()
            self.hotkeys.close()
            self.recognizer.shutdown()
        finally:
            self.tray.hide()
            self.qapp.quit()
