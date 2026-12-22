"""Tight one-screen home: one action, one sound decision, nothing else."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .config import default_video_dir
from .recorder import system_audio_available
from .theme import get_palette
from .widgets import BaseWindow, CheckChip, KeyCap, ThemedButton, qcolor


class HomeGlyph(QWidget):
    """A compact capture-frame mark: selection corners, record dot, pointer."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(112, 76)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        frame = QRectF(15, 12, 82, 48)

        painter.setPen(Qt.PenStyle.NoPen)
        for grow, alpha in ((5, 14), (2.5, 22)):
            painter.setBrush(qcolor(p["accent"], alpha))
            painter.drawRoundedRect(frame.adjusted(-grow, -grow, grow, grow), 16, 16)
        g = QLinearGradient(frame.topLeft(), frame.bottomRight())
        g.setColorAt(0.0, QColor("#EDF1FF"))
        g.setColorAt(1.0, QColor("#DEE8FF"))
        painter.setBrush(g)
        painter.setPen(QPen(qcolor(p["accent"], 220), 1.9, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(frame, 11, 11)

        painter.setPen(QPen(qcolor(p["accent"]), 1.5))
        painter.setBrush(QColor("#FFFFFF"))
        for pt in (frame.topLeft(), frame.topRight(), frame.bottomLeft(), frame.bottomRight()):
            painter.drawRoundedRect(QRectF(pt.x() - 3.5, pt.y() - 3.5, 7, 7), 2, 2)

        c = frame.center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(p["record"], 34))
        painter.drawEllipse(c, 18, 18)
        painter.setBrush(qcolor(p["record"], 58))
        painter.drawEllipse(c, 12, 12)
        painter.setBrush(QColor(p["record"]))
        painter.drawEllipse(c, 7, 7)

        cur = QPolygonF([
            QPointF(85, 51), QPointF(85, 67), QPointF(90, 62.5),
            QPointF(94, 70), QPointF(97.5, 68.3), QPointF(93.5, 61), QPointF(100, 60.5),
        ])
        painter.setPen(QPen(QColor("#FFFFFF"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor("#172033"))
        painter.drawPolygon(cur)
        painter.setPen(QPen(QColor("#172033"), 1.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor("#172033"))
        painter.drawPolygon(cur)
        painter.end()


class HomeWindow(BaseWindow):
    new_recording_requested = Signal()
    open_folder_requested = Signal()

    def __init__(self):
        super().__init__(initial_size=(584, 416), min_size=(584, 416), resizable=False)
        body = QVBoxLayout()
        body.setContentsMargins(36, 0, 36, 12)
        body.setSpacing(0)
        self.root.addLayout(body, 1)

        body.addStretch(1)
        body.addWidget(HomeGlyph(), 0, Qt.AlignmentFlag.AlignHCenter)
        body.addSpacing(9)

        title = QLabel("Record a region.")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(f"font-size: 25px; font-weight: 700; color: {get_palette()['text']}; background: transparent;")
        body.addWidget(title)
        body.addSpacing(4)

        subtitle = QLabel("Draw a rectangle. Press F9 to stop.")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet(f"font-size: 13.5px; color: {get_palette()['text_2']}; background: transparent;")
        body.addWidget(subtitle)
        body.addSpacing(15)

        self.new_btn = ThemedButton("New recording", "cta", "record-ring", height=46)
        self.new_btn.setMinimumWidth(204)
        self.new_btn.setToolTip("Draw a rectangle to record (Ctrl+Shift+R)")
        shadow = QGraphicsDropShadowEffect(self.new_btn)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(59, 91, 255, 70))
        self.new_btn.setGraphicsEffect(shadow)
        self.new_btn.clicked.connect(self.new_recording_requested.emit)
        body.addWidget(self.new_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        body.addSpacing(9)

        self.sound_chip = CheckChip(
            "Record system sound",
            icon_name="volume",
            checked=system_audio_available(),
            tooltip="Include audio playing on this PC (what you hear).",
        )
        self.sound_chip.toggled.connect(self._on_sound_toggled)
        body.addWidget(self.sound_chip, 0, Qt.AlignmentFlag.AlignHCenter)
        body.addSpacing(8)

        keys = QHBoxLayout()
        keys.setContentsMargins(0, 0, 0, 0)
        keys.setSpacing(5)
        keys.addStretch(1)
        for i, key in enumerate(("Ctrl", "Shift", "R")):
            if i:
                plus = QLabel("+")
                plus.setObjectName("Muted")
                plus.setStyleSheet("font-size: 11px; background: transparent;")
                keys.addWidget(plus)
            keys.addWidget(KeyCap(key))
        keys.addStretch(1)
        body.addLayout(keys)
        body.addStretch(1)

        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        footer.setSpacing(8)
        self._save_note_text = "Saves to Videos\\" + default_video_dir().name
        self.status_label = QLabel(self._save_note_text)
        self.status_label.setObjectName("Muted")
        self.status_label.setStyleSheet("font-size: 11.5px; background: transparent;")
        footer.addWidget(self.status_label)
        footer.addStretch(1)
        open_btn = ThemedButton("Open folder", "ghost", "folder", height=32)
        open_btn.clicked.connect(self.open_folder_requested.emit)
        footer.addWidget(open_btn)
        body.addLayout(footer)

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._reset_status)

    def record_sound(self) -> bool:
        return self.sound_chip.isChecked()

    def _on_sound_toggled(self, checked: bool):
        if checked and not system_audio_available():
            self.sound_chip.setChecked(False)
            self.show_status("No playback device found for system sound.", "error", 3600)

    def _reset_status(self):
        p = get_palette()
        self.status_label.setText(self._save_note_text)
        self.status_label.setToolTip("")
        self.status_label.setStyleSheet(f"font-size: 11.5px; color: {p['muted']}; background: transparent;")

    def show_status(self, text: str, kind: str = "info", duration_ms: int = 3200) -> None:
        """Footer doubles as a quiet status line, so nothing overlaps the main UI."""
        p = get_palette()
        color = p["success"] if kind == "success" else (p["record"] if kind == "error" else p["accent_text"])
        fm = QFontMetricsF(self.status_label.font())
        self.status_label.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, 395))
        self.status_label.setToolTip(text)
        self.status_label.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {color}; background: transparent;"
        )
        self._status_timer.start(duration_ms)