import threading
import time

import numpy as np
import pytest

from app.core import audio_recorder
from app.core.audio_recorder import AudioRecorder, NoMicrophoneError
from app.utils.audio_utils import (
    EnergyVAD, level_0_1, prepare_for_engine, read_wav, resample, rms_dbfs, to_float32, to_mono, write_wav,
)


# ---------------- conversion ----------------
def test_int16_to_float():
    x = np.array([0, 16384, -32768, 32767], dtype=np.int16)
    y = to_float32(x)
    assert y.dtype == np.float32
    assert np.allclose(y, [0, 0.5, -1.0, 32767 / 32768])


def test_int32_and_uint8():
    assert np.isclose(to_float32(np.array([2 ** 30], np.int32))[0], 0.5)
    assert np.isclose(to_float32(np.array([0, 128, 255], np.uint8))[1], 0.0)
    with pytest.raises(ValueError):
        to_float32(np.array([1 + 2j]))


def test_stereo_to_mono():
    x = np.stack([np.ones(10, np.float32), -np.ones(10, np.float32) * 0.5], axis=1)
    assert np.allclose(to_mono(x), 0.25)


@pytest.mark.parametrize("src", [8000, 22050, 32000, 44100, 48000, 96000])
def test_resample_preserves_tone_and_length(src):
    t = np.arange(src) / src  # 1 second
    x = 0.5 * np.sin(2 * np.pi * 440 * t).astype(np.float32)
    y = resample(x, src, 16000)
    assert abs(y.size - 16000) <= 2
    spec = np.abs(np.fft.rfft(y[2000:14000] * np.hanning(12000)))
    peak_hz = np.argmax(spec) * 16000 / 12000
    assert abs(peak_hz - 440) < 3
    assert 0.3 < np.max(np.abs(y[1000:-1000])) < 0.6


def test_resample_removes_aliasing():
    src = 48000
    t = np.arange(src) / src
    x = np.sin(2 * np.pi * 12000 * t).astype(np.float32)  # above the 8 kHz Nyquist of 16 kHz
    y = resample(x, src, 16000)
    assert rms_dbfs(y[1000:-1000]) < -35


def test_prepare_for_engine_output_format():
    x = (np.random.default_rng(0).standard_normal((4800, 2)) * 2000).astype(np.int16)
    y = prepare_for_engine(x, 48000)
    assert y.dtype == np.float32 and y.ndim == 1 and y.flags.c_contiguous
    assert abs(y.size - 1600) <= 1
    assert np.max(np.abs(y)) <= 1.0


def test_levels():
    assert level_0_1(np.zeros(100, np.float32)) == 0.0
    assert level_0_1(np.ones(100, np.float32)) == 1.0
    assert rms_dbfs(np.array([], np.float32)) == -120.0


def test_energy_vad_detects_speech_then_silence():
    rate = 16000
    vad = EnergyVAD(rate)
    rng = np.random.default_rng(1)
    vad.feed(rng.standard_normal(rate // 2).astype(np.float32) * 0.001)  # quiet room
    assert not vad.heard_speech
    vad.feed(np.sin(np.arange(rate) / 3).astype(np.float32) * 0.3)  # loud "speech"
    assert vad.heard_speech and vad.silence_s == 0
    vad.feed(rng.standard_normal(rate).astype(np.float32) * 0.001)
    assert vad.silence_s > 0.9


def test_wav_roundtrip(tmp_path):
    x = (np.sin(np.arange(1600) / 5) * 0.5).astype(np.float32)
    write_wav(tmp_path / "a.wav", x)
    y, rate = read_wav(tmp_path / "a.wav")
    assert rate == 16000 and np.allclose(x, y, atol=1e-4)


# ---------------- recorder with a fake PortAudio ----------------
class FakeStream:
    def __init__(self, callback, samplerate, channels, stall_after=None, **kw):
        self.cb, self.rate, self.channels = callback, samplerate, channels
        self.active = False
        self.stall_after = stall_after
        self._t = None

    def start(self):
        self.active = True
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        n, sent = int(self.rate * 0.02), 0
        t = 0
        while self.active:
            if self.stall_after is not None and sent >= self.stall_after:
                time.sleep(0.05)
                continue
            block = (0.2 * np.sin(2 * np.pi * 300 * (np.arange(n) + t) / self.rate)).astype(np.float32)
            self.cb(np.repeat(block[:, None], self.channels, axis=1), n, None, None)
            t += n
            sent += 1
            time.sleep(0.02)

    def abort(self):
        self.active = False

    def close(self):
        self.active = False


class FakeSD:
    def __init__(self, rate_ok=(48000,), stall_after=None, devices=True):
        self.rate_ok, self.stall_after, self.devices = rate_ok, stall_after, devices
        self.opened = []

    def query_devices(self):
        if not self.devices:
            return []
        return [{"name": "Fake Mic", "max_input_channels": 2, "hostapi": 0, "default_samplerate": 48000.0}]

    def query_hostapis(self):
        return [{"name": "Windows WASAPI", "default_input_device": 0 if self.devices else -1}]

    def WasapiSettings(self, auto_convert=False):
        return object()

    def InputStream(self, device, samplerate, channels, callback, **kw):
        if samplerate not in self.rate_ok:
            raise RuntimeError("Invalid sample rate [PaErrorCode -9997]")
        self.opened.append((samplerate, channels))
        return FakeStream(callback, samplerate, channels, self.stall_after)


def test_recorder_falls_back_to_native_rate_and_resamples(monkeypatch):
    fake = FakeSD(rate_ok=(48000,))
    monkeypatch.setattr(audio_recorder, "sd", fake)
    r = AudioRecorder()
    dev = r.start(max_seconds=10)
    assert dev.name == "Fake Mic" and r.recording
    time.sleep(0.5)
    assert r.level > 0.3 and r.duration > 0.2
    audio = r.stop()
    assert fake.opened[0] == (48000, 1)
    assert audio.dtype == np.float32 and 0.25 * 16000 < audio.size < 1.0 * 16000
    assert not r.recording


def test_recorder_max_duration_event(monkeypatch):
    monkeypatch.setattr(audio_recorder, "sd", FakeSD(rate_ok=(16000,)))
    events = []
    r = AudioRecorder()
    r.start(max_seconds=0.2, on_event=lambda k, m: events.append(k))
    time.sleep(0.5)
    r.stop()
    assert "max_duration" in events


def test_recorder_detects_disconnected_microphone(monkeypatch):
    monkeypatch.setattr(audio_recorder, "sd", FakeSD(rate_ok=(16000,), stall_after=5))
    monkeypatch.setattr(AudioRecorder, "WATCHDOG_S", 0.3)
    got = threading.Event()
    r = AudioRecorder()
    r.start(on_event=lambda k, m: got.set() if k == "device_lost" else None)
    assert got.wait(3), "device loss not detected"
    audio = r.stop()
    assert audio.size > 0  # audio captured before the loss is kept


def test_no_microphone(monkeypatch):
    monkeypatch.setattr(audio_recorder, "sd", FakeSD(devices=False))
    with pytest.raises(NoMicrophoneError):
        AudioRecorder().start()


def test_missing_selected_device_falls_back_with_warning(monkeypatch):
    monkeypatch.setattr(audio_recorder, "sd", FakeSD(rate_ok=(16000,)))
    r = AudioRecorder()
    r.start(device_name="USB Headset That Is Unplugged")
    r.cancel()
    assert r.warnings and "not found" in r.warnings[0]


# ---------------- real hardware ----------------
def _has_real_mic():
    try:
        return bool(audio_recorder.list_input_devices())
    except Exception:
        return False


@pytest.mark.skipif(not _has_real_mic(), reason="no microphone on this machine")
def test_real_microphone_capture():
    devs = audio_recorder.list_input_devices()
    assert any(d.is_default for d in devs) or devs
    r = AudioRecorder()
    r.start(max_seconds=5)
    time.sleep(1.0)
    audio = r.stop()
    assert audio.dtype == np.float32
    assert 0.7 * 16000 < audio.size < 1.6 * 16000, audio.size
