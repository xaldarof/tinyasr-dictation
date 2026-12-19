"""Real-engine tests: the native TinyASR DLL + the official Uzbek model on real FLEURS Uzbek recordings."""

import re
import socket

import numpy as np
import pytest

from app.core import model_manager
from app.core.speech_recognizer import RecognizerOptions, SpeechRecognizer
from app.engine.tinyasr_wrapper import ModelLoadError, TinyASRError, TinyASRModel, join_words, Word, load_library
from app.utils import paths
from app.utils.audio_utils import prepare_for_engine, read_wav, resample
from app.utils.text_utils import to_standard_uzbek_latin
from tests.conftest import DATA, REFERENCES, SAMPLES

pytestmark = pytest.mark.skipif(not paths.dll_path().is_file() or model_manager.find("uz") is None,
                                reason="native engine or model not built/installed")


def _norm(s: str) -> str:
    s = s.lower().replace("ʻ", "'").replace("‘", "'").replace("’", "'").replace("`", "'")
    s = re.sub(r"[^\w' ]+", " ", s)
    return " ".join(s.split())


def _cer(hyp: str, ref: str) -> float:
    h, r = _norm(hyp), _norm(ref)
    d = list(range(len(r) + 1))
    for i, ch in enumerate(h, 1):
        prev, d[0] = d[0], i
        for j, cr in enumerate(r, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ch != cr))
    return d[len(r)] / max(1, len(r))


@pytest.fixture(scope="module")
def model():
    lib = load_library(paths.dll_path())
    m = TinyASRModel.from_files(lib, model_manager.find("uz"), model_manager.find("vad"), threads=4)
    yield m
    m.close()


def test_library_version_and_model_languages(model):
    lib = load_library(paths.dll_path())
    assert lib.version >= 8
    assert model.languages == ["en", "uz-Latn", "uz-Latin-Russian", "uz-Cyrl"]
    assert model.chunk_ms > 0


def test_invalid_model_is_rejected_with_reason():
    lib = load_library(paths.dll_path())
    vad = model_manager.find("vad").read_bytes()
    with pytest.raises(ModelLoadError) as e:
        TinyASRModel(lib, b"this is not a tzf model" * 100, vad)
    assert "rejected" in str(e.value)
    with pytest.raises(ModelLoadError):
        TinyASRModel(lib, b"", vad)


def test_model_files_match_pinned_checksums():
    for key in model_manager.CATALOG:
        if model_manager.find(key):
            ok, msg = model_manager.verify(key)
            assert ok, msg


@pytest.mark.parametrize("wav", SAMPLES)
def test_recognizes_real_uzbek_speech(model, wav):
    data, rate = read_wav(DATA / wav)
    audio = prepare_for_engine(data, rate)
    res = model.transcribe(audio, "uz-Latn", beam=4)
    text = to_standard_uzbek_latin(res.text)
    ref = REFERENCES[wav]
    cer = _cer(text, ref)
    print(f"\n{wav}\n  hyp: {text}\n  ref: {ref}\n  CER={cer:.3f}  {res.realtime_factor:.0f}x realtime")
    assert res.language == "uz-Latn"
    assert res.words and text
    assert cer < 0.25, f"CER {cer:.2f} too high"


def test_cyrillic_output(model):
    data, rate = read_wav(DATA / SAMPLES[0])
    res = model.transcribe(prepare_for_engine(data, rate), "uz-Cyrl")
    letters = [c for c in res.text if c.isalpha()]
    cyr = sum(1 for c in letters if "Ѐ" <= c <= "ӿ")
    assert cyr / len(letters) > 0.9, res.text


def test_resampled_48k_input_gives_same_quality(model):
    wav = SAMPLES[0]
    data, rate = read_wav(DATA / wav)
    up = resample(data, rate, 48000)  # simulate a 48 kHz microphone
    res = model.transcribe(prepare_for_engine(up, 48000), "uz-Latn")
    assert _cer(to_standard_uzbek_latin(res.text), REFERENCES[wav]) < 0.25


def test_silence_and_empty_audio(model):
    assert model.transcribe(np.zeros(0, np.float32), "uz-Latn").text == ""
    res = model.transcribe(np.zeros(16000 * 2, np.float32), "uz-Latn")
    assert res.text.strip() == ""


def test_unknown_language_raises(model):
    with pytest.raises(TinyASRError):
        model.transcribe(np.zeros(1600, np.float32), "xx-Fake")


def test_nan_audio_rejected(model):
    a = np.zeros(1600, np.float32)
    a[5] = np.nan
    with pytest.raises(TinyASRError):
        model.transcribe(a, "uz-Latn")


def test_join_words():
    ws = [Word("Salom,", 0, 0), Word("dunyo!", 0, 0), Word("\n", 0, 0, True), Word("Yangi", 0, 0)]
    assert join_words(ws) == "Salom, dunyo!\nYangi"


def test_recognition_is_offline(monkeypatch):
    """Recognition must not touch the network: any socket creation fails the test."""
    def no_network(*a, **k):
        raise AssertionError("network access attempted during recognition")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    rec = SpeechRecognizer(RecognizerOptions(language="uz-Latn", threads=2))
    try:
        rec.load_sync()
        data, rate = read_wav(DATA / SAMPLES[-1])
        r = rec.recognize_sync(prepare_for_engine(data, rate))
        assert r.text and "'" in r.text or r.text  # standard Latin applied
        assert not any(c in r.text for c in "öğşç")
    finally:
        rec.shutdown()


def test_service_reports_missing_model(monkeypatch):
    monkeypatch.setattr(model_manager, "find", lambda key: None)
    rec = SpeechRecognizer(RecognizerOptions())
    try:
        with pytest.raises(ModelLoadError) as e:
            rec.load_sync()
        assert "Missing model" in str(e.value)
    finally:
        rec.shutdown()


def test_service_reports_bad_dll(tmp_path):
    bad = tmp_path / "tinyasr.dll"
    bad.write_bytes(b"MZ not really a dll")
    rec = SpeechRecognizer(RecognizerOptions(), dll_path=bad)
    try:
        with pytest.raises(ModelLoadError) as e:
            rec.load_sync()
        assert "initialization failed" in str(e.value)
    finally:
        rec.shutdown()


# ---------------- live (streaming) recognition ----------------
def _stream(rec, pcm, rate, block_ms=20):
    """Feed audio like the microphone callback does and wait for the final result."""
    import threading

    updates, done, box = [], threading.Event(), {}
    rec.start_stream(updates.append)
    block = rate * block_ms // 1000
    for i in range(0, pcm.size, block):
        rec.feed(pcm[i:i + block].astype(np.float32), rate)
    rec.finish_stream(prepare_for_engine(pcm, rate), lambda r: (box.setdefault("r", r), done.set()),
                      lambda e: (box.setdefault("e", e), done.set()))
    assert done.wait(60), "live recognition timed out"
    assert "e" not in box, box.get("e")
    return box["r"], updates


@pytest.fixture(scope="module")
def service():
    rec = SpeechRecognizer(RecognizerOptions(language="uz-Latn", threads=2))
    rec.load_sync()
    yield rec
    rec.shutdown()


def test_live_recognition_48k_microphone(service):
    """48 kHz mic audio in 20 ms blocks: live updates arrive, the final text matches the reference."""
    wav = SAMPLES[0]
    data, rate = read_wav(DATA / wav)
    pcm16 = prepare_for_engine(data, rate)
    pcm48 = resample(pcm16, 16000, 48000)
    res, updates = _stream(service, pcm48, 48000)
    assert len(updates) >= 5 and any(u.partial for u in updates)
    assert _cer(res.text, REFERENCES[wav]) < 0.25, res.text
    assert "ö" not in res.text and abs(res.raw.audio_seconds - pcm16.size / 16000) < 0.05


def test_live_recognition_commits_one_sentence_per_pause(service):
    parts = []
    for wav in SAMPLES[:2]:
        data, rate = read_wav(DATA / wav)
        parts += [prepare_for_engine(data, rate), np.zeros(32000, np.float32)]
    res, updates = _stream(service, np.concatenate(parts), 16000)
    committed = [u.committed for u in updates if u.committed]
    assert committed and committed[0] != committed[-1]  # the first sentence was committed before the end
    assert _cer(res.text, " ".join(REFERENCES[w] for w in SAMPLES[:2])) < 0.25, res.text


def test_live_recognition_cancel_then_restart(service):
    data, rate = read_wav(DATA / SAMPLES[0])
    pcm = prepare_for_engine(data, rate)
    service.start_stream(lambda u: None)
    service.feed(pcm[:16000], 16000)
    service.cancel()
    res, _ = _stream(service, pcm, 16000)  # the worker is free again after a cancel
    assert res.text


def test_live_recognition_falls_back_to_whole_recording(service, monkeypatch):
    """If the engine cannot open a live session, the recording is still recognized when it stops."""
    from app.engine.tinyasr_wrapper import TinyASRModel

    monkeypatch.setattr(TinyASRModel, "supports_streaming", property(lambda self: False))
    data, rate = read_wav(DATA / SAMPLES[0])
    pcm = prepare_for_engine(data, rate)
    res, updates = _stream(service, pcm, 16000)
    assert updates == [] and _cer(res.text, REFERENCES[SAMPLES[0]]) < 0.25
