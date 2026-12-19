"""Speech recognition service: owns the TinyASR model on a dedicated worker thread.

The model is loaded once and reused. All inference runs on the worker thread, so the GUI never blocks. Results are
delivered through callbacks (invoked on the worker thread — the Qt layer re-emits them as queued signals).

Live dictation uses a TinyASR session: the recorder feeds audio while it records (``feed``), the worker pushes it to
the engine and reports the text so far (``LiveText``: committed sentences + the unstable partial). Committed words come
from the engine's full-context pass (same beam as a whole-file pass), so the session's final text is the result; there
is no second recognition after the user stops. If the session cannot run (old DLL, engine error), ``finish_stream``
falls back to recognizing the complete recording.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from app.core import model_manager
from app.engine.tinyasr_wrapper import (
    ModelLoadError, TinyASRError, TinyASRModel, TinyASRSession, TranscriptionCancelled, TranscriptionResult, Word,
    join_words, load_library,
)
from app.utils import paths
from app.utils.audio_utils import StreamResampler
from app.utils.text_utils import postprocess

log = logging.getLogger(__name__)


@dataclass
class RecognizerOptions:
    language: str = "uz-Latn"
    beam: int = 4
    threads: int = 2
    paragraphs: bool = False
    standard_latin: bool = True
    apostrophe: str = "ascii"


@dataclass
class Recognition:
    text: str           # post-processed text shown to the user
    raw: TranscriptionResult


@dataclass
class LiveText:
    committed: str      # final text so far (post-processed)
    partial: str        # words not final yet (replaced by the next update)
    seconds: float      # audio pushed to the engine so far


PUSH_SECONDS = 0.1  # how much audio to gather before a push (the engine decodes in its own 320 ms chunks)


class _Stream:
    """Hand-off between the audio thread (feed) and the worker (the session)."""

    def __init__(self, on_update: Callable[[LiveText], None]):
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.on_update = on_update
        self.cancelled = threading.Event()


class SpeechRecognizer:
    def __init__(self, options: RecognizerOptions, dll_path: Optional[Path] = None):
        self.options = options
        self._dll_path = Path(dll_path) if dll_path else paths.dll_path()
        self._model: Optional[TinyASRModel] = None
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name="asr-worker", daemon=True)
        self._thread.start()
        self.languages: list[str] = []
        self.engine_version = 0
        self._stream: Optional[_Stream] = None

    # ---- public API (any thread) ----
    def load(self, on_done: Callable[[Optional[str]], None]) -> None:
        """Load (or reload) the model on the worker. on_done(error_message_or_None)."""
        self._q.put(("load", on_done))

    def recognize(self, pcm16k: np.ndarray, on_result: Callable[[Recognition], None],
                  on_error: Callable[[str], None], on_progress: Optional[Callable[[float], None]] = None) -> None:
        self._cancel.clear()
        self._q.put(("recognize", pcm16k, on_result, on_error, on_progress))

    def cancel(self) -> None:
        self._cancel.set()
        st, self._stream = self._stream, None
        if st:
            st.cancelled.set()
            st.q.put(("cancel",))

    # ---- live dictation ----
    def start_stream(self, on_update: Callable[[LiveText], None]) -> None:
        """Begin a live session. Then call feed() from the audio thread and finish_stream() or cancel()."""
        self.cancel()
        self._cancel.clear()
        st = _Stream(on_update)
        self._stream = st
        self._q.put(("stream", st))

    def feed(self, pcm: np.ndarray, rate: int) -> None:
        """Any thread (PortAudio callback): queue raw mono audio for the live session."""
        st = self._stream
        if st is not None:
            st.q.put(("audio", pcm, int(rate)))

    def finish_stream(self, recording: np.ndarray, on_result: Callable[[Recognition], None],
                      on_error: Callable[[str], None]) -> None:
        """End the live session and deliver the final text. ``recording`` (16 kHz) is the fallback if it failed."""
        st, self._stream = self._stream, None
        if st is None:
            self.recognize(recording, on_result, on_error)
            return
        st.q.put(("finish", recording, on_result, on_error))

    def update_options(self, options: RecognizerOptions, on_done: Callable[[Optional[str]], None]) -> None:
        self._q.put(("options", options, on_done))

    def recognize_sync(self, pcm16k: np.ndarray, timeout: float = 120.0) -> Recognition:
        """Blocking helper (tests / CLI)."""
        done = threading.Event()
        box: dict = {}
        self.recognize(pcm16k, lambda r: (box.setdefault("r", r), done.set()),
                       lambda e: (box.setdefault("e", e), done.set()))
        if not done.wait(timeout):
            raise TimeoutError("Recognition timed out")
        if "e" in box:
            raise TinyASRError(box["e"])
        return box["r"]

    def load_sync(self, timeout: float = 60.0) -> None:
        done = threading.Event()
        box: dict = {}
        self.load(lambda err: (box.setdefault("e", err), done.set()))
        if not done.wait(timeout):
            raise TimeoutError("Model loading timed out")
        if box.get("e"):
            raise ModelLoadError(box["e"])

    @property
    def ready(self) -> bool:
        return self._model is not None

    def shutdown(self) -> None:
        self._cancel.set()
        self._q.put(("quit",))
        self._thread.join(timeout=10)

    # ---- worker ----
    def _run(self) -> None:
        while True:
            job = self._q.get()
            kind = job[0]
            try:
                if kind == "quit":
                    if self._model:
                        self._model.close()
                    return
                if kind == "load":
                    job[1](self._do_load())
                elif kind == "options":
                    old = self.options
                    self.options = job[1]
                    need_reload = self._model is None or old.paragraphs != self.options.paragraphs
                    if self._model and old.threads != self.options.threads:
                        self._model.set_threads(self.options.threads)
                    job[2](self._do_load() if need_reload else None)
                elif kind == "recognize":
                    self._do_recognize(*job[1:])
                elif kind == "stream":
                    self._do_stream(job[1])
            except Exception as e:  # never let the worker die
                log.exception("ASR worker job %s failed", kind)
                cb = {"load": 1, "options": 2}.get(kind)
                if cb is not None:
                    job[cb](str(e))
                elif kind == "recognize":
                    job[3](f"Recognition failed: {e}")

    def _do_load(self) -> Optional[str]:
        missing = model_manager.missing_required()
        if missing:
            return "Missing model files: " + ", ".join(m.filename for m in missing) + \
                ". Open Model management to download or import them."
        try:
            t0 = time.perf_counter()
            lib = load_library(self._dll_path)
            para_path = model_manager.find("tinypar") if self.options.paragraphs else None
            new = TinyASRModel.from_files(lib, model_manager.find("uz"), model_manager.find("vad"), para_path,
                                          threads=self.options.threads)
            if self._model:
                self._model.close()
            self._model = new
            self.languages = new.languages
            self.engine_version = lib.version
            log.info("TinyASR v%d loaded model in %.2fs; languages=%s threads=%d paragraphs=%s",
                     lib.version, time.perf_counter() - t0, new.languages, self.options.threads, new.paragraphs)
            return None
        except ModelLoadError as e:
            return f"Invalid model: {e}"
        except TinyASRError as e:
            return f"TinyASR initialization failed: {e}"

    def _do_recognize(self, pcm, on_result, on_error, on_progress) -> None:
        if self._model is None:
            err = self._do_load()
            if err:
                on_error(err)
                return
        opts = self.options
        lang = "" if opts.language == "auto" else opts.language
        try:
            res = self._model.transcribe(pcm, lang, opts.beam, on_progress, self._cancel.is_set)
        except TranscriptionCancelled:
            log.info("Recognition cancelled")
            return
        except TinyASRError as e:
            on_error(f"Recognition failed: {e}")
            return
        text = postprocess(res.text, res.language or opts.language, opts.standard_latin, opts.apostrophe)
        log.info("Recognized %.1fs of audio in %.2fs (%.0fx realtime), lang=%s, %d chars",
                 res.audio_seconds, res.elapsed_seconds, res.realtime_factor, res.language, len(text))
        log.debug("Text: %s", text)
        on_result(Recognition(text=text, raw=res))

    def _do_stream(self, st: _Stream) -> None:
        """Run one live session until finish / cancel arrives on its queue."""
        session: Optional[TinyASRSession] = None
        failed = ""
        if self._model is None:
            failed = self._do_load() or ""
        opts = self.options
        if not failed:
            try:
                if not self._model.supports_streaming:
                    raise TinyASRError("live recognition is not supported by this engine build")
                session = self._model.open_session("" if opts.language == "auto" else opts.language, opts.beam)
            except TinyASRError as e:
                failed = str(e)
        if failed:
            log.warning("Live recognition unavailable (%s); the recording will be recognized when it stops", failed)
        resampler: Optional[StreamResampler] = None
        pending: list[np.ndarray] = []
        pending_n = 0
        committed: list[Word] = []
        partial: list[Word] = []
        lang = opts.language

        def text(words: list[Word]) -> str:
            return postprocess(join_words(words), lang, opts.standard_latin, opts.apostrophe)

        def apply(events) -> bool:
            nonlocal partial, lang
            changed = False
            for ev in events:
                if ev.type == "commit":
                    committed.extend(ev.words)
                    partial = []
                    changed = True
                elif ev.type == "replace":
                    committed[:] = ev.words
                    partial = []
                    changed = True
                elif ev.type == "partial":
                    partial = ev.words
                    changed = True
                elif ev.type == "language" and ev.lang:
                    lang = ev.lang
            return changed

        def push(pcm: np.ndarray) -> None:
            nonlocal session, failed
            if session is None or pcm.size == 0:
                return
            try:
                if apply(session.push(pcm)) and not st.cancelled.is_set():
                    st.on_update(LiveText(text(committed), text(partial), session.samples / 16000))
            except TinyASRError as e:
                log.exception("Live recognition failed")
                failed = str(e)
                session.close()
                session = None

        try:
            while True:
                job = st.q.get()
                kind = job[0]
                if kind == "cancel":
                    return
                if kind == "audio":
                    _, pcm, rate = job
                    if resampler is None or resampler.src != rate:
                        resampler = StreamResampler(rate)
                    chunk = resampler.push(pcm)
                    pending.append(chunk)
                    pending_n += chunk.size
                    # Push in ~100 ms blocks; if the engine fell behind, the queue holds more and we push it at once.
                    if pending_n >= PUSH_SECONDS * 16000 and st.q.empty() or pending_n >= 16000:
                        push(np.concatenate(pending))
                        pending, pending_n = [], 0
                    continue
                if kind == "finish":
                    _, recording, on_result, on_error = job
                    if resampler is not None:
                        pending.append(resampler.flush())
                    if pending:
                        push(np.concatenate(pending))
                    if session is None:  # live recognition failed: recognize the whole recording instead
                        self._do_recognize(recording, on_result, on_error, None)
                        return
                    t0 = time.perf_counter()
                    try:
                        apply(session.finish())
                        lang = session.language or lang
                    except TinyASRError as e:
                        log.exception("Finishing live recognition failed; recognizing the recording instead")
                        session.close()
                        session = None
                        self._do_recognize(recording, on_result, on_error, None)
                        return
                    words = committed + partial
                    raw_text = join_words(words)
                    res = TranscriptionResult(text=raw_text, words=words, language=lang,
                                              audio_seconds=session.samples / 16000,
                                              elapsed_seconds=time.perf_counter() - t0)
                    final = postprocess(raw_text, lang, opts.standard_latin, opts.apostrophe)
                    log.info("Live recognition: %.1fs of audio, finished %.2fs after stop, lang=%s, %d chars",
                             res.audio_seconds, res.elapsed_seconds, lang, len(final))
                    log.debug("Text: %s", final)
                    on_result(Recognition(text=final, raw=res))
                    return
        finally:
            if session is not None:
                session.close()
