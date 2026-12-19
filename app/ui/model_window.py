"""Model management: status, download (explicit user action only), verification, offline import."""

from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from app.core import model_manager
from app.ui import theme
from app.utils import paths


class _Bridge(QObject):
    progress = Signal(str, int, int)
    finished = Signal(str)  # error message or ""


class ModelWindow(QDialog):
    models_changed = Signal()

    def __init__(self, parent=None, first_run: bool = False):
        super().__init__(parent)
        self.setWindowTitle("TinyASR Dictation — Models")
        self.setWindowIcon(theme.mic_icon())
        self.setMinimumWidth(640)
        self._cancel = threading.Event()
        self._busy = False
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.finished.connect(self._on_finished)

        intro = QLabel(
            ("<b>Initial setup:</b> the Uzbek speech model is not installed yet. " if first_run else "") +
            "Models come from the official TinyASR repository "
            f"(<a href='{model_manager.UPSTREAM_REPO}'>dkaraush/tinyasr</a>, commit "
            f"{model_manager.UPSTREAM_COMMIT[:7]}) and are verified with SHA-256. After installation everything works "
            "offline. Models are licensed GPL-3.0-or-later (Silero VAD: MIT).")
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Model", "Description", "Size", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.download_btn = QPushButton("Download missing models")
        self.download_btn.setObjectName("Primary")
        self.verify_btn = QPushButton("Verify")
        self.import_btn = QPushButton("Import file…")
        self.folder_btn = QPushButton("Open folder")
        self.close_btn = QPushButton("Close")
        row = QHBoxLayout()
        for b in (self.download_btn, self.verify_btn, self.import_btn, self.folder_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.close_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(self.table)
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addLayout(row)

        self.download_btn.clicked.connect(self._download)
        self.verify_btn.clicked.connect(self._verify)
        self.import_btn.clicked.connect(self._import)
        self.folder_btn.clicked.connect(lambda: os.startfile(paths.user_models_dir()))  # noqa: S606
        self.close_btn.clicked.connect(self.close)
        self.refresh()

    def refresh(self) -> None:
        sts = model_manager.status()
        self.table.setRowCount(len(sts))
        for i, s in enumerate(sts):
            m = s.model
            state = ("Bundled" if s.bundled else "Installed") if s.installed else \
                ("Missing (required)" if m.required else "Not installed (optional)")
            vals = [m.filename, m.description, f"{m.gz_size / 1e6:.1f} MB download", state]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if j == 3:
                    item.setForeground(Qt.darkGreen if s.installed else (Qt.red if m.required else Qt.gray))
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        missing = [s for s in sts if not s.installed]
        self.download_btn.setEnabled(bool(missing) and not self._busy)
        self.download_btn.setText("Download missing models" if missing else "All models installed")

    def _download(self) -> None:
        if self._busy:
            self._cancel.set()
            return
        keys = [s.model.key for s in model_manager.status() if not s.installed]
        if not keys:
            return
        self._busy = True
        self._cancel.clear()
        self.download_btn.setText("Cancel download")
        self.download_btn.setEnabled(True)
        self.progress.setVisible(True)
        self.status.setText("Downloading from GitHub…")

        def work():
            try:
                for k in keys:
                    model_manager.download(k, lambda f, d, t: self.bridge.progress.emit(f, d, t), self._cancel.is_set)
                self.bridge.finished.emit("")
            except model_manager.DownloadCancelled:
                self.bridge.finished.emit("Download cancelled.")
            except Exception as e:  # network errors, checksum mismatch, disk full ...
                self.bridge.finished.emit(f"Download failed: {e}")

        threading.Thread(target=work, name="model-download", daemon=True).start()

    def _on_progress(self, name: str, done: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.setText(f"Downloading {name}: {done / 1e6:.1f} / {total / 1e6:.1f} MB")

    def _on_finished(self, err: str) -> None:
        self._busy = False
        self.progress.setVisible(False)
        self.status.setText(err or "Models installed and verified. Recognition now works offline.")
        self.status.setStyleSheet(f"color: {theme.ERROR};" if err else "")
        self.refresh()
        if not err:
            self.models_changed.emit()

    def _verify(self) -> None:
        msgs = []
        for s in model_manager.status():
            if s.installed:
                ok, msg = model_manager.verify(s.model.key)
                msgs.append(("✔ " if ok else "✖ ") + msg)
        self.status.setText("\n".join(msgs) or "No models installed.")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import model file", "",
                                              "TinyASR models (*.tzf *.tzf.gz *.onnx *.onnx.gz *.tpar *.tpar.gz)")
        if not path:
            return
        name = os.path.basename(path).lower()
        key = next((k for k, m in model_manager.CATALOG.items() if name.startswith(m.filename.lower())), None)
        if key is None:
            QMessageBox.warning(self, "Import", "Unknown model file. Expected one of: " +
                                ", ".join(m.filename for m in model_manager.CATALOG.values()))
            return
        try:
            model_manager.import_file(key, path)
        except Exception as e:
            QMessageBox.critical(self, "Import failed", str(e))
            return
        self.status.setText(f"Imported {model_manager.CATALOG[key].filename}.")
        self.refresh()
        self.models_changed.emit()
