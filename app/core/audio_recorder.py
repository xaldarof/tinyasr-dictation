"""Microphone capture with sounddevice (PortAudio).

Each audio block is kept in memory (the whole recording is returned as 16 kHz mono float32 when recording stops) and,
when an ``on_audio`` callback is given, also handed to it right away for live recognition. Audio is never written to
disk unless the user enables debug audio.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from app.utils.paths import IS_MACOS
from app.utils.audio_utils import EnergyVAD, TARGET_RATE, level_0_1, prepare_for_engine, rms_dbfs

log = logging.getLogger(__name__)

try:
    import sounddevice as sd
except Exception as e:  # PortAudio missing would be a packaging error; report it instead of crashing at import
    sd = None
    _SD_IMPORT_ERROR = e
else:
    _SD_IMPORT_ERROR = None


class AudioError(RuntimeError):
    pass


class NoMicrophoneError(AudioError):
    pass


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    hostapi: str
    channels: int
    default_rate: int
    is_default: bool = False


def _require_sd():
    if sd is None:
        raise AudioError(f"Audio subsystem unavailable: {_SD_IMPORT_ERROR}")
    return sd


def list_input_devices() -> list[InputDevice]:
    """Input devices of the preferred host API (WASAPI gives full device names; falls back to MME)."""
    s = _require_sd()
    try:
        devices = s.query_devices()
        apis = s.query_hostapis()
    except Exception as e:
        raise AudioError(f"Could not enumerate audio devices: {e}") from e
    api_names = [a["name"] for a in apis]
    preferred = next((i for i, n in enumerate(api_names) if "WASAPI" in n), None)
    if preferred is None:
        preferred = next((i for i, n in enumerate(api_names) if "MME" in n), 0)
    default_in = apis[preferred].get("default_input_device", -1)
    out = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] > 0 and d["hostapi"] == preferred:
            out.append(InputDevice(i, d["name"], api_names[d["hostapi"]], int(d["max_input_channels"]),
                                   int(d["default_samplerate"]), i == default_in))
    return out


def default_input_device() -> Optional[InputDevice]:
    devs = list_input_devices()
    return next((d for d in devs if d.is_default), devs[0] if devs else None)


def find_device(name: str) -> Optional[InputDevice]:
    devs = list_input_devices()
    if name:
        for d in devs:
            if d.name == name:
                return d
    return next((d for d in devs if d.is_default), devs[0] if devs else None)


EventFn = Callable[[str, str], None]  # (kind, message): "max_duration" | "auto_stop" | "device_lost"
AudioFn = Callable[[np.ndarray, int], None]  # (raw mono float32 block, its sample rate), on the audio thread


class AudioRecorder:
    """Thread-safe recorder. Callbacks from PortAudio's thread only append to a list and update meters."""

    WATCHDOG_S = 2.0

    def __init__(self):
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._rate = TARGET_RATE
        self._channels = 1
        self._frames = 0
        self._last_cb = 0.0
        self._level = 0.0
        self._peak_db = -120.0
        self._on_event: Optional[EventFn] = None
        self._on_audio: Optional[AudioFn] = None
        self._max_frames = 0
        self._vad: Optional[EnergyVAD] = None
        self._auto_stop_s = 0.0
        self._fired: set[str] = set()
        self._watchdog: Optional[threading.Thread] = None
        self._running = threading.Event()
        self.device: Optional[InputDevice] = None
        self.warnings: list[str] = []

    # ---- state for the UI (polled) ----
    @property
    def recording(self) -> bool:
        return self._running.is_set()

    @property
    def level(self) -> float:
        return self._level

    @property
    def duration(self) -> float:
        return self._frames / self._rate if self._rate else 0.0

    # ---- control ----
    def start(self, device_name: str = "", max_seconds: float = 120.0, auto_stop_silence: float = 0.0,
              on_event: Optional[EventFn] = None, on_audio: Optional[AudioFn] = None) -> InputDevice:
        s = _require_sd()
        if self.recording:
            raise AudioError("Already recording")
        dev = find_device(device_name)
        if dev is None:
            raise NoMicrophoneError("No microphone detected. Connect a microphone and check the "
                                    f"{'macOS' if IS_MACOS else 'Windows'} sound settings.")
        if device_name and dev.name != device_name:
            self.warnings = [f"Selected microphone “{device_name}” not found; using “{dev.name}”."]
            log.warning(self.warnings[0])
        else:
            self.warnings = []
        self._chunks, self._frames, self._fired = [], 0, set()
        self._level, self._peak_db = 0.0, -120.0
        self._on_event = on_event
        self._on_audio = on_audio
        self._auto_stop_s = auto_stop_silence
        self._stream = self._open(s, dev)
        self._max_frames = int(max_seconds * self._rate) if max_seconds > 0 else 0
        self._vad = EnergyVAD(self._rate) if auto_stop_silence > 0 else None
        self.device = dev
        self._last_cb = time.monotonic()
        self._running.set()
        try:
            self._stream.start()
        except Exception as e:
            self._running.clear()
            self._close_stream()
            raise AudioError(self._explain(e)) from e
        self._watchdog = threading.Thread(target=self._watch, name="mic-watchdog", daemon=True)
        self._watchdog.start()
        log.info("Recording from %r (%s) at %d Hz x%d", dev.name, dev.hostapi, self._rate, self._channels)
        return dev

    def _open(self, s, dev: InputDevice):
        extra = None
        if "WASAPI" in dev.hostapi:
            try:
                extra = s.WasapiSettings(auto_convert=True)  # let Windows resample to 16 kHz when possible
            except Exception:
                extra = None
        attempts = [(TARGET_RATE, 1, extra), (dev.default_rate, 1, None), (dev.default_rate, min(2, dev.channels), None)]
        last: Optional[Exception] = None
        for rate, ch, ex in attempts:
            try:
                stream = s.InputStream(device=dev.index, samplerate=rate, channels=ch, dtype="float32",
                                       blocksize=0, latency="low", callback=self._callback, extra_settings=ex)
                self._rate, self._channels = int(rate), ch
                return stream
            except Exception as e:
                last = e
                log.debug("Opening %s at %d Hz x%d failed: %s", dev.name, rate, ch, e)
        raise AudioError(self._explain(last))

    @staticmethod
    def _explain(e: Optional[Exception]) -> str:
        msg = str(e) if e else "unknown error"
        low = msg.lower()
        if "access" in low or "denied" in low or "-9997" in low or "unanticipated host error" in low:
            if IS_MACOS:
                return ("Microphone access was denied or the device is busy. Allow TinyASR Dictation in System "
                        f"Settings → Privacy & Security → Microphone. ({msg})")
            return ("Microphone access was denied or the device is busy. Check Windows Settings → Privacy & security "
                    f"→ Microphone → “Let desktop apps access your microphone”. ({msg})")
        if "invalid device" in low or "-9996" in low or "device unavailable" in low:
            return f"The microphone is unavailable or was disconnected. ({msg})"
        return f"Could not open the microphone: {msg}"

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.debug("Audio status: %s", status)
        if not self._running.is_set():
            return
        self._last_cb = time.monotonic()
        data = indata.copy()
        mono = data[:, 0] if data.shape[1] == 1 else data.mean(axis=1)
        with self._lock:
            self._chunks.append(mono)
            self._frames += frames
        if self._on_audio is not None:
            try:
                self._on_audio(mono, self._rate)
            except Exception:
                log.exception("Live audio handler failed")
        self._level = 0.6 * self._level + 0.4 * level_0_1(mono)
        self._peak_db = max(self._peak_db, rms_dbfs(mono))
        if self._max_frames and self._frames >= self._max_frames:
            self._fire("max_duration", "Maximum recording duration reached")
        if self._vad is not None:
            self._vad.feed(mono)
            if self._vad.heard_speech and self._vad.silence_s >= self._auto_stop_s:
                self._fire("auto_stop", "Silence detected")

    def _fire(self, kind: str, msg: str) -> None:
        if kind in self._fired:
            return
        self._fired.add(kind)
        if self._on_event:
            try:
                self._on_event(kind, msg)
            except Exception:
                log.exception("Recorder event handler failed")

    def _watch(self) -> None:
        while self._running.is_set():
            time.sleep(0.25)
            if not self._running.is_set():
                break
            stream = self._stream
            stalled = time.monotonic() - self._last_cb > self.WATCHDOG_S
            inactive = stream is not None and not stream.active
            if stalled or inactive:
                log.warning("Microphone stopped delivering audio (stalled=%s inactive=%s)", stalled, inactive)
                self._fire("device_lost", "The microphone stopped responding or was disconnected.")
                break

    def stop(self) -> np.ndarray:
        """Stop and return the recording as 16 kHz mono float32."""
        self._running.clear()
        self._close_stream()
        with self._lock:
            chunks, self._chunks = self._chunks, []
        raw = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        self._level = 0.0
        if raw.size and self._peak_db < -75.0:
            # macOS delivers silence (no error) when the app has no microphone permission.
            allowed = ("TinyASR Dictation (or the terminal it runs from) is allowed in System Settings → Privacy & "
                       "Security → Microphone") if IS_MACOS else "Windows allows desktop apps to use the microphone"
            self.warnings.append("The recording is silent. Check that the right microphone is selected, that it is "
                                 f"not muted, and that {allowed}.")
        return prepare_for_engine(raw, self._rate)

    def cancel(self) -> None:
        self._running.clear()
        self._close_stream()
        with self._lock:
            self._chunks = []
        self._level = 0.0

    def _close_stream(self) -> None:
        st, self._stream = self._stream, None
        if st is not None:
            try:
                st.abort() if st.active else None
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                log.debug("Closing stream failed", exc_info=True)


class WavFileRecorder(AudioRecorder):
    """Diagnostics / demos: replaces the microphone with a WAV file played in real time (``--input-wav``)."""

    def __init__(self, path: str):
        super().__init__()
        from app.utils.audio_utils import read_wav, to_float32, to_mono

        data, rate = read_wav(path)
        self._file_audio = to_mono(to_float32(data))
        self._file_rate = int(rate)
        self._feeder: Optional[threading.Thread] = None

    def start(self, device_name: str = "", max_seconds: float = 120.0, auto_stop_silence: float = 0.0,
              on_event: Optional[EventFn] = None, on_audio: Optional[AudioFn] = None) -> InputDevice:
        if self.recording:
            raise AudioError("Already recording")
        self.warnings, self._chunks, self._frames, self._fired = [], [], 0, set()
        self._level, self._peak_db = 0.0, -120.0
        self._on_event, self._auto_stop_s = on_event, auto_stop_silence
        self._on_audio = on_audio
        self._rate, self._channels = self._file_rate, 1
        self._max_frames = int(max_seconds * self._rate) if max_seconds > 0 else 0
        self._vad = EnergyVAD(self._rate) if auto_stop_silence > 0 else None
        self.device = InputDevice(-1, "WAV file (simulated microphone)", "file", 1, self._file_rate, False)
        self._running.set()
        self._feeder = threading.Thread(target=self._feed, name="wav-feeder", daemon=True)
        self._feeder.start()
        return self.device

    def _feed(self) -> None:
        block = self._file_rate // 50  # 20 ms
        pos = 0
        while self._running.is_set():
            chunk = self._file_audio[pos:pos + block]
            if chunk.size == 0:
                chunk = np.zeros(block, np.float32)  # silence after the file ends
            pos += block
            self._callback(chunk[:, None], chunk.size, None, None)
            time.sleep(0.02)
