"""Compact dictation overlay: a small always-on-top pill that shows the recognition live, one sentence per line.

It never takes focus from the app you are typing in: it is shown without activating, is a WS_EX_NOACTIVATE tool
window (clicks on it don't activate it; it is not in the taskbar or Alt+Tab) and, while recording / recognizing, it is
click-through, so the mouse reaches the window underneath as if the overlay was not there.

    ╭──────────────────────────────────╮
    │ ● 0:12  ▁▃▅▂▇▃▁          UZ  ⚙ ✕ │   state dot, timer, live level, language chip
    │ Salom, bugun ishga boraman.      │   previous sentence
    │ Ertaga soat beshda uchrash…      │   current sentence (grey while not final)
    ╰──────────────────────────────────╯
"""

from __future__ import annotations

import os
import sys
import re
from collections import deque

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from app.config import LANGUAGE_LABELS
from app.core.state import AppState
from app.ui import theme

WIDTH = 240
LINES = 2

SHORT_LANG = {"uz-Latn": "UZ", "uz-Cyrl": "ЎЗ", "uz-Latin-Russian": "UZ+RU", "en": "EN", "auto": "AUTO"}

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text or "") if s.strip()]


class _Dot(QWidget):
    """State indicator; pulses while recording."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(12, 12)
        self.color = QColor(theme.STATE_COLORS["idle"])
        self.pulse = False
        self._phase = 0
        self._timer = QTimer(self, interval=60, timeout=self._tick)

    def set(self, color: str, pulse: bool) -> None:
        self.color = QColor(color)
        self.pulse = pulse
        self._timer.start() if pulse else self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 1) % 30
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if self.pulse:
            t = abs(15 - self._phase) / 15.0  # 1 → 0 → 1
            halo = QColor(self.color)
            halo.setAlphaF(0.15 + 0.25 * (1 - t))
            p.setBrush(halo)
            p.drawEllipse(QRectF(0, 0, 12, 12))
        p.setBrush(self.color)
        p.drawEllipse(QRectF(3, 3, 6, 6))


class _Wave(QWidget):
    """Scrolling microphone level bars."""

    BARS = 18

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.BARS * 4, 16)
        self.levels: deque[float] = deque([0.0] * self.BARS, maxlen=self.BARS)
        self.color = QColor(theme.RECORD)
        self.active = False

    def push(self, level: float) -> None:
        self.levels.append(max(0.0, min(1.0, level)))
        self.update()

    def reset(self) -> None:
        self.levels.extend([0.0] * self.BARS)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        h = self.height()
        for i, lv in enumerate(self.levels):
            bh = max(2.0, lv * h) if self.active else 2.0
            c = QColor(self.color if self.active else QColor("#4a5160"))
            c.setAlphaF(0.35 + 0.65 * (i + 1) / self.BARS if self.active else 1.0)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(i * 4, (h - bh) / 2, 2, bh), 1, 1)


class _Line(QWidget):
    """One line of text, cut at the *start* ("…end of the sentence") so the newest words stay visible."""

    # current sentence bright (its unfinished words a little softer), the previous one dimmed
    COLORS = {"text": "#eef1f6", "live": "#c9cfda", "old": "#7d8597", "hint": "#6c7486", "error": theme.ERROR}

    def __init__(self):
        super().__init__()
        f = QFont(self.font())
        f.setPointSizeF(theme.pt(10))
        self.setFont(f)
        self.setFixedHeight(QFontMetrics(f).height() + 2)
        self.text = ""
        self.kind = "text"
        self.elide = Qt.ElideLeft

    def set(self, text: str, kind: str = "text", elide=Qt.ElideLeft) -> None:
        if (text, kind, elide) != (self.text, self.kind, self.elide):
            self.text, self.kind, self.elide = text, kind, elide
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setPen(QColor(self.COLORS.get(self.kind, self.COLORS["text"])))
        shown = QFontMetrics(self.font()).elidedText(self.text, self.elide, self.width())
        p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, shown)


class FloatingWindow(QWidget):
    record_clicked = Signal()
    settings_clicked = Signal()
    language_changed = Signal(str)
    hidden = Signal()
    moved = Signal(int, int)

    def __init__(self):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        super().__init__(None, flags)
        self.setObjectName("Floating")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWindowTitle("TinyASR Dictation")
        self.setWindowIcon(theme.mic_icon())
        self.setStyleSheet(theme.OVERLAY_STYLESHEET)
        self.setFixedWidth(WIDTH)
        self.state = AppState.IDLE
        self._drag: QPoint | None = None
        self._dragged = False
        self._hints = ("", "")
        self._target = ""
        self._languages: list[str] = []
        self._language = ""
        self._final = ""
        self._live: tuple[str, str] = ("", "")
        self._message = ""
        self._click_through: bool | None = None
        self._hide_timer = QTimer(self, singleShot=True, timeout=self.hide)

        self.dot = _Dot()
        self.dot.setToolTip("Start / stop recording")
        self.duration_label = QLabel("0:00")
        self.duration_label.setObjectName("Duration")
        self.wave = _Wave()
        self.lang_btn = QToolButton()
        self.lang_btn.setObjectName("Lang")
        self.lang_btn.setFocusPolicy(Qt.NoFocus)
        self.settings_btn = QToolButton(text="⚙")
        self.settings_btn.setToolTip("Settings")
        self.close_btn = QToolButton(text="✕")
        self.close_btn.setToolTip("Hide (the app keeps running in the tray)")
        for b in (self.settings_btn, self.close_btn):
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(QSize(20, 20))
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        header.addWidget(self.dot)
        header.addWidget(self.duration_label)
        header.addWidget(self.wave)
        header.addStretch(1)
        header.addWidget(self.lang_btn)
        header.addWidget(self.settings_btn)
        header.addWidget(self.close_btn)

        self.lines = [_Line() for _ in range(LINES)]
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 10, 9)
        root.setSpacing(3)
        root.addLayout(header)
        for ln in self.lines:
            root.addWidget(ln)

        self.lang_btn.clicked.connect(self._next_language)
        self.settings_btn.clicked.connect(self.settings_clicked)
        self.close_btn.clicked.connect(self.hide)
        self.set_state(AppState.IDLE)
        self.adjustSize()

    # ---------------- public API ----------------
    def set_hotkey_hints(self, toggle: str, insert: str) -> None:
        self._hints = (toggle, insert)
        self.dot.setToolTip(f"Start / stop recording ({toggle})" if toggle else "Start / stop recording")
        self._render()

    def set_languages(self, codes: list[str], current: str) -> None:
        self._languages = list(codes) + ["auto"]
        self._language = current if current in self._languages else self._languages[0]
        self._update_lang_btn()

    def set_state(self, state: AppState, message: str = "") -> None:
        self.state = state
        rec, busy = state == AppState.RECORDING, state == AppState.PROCESSING
        self.dot.set(theme.STATE_COLORS[state.value], pulse=rec or busy)
        self.wave.active = rec
        self.wave.setVisible(rec)
        if not rec:
            self.wave.reset()
        self.duration_label.setVisible(rec or busy)
        self.lang_btn.setEnabled(not (rec or busy))
        self.settings_btn.setVisible(not (rec or busy))
        self.close_btn.setVisible(not (rec or busy))
        if rec:
            self._final, self._live = "", ("", "")
        self._message = message
        self._hide_timer.stop()
        self._apply_overlay_style()
        self._render()

    def set_level(self, level: float) -> None:
        self.wave.push(level)

    def set_duration(self, seconds: float) -> None:
        s = int(seconds)
        self.duration_label.setText(f"{s // 60}:{s % 60:02d}")

    def set_live(self, committed: str, partial: str) -> None:
        """Text so far while recording: committed (final) sentences and the partial (still changing) words."""
        self._live = (committed, partial)
        self._message = ""
        self._render()

    def set_text(self, text: str) -> None:
        """The final text of a dictation (what Insert pastes)."""
        self._final = text or ""
        self._live = (self._final, "")
        self._render()

    def text(self) -> str:
        return self._final.strip()

    def show_message(self, message: str) -> None:
        self._message = message
        self._render()

    def set_target(self, name: str) -> None:
        self._target = name
        self.setToolTip(f"Text goes to {name}" if name else "")
        self._render()

    def lines_text(self) -> list[str]:
        return [ln.text for ln in self.lines]

    def hide_later(self, ms: int) -> None:
        self._hide_timer.start(ms)

    def show_near_cursor_or_saved(self, pos: list[int] | None) -> None:
        self._hide_timer.stop()
        if not self.isVisible():
            self.adjustSize()
            screen = QGuiApplication.primaryScreen().availableGeometry()
            if pos and len(pos) == 2 and screen.adjusted(-50, -50, 50, 50).contains(QPoint(*pos)):
                x = min(max(pos[0], screen.left()), screen.right() - self.width())
                y = min(max(pos[1], screen.top()), screen.bottom() - self.height())
                self.move(QPoint(x, y))
            else:  # bottom centre, just above the taskbar
                self.move(screen.center().x() - self.width() // 2, screen.bottom() - self.height() - 48)
        self.show()
        self._apply_overlay_style()
        self.raise_()

    # ---------------- rendering ----------------
    def _render(self) -> None:
        st = self.state
        msg = self._message
        error = st == AppState.ERROR
        toggle = self._hints[0]
        rows: list[tuple[str, str]] = []
        if error and msg:
            rows = self._wrap(msg, "error")
        elif st == AppState.RECORDING:
            committed, partial = self._live
            sents = [(s, "text") for s in split_sentences(committed)]
            sents += [(s, "live") for s in split_sentences(partial)]
            if not sents:
                hint = f"{toggle} stop · Esc cancel" if toggle else "Esc cancel"
                rows = [("Listening…", "live"), (msg or hint, "hint")]
            else:
                rows = sents[-LINES:]
        elif st == AppState.PROCESSING:
            sents = [(s, "text") for s in split_sentences(" ".join(self._live).strip())]
            rows = sents[-LINES:] or [("Recognizing…", "live")]
        elif self._final or msg:
            sents = [(s, "text") for s in split_sentences(self._final)][-(LINES - (1 if msg else 0)):]
            rows = sents + ([(msg, "hint")] if msg else [])
            if len(rows) > LINES:
                rows = rows[-LINES:]
            if not sents and msg:
                rows = self._wrap(msg, "hint")
        else:
            rows = [("Ready", "old"),
                    (f"{toggle} to dictate" + (f" → {self._target}" if self._target else "") if toggle else
                     "Click ● to dictate", "hint")]
        if len(rows) < LINES:
            pad = [("", "text")] * (LINES - len(rows))
            # live text grows upwards from the bottom line, so it does not jump when recording stops
            rows = pad + rows if st in (AppState.RECORDING, AppState.PROCESSING) else rows + pad
        for i, (ln, (text, kind)) in enumerate(zip(self.lines, rows)):
            # the older line is dimmed; error / hint text wraps from the right instead of keeping the end
            if kind == "text" and i < LINES - 1 and st == AppState.RECORDING:
                kind = "old"
            ln.set(text, kind, Qt.ElideRight if kind in ("error", "hint") else Qt.ElideLeft)
        self.lines[-1].setToolTip(msg if msg and len(msg) > 40 else "")

    def _wrap(self, text: str, kind: str) -> list[tuple[str, str]]:
        """Word-wrap a message into at most LINES lines (the last one elided)."""
        fm = QFontMetrics(self.lines[0].font())
        width = max(80, self.lines[0].width() or WIDTH - 24)
        out: list[list[str]] = [[]]
        for word in text.split():
            if len(out) < LINES and out[-1] and fm.horizontalAdvance(" ".join(out[-1] + [word])) > width:
                out.append([])
            out[-1].append(word)  # the last line takes the rest; it is elided when painted
        out_text = [" ".join(ws) for ws in out]
        return [(t, kind) for t in out_text]

    def _update_lang_btn(self) -> None:
        self.lang_btn.setText(SHORT_LANG.get(self._language, self._language[:5].upper()))
        self.lang_btn.setToolTip(f"Language: {LANGUAGE_LABELS.get(self._language, self._language)} (click to change)")

    def _next_language(self) -> None:
        if not self._languages:
            return
        i = (self._languages.index(self._language) + 1) % len(self._languages) if self._language in self._languages \
            else 0
        self._language = self._languages[i]
        self._update_lang_btn()
        self.language_changed.emit(self._language)

    def _apply_overlay_style(self) -> None:
        if (os.name != "nt" and sys.platform != "darwin") or not self.isVisible():
            return
        click_through = self.state in (AppState.RECORDING, AppState.PROCESSING)
        try:
            from app.utils.system import api
            api.set_overlay_style(int(self.winId()), click_through)
            self._click_through = click_through
        except Exception:  # pragma: no cover - cosmetic
            pass

    # ---------------- painting / events ----------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, QColor(20, 22, 28, 236))
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.drawPath(path)

    def showEvent(self, e):
        super().showEvent(e)
        self._apply_overlay_style()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._hide_timer.stop()
        self.hidden.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragged = False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._dragged = True
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            if self._dragged:
                self.moved.emit(self.x(), self.y())
            elif self.dot.geometry().adjusted(-6, -6, 6, 6).contains(e.position().toPoint()):
                self.record_clicked.emit()
        super().mouseReleaseEvent(e)
