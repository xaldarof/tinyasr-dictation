"""Entry point: single instance, logging, Qt application, tray controller.

Usage:
    python -m app.main               # start (tray + floating window)
    python -m app.main --background  # start hidden in the tray / menu bar (used by "start at sign-in")
    python -m app.main --transcribe file.wav [--lang uz-Cyrl]   # CLI: recognize a WAV and print the text
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

if __package__ in (None, ""):  # allow "python app/main.py" and the PyInstaller entry script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import Config  # noqa: E402
from app.utils import paths  # noqa: E402
from app.utils.logging import setup_logging  # noqa: E402

log = logging.getLogger("app")


def _transcribe_cli(path: str, lang: str | None, output: str | None = None) -> int:
    """Offline recognition of a WAV file from the command line (diagnostics / scripting)."""
    from app.core.speech_recognizer import RecognizerOptions, SpeechRecognizer
    from app.utils.audio_utils import prepare_for_engine, read_wav

    cfg = Config.load()
    opts = RecognizerOptions(language=lang or cfg.language, beam=cfg.beam, threads=cfg.effective_threads(),
                             paragraphs=cfg.paragraphs, standard_latin=cfg.standard_latin, apostrophe=cfg.apostrophe)
    rec = SpeechRecognizer(opts)
    try:
        rec.load_sync()
        data, rate = read_wav(path)
        r = rec.recognize_sync(prepare_for_engine(data, rate))
        info = f"[{r.raw.language}, {r.raw.audio_seconds:.1f}s audio in {r.raw.elapsed_seconds:.2f}s]"
        log.info("Transcribed %s %s", path, info)
        if output:
            with open(output, "w", encoding="utf-8") as f:
                f.write(r.text + "\n")
        if sys.stdout is not None:  # the windowed .exe has no console
            sys.stdout.reconfigure(encoding="utf-8")
            print(r.text)
            if sys.stderr is not None:
                print(info, file=sys.stderr)
        return 0 if r.text else 2
    except Exception as e:
        log.error("Transcription failed: %s", e)
        if output:
            with open(output, "w", encoding="utf-8") as f:
                f.write(f"error: {e}\n")
        if sys.stderr is not None:
            print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        rec.shutdown()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="TinyASRDictation")
    ap.add_argument("--background", action="store_true", help="start minimized to the tray")
    ap.add_argument("--transcribe", metavar="WAV", help="recognize a WAV file and print the text")
    ap.add_argument("--lang", help="language code for --transcribe (uz-Latn, uz-Cyrl, uz-Latin-Russian, en)")
    ap.add_argument("--output", metavar="TXT", help="with --transcribe: also write the text to this UTF-8 file")
    ap.add_argument("--input-wav", metavar="WAV", help=argparse.SUPPRESS)  # diagnostics: WAV instead of mic
    ap.add_argument("--autostart", choices=["on", "off"],
                    help="enable/disable start at sign-in, save the setting and exit (used by the installer)")
    args = ap.parse_args(argv)

    cfg = Config.load()
    setup_logging(cfg.log_level)
    if args.transcribe:
        return _transcribe_cli(args.transcribe, args.lang, args.output)
    if args.autostart:
        from app.utils import autostart

        cfg.start_with_windows = args.autostart == "on"
        cfg.save()
        autostart.apply(cfg.start_with_windows)
        log.info("Autostart set to %s", args.autostart)
        return 0

    # Named mutex: lets the installer/uninstaller detect a running instance (Inno Setup AppMutex).
    if os.name == "nt":
        import ctypes

        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "TinyASRDictationRunning")  # noqa: F841

    from PySide6.QtCore import Qt
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMessageBox

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qapp = QApplication(sys.argv[:1])
    if paths.IS_MACOS:
        from app.utils import macos

        macos.set_accessory_app()  # menu bar app: no Dock icon; showing the overlay never activates the app
    qapp.setApplicationName(paths.APP_NAME)
    qapp.setQuitOnLastWindowClosed(False)  # keep running in the tray when windows close

    # ---- single instance: a second launch just shows the first instance's window ----
    server_name = f"{paths.APP_ID}-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        log.info("Another instance is running; asked it to show its window")
        return 0
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.listen(server_name)

    from PySide6.QtWidgets import QSystemTrayIcon
    if not QSystemTrayIcon.isSystemTrayAvailable():
        where = "macOS menu bar" if paths.IS_MACOS else "Windows system tray"
        QMessageBox.critical(None, paths.APP_NAME, f"The {where} is not available.")
        return 1

    from app.application import Application

    log.info("Starting %s (frozen=%s)", paths.APP_NAME, paths.is_frozen())
    app = Application(qapp, cfg, background=args.background, input_wav=args.input_wav)

    def on_conn():
        c = server.nextPendingConnection()
        if c:
            c.readyRead.connect(lambda: (c.readAll(), app.show_window()))

    server.newConnection.connect(on_conn)
    qapp.aboutToQuit.connect(app.quit)
    rc = qapp.exec()
    server.close()
    return rc


if __name__ == "__main__":
    sys.exit(main())
