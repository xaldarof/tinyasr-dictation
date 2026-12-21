# TinyASR Dictation — developer guide

Building from source, architecture, tests and full reference. For installing and using the app, see the
[README](../README.md).

* Speech recognition: the real **[TinyASR](https://github.com/dkaraush/tinyasr)** engine (Rust, C API), built
  as `tinyasr.dll` and called through `ctypes`. No Whisper, no cloud.
* Model: the official upstream **Uzbek model `uz.tzf`** (trained with kotib.ai). It covers **uz-Latn**,
  **uz-Cyrl**, **uz-Latin-Russian** (mixed Uzbek/Russian) and English.
* Fully offline after setup. There is no telemetry, no account, and no API key, and audio never leaves the PC.

## Verified results (this machine: Windows 11 x64, 12th-gen Intel Core i5)

| Check | Result |
|---|---|
| Native engine builds with MSVC as a DLL; all 19 `tinyasr.h` functions are exported; it depends only on OS DLLs | ✔ |
| Real Uzbek speech (FLEURS `uz_uz` dev, 3 utterances) | CER 3–22 % vs. human transcripts, **40–53× realtime** on CPU (4 threads, beam 4) |
| Model load time / RAM | 0.2 s / ~177 MB working set for the whole app |
| Packaged `.exe` transcribes a real WAV offline (frozen smoke test) | ✔ |
| Automated tests | 75 tests (68 + 7 desktop-interactive) |

Example (FLEURS utterance, Latin output with standard spelling):

```
model:     Bir kunda bor-yo'g'i 18 ta medal bo'lgani sababli bir qator mamlakatlar medal shox supasiga ko'tarila olmadi.
reference: Bir kunda bor-yo'g'i o'n sakkizta medal bo'lgani sababli bir qator mamlakatlar medal shohsupasiga ko'tarila olmadi.
cyrillic:  Бир кунда бор-йўғи 18 та медал бўлгани сабабли бир қатор мамлакатлар медал шоҳсупасига кўтарила олмади.
```

---

## Installation

### Option A: installer (recommended)

Run `TinyASRDictation-Setup-1.0.0-x64.exe`. By default it installs for the current user into
`%LOCALAPPDATA%\Programs\TinyASR Dictation`, with no administrator rights needed. You can choose "all users" instead.
It creates a Start menu shortcut and asks about a desktop icon and *Start with Windows*. It bundles the Uzbek model,
so recognition works offline right after installing. Uninstall from *Settings → Apps* or the Start menu. The
uninstaller closes the running app, removes the autostart entry, and asks whether to delete your settings, logs and
downloaded models.

Silent install (IT deployment): `TinyASRDictation-Setup-1.0.0-x64.exe /VERYSILENT /CURRENTUSER /TASKS=autostart`

Build the installer: `powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 [-Build]`
(needs Inno Setup 6: `winget install JRSoftware.InnoSetup --scope user`).

### Option B: portable folder (no Python needed)

1. Unzip `TinyASRDictation-win-x64.zip` to a folder such as `C:\Apps\TinyASRDictation`.
2. Run `TinyASRDictation.exe`. A microphone icon appears in the system tray (click `^` if it's hidden).
3. The Uzbek model is bundled, so recognition works right away and offline.
   If you built without models (`-NoModels`), the **Models** window opens on first start. Click **Download missing
   models** (~37 MB, one-time). On an offline PC, use **Import file…** with `uz.tzf.gz` and `silero_vad.onnx.gz`
   copied from https://github.com/dkaraush/tinyasr/tree/main/models.

The packaged app adds itself to *Start with Windows* (HKCU `Run` key, no admin rights). You can turn this off in
Settings → General.

### Option C: build from source

Requirements: Windows 10/11 x64, Python 3.11+, Rust (stable, `x86_64-pc-windows-msvc`), Visual Studio Build Tools
(C++ workload, for the MSVC linker), git.

```powershell
git clone https://github.com/xaldarof/tinyasr-dictation.git; cd tinyasr-dictation
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# → dist\TinyASRDictation\TinyASRDictation.exe and dist\TinyASRDictation-win-x64.zip
```

`build_windows.ps1` runs these steps (each can also be run on its own):

| Step | Command |
|---|---|
| Python venv + dependencies | `python -m venv .venv; .venv\Scripts\pip install -r requirements.txt` |
| Native engine (pinned upstream commit, static CRT) | `scripts\build_native.ps1` |
| Download + verify models | `.venv\Scripts\python scripts\download_models.py` (`--user`, `--verify`, `--import-dir DIR`) |
| Tests | `.venv\Scripts\python -m pytest tests` |
| Package | PyInstaller one-folder build + zip |

Flags: `-SkipNative`, `-NoModels` (smaller zip; models are downloaded on first run), `-SkipTests`.

Run from source without packaging: `.venv\Scripts\python -m app.main`


### Option D: macOS (Apple Silicon M1/M2/M3/M4)

Requirements: macOS 11+, Python 3.11+ (`brew install python@3.12`), Rust (stable, via `rustup`), Xcode Command Line
Tools (`xcode-select --install`), git.

```bash
git clone https://github.com/xaldarof/tinyasr-dictation.git && cd tinyasr-dictation
scripts/build_macos.sh
# → dist/TinyASR Dictation.app, dist/TinyASRDictation-macos-arm64.zip, dist/TinyASRDictation-1.1.0-macos-arm64.dmg
```

| Step | Command |
|---|---|
| Python venv + dependencies (adds PyObjC on macOS) | `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt` |
| Native engine (`libtinyasr.dylib`, pinned upstream commit) | `scripts/build_native.sh [--arch arm64\|x86_64\|universal]` |
| Download + verify models | `.venv/bin/python scripts/download_models.py` |
| Tests | `.venv/bin/python -m pytest tests` |
| Package | PyInstaller `.app` (menu bar app: `LSUIElement`, microphone usage text), ad-hoc signed, `.zip` + `.dmg` |

Flags: `--skip-native`, `--no-models`, `--skip-tests`, `--python python3.12`.

Run from source: `.venv/bin/python -m app.main`. The *terminal* then needs the Microphone and Accessibility
permissions, because macOS gives them to the app that started Python.

How the Windows pieces map to macOS:

| Windows | macOS |
|---|---|
| `tinyasr.dll` (MSVC, AVX2/AVX-512/VNNI kernels) | `libtinyasr.dylib` (NEON; `sdot` / `i8mm` kernels chosen at runtime on M2+) |
| `RegisterHotKey` + `WH_KEYBOARD_LL` hook (`app/core/hotkey_manager.py`) | Quartz event tap on its own CFRunLoop thread (`app/core/hotkey_manager_mac.py`); swallows the shortcut, ignores the app's own Cmd+V |
| `SendInput` Ctrl+V, `SetForegroundWindow` (`app/utils/win32.py`) | `CGEventPost` Cmd+V, `NSRunningApplication.activate` (`app/utils/macos.py`); the target is the frontmost *app* |
| `CF_UNICODETEXT`, excluded from clipboard history | `NSPasteboard`, marked `org.nspasteboard.ConcealedType` / `TransientType` for clipboard managers |
| `WS_EX_NOACTIVATE` / `WS_EX_TRANSPARENT` overlay | accessory app (no Dock icon), `NSWindow.ignoresMouseEvents`, status-window level, on all Spaces |
| HKCU `Run` key | `~/Library/LaunchAgents/uz.tinyasr.dictation.plist` (packaged app only) |
| `%LOCALAPPDATA%\TinyASRDictation\` | `~/Library/Application Support/TinyASRDictation/`, logs in `~/Library/Logs/TinyASRDictation/` |
| Ctrl+Win+Space / Ctrl+Win+Enter | Ctrl+Opt+Space / Ctrl+Opt+Enter (Ctrl+Cmd+Space is the emoji picker). Specs accept `Cmd`/`Win` and `Opt`/`Alt`. |

Permissions: **Accessibility** is needed for the event tap and for posting Cmd+V. While it is missing, the app shows
a notification, opens the system prompt once, and checks every 2 s, registering the hotkeys as soon as it is
granted. **Microphone**: macOS records silence (no error) without it, so the "recording is silent" warning names the
setting. The build is signed ad hoc, so macOS sees every rebuild as a new app: turn its Accessibility entry off and on
again after reinstalling.

Measured on an M1 (4 threads, beam 4): **48–62× realtime** on the FLEURS samples, model load 0.1–0.2 s, the same
transcripts as on Windows.

Tests on macOS: the Windows-only hotkey tests skip themselves; the event-tap and end-to-end paste tests run when the
terminal has the Accessibility permission, and skip otherwise.

---

## Usage

1. Open Telegram Desktop and select a chat (click into the message field).
2. Press **Ctrl + Win + Space** and speak. A small overlay (240×82) shows the recognized text live, one sentence per
   line: the current sentence at the bottom (still-changing words slightly softer), the previous one dimmed above it.
   The overlay never takes focus and lets mouse clicks through while you dictate, so Telegram (or a game) is not
   affected.
3. Press **Ctrl + Win + Space** (or **Ctrl + Win + Enter**) again. The final text is pasted into Telegram right away.
4. Press **Enter in Telegram** yourself to send.

| Shortcut | Action |
|---|---|
| Ctrl + Win + Space | Start recording / stop and insert |
| Ctrl + Win + Enter | While recording: stop and insert. After a failed insert: try again |
| Esc | Cancel recording (global, only *while recording*) |

Overlay: click the **●** to start recording, the language chip (**UZ** / **ЎЗ** / **UZ+RU** / **EN** / **AUTO**) to
switch language, ⚙ for settings, ✕ to hide. Drag it to move it (the position is remembered). These work when not
recording; during recording the overlay is click-through.

Other controls:

* **Language**: the chip in the overlay (click to cycle), or Settings. Oʻzbekcha (lotin) · Ўзбекча (кирилл) ·
  Oʻzbekcha + русский (aralash) · English · Auto (tries every language, about 4× slower).
* **Tray menu**: Open window, Start recording, Settings, Model management, Exit. Closing the window (✕) only hides
  it; the app keeps running in the tray.
* **Command-line recognition** (diagnostics / scripting):
  `TinyASRDictation.exe --transcribe audio.wav [--lang uz-Cyrl] [--output text.txt]`

### About the default hotkeys (important)

Windows 11 reserves both requested defaults, so `RegisterHotKey` fails for them with error 1409:

* **Ctrl + Win + Space**: "switch to the previous input language"
* **Ctrl + Win + Enter**: "turn Narrator on/off"

TinyASR Dictation keeps these defaults by intercepting exactly these two combinations with a low-level keyboard hook
while it runs. Windows does not see them, so Narrator does not start and the layout does not switch. The app also
sends an unassigned "mask" key so the Start menu does not pop up. Settings → Hotkeys explains this. To leave the
Windows shortcuts alone, untick **Override shortcuts reserved by Windows** and choose other keys, such as
**Ctrl + Alt + Space** / **Ctrl + Alt + Enter**, which register normally.

Any shortcut that another app already owns is reported in a tray notification and in Settings with the reason.
`Win + L`, `Ctrl + Alt + Del` and `Alt + Tab` can never be used.

### Settings

| Tab | Options |
|---|---|
| General | Language · Start with Windows · Show window on start |
| Recognition | **Standard Uzbek Latin spelling**: the upstream model writes Latin Uzbek as `ö ğ ş ç`; this converts to `oʻ gʻ sh ch` (on by default) · apostrophe style `o'` (ASCII, default) or `oʻ` (official U+02BB) · paragraph splitting (tinypar) · beam width (1 = fastest, 4 = default) · CPU threads |
| Audio | Microphone · maximum recording length (default 120 s) · auto-stop after N seconds of silence (off by default) |
| Hotkeys | The three shortcuts · override of Windows-reserved shortcuts |
| Privacy | Restore previous clipboard text after inserting (default on) · save debug recordings (default **off**) · log level · open data folder |

Data folder: `%LOCALAPPDATA%\TinyASRDictation\` (`config.json`, `logs\`, `models\`, `debug_audio\`).

---

## How it works

```
Global hotkey (RegisterHotKey / LL hook thread)
   │
   ▼
AudioRecorder (sounddevice/PortAudio, WASAPI) ──► each block → StreamResampler (16 kHz) → live session
   │                                                    │
   ▼                                                    ▼
FloatingWindow overlay (PySide6, no-activate,  SpeechRecognizer worker thread
 click-through while recording) ◄── partial /     └─ TinyASRSession (ctypes → tinyasr.dll)
   │                               committed text      tinyasr_session_new / _push / _finish
   ▼                                                   commits per sentence (full-context, beam 4), Silero VAD
TextInserter: restore focus to captured window → CF_UNICODETEXT clipboard → wait for modifier
              release → SendInput Ctrl+V → restore previous clipboard. (Enter is never sent.)
```

* **Live recognition.** Audio is pushed to a TinyASR live session while you speak (every ~100 ms). The engine sends
  partial words every 320 ms and commits each sentence at a pause, decoded by the same full-context pass (beam 4)
  used for whole files. So the session's final text *is* the result: it is ready a moment after you stop, with no
  second pass. If a live session cannot run (an older DLL, an engine error), the whole recording is recognized with
  `tinyasr_file_*` when you stop, as before. Mic audio at 44.1/48 kHz is resampled block by block, giving the same
  samples as resampling the whole recording.
* **The model loads once** on a dedicated worker thread and is reused. Inference never runs on the GUI thread.
* **Text insertion** uses the clipboard plus a simulated Ctrl+V, so Unicode (Uzbek Latin/Cyrillic, Russian, emoji) is
  inserted exactly. It is marked to stay out of Win+V clipboard history and cloud clipboard. Works with Telegram
  Desktop, browsers, WhatsApp, Discord, Word, and other apps that accept normal text input. It does not use the
  Telegram APIs.
* **Offline guarantee**: recognition code has no network imports (a test fails if any socket is opened during
  recognition). Only *Model management → Download* (or `download_models.py`) connects, and only to
  `raw.githubusercontent.com/dkaraush/tinyasr/<pinned commit>`. Files are verified with SHA-256.

Project layout:

```
app/
  main.py               entry point, single-instance, CLI (--transcribe, --background)
  application.py        controller / state wiring
  config.py             settings (JSON)
  core/                 audio_recorder, speech_recognizer, text_inserter, hotkey_manager, model_manager, state
  engine/               tinyasr_wrapper.py (ctypes), native/tinyasr.dll, models/*.tzf|onnx|tpar
  ui/                   floating_window, settings_window, model_window, tray, theme
  utils/                audio_utils, text_utils, win32 (ctypes), autostart, paths, logging
scripts/                build_native.ps1, download_models.py, build_windows.ps1
tests/                  pytest suite + 3 FLEURS Uzbek WAVs with reference transcripts
third_party/tinyasr/    upstream sources (fetched by build_native.ps1)
```

(Relative to the requested layout: the floating window is the main window, so `ui/main_window.py` was folded into
`floating_window.py`; `ui/model_window.py`, `ui/theme.py`, `core/state.py`, `utils/win32.py`, `utils/text_utils.py`
and `utils/autostart.py` were added.)

---

## Testing

```powershell
.venv\Scripts\python -m pytest tests                 # everything
$env:TINYASR_SKIP_DESKTOP_TESTS = "1"                # skip the 7 tests that inject keystrokes / move focus
```

| File | Covers |
|---|---|
| `test_recognizer.py` | DLL load, version, model languages, invalid-model rejection, pinned checksums, **recognition of 3 real Uzbek WAVs** (CER < 25 %), Cyrillic output, 48 kHz input, silence, unknown language, NaN input, **offline (sockets blocked)**, missing model / broken DLL errors; **live recognition**: 48 kHz mic blocks with live updates, one commit per sentence, cancel + restart, fallback to whole-recording recognition |
| `test_audio.py` | int16/int32/uint8 → float, stereo → mono, resampling 8–96 kHz (frequency, length, anti-aliasing), levels, energy VAD, WAV I/O, recorder with a fake PortAudio (rate fallback, max duration, **microphone disconnection**, no microphone, missing device), **real microphone capture** |
| `test_text_inserter.py` | Unicode clipboard round-trips (Latin/Cyrillic/Russian/emoji), paste sequence contains no Enter, closed or absent target window, Uzbek Latin normalization, **end-to-end paste into another window** with a check that no newline was typed and the previous clipboard was restored |
| `test_hotkeys.py` | Parsing/formatting, RegisterHotKey + real WM_HOTKEY trigger, conflict with another app (error 1409 explained), Windows-reserved defaults detected, keyboard-hook override, hook trigger, duplicates, unregistering |
| `test_gui_states.py` | State machine; overlay in all 5 states, one sentence per line, language chip; the full controller cycle Idle → Recording (live text) → Processing → auto-Insert → Idle, cancel during recording/processing, microphone error, recognition error, empty result |
| `test_config_models.py` | Config round-trip, BOM tolerance, model download (local mirror) with checksum verification, tamper rejection, cancel, offline import |

**Desktop end-to-end smoke test** (real app, real global hotkeys, insertion into a *separate process*, about 25 s,
hands off the keyboard while it runs):

```powershell
.venv\Scripts\python scripts\e2e_smoke.py          # from source
.venv\Scripts\python scripts\e2e_smoke.py --exe    # the packaged .exe
```

### Manual test procedure

1. Launch `TinyASRDictation.exe`. The tray icon appears, and the overlay shows "Ready / Ctrl+Win+Space to dictate".
2. Open Telegram Desktop and select a chat. Click into the message field.
3. Press **Ctrl + Win + Space**. Check that the overlay shows a pulsing red dot, the level bars move, the timer counts,
   Telegram's text cursor still blinks (focus unchanged), and Narrator / the keyboard layout did **not** change.
4. Speak Uzbek: *"Assalomu alaykum. Bugun soat beshda uchrashamizmi?"* The words appear while you speak, and after
   the pause the first sentence moves up a line.
5. Press **Ctrl + Win + Space**. The text appears in Telegram's message field.
6. Confirm the message was **not sent** and is still a draft in the input field.
7. Press **Enter** in Telegram to send it.
8. Repeat with the language set to **Ўзбекча (кирилл)** and **aralash**, and test **Esc** during recording (it should
    cancel).

**Offline check:** after the models are installed, turn off Wi-Fi or unplug the network cable (or enable airplane
mode) and repeat steps 3–7. Recognition works the same. You can also confirm in Resource Monitor → Network that
`TinyASRDictation.exe` has no connections.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| "Missing model" | Tray → Model management → Download, or Import file… (offline). `scripts\download_models.py --verify` checks integrity. |
| "Invalid model / TinyASR rejected the model" | The file is corrupted or for another engine version. Delete it from `%LOCALAPPDATA%\TinyASRDictation\models` and download again. Only models from the upstream `dkaraush/tinyasr` repo are compatible. |
| "TinyASR initialization failed: Could not load native engine" | `app\engine\native\tinyasr.dll` is missing or was blocked by antivirus. Rebuild with `scripts\build_native.ps1` or restore it from the zip. |
| No microphone / "access denied" | Windows Settings → Privacy & security → Microphone → turn on **Microphone access** and **Let desktop apps access your microphone**. Check the device in Settings → Audio. |
| "The recording is silent" | Wrong input device or it's muted. Pick another microphone in Settings → Audio. Check the input level in Windows Sound settings. |
| Microphone unplugged while recording | The app stops, recognizes what it captured, and shows a warning. |
| Hotkey conflict notification | Another program uses that shortcut. Pick another one in Settings → Hotkeys (for example Ctrl+Alt+Space). |
| Ctrl+Win+Space still switches keyboard layout | "Override shortcuts reserved by Windows" is off, or another keyboard hook (for example a macro tool) runs first. Enable the option or choose another shortcut. |
| Text not inserted, "text is on the clipboard" | The target window closed, or Windows refused the focus switch. Click into the field and press Ctrl+V. If the target app runs **as administrator**, Windows blocks simulated input from a normal app: run both at the same level. |
| Esc stops working in games/apps | Esc is only captured *while recording*. Stop or cancel the recording to release it. |
| Latin text contains ö/ğ/ş | Enable Settings → Recognition → Standard Uzbek Latin spelling. |
| Slow recognition | Lower the beam width to 1–2, avoid the "Auto" language (it runs every language), set CPU threads to the number of performance cores. |
| Logs | `%LOCALAPPDATA%\TinyASRDictation\logs\tinyasr-dictation.log` (no audio is logged; recognized text only at DEBUG level). |

GPU: the TinyASR engine is CPU-only (INT4 SIMD kernels for AVX2 / AVX-512 / AVX-VNNI, chosen at runtime). CUDA is
not supported upstream and not needed at 40× realtime.

## Licenses

TinyASR Dictation is licensed under **GPL-3.0-or-later** (`../LICENSE`), because it redistributes the GPL-licensed
TinyASR engine and models. The upstream license reads: *"tinyasr, including the model files in `models/`, is licensed
under the GNU General Public License v3.0 or later. If you distribute the app with this library or models … please
contribute to open source and release source code of your app."* See `../THIRD_PARTY_LICENSES.md` for all components
(TinyASR GPL-3.0-or-later; Uzbek model GPL-3.0-or-later, trained on YODAS v3 CC BY 3.0 with kotib.ai; Silero VAD MIT;
Qt/PySide6 LGPL-3.0; NumPy BSD; PortAudio/sounddevice MIT; test audio: FLEURS CC BY 4.0).
