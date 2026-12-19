"""Pure-numpy audio helpers: format conversion, resampling to 16 kHz, levels, simple energy VAD, WAV I/O."""

from __future__ import annotations

import wave
from math import gcd
from pathlib import Path

import numpy as np

TARGET_RATE = 16_000


def to_float32(x: np.ndarray) -> np.ndarray:
    """Convert int16/int32/uint8/float audio to float32 in [-1, 1]."""
    x = np.asarray(x)
    if x.dtype == np.float32:
        return x
    if np.issubdtype(x.dtype, np.floating):
        return x.astype(np.float32)
    if x.dtype == np.int16:
        return (x.astype(np.float32) / 32768.0)
    if x.dtype == np.int32:
        return (x.astype(np.float32) / 2147483648.0)
    if x.dtype == np.uint8:
        return ((x.astype(np.float32) - 128.0) / 128.0)
    raise ValueError(f"Unsupported audio sample format: {x.dtype}")


def to_mono(x: np.ndarray) -> np.ndarray:
    """(frames, channels) -> (frames,) by averaging channels."""
    x = np.asarray(x)
    if x.ndim == 1:
        return x
    if x.ndim == 2:
        return x.mean(axis=1, dtype=np.float32) if x.shape[1] > 1 else x[:, 0]
    raise ValueError(f"Unsupported audio shape: {x.shape}")


def _lowpass_kernel(cutoff: float, taps: int) -> np.ndarray:
    """Windowed-sinc low-pass FIR; cutoff as a fraction of the (upsampled) Nyquist frequency."""
    n = np.arange(taps) - (taps - 1) / 2
    h = cutoff * np.sinc(cutoff * n) * np.kaiser(taps, 8.6)
    return (h / h.sum()).astype(np.float64)


def resample(x: np.ndarray, src_rate: int, dst_rate: int = TARGET_RATE) -> np.ndarray:
    """Band-limited rational resampling (polyphase via upsample -> FIR -> decimate), numpy only."""
    x = np.asarray(x, dtype=np.float32).reshape(-1)
    if src_rate == dst_rate or x.size == 0:
        return x.astype(np.float32, copy=False)
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError("Sample rates must be positive")
    g = gcd(int(src_rate), int(dst_rate))
    up, down = dst_rate // g, src_rate // g
    if up > 64 or down > 64:  # unusual rate pair: fall back to linear interpolation after an anti-alias filter
        if dst_rate < src_rate:
            h = _lowpass_kernel(dst_rate / src_rate * 0.95, 63)
            x = np.convolve(x, h, mode="same").astype(np.float32)
        n_out = int(round(x.size * dst_rate / src_rate))
        t = np.arange(n_out) * (src_rate / dst_rate)
        return np.interp(t, np.arange(x.size), x).astype(np.float32)
    taps_per_phase = 24
    taps = taps_per_phase * max(up, down) | 1
    h = _lowpass_kernel(0.95 / max(up, down), taps) * up
    out_len = int(np.ceil(x.size * up / down))
    # Polyphase: output sample k reads input sample around (k*down)/up.
    y = np.zeros(out_len, dtype=np.float64)
    half = (taps - 1) // 2
    xp = np.concatenate([np.zeros(taps // up + 2), x.astype(np.float64), np.zeros(taps // up + 2)])
    pad = taps // up + 2
    k = np.arange(out_len)
    pos = k * down  # position in the upsampled signal
    for j in range(-half, half + 1):
        idx = pos + j  # upsampled index
        valid = (idx % up) == 0
        if not valid.any():
            continue
        src = idx[valid] // up + pad
        y[valid] += h[j + half] * xp[src]
    return y.astype(np.float32)


class StreamResampler:
    """Chunk-by-chunk version of :func:`resample` for live audio.

    Input is processed in whole units of ``src_rate / gcd`` samples (each gives a whole number of output samples), each
    with enough real neighbouring samples on both sides that the FIR filter never sees the zero padding of a block
    edge. The output therefore matches resampling the whole recording at once (up to float rounding), lagging the
    input by ``context`` samples; :meth:`flush` returns the rest at the end.
    """

    def __init__(self, src_rate: int, dst_rate: int = TARGET_RATE):
        self.src, self.dst = int(src_rate), int(dst_rate)
        g = gcd(self.src, self.dst)
        self.unit_in, self.unit_out = self.src // g, self.dst // g
        self.passthrough = self.src == self.dst
        self.context = self.unit_in * -(-160 // self.unit_in)  # >= the filter half-length, in whole units
        self._buf = np.zeros(self.context, dtype=np.float32)  # leading zeros = what resample() pads with
        self._done = 0  # input samples (excluding the leading context) already converted

    def push(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        if self.passthrough:
            return x
        self._buf = np.concatenate([self._buf, x])
        ready = self._buf.size - 2 * self.context  # samples that have a full right-hand context
        units = ready // self.unit_in
        if units <= 0:
            return np.zeros(0, dtype=np.float32)
        n_in = units * self.unit_in
        y = resample(self._buf[: n_in + 2 * self.context], self.src, self.dst)
        off = self.context // self.unit_in * self.unit_out
        out = y[off: off + units * self.unit_out]
        self._buf = self._buf[n_in:]
        return out

    def flush(self) -> np.ndarray:
        if self.passthrough:
            return np.zeros(0, dtype=np.float32)
        rest = self._buf.size - self.context
        if rest <= 0:
            return np.zeros(0, dtype=np.float32)
        y = resample(self._buf, self.src, self.dst)
        off = self.context // self.unit_in * self.unit_out
        n_out = int(np.ceil(rest * self.dst / self.src))
        self._buf = np.zeros(self.context, dtype=np.float32)
        return y[off: off + n_out]


def prepare_for_engine(x: np.ndarray, src_rate: int) -> np.ndarray:
    """Any recorder/file audio -> contiguous 16 kHz mono float32 clipped to [-1, 1]."""
    mono = to_mono(to_float32(x))
    out = resample(mono, src_rate, TARGET_RATE)
    return np.ascontiguousarray(np.clip(out, -1.0, 1.0), dtype=np.float32)


def rms_dbfs(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=np.float32)
    if x.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return 20.0 * np.log10(max(rms, 1e-6))


def level_0_1(x: np.ndarray) -> float:
    """Meter value in [0, 1] mapping -60..0 dBFS."""
    return float(min(1.0, max(0.0, (rms_dbfs(x) + 60.0) / 60.0)))


def is_silent(x: np.ndarray, threshold_dbfs: float = -70.0) -> bool:
    return rms_dbfs(x) < threshold_dbfs


class EnergyVAD:
    """Tiny adaptive energy detector used only for the optional *auto-stop after silence* feature.

    Speech recognition itself uses the Silero VAD inside the TinyASR engine.
    """

    def __init__(self, rate: int, frame_ms: int = 30, margin_db: float = 12.0):
        self.frame = max(1, rate * frame_ms // 1000)
        self.frame_s = self.frame / rate
        self.margin_db = margin_db
        self.noise_db = -60.0
        self.heard_speech = False
        self.silence_s = 0.0
        self._buf = np.zeros(0, dtype=np.float32)

    def feed(self, x: np.ndarray) -> None:
        self._buf = np.concatenate([self._buf, np.asarray(x, dtype=np.float32).reshape(-1)])
        while self._buf.size >= self.frame:
            f, self._buf = self._buf[: self.frame], self._buf[self.frame:]
            db = rms_dbfs(f)
            speech = db > max(self.noise_db + self.margin_db, -50.0)
            if speech:
                self.heard_speech = True
                self.silence_s = 0.0
            else:
                self.silence_s += self.frame_s
                self.noise_db = 0.95 * self.noise_db + 0.05 * db  # track the noise floor in non-speech frames


def read_wav(path: Path | str) -> tuple[np.ndarray, int]:
    """Read a PCM WAV (8/16/32-bit int or 32-bit float via soundfile if available)."""
    try:
        import soundfile as sf  # optional, handles float WAV / FLAC

        data, rate = sf.read(str(path), dtype="float32", always_2d=False)
        return data, int(rate)
    except ImportError:
        pass
    with wave.open(str(path), "rb") as w:
        rate, ch, width, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    dtype = {1: np.uint8, 2: np.int16, 4: np.int32}.get(width)
    if dtype is None:
        raise ValueError(f"Unsupported WAV sample width: {width * 8} bit")
    data = np.frombuffer(raw, dtype=dtype)
    if ch > 1:
        data = data.reshape(-1, ch)
    return to_float32(data), rate


def write_wav(path: Path | str, x: np.ndarray, rate: int = TARGET_RATE) -> None:
    pcm = (np.clip(np.asarray(x, dtype=np.float32), -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
