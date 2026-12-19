"""Locating, verifying, downloading and importing TinyASR model files.

Models come only from the official upstream repository (github.com/dkaraush/tinyasr, ``models/``), pinned to a
specific commit and verified with SHA-256 of both the compressed download and the decompressed file. Network access
happens only when the user explicitly asks for a download; recognition never touches the network.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.utils import paths

log = logging.getLogger(__name__)

UPSTREAM_REPO = "https://github.com/dkaraush/tinyasr"
UPSTREAM_COMMIT = "fcb04d3b46fde69a6f73461a75567f94d613f0f9"  # 2026-12-17, engine version 9
RAW_BASE = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{UPSTREAM_COMMIT}/models/"


@dataclass(frozen=True)
class ModelFile:
    key: str
    filename: str          # decompressed file name
    description: str
    gz_sha256: str
    gz_size: int
    sha256: str            # of the decompressed file
    size: int
    git_blob_sha1: str     # of the .gz in the upstream git tree (cross-check with GitHub)
    required: bool = True
    license: str = "GPL-3.0-or-later"

    @property
    def url(self) -> str:
        return RAW_BASE + self.filename + ".gz"


CATALOG: dict[str, ModelFile] = {
    "uz": ModelFile(
        key="uz", filename="uz.tzf",
        description="Uzbek recognizer (uz-Latn, uz-Cyrl, uz-Latin-Russian, en) — trained with kotib.ai",
        gz_sha256="525696fb30a35ca5adb5615faec55553f451b9c2aa5401b33fa15bec2ae833b6", gz_size=34_192_850,
        sha256="1d792a998e99f902e9fb5222efcbf9c0672bcd933f7b547f796dc5e29586058a", size=39_151_265,
        git_blob_sha1="c401f86636f691edb358866ac1deafed68cc812f"),
    "vad": ModelFile(
        key="vad", filename="silero_vad.onnx",
        description="Silero VAD (voice activity detection, required by the engine)",
        gz_sha256="4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13", gz_size=1_936_861,
        sha256="f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31", size=2_204_103,
        git_blob_sha1="a7c248644718ed29544de783889463a292995045", license="MIT (Silero VAD)"),
    "tinypar": ModelFile(
        key="tinypar", filename="tinypar.tpar",
        description="Paragraph / line-break model (optional)",
        gz_sha256="e8b35212b43fd673de7fd86ced813fe44a2b126132a52b1c394d227e04917f4c", gz_size=714_848,
        sha256="0a1d94dd4580a67ba3a38946ff66681e2640bf02e411604410a12b6103896ac9", size=809_036,
        git_blob_sha1="32979b5bb15f2d83da7d5de3a78cd2c402d41011", required=False),
}

REQUIRED_KEYS = [k for k, m in CATALOG.items() if m.required]


class ModelError(RuntimeError):
    pass


class DownloadCancelled(ModelError):
    pass


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def search_dirs() -> list[Path]:
    """User-downloaded models first, then models bundled with the application."""
    return [paths.user_models_dir(), paths.bundled_models_dir()]


def find(key: str) -> Optional[Path]:
    m = CATALOG[key]
    for d in search_dirs():
        p = d / m.filename
        if p.is_file() and p.stat().st_size == m.size:
            return p
    return None


@dataclass
class ModelStatus:
    model: ModelFile
    path: Optional[Path]

    @property
    def installed(self) -> bool:
        return self.path is not None

    @property
    def bundled(self) -> bool:
        return self.path is not None and self.path.parent == paths.bundled_models_dir()


def status() -> list[ModelStatus]:
    return [ModelStatus(m, find(k)) for k, m in CATALOG.items()]


def missing_required() -> list[ModelFile]:
    return [CATALOG[k] for k in REQUIRED_KEYS if find(k) is None]


def verify(key: str) -> tuple[bool, str]:
    m = CATALOG[key]
    p = find(key)
    if p is None:
        return False, f"{m.filename} is not installed"
    digest = sha256_file(p)
    if digest != m.sha256:
        return False, f"{m.filename}: checksum mismatch (file corrupted or from a different version)"
    return True, f"{m.filename}: OK"


ProgressFn = Callable[[str, int, int], None]  # (filename, done_bytes, total_bytes)


def download(key: str, progress: Optional[ProgressFn] = None, cancelled: Optional[Callable[[], bool]] = None,
             dest_dir: Optional[Path] = None, timeout: float = 30.0) -> Path:
    """Download one model from the pinned upstream commit, verify both hashes, install atomically."""
    import urllib.request  # imported lazily: the recognition path never loads networking code

    m = CATALOG[key]
    dest_dir = dest_dir or paths.user_models_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / m.filename
    log.info("Downloading %s from %s", m.filename, m.url)
    req = urllib.request.Request(m.url, headers={"User-Agent": "TinyASR-Dictation"})
    with tempfile.TemporaryDirectory(dir=dest_dir) as tmpd:
        gz_path = Path(tmpd) / (m.filename + ".gz")
        h = hashlib.sha256()
        done = 0
        with urllib.request.urlopen(req, timeout=timeout) as r, open(gz_path, "wb") as f:
            total = int(r.headers.get("Content-Length") or m.gz_size)
            while True:
                if cancelled and cancelled():
                    raise DownloadCancelled("Download cancelled")
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(m.filename, done, total)
        if h.hexdigest() != m.gz_sha256:
            raise ModelError(f"{m.filename}.gz checksum mismatch — download corrupted or tampered with")
        out_tmp = Path(tmpd) / m.filename
        with gzip.open(gz_path, "rb") as src, open(out_tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        if sha256_file(out_tmp) != m.sha256:
            raise ModelError(f"{m.filename} checksum mismatch after decompression")
        os.replace(out_tmp, target)
    log.info("Installed %s", target)
    return target


def import_file(key: str, source: Path, dest_dir: Optional[Path] = None) -> Path:
    """Install a model from a local file (.gz or decompressed) — for machines without internet access."""
    m = CATALOG[key]
    dest_dir = dest_dir or paths.user_models_dir()
    source = Path(source)
    with tempfile.TemporaryDirectory(dir=dest_dir) as tmpd:
        out_tmp = Path(tmpd) / m.filename
        with open(source, "rb") as f:
            magic = f.read(2)
        if magic == b"\x1f\x8b":
            with gzip.open(source, "rb") as src, open(out_tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        else:
            shutil.copyfile(source, out_tmp)
        if sha256_file(out_tmp) != m.sha256:
            raise ModelError(f"{source.name} is not the expected {m.filename} (checksum mismatch)")
        os.replace(out_tmp, dest_dir / m.filename)
    return dest_dir / m.filename


def ensure_required(progress: Optional[ProgressFn] = None, include_optional: bool = True) -> list[Path]:
    keys = list(CATALOG) if include_optional else REQUIRED_KEYS
    return [find(k) or download(k, progress) for k in keys]
