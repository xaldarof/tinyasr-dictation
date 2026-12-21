# Third-party components and licenses

TinyASR Dictation itself is licensed under the **GNU General Public License v3.0 or later** (see `LICENSE`), because
it links to and redistributes the GPL-licensed TinyASR engine and models. If you redistribute the application, you
must make the complete corresponding source code available under the same license.

| Component | Used for | License | Source |
|---|---|---|---|
| **TinyASR engine** (`tinyasr.dll` / `libtinyasr.dylib`, built from upstream commit `fcb04d3`) | Speech recognition | **GPL-3.0-or-later** | https://github.com/dkaraush/tinyasr |
| **TinyASR Uzbek model** (`uz.tzf`) | Uzbek recognizer (uz-Latn, uz-Cyrl, uz-Latin-Russian, en) | **GPL-3.0-or-later** (upstream: "tinyasr, including the model files in `models/`, is licensed under GPL-3.0-or-later") | https://github.com/dkaraush/tinyasr/tree/main/models |
| TinyASR paragraph model (`tinypar.tpar`) | Optional line/paragraph breaks | GPL-3.0-or-later | same |
| Silero VAD (`silero_vad.onnx`, shipped in the TinyASR repo) | Voice activity detection inside the engine | MIT | https://github.com/snakers4/silero-vad |
| Python | Runtime (bundled by PyInstaller) | PSF License | https://www.python.org |
| PySide6 / Qt 6 | GUI | LGPL-3.0 (used unmodified, dynamically linked) | https://www.qt.io/qt-for-python |
| NumPy | Audio processing | BSD-3-Clause | https://numpy.org |
| python-sounddevice + PortAudio | Microphone capture | MIT / PortAudio (MIT-style) | https://github.com/spatialaudio/python-sounddevice |
| python-soundfile + libsndfile | WAV/FLAC reading (`--transcribe`) | BSD-3-Clause / LGPL-2.1-or-later | https://github.com/bastibe/python-soundfile |
| PyObjC (macOS only) | Hotkeys, paste, clipboard, Accessibility checks | MIT | https://github.com/ronaldoussoren/pyobjc |
| PyInstaller bootloader | Packaging | GPL-2.0-or-later with bootloader exception | https://pyinstaller.org |

## Model training data and attribution

* The TinyASR models were trained primarily on **YODAS v3** (ESPnet), a corpus of Creative Commons-licensed YouTube
  audio, **CC BY 3.0** — https://huggingface.co/datasets/espnet/yodas3 (see the dataset card for per-source
  attribution).
* The Uzbek model was trained in collaboration with **kotib.ai** (https://kotib.ai/), which contributed to dataset
  collection and benchmarking (attribution from the upstream README).

## Test data (not distributed in the executable)

`tests/data/*.wav` and `tests/data/fleurs_uz_dev.tsv` are three utterances and the transcript table of the
**FLEURS** dataset (Google), Uzbek `uz_uz` dev split, licensed **CC BY 4.0** —
https://huggingface.co/datasets/google/fleurs.

## Integrity of model files

Model files are downloaded from the pinned upstream commit and verified with SHA-256 (see
`app/core/model_manager.py`, which also records the upstream git blob SHA-1 of each `.gz`).
