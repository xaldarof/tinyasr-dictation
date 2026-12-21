"""Shared look: a compact dark theme and a programmatically drawn microphone icon."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
import re
import sys

from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

ACCENT = "#4f8cff"
RECORD = "#ff4d5e"
PROCESS = "#f5a524"
OK = "#33c27f"
ERROR = "#ff6b6b"

STATE_COLORS = {"idle": "#8a93a6", "recording": RECORD, "processing": PROCESS, "result": OK, "error": ERROR}

STYLESHEET = f"""
QWidget#Floating {{ background: #1c1f26; border: 1px solid #2d323d; border-radius: 12px; }}
QWidget {{ color: #e6e9ef; font-family: 'Segoe UI', 'Segoe UI Variable'; font-size: 10pt; }}
QLabel#Title {{ font-weight: 600; font-size: 10.5pt; }}
QLabel#Muted, QLabel#Hint {{ color: #8a93a6; font-size: 9pt; }}
QLabel#Status {{ font-weight: 600; }}
QLabel#Duration {{ font-family: 'Cascadia Mono', Consolas, monospace; color: #c4cad6; }}
QPlainTextEdit {{ background: #14161b; border: 1px solid #2d323d; border-radius: 8px; padding: 6px;
                 font-size: 11pt; selection-background-color: {ACCENT}; }}
QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QPushButton {{ background: #2a2f3a; border: 1px solid #353b48; border-radius: 7px; padding: 5px 12px; }}
QPushButton:hover {{ background: #323846; }}
QPushButton:disabled {{ color: #5d6473; background: #22262e; }}
QPushButton#Primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#Primary:hover {{ background: #6a9dff; }}
QPushButton#Primary:disabled {{ background: #2b3a57; border-color: #2b3a57; color: #8796b5; }}
QPushButton#Record {{ border-radius: 14px; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px;
                     padding: 0; font-size: 11pt; }}
QPushButton#Record[recording="true"] {{ background: {RECORD}; border-color: {RECORD}; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 3px; color: #a9b0bf; }}
QToolButton:hover {{ background: #2a2f3a; color: white; }}
QComboBox {{ background: #2a2f3a; border: 1px solid #353b48; border-radius: 6px; padding: 2px 8px; }}
QComboBox QAbstractItemView {{ background: #22262e; selection-background-color: {ACCENT}; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3a4150; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #4a5262; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QProgressBar {{ background: #14161b; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {OK}; border-radius: 3px; }}
QProgressBar#Busy::chunk {{ background: {PROCESS}; }}
"""

# The dictation overlay paints its own rounded background (translucent window), so only the children are styled.
OVERLAY_STYLESHEET = f"""
QWidget {{ color: #e6e9ef; font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 10pt; background: transparent; }}
QLabel#Duration {{ font-family: 'Cascadia Mono', Consolas, monospace; font-size: 8.5pt; color: #9aa2b2; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 0; color: #8b93a5; font-size: 9pt; }}
QToolButton:hover {{ background: rgba(255, 255, 255, 18); color: white; }}
QToolButton#Lang {{ background: rgba(255, 255, 255, 14); border-radius: 7px; padding: 1px 7px; font-size: 8pt;
                    font-weight: 600; color: #c4cad6; letter-spacing: 0.5px; }}
QToolButton#Lang:hover {{ background: rgba(79, 140, 255, 60); color: white; }}
QToolButton#Lang:disabled {{ color: #6c7486; background: rgba(255, 255, 255, 8); }}
QToolTip {{ background: #22262e; color: #e6e9ef; border: 1px solid #353b48; padding: 4px; }}
"""


# The stylesheets are written for Windows (96 dpi: 10pt ≈ 13 px). Qt on macOS uses 72 dpi points (10pt = 10 px), so
# scale point sizes there to keep the same layout, and use the system fonts.
FONT_SCALE = 96 / 72 if sys.platform == "darwin" else 1.0


def pt(size: float) -> float:
    return round(size * FONT_SCALE * 2) / 2


def _for_platform(css: str) -> str:
    if sys.platform != "darwin":
        return css
    css = re.sub(r"(\d+(?:\.\d+)?)pt", lambda m: f"{pt(float(m.group(1))):g}pt", css)
    css = css.replace("'Segoe UI Variable Text', 'Segoe UI'", "'.AppleSystemUIFont', 'Helvetica Neue'")
    css = css.replace("'Segoe UI', 'Segoe UI Variable'", "'.AppleSystemUIFont', 'Helvetica Neue'")
    return css.replace("'Cascadia Mono', Consolas, monospace", "Menlo, monospace")


STYLESHEET = _for_platform(STYLESHEET)
OVERLAY_STYLESHEET = _for_platform(OVERLAY_STYLESHEET)


def mic_icon(color: str = ACCENT, size: int = 64, dot: str | None = None) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64.0
    p.setBrush(QBrush(QColor(color)))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(2 * s, 2 * s, 60 * s, 60 * s))
    white = QColor("white")
    p.setBrush(QBrush(white))
    body = QPainterPath()
    body.addRoundedRect(QRectF(25 * s, 12 * s, 14 * s, 25 * s), 7 * s, 7 * s)
    p.drawPath(body)
    pen = QPen(white, 3.5 * s)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(19 * s, 20 * s, 26 * s, 24 * s), 200 * 16, 140 * 16)
    p.drawLine(QPointF(32 * s, 44 * s), QPointF(32 * s, 51 * s))
    p.drawLine(QPointF(25 * s, 51 * s), QPointF(39 * s, 51 * s))
    if dot:
        p.setPen(QPen(QColor("#1c1f26"), 3 * s))
        p.setBrush(QBrush(QColor(dot)))
        p.drawEllipse(QRectF(42 * s, 42 * s, 20 * s, 20 * s))
    p.end()
    return QIcon(pm)


def menubar_icon(size: int = 44) -> QIcon:
    """macOS menu bar icon: a black microphone used as a template (the system tints it for light/dark mode)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 44.0
    black = QColor("black")
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(black))
    body = QPainterPath()
    body.addRoundedRect(QRectF(16 * s, 4 * s, 12 * s, 22 * s), 6 * s, 6 * s)
    p.drawPath(body)
    pen = QPen(black, 3.2 * s)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(10 * s, 12 * s, 24 * s, 21 * s), 200 * 16, 140 * 16)
    p.drawLine(QPointF(22 * s, 33 * s), QPointF(22 * s, 39 * s))
    p.drawLine(QPointF(16 * s, 39.5 * s), QPointF(28 * s, 39.5 * s))
    p.end()
    icon = QIcon(pm)
    icon.setIsMask(True)
    return icon
