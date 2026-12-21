"""ctypes binding for the upstream TinyASR C API (include/tinyasr.h).

Only functions that exist in the upstream header are bound. Ownership rules from the header:

* Model bytes passed to ``tinyasr_load`` / ``tinyasr_set_para`` / ``tinyasr_file_new`` are *copied* by the library,
  so the Python buffers may be released right after the call.
* Strings returned by the library are UTF-8 JSON owned by the object that produced them and valid only until the
  next call on that object; we decode them immediately.
* Objects are not thread-safe; a model may serve several sessions, but ``tinyasr_set_threads`` / ``tinyasr_set_para``
  must only be called while no session or file transcription is running. ``TinyASRModel`` serialises all access to
  the native handle with a lock, so it is safe to call from any thread (calls simply queue up).

This module deliberately has no network code: recognition is fully offline.
"""

from __future__ import annotations

import ctypes as C
import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

import numpy as np

from app.utils import paths

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000  # Hz, required by the engine (header: "mono float, 16 kHz, [-1, 1]")
DLL_NAME = paths.LIBRARY_NAME
_ERR_LEN = 1024


class TinyASRError(RuntimeError):
    """Raised for any failure inside the native engine or its binding."""


class ModelLoadError(TinyASRError):
    """The model file is missing, corrupted or incompatible with the engine version."""


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    join: bool = False  # True: written without a space before it (e.g. "\n" or units of one word)


@dataclass
class TranscriptionResult:
    text: str
    words: list[Word] = field(default_factory=list)
    language: str = ""
    audio_seconds: float = 0.0
    elapsed_seconds: float = 0.0

    @property
    def realtime_factor(self) -> float:
        return self.audio_seconds / self.elapsed_seconds if self.elapsed_seconds > 0 else 0.0


def join_words(words: Iterable[Word]) -> str:
    """Join engine words into text following the engine's ``join`` flag (no space before joined words)."""
    out: list[str] = []
    for w in words:
        if out and not w.join and not out[-1].endswith("\n"):
            out.append(" ")
        out.append(w.text)
    return "".join(out).strip(" ")


class TinyASRLibrary:
    """Loads ``tinyasr.dll`` and declares the C signatures from ``tinyasr.h``."""

    def __init__(self, dll_path: os.PathLike | str):
        dll_path = Path(dll_path)
        if not dll_path.is_file():
            raise TinyASRError(f"Native engine not found: {dll_path}")
        try:
            # winmode=0 keeps the classic search order so a DLL next to tinyasr.dll could be found if ever needed.
            self._lib = C.CDLL(str(dll_path), winmode=0) if os.name == "nt" else C.CDLL(str(dll_path))
        except OSError as e:  # wrong architecture, missing VC runtime, ...
            raise TinyASRError(f"Could not load native engine {dll_path.name}: {e}") from e
        self.path = dll_path
        L = self._lib
        vp, sz, u32, cp = C.c_void_p, C.c_size_t, C.c_uint32, C.c_char_p
        fp = C.POINTER(C.c_float)
        sig = {
            "tinyasr_version": ([], u32),
            "tinyasr_load": ([cp, sz, cp, sz, cp, sz], vp),
            "tinyasr_set_para": ([vp, cp, sz, cp, sz], C.c_int),
            "tinyasr_free": ([vp], None),
            "tinyasr_chunk_ms": ([vp], u32),
            "tinyasr_lang_count": ([vp], u32),
            "tinyasr_lang": ([vp, u32], cp),
            "tinyasr_set_threads": ([vp, u32], None),
            "tinyasr_file_new": ([vp, fp, sz, cp, u32], vp),
            "tinyasr_file_lang": ([vp], cp),
            "tinyasr_file_next": ([vp], cp),
            "tinyasr_file_progress": ([vp], C.c_float),
            "tinyasr_file_free": ([vp], None),
        }
        for name, (args, res) in sig.items():
            try:
                fn = getattr(L, name)
            except AttributeError as e:
                raise TinyASRError(f"{dll_path.name} does not export {name}; rebuild it with --features c-api") from e
            fn.argtypes = args
            fn.restype = res
        # Live sessions (streaming). Optional so an older DLL still works for whole-recording recognition.
        session_sig = {
            "tinyasr_session_new": ([vp, cp, cp, vp, u32, C.c_int], vp),
            "tinyasr_session_push": ([vp, fp, sz], cp),
            "tinyasr_session_finish": ([vp], cp),
            "tinyasr_session_lang": ([vp], cp),
            "tinyasr_session_free": ([vp], None),
        }
        self.has_sessions = True
        for name, (args, res) in session_sig.items():
            fn = getattr(L, name, None)
            if fn is None:
                self.has_sessions = False
                log.warning("%s does not export %s: live recognition disabled", dll_path.name, name)
                break
            fn.argtypes = args
            fn.restype = res
        self.version = int(L.tinyasr_version())

    def __getattr__(self, item):  # direct access to bound functions: lib.tinyasr_load(...)
        return getattr(self._lib, item)


_lib_cache: dict[str, TinyASRLibrary] = {}
_lib_lock = threading.Lock()


def load_library(dll_path: os.PathLike | str) -> TinyASRLibrary:
    key = str(Path(dll_path).resolve())
    with _lib_lock:
        if key not in _lib_cache:
            _lib_cache[key] = TinyASRLibrary(dll_path)
        return _lib_cache[key]


class TinyASRModel:
    """A loaded recognizer (+ VAD, optional paragraph model). Load once, reuse for every recognition."""

    def __init__(self, lib: TinyASRLibrary, asr: bytes, vad: bytes, para: Optional[bytes] = None, threads: int = 0):
        if not asr:
            raise ModelLoadError("The recognizer model file is empty")
        if not vad:
            raise ModelLoadError("The VAD model file is empty")
        self._lib = lib
        self._lock = threading.RLock()
        err = C.create_string_buffer(_ERR_LEN)
        handle = lib.tinyasr_load(asr, len(asr), vad, len(vad), err, _ERR_LEN)
        if not handle:
            reason = err.value.decode("utf-8", "replace") or "unknown reason"
            raise ModelLoadError(f"TinyASR rejected the model: {reason}")
        self._h: Optional[int] = handle
        self.languages: list[str] = [
            lib.tinyasr_lang(handle, i).decode("utf-8") for i in range(lib.tinyasr_lang_count(handle))
        ]
        self.chunk_ms = int(lib.tinyasr_chunk_ms(handle))
        self.paragraphs = False
        if para:
            self.set_paragraph_model(para)
        if threads:
            self.set_threads(threads)

    @classmethod
    def from_files(cls, lib: TinyASRLibrary, asr_path: Path, vad_path: Path, para_path: Optional[Path] = None,
                   threads: int = 0) -> "TinyASRModel":
        for p in (asr_path, vad_path):
            if not Path(p).is_file():
                raise ModelLoadError(f"Model file not found: {p}")
        asr = Path(asr_path).read_bytes()
        vad = Path(vad_path).read_bytes()
        para = Path(para_path).read_bytes() if para_path and Path(para_path).is_file() else None
        return cls(lib, asr, vad, para, threads)

    # -- configuration (only while nothing is running: guaranteed by the lock) --
    def set_threads(self, n: int) -> None:
        with self._lock:
            self._lib.tinyasr_set_threads(self._handle(), max(0, int(n)))

    def set_paragraph_model(self, para: Optional[bytes]) -> None:
        with self._lock:
            err = C.create_string_buffer(_ERR_LEN)
            ok = self._lib.tinyasr_set_para(self._handle(), para, len(para) if para else 0, err, _ERR_LEN)
            if para and not ok:
                raise ModelLoadError(f"Paragraph model rejected: {err.value.decode('utf-8', 'replace')}")
            self.paragraphs = bool(para)

    # -- recognition --
    def resolve_languages(self, langs: Optional[Sequence[str] | str]) -> str:
        """Validate requested language codes against the model; returns the comma-separated list for the C API."""
        if langs is None or langs == "" or langs == "auto":
            return ""
        if isinstance(langs, str):
            langs = [c.strip() for c in langs.split(",") if c.strip()]
        known = {l.lower(): l for l in self.languages}
        chosen = [known[c.lower()] for c in langs if c.lower() in known]
        if not chosen:
            raise TinyASRError(
                f"Language {', '.join(langs)} is not supported by this model (available: {', '.join(self.languages)})"
            )
        return ",".join(chosen)

    def transcribe(self, pcm: np.ndarray, langs: Optional[Sequence[str] | str] = None, beam: int = 4,
                   progress: Optional[Callable[[float], None]] = None,
                   cancelled: Optional[Callable[[], bool]] = None) -> TranscriptionResult:
        """Run the full-context pass over a complete 16 kHz mono float32 recording."""
        import time

        audio = np.ascontiguousarray(pcm, dtype=np.float32).reshape(-1)
        if audio.size == 0:
            return TranscriptionResult(text="", audio_seconds=0.0)
        if not np.isfinite(audio).all():
            raise TinyASRError("Audio contains NaN/Inf samples")
        lang_arg = self.resolve_languages(langs).encode("ascii")
        t0 = time.perf_counter()
        words: list[Word] = []
        with self._lock:
            h = self._handle()
            f = self._lib.tinyasr_file_new(h, audio.ctypes.data_as(C.POINTER(C.c_float)), audio.size, lang_arg,
                                           max(0, int(beam)))
            if not f:
                raise TinyASRError("tinyasr_file_new failed")
            try:
                while True:
                    if cancelled and cancelled():
                        raise TranscriptionCancelled()
                    raw = self._lib.tinyasr_file_next(f)
                    if raw is None:
                        break
                    for w in json.loads(raw.decode("utf-8")):
                        words.append(Word(w.get("text", ""), float(w.get("start", 0)), float(w.get("end", 0)),
                                          bool(w.get("join", False))))
                    if progress:
                        p = float(self._lib.tinyasr_file_progress(f))
                        if p >= 0:
                            progress(p)
                lang_raw = self._lib.tinyasr_file_lang(f)
                lang = lang_raw.decode("utf-8") if lang_raw else ""
            finally:
                self._lib.tinyasr_file_free(f)
        elapsed = time.perf_counter() - t0
        return TranscriptionResult(text=join_words(words), words=words, language=lang,
                                   audio_seconds=audio.size / SAMPLE_RATE, elapsed_seconds=elapsed)

    @property
    def supports_streaming(self) -> bool:
        return bool(getattr(self._lib, "has_sessions", False))

    def open_session(self, langs: Optional[Sequence[str] | str] = None, beam: int = 4,
                     low_cpu: bool = False) -> "TinyASRSession":
        """Start a live session: push audio as it is recorded, get partial / committed words back."""
        if not self.supports_streaming:
            raise TinyASRError("This tinyasr.dll has no live-session API")
        lang_arg = self.resolve_languages(langs)
        start = lang_arg.split(",")[0] if lang_arg else ""
        with self._lock:
            h = self._lib.tinyasr_session_new(self._handle(), lang_arg.encode("ascii"),
                                              start.encode("ascii") or None, None, max(0, int(beam)), int(low_cpu))
        if not h:
            raise TinyASRError("tinyasr_session_new failed")
        return TinyASRSession(self, h)

    # -- lifetime --
    def _handle(self) -> int:
        if not self._h:
            raise TinyASRError("Model has been released")
        return self._h

    def close(self) -> None:
        with self._lock:
            if self._h:
                self._lib.tinyasr_free(self._h)
                self._h = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


@dataclass
class StreamEvent:
    """One event of a live session (see tinyasr.h): commit / replace carry final words, partial the unstable ones."""
    type: str                       # "commit" | "replace" | "partial" | "language" | "eou"
    words: list[Word] = field(default_factory=list)
    lang: str = ""
    p: float = 0.0


def _words(items) -> list[Word]:
    return [Word(w.get("text", ""), float(w.get("start", 0)), float(w.get("end", 0)), bool(w.get("join", False)))
            for w in items or []]


def parse_events(raw: Optional[bytes]) -> list[StreamEvent]:
    if not raw:
        return []
    out = []
    for e in json.loads(raw.decode("utf-8")):
        t = e.get("type", "")
        if t in ("commit", "replace"):
            out.append(StreamEvent(t, _words(e.get("words"))))
        elif t == "partial":
            out.append(StreamEvent(t, _words(e.get("open")) + _words(e.get("tail"))))
        elif t == "language":
            out.append(StreamEvent(t, lang=e.get("lang", "")))
        elif t == "eou":
            out.append(StreamEvent(t, p=float(e.get("p", 0.0))))
    return out


class TinyASRSession:
    """A live recognition session. Not thread-safe: use it from one thread (the ASR worker)."""

    def __init__(self, model: TinyASRModel, handle: int):
        self._model = model
        self._lib = model._lib
        self._h: Optional[int] = handle
        self.samples = 0

    def push(self, pcm: np.ndarray) -> list[StreamEvent]:
        audio = np.ascontiguousarray(pcm, dtype=np.float32).reshape(-1)
        if audio.size == 0 or not self._h:
            return []
        self.samples += audio.size
        with self._model._lock:  # set_threads / set_para must not run meanwhile
            raw = self._lib.tinyasr_session_push(self._h, audio.ctypes.data_as(C.POINTER(C.c_float)), audio.size)
            return parse_events(raw)

    def finish(self) -> list[StreamEvent]:
        if not self._h:
            return []
        with self._model._lock:
            return parse_events(self._lib.tinyasr_session_finish(self._h))

    @property
    def language(self) -> str:
        if not self._h:
            return ""
        raw = self._lib.tinyasr_session_lang(self._h)
        return raw.decode("utf-8") if raw else ""

    def close(self) -> None:
        if self._h:
            with self._model._lock:
                self._lib.tinyasr_session_free(self._h)
            self._h = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


class TranscriptionCancelled(TinyASRError):
    """Raised when the caller cancels a running transcription."""
