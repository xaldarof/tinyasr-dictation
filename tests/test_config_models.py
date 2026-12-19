import gzip
import json
import shutil

import pytest

from app.config import Config
from app.core import model_manager


def test_config_roundtrip(tmp_path):
    p = tmp_path / "config.json"
    c = Config(language="uz-Cyrl", beam=2)
    c.hotkeys.toggle_record = "Ctrl+Alt+Space"
    c.save(p)
    d = Config.load(p)
    assert d.language == "uz-Cyrl" and d.beam == 2 and d.hotkeys.toggle_record == "Ctrl+Alt+Space"


def test_config_with_bom_and_unknown_keys(tmp_path):
    """Regression: a UTF-8 BOM (PowerShell 5 / Notepad) must not reset settings to defaults."""
    p = tmp_path / "config.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"start_with_windows": False, "bogus": 1,
                                                 "hotkeys": {"insert": "F10", "nope": "x"}}).encode())
    c = Config.load(p)
    assert c.start_with_windows is False and c.hotkeys.insert == "F10"


def test_corrupt_config_falls_back_to_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{not json", encoding="utf-8")
    assert Config.load(p).language == "uz-Latn"


def test_threads_default_is_reasonable():
    assert 1 <= Config().effective_threads() <= 4


@pytest.fixture
def local_mirror(tmp_path, monkeypatch):
    """A file:// mirror of the upstream models folder built from the installed files (no network)."""
    src = model_manager.find("tinypar")
    if src is None:
        pytest.skip("tinypar model not installed")
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    gz = mirror / "tinypar.tpar.gz"
    # Re-compressing gives a different .gz hash than upstream, so pin the test's expected gz hash to this file.
    with open(src, "rb") as f, gzip.open(gz, "wb") as g:
        shutil.copyfileobj(f, g)
    m = model_manager.CATALOG["tinypar"]
    patched = model_manager.ModelFile(**{**m.__dict__, "gz_sha256": model_manager.sha256_file(gz),
                                         "gz_size": gz.stat().st_size})
    monkeypatch.setitem(model_manager.CATALOG, "tinypar", patched)
    monkeypatch.setattr(model_manager, "RAW_BASE", mirror.as_uri() + "/")
    return mirror


def test_download_verifies_and_installs(local_mirror, tmp_path):
    dest = tmp_path / "models"
    dest.mkdir()
    seen = []
    p = model_manager.download("tinypar", lambda f, d, t: seen.append(d), dest_dir=dest)
    assert p.is_file() and model_manager.sha256_file(p) == model_manager.CATALOG["tinypar"].sha256
    assert seen and seen[-1] == model_manager.CATALOG["tinypar"].gz_size
    assert [x.name for x in dest.iterdir()] == ["tinypar.tpar"]  # no temp files left behind


def test_download_rejects_tampered_file(local_mirror, tmp_path):
    (local_mirror / "tinypar.tpar.gz").write_bytes(gzip.compress(b"evil"))
    dest = tmp_path / "models"
    dest.mkdir()
    with pytest.raises(model_manager.ModelError):
        model_manager.download("tinypar", dest_dir=dest)
    assert not (dest / "tinypar.tpar").exists()


def test_download_can_be_cancelled(local_mirror, tmp_path):
    dest = tmp_path / "models"
    dest.mkdir()
    with pytest.raises(model_manager.DownloadCancelled):
        model_manager.download("tinypar", cancelled=lambda: True, dest_dir=dest)


def test_import_from_local_gz_and_reject_wrong_file(tmp_path):
    src = model_manager.find("tinypar")
    if src is None:
        pytest.skip("tinypar model not installed")
    gz = tmp_path / "tinypar.tpar.gz"
    with open(src, "rb") as f, gzip.open(gz, "wb") as g:
        shutil.copyfileobj(f, g)
    dest = tmp_path / "models"
    dest.mkdir()
    assert model_manager.import_file("tinypar", gz, dest).is_file()
    bad = tmp_path / "uz.tzf"
    bad.write_bytes(b"not a model")
    with pytest.raises(model_manager.ModelError):
        model_manager.import_file("uz", bad, dest)


def test_catalog_urls_are_pinned_to_official_repo():
    for m in model_manager.CATALOG.values():
        assert m.url.startswith("https://raw.githubusercontent.com/dkaraush/tinyasr/" + model_manager.UPSTREAM_COMMIT)
