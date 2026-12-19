"""State machine + GUI state transitions with the real Application controller and fake hardware/engine."""

import numpy as np
import pytest

from app.core.state import AppState, InvalidTransition, StateMachine
from tests.conftest import pump, wait_until


def test_state_machine_happy_path():
    sm = StateMachine()
    for s in (AppState.RECORDING, AppState.PROCESSING, AppState.RESULT, AppState.IDLE):
        sm.to(s)
    assert sm.history[-1] == AppState.IDLE


def test_state_machine_rejects_invalid():
    sm = StateMachine()
    with pytest.raises(InvalidTransition):
        sm.to(AppState.PROCESSING)  # cannot process without recording
    sm.to(AppState.RECORDING)
    with pytest.raises(InvalidTransition):
        sm.to(AppState.RESULT)
    assert not sm.can_insert


def test_floating_window_reflects_states(qapp):
    from app.ui.floating_window import FloatingWindow, WIDTH

    w = FloatingWindow()
    w.set_hotkey_hints("F9", "F10")
    w.set_languages(["uz-Latn", "uz-Cyrl", "en"], "uz-Latn")
    w.set_state(AppState.IDLE)
    assert w.lines_text()[0] == "Ready" and "F9" in w.lines_text()[1]
    assert w.lang_btn.text() == "UZ" and w.settings_btn.isVisibleTo(w)
    w.set_state(AppState.RECORDING)
    assert w.wave.active and not w.settings_btn.isVisibleTo(w) and not w.lang_btn.isEnabled()
    assert w.lines_text()[0] == "Listening…" and "Esc" in w.lines_text()[1]
    w.set_level(0.5)
    assert w.wave.levels[-1] == 0.5
    w.set_duration(65)
    assert w.duration_label.text() == "1:05"
    # live text: one sentence per line, newest at the bottom, partial words shown as "live"
    w.set_live("Birinchi gap. Ikkinchi gap.", "Uchinchi gap ham")
    assert w.lines_text() == ["Ikkinchi gap.", "Uchinchi gap ham"]
    assert [ln.kind for ln in w.lines] == ["old", "live"]
    w.set_live("Salom.", "")
    assert w.lines_text() == ["", "Salom."]
    w.set_state(AppState.PROCESSING)
    assert w.lines_text()[-1] == "Salom."
    w.set_text("Salom dunyo")
    w.set_state(AppState.RESULT)
    assert w.text() == "Salom dunyo"
    w.set_state(AppState.ERROR, "Microphone permission denied")
    assert "permission" in " ".join(w.lines_text()) and w.lines[0].kind == "error"
    assert w.width() == WIDTH and w.sizeHint().height() <= 100
    w.close()


def test_language_chip_cycles(qapp):
    from app.ui.floating_window import FloatingWindow

    w = FloatingWindow()
    got = []
    w.language_changed.connect(got.append)
    w.set_languages(["uz-Latn", "uz-Cyrl"], "uz-Cyrl")
    w._next_language()
    w._next_language()
    assert got == ["auto", "uz-Latn"] and w.lang_btn.text() == "UZ"
    w.close()


def test_split_sentences():
    from app.ui.floating_window import split_sentences

    assert split_sentences("Salom. Qalaysiz? Yaxshi!  Rahmat") == ["Salom.", "Qalaysiz?", "Yaxshi!", "Rahmat"]
    assert split_sentences("") == []
    assert split_sentences("3.5 kilo") == ["3.5 kilo"]


# ---------------- controller with fakes ----------------
class FakeRecorder:
    def __init__(self, fail=None):
        self.fail = fail
        self.level, self.duration, self.warnings = 0.4, 1.5, []
        self.recording = False

    def start(self, *a, **k):
        if self.fail:
            from app.core.audio_recorder import AudioError
            raise AudioError(self.fail)
        self.recording = True

        class D:
            name = "Fake Mic"
        return D()

    def stop(self):
        self.recording = False
        return np.zeros(16000 * 2, np.float32)

    def cancel(self):
        self.recording = False


class FakeRecognizer:
    def __init__(self, *a, **k):
        self.languages = ["en", "uz-Latn", "uz-Latin-Russian", "uz-Cyrl"]
        self.jobs = []

    def load(self, cb):
        cb(None)

    def recognize(self, pcm, on_result, on_error, on_progress=None):
        self.jobs.append((pcm, on_result, on_error))

    def start_stream(self, on_update):
        self.on_update = on_update
        self.streams = getattr(self, "streams", 0) + 1

    def feed(self, pcm, rate):
        pass

    def finish_stream(self, recording, on_result, on_error):
        self.jobs.append((recording, on_result, on_error))

    def cancel(self):
        pass

    def update_options(self, o, cb):
        cb(None)

    def shutdown(self):
        pass


class FakeHotkeys:
    def __init__(self, cb, allow_hook=True):
        self.cb, self.allow_hook, self.registered = cb, allow_hook, {}

    def set_bindings(self, b):
        from app.core.hotkey_manager import BindingStatus, parse_hotkey
        self.registered.update(b)
        return [BindingStatus(a, parse_hotkey(s), True, "native") for a, s in b.items()]

    def register(self, action, spec, force_hook=False):
        from app.core.hotkey_manager import BindingStatus, parse_hotkey
        self.registered[action] = spec
        return BindingStatus(action, parse_hotkey(spec), True, "native")

    def unregister(self, action):
        self.registered.pop(action, None)

    def close(self):
        pass


class FakeInserter:
    def __init__(self, **k):
        self.inserted = []
        self.restore_clipboard = True

    def insert(self, text, target):
        from app.core.text_inserter import InsertResult
        self.inserted.append(text)
        return InsertResult(True, "Inserted")

    def copy(self, text):
        from app.core.text_inserter import InsertResult
        return InsertResult(True, "Copied")


@pytest.fixture
def make_app(qapp, monkeypatch):
    import app.application as A
    from app.config import Config

    monkeypatch.setattr(A, "SpeechRecognizer", FakeRecognizer)
    monkeypatch.setattr(A, "HotkeyManager", FakeHotkeys)
    monkeypatch.setattr(A, "TextInserter", FakeInserter)
    monkeypatch.setattr(A.model_manager, "missing_required", lambda: [])
    monkeypatch.setattr(A, "capture_target", lambda: None)
    monkeypatch.setattr(Config, "save", lambda self, path=None: None)
    apps = []

    def make(recorder=None):
        monkeypatch.setattr(A, "AudioRecorder", lambda: recorder or FakeRecorder())
        a = A.Application(qapp, Config(show_window_on_start=False, start_with_windows=False))
        apps.append(a)
        return a

    yield make
    for a in apps:
        a.window.close()
        a.tray.hide()


def _finish_recognition(app, text, qapp):
    from app.core.speech_recognizer import Recognition
    from app.engine.tinyasr_wrapper import TranscriptionResult

    _, on_result, _ = app.recognizer.jobs[-1]
    on_result(Recognition(text, TranscriptionResult(text, [], "uz-Latn", 2.0, 0.05)))
    pump(qapp, 0.05)


def test_full_dictation_cycle(make_app, qapp):
    from app.core.speech_recognizer import LiveText

    app = make_app()
    assert app.sm.state == AppState.IDLE
    app._on_hotkey("toggle_record")
    assert app.sm.state == AppState.RECORDING and app.window.isVisible()
    assert "cancel" in app.hotkeys.registered  # Esc active only while recording
    assert app.recognizer.streams == 1
    app.recognizer.on_update(LiveText("Salom, dunyo!", "Bugun", 1.0))  # live text from the worker thread
    pump(qapp, 0.05)
    assert app.window.lines_text() == ["Salom, dunyo!", "Bugun"]
    app._on_hotkey("toggle_record")
    assert app.sm.state == AppState.PROCESSING and "cancel" not in app.hotkeys.registered
    _finish_recognition(app, "Salom, dunyo! Bugun havo yaxshi.", qapp)
    # inserted automatically: no review step
    assert wait_until(qapp, lambda: app.sm.state == AppState.IDLE, 3)
    assert app.inserter.inserted == ["Salom, dunyo! Bugun havo yaxshi."]
    assert not app.window.isVisible()


def test_insert_hotkey_while_recording_stops_and_inserts(make_app, qapp):
    app = make_app()
    app.toggle_recording()
    app._on_hotkey("insert")
    assert app.sm.state == AppState.PROCESSING
    _finish_recognition(app, "Salom", qapp)
    assert wait_until(qapp, lambda: app.inserter.inserted == ["Salom"], 3)


def test_cancel_while_recording(make_app, qapp):
    app = make_app()
    app.toggle_recording()
    app._on_hotkey("cancel")
    assert app.sm.state == AppState.IDLE and app.recognizer.jobs == []


def test_cancel_while_processing_ignores_late_result(make_app, qapp):
    app = make_app()
    app.toggle_recording()
    app.toggle_recording()
    app.cancel()
    assert app.sm.state == AppState.IDLE
    _finish_recognition(app, "late", qapp)
    assert app.sm.state == AppState.IDLE and app.window.text() == ""


def test_microphone_error_state(make_app, qapp):
    app = make_app(FakeRecorder(fail="Microphone access was denied"))
    app.toggle_recording()
    assert app.sm.state == AppState.ERROR
    assert "denied" in " ".join(app.window.lines_text())
    app.recorder.fail = None
    app.toggle_recording()  # recover from error by recording again
    assert app.sm.state == AppState.RECORDING


def test_recognition_error_state(make_app, qapp):
    app = make_app()
    app.toggle_recording()
    app.toggle_recording()
    app.recognizer.jobs[-1][2]("Recognition failed: boom")
    pump(qapp, 0.05)
    assert app.sm.state == AppState.ERROR and "boom" in " ".join(app.window.lines_text())


def test_insert_hotkey_ignored_without_text(make_app, qapp):
    app = make_app()
    app._on_hotkey("insert")
    assert app.inserter.inserted == [] and app.sm.state == AppState.IDLE


def test_empty_recognition_result(make_app, qapp):
    app = make_app()
    app.toggle_recording()
    app.toggle_recording()
    _finish_recognition(app, "", qapp)
    assert app.sm.state == AppState.RESULT and "No speech" in " ".join(app.window.lines_text())
    assert app.inserter.inserted == []
