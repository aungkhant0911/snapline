"""Small in-window sheets used by the editor: discard confirmation and save progress."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import paint_icon
from .theme import get_palette
from .widgets import ThemedButton, qcolor


class DialogBadge(QWidget):
    def __init__(self, icon_name: str, tone: str = "accent", size: int = 44, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.tone = tone
        self._size = size
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.tone == "record":
            bg, fg = p["record_soft"], p["record"]
        elif self.tone == "success":
            bg, fg = p["success_soft"], p["success"]
        else:
            bg, fg = p["accent_soft"], p["accent_text"]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(bg))
        painter.drawRoundedRect(QRectF(0, 0, self._size, self._size), 13, 13)
        inset = 10.5
        paint_icon(painter, self.icon_name, QRectF(inset, inset, self._size - 2 * inset, self._size - 2 * inset), fg)
        painter.end()


def make_dialog_header(icon_name: str, title: str, subtitle: str = "", tone: str = "accent", icon_size: int = 44) -> QWidget:
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(14)
    lay.addWidget(DialogBadge(icon_name, tone, icon_size), 0, Qt.AlignmentFlag.AlignTop)
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(3)
    title_lbl = QLabel(title)
    title_lbl.setObjectName("ModalTitle")
    title_lbl.setStyleSheet("font-size: 19px; font-weight: 700; background: transparent;")
    col.addWidget(title_lbl)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("ModalSubtitle")
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size: 12.5px; background: transparent;")
        col.addWidget(sub)
    lay.addLayout(col, 1)
    return row


class OverlayModal(QWidget):
    """Dimmed sheet that lives inside a BaseWindow, so no extra native windows appear."""

    dismissed = Signal()

    def __init__(self, parent_window: QWidget, *, width: int = 500, closable: bool = True):
        super().__init__(parent_window)
        self._window = parent_window
        self._closable = closable
        self.modal_width = width
        self._closed = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(parent_window.rect())

        self.panel = QFrame(self)
        self.panel.setObjectName("ModalPanel")
        shadow = QGraphicsDropShadowEffect(self.panel)
        shadow.setBlurRadius(54)
        shadow.setOffset(0, 16)
        shadow.setColor(QColor(3, 8, 20, 110))
        self.panel.setGraphicsEffect(shadow)
        self.layout = QVBoxLayout(self.panel)
        self.layout.setContentsMargins(26, 23, 26, 22)
        self.layout.setSpacing(14)
        parent_window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._window and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._window.rect())
            self._position_panel()
        return False

    def _position_panel(self):
        w = min(self.modal_width, max(280, self.width() - 36))
        self.panel.setFixedWidth(w)
        self.layout.activate()
        h = min(self.panel.sizeHint().height(), max(120, self.height() - 20))
        self.panel.setFixedHeight(h)
        self.panel.move((self.width() - w) // 2, max(10, (self.height() - h) // 2))

    def show_modal(self):
        self.setGeometry(self._window.rect())
        self._position_panel()
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(*get_palette()["scrim"]))
        painter.end()

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.request_close()
        event.accept()

    def request_close(self):
        if not self._closable:
            return
        self.close_modal()
        self.dismissed.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.request_close()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept_default()
            event.accept()
            return
        super().keyPressEvent(event)

    def accept_default(self):
        pass

    def close_modal(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._window.removeEventFilter(self)
        except Exception:
            pass
        self.hide()
        self.deleteLater()


class ConfirmModal(OverlayModal):
    confirmed = Signal()

    def __init__(self, parent_window, *, title: str, message: str, confirm_label: str = "Discard",
                 cancel_label: str = "Keep editing", danger: bool = True, icon_name: str = "trash", tone: str = "record"):
        super().__init__(parent_window, width=464)
        self.layout.addWidget(make_dialog_header(icon_name, title, message, tone=tone, icon_size=42))
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        foot.setSpacing(8)
        foot.addStretch(1)
        cancel = ThemedButton(cancel_label, "secondary", height=38)
        cancel.clicked.connect(self.request_close)
        confirm = ThemedButton(confirm_label, "danger_solid" if danger else "primary", height=38)
        confirm.clicked.connect(self._confirm)
        foot.addWidget(cancel)
        foot.addWidget(confirm)
        self.layout.addLayout(foot)

    def _confirm(self):
        self.confirmed.emit()
        self.close_modal()

    def accept_default(self):
        # Enter is safe by default on destructive prompts.
        self.request_close()


class ProgressModal(OverlayModal):
    cancel_requested = Signal()

    def __init__(self, parent_window, filename: str, *, indeterminate: bool = False):
        super().__init__(parent_window, width=496, closable=False)
        self._indeterminate = bool(indeterminate)
        self._closing = False
        self.layout.addWidget(
            make_dialog_header(
                "film",
                "Saving your clip",
                "Putting the final trim together. Usually just a few seconds.",
            )
        )
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        status = QLabel("Writing file" if self._indeterminate else "Optimizing video")
        status.setStyleSheet("font-size: 13px; font-weight: 600; background: transparent;")
        row.addWidget(status)
        row.addStretch(1)
        self.percent_label = QLabel("0%")
        self.percent_label.setStyleSheet("font-size: 21px; font-weight: 700; background: transparent;")
        row.addWidget(self.percent_label)
        self.layout.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(4)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(9)
        self.layout.addWidget(self.bar)

        self.file_label = QLabel("")
        self.file_label.setObjectName("Muted")
        self.file_label.setStyleSheet("font-size: 11.5px; background: transparent;")
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._set_label(filename)
        self.layout.addWidget(self.file_label)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 3, 0, 0)
        foot.addStretch(1)
        cancel = ThemedButton("Cancel", "secondary", height=36)
        cancel.clicked.connect(self._cancel)
        foot.addWidget(cancel)
        self.layout.addLayout(foot)

        self._fake_timer = QTimer(self)
        self._fake_timer.setInterval(95)
        self._fake_timer.timeout.connect(self._fake_tick)

    def _set_label(self, text: str):
        fm = QFontMetricsF(self.file_label.font())
        self.file_label.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, 426))
        self.file_label.setToolTip(text)

    def show_modal(self):
        super().show_modal()
        if self._indeterminate:
            self._fake_timer.start()

    def _fake_tick(self):
        value = self.bar.value()
        if value < 93:
            self.set_progress(min(93, value + 2))

    def set_progress(self, value: int):
        v = max(0, min(100, int(value)))
        self.bar.setValue(v)
        self.percent_label.setText(f"{v}%")
        if v >= 100:
            self._fake_timer.stop()

    def _cancel(self):
        if self._closing:
            return
        self._closing = True
        self._fake_timer.stop()
        self.cancel_requested.emit()

    def request_close(self):
        pass

    def accept_default(self):
        pass