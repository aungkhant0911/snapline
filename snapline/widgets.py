"""Minimal custom UI primitives: frameless window, buttons, keycaps, toast."""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import brand_pixmap, icon, paint_icon
from .theme import font_px, get_palette
from .winutil import MSG


def qcolor(hex_color: str, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


class BrandMark(QWidget):
    def __init__(self, size: int = 24, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, brand_pixmap(self._size, self.devicePixelRatioF() or 1.0))
        p.end()


class WindowControlButton(QWidget):
    clicked = Signal()

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._hover = False
        self._pressed = False
        self.setFixedSize(42, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._refresh_tip()

    def _refresh_tip(self):
        tips = {"minimize": "Minimize", "maximize": "Maximize", "restore": "Restore down", "close": "Close"}
        self.setToolTip(tips.get(self.kind, ""))

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self._refresh_tip()
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self._pressed = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(3, 3, self.width() - 6, self.height() - 6)
        if self._hover:
            if self.kind == "close":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor("#E5484D", 235 if self._pressed else 255))
                painter.drawRoundedRect(r, 8, 8)
                col = "#FFFFFF"
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor(p["surface_3"] if self._pressed else p["surface_2"], 235))
                painter.drawRoundedRect(r, 8, 8)
                col = p["text"]
        else:
            col = p["text_2"]
        paint_icon(painter, self.kind, QRectF(13, 8, 16, 16), col)
        painter.end()


class TitleBar(QWidget):
    def __init__(self, window: "BaseWindow"):
        super().__init__(window)
        self._window = window
        self._drag_origin: QPoint | None = None
        self.setFixedHeight(48)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 8, 4)
        lay.setSpacing(9)
        lay.addWidget(BrandMark(23))
        title = QLabel("Snapline")
        title.setStyleSheet("font-size: 13.5px; font-weight: 700; background: transparent;")
        lay.addWidget(title)
        lay.addStretch(1)

        self.min_btn = WindowControlButton("minimize")
        self.max_btn = WindowControlButton("maximize")
        self.close_btn = WindowControlButton("close")
        self.min_btn.clicked.connect(window.showMinimized)
        self.max_btn.clicked.connect(window.toggle_maximize)
        self.close_btn.clicked.connect(window.close)
        lay.addSpacing(6)
        lay.addWidget(self.min_btn)
        self.max_btn.setVisible(window._resizable)
        lay.addWidget(self.max_btn)
        lay.addWidget(self.close_btn)

    def set_maximized(self, maximized: bool) -> None:
        self.max_btn.set_kind("restore" if maximized else "maximize")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            wh = self._window.windowHandle()
            if wh is not None:
                try:
                    if wh.startSystemMove():
                        event.accept()
                        return
                except Exception:
                    pass
            self._drag_origin = event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if not self._window.isMaximized():
                self._window.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_origin = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._window._resizable:
            self._window.toggle_maximize()
            event.accept()


class BaseWindow(QWidget):
    """Rounded frameless card. Resizable windows get native edge hit-testing."""

    def __init__(self, *, initial_size=(1040, 740), min_size=(900, 640), resizable: bool = True):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._resizable = bool(resizable)
        self._maximized = False
        self.setMinimumSize(*min_size)
        if not self._resizable:
            self.setFixedSize(*initial_size)
        else:
            self.resize(*initial_size)

        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(12, 12, 12, 12)
        self.outer.setSpacing(0)
        self.card = QFrame(self)
        self.card.setObjectName("WindowCard")
        self.outer.addWidget(self.card)

        self._shadow = QGraphicsDropShadowEffect(self.card)
        self._shadow.setBlurRadius(46)
        self._shadow.setOffset(0, 12)
        self._shadow.setColor(QColor(8, 14, 28, 78))
        self.card.setGraphicsEffect(self._shadow)

        self.root = QVBoxLayout(self.card)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(0)
        self.titlebar = TitleBar(self)
        self.root.addWidget(self.titlebar)

        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w, h = self.width(), self.height()
            self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)

    def toggle_maximize(self) -> None:
        if not self._resizable:
            return
        self.showNormal() if self._maximized else self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self._resizable:
            self._sync_maximized_state()

    def _sync_maximized_state(self) -> None:
        is_max = self.isMaximized()
        if is_max == self._maximized and not (is_max and self.outer.contentsMargins().left() != 0):
            return
        self._maximized = is_max
        if is_max:
            self.outer.setContentsMargins(0, 0, 0, 0)
            self.card.setGraphicsEffect(None)
        else:
            self.outer.setContentsMargins(12, 12, 12, 12)
            self.card.setGraphicsEffect(self._shadow)
        self.titlebar.set_maximized(is_max)
        self.card.setProperty("maximized", "true" if is_max else "false")
        self.card.style().unpolish(self.card)
        self.card.style().polish(self.card)
        self.card.update()

    def nativeEvent(self, eventType, message):
        try:
            if self._resizable and bytes(eventType) == b"windows_generic_MSG" and not self._maximized:
                msg = MSG.from_address(int(message))
                if msg.message == 0x0084:  # WM_NCHITTEST
                    pt = self.mapFromGlobal(QCursor.pos())
                    w, h, border = self.width(), self.height(), 14
                    if border <= pt.x() < w - border and border <= pt.y() < h - border:
                        return False, 0
                    left, right = pt.x() < border, pt.x() >= w - border
                    top, bottom = pt.y() < border, pt.y() >= h - border
                    if top and left:
                        return True, 13
                    if top and right:
                        return True, 14
                    if bottom and left:
                        return True, 16
                    if bottom and right:
                        return True, 17
                    if left:
                        return True, 10
                    if right:
                        return True, 11
                    if top:
                        return True, 12
                    if bottom:
                        return True, 15
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def center_on_screen(self) -> None:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen:
            g = screen.availableGeometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + (g.height() - self.height()) // 2)

    def present(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()


class IconButton(QWidget):
    clicked = Signal()

    def __init__(self, icon_name: str, tooltip: str = "", *, size: int = 34, icon_size: int = 18,
                 color_key: str = "text_2", surface: bool = False, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.color_key = color_key
        self.icon_size = icon_size
        self._surface = surface
        self._hover = False
        self._pressed = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self._pressed = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
        else:
            self._pressed = False
            self.update()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        bg, border = None, None
        if self._pressed:
            bg = p["surface_3"]
        elif self._hover:
            bg = p["surface_2"]
            border = p["border"] if self._surface else None
        elif self._surface:
            bg, border = p["surface"], p["border"]
        if bg:
            painter.setPen(QPen(qcolor(border), 1) if border else Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(bg))
            painter.drawRoundedRect(r, 9, 9)
        col = p["text"] if (self._hover or self._pressed) else p[self.color_key]
        off = (self.width() - self.icon_size) / 2.0
        paint_icon(painter, self.icon_name, QRectF(off, off, self.icon_size, self.icon_size), col)
        if self.hasFocus():
            painter.setPen(QPen(qcolor(p["accent"], 150), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
        painter.end()


class ThemedButton(QPushButton):
    """QPushButton with an optional vector icon whose color fits its variant."""

    def __init__(self, text: str, variant: str = "primary", icon_name: str | None = None, *,
                 icon_role: str = "auto", height: int = 38, parent=None):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_role = icon_role
        self._variant = variant
        self.setProperty("variant", variant)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMinimumHeight(height)
        self.setIconSize(QSize(16, 16))
        if icon_name:
            p = get_palette()
            role = icon_role
            if role == "auto":
                role = "on_accent" if variant in ("primary", "cta", "danger_solid") else "text"
            color = {
                "on_accent": "#FFFFFF",
                "record": p["record"],
                "text_2": p["text_2"],
            }.get(role, p["text"])
            self.setIcon(icon(icon_name, color, 16, color))


class KeyCap(QWidget):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.text = text
        self.setFont(font_px(11, 600, mono=True))
        fm = QFontMetrics(self.font())
        self.setFixedSize(max(24, fm.horizontalAdvance(text) + 15), 23)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        painter.setPen(QPen(qcolor(p["border_strong"]), 1))
        painter.setBrush(qcolor(p["surface"]))
        painter.drawRoundedRect(r, 6, 6)
        painter.setPen(QPen(qcolor(p["border"], 220), 1))
        painter.drawLine(QPointF(4, self.height() - 3.5), QPointF(self.width() - 4, self.height() - 3.5))
        painter.setFont(self.font())
        painter.setPen(qcolor(p["text_2"]))
        painter.drawText(r.adjusted(0, -0.5, 0, -0.5), Qt.AlignmentFlag.AlignCenter, self.text)
        painter.end()


class Toast(QWidget):
    """Transient confirmation pill near the bottom of a window card."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._text = ""
        self._kind = "info"
        self._fading_out = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._on_anim_finished)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self.hide()
        parent.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize:
            self._reposition()
        return False

    def _reposition(self):
        parent = self.parentWidget()
        if parent:
            self.move((parent.width() - self.width()) // 2, max(12, parent.height() - 70))

    def show_message(self, text: str, kind: str = "info", duration_ms: int = 2800) -> None:
        self._text = text
        self._kind = kind
        self._fading_out = False
        fm = QFontMetrics(font_px(12.5, 600))
        width = min(max(190, fm.horizontalAdvance(text) + 66), max(220, self.parentWidget().width() - 50))
        self.setFixedSize(width, 42)
        self._reposition()
        self._timer.stop()
        self._anim.stop()
        self._effect.setOpacity(max(self._effect.opacity(), 0.01))
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()
        self.show()
        self.raise_()
        self._timer.start(duration_ms)

    def _fade_out(self):
        self._fading_out = True
        self._anim.stop()
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_finished(self):
        if self._fading_out:
            self.hide()
            self._fading_out = False

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._kind == "error":
            bg, fg, ic = p["record"], "#FFFFFF", "info"
        elif self._kind == "success":
            bg, fg, ic = p["text"], "#FFFFFF", "check"
        else:
            bg, fg, ic = p["text"], "#FFFFFF", "info"
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(bg, 244))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 13, 13)
        paint_icon(painter, ic, QRectF(16, 12, 18, 18), fg)
        painter.setPen(qcolor(fg))
        painter.setFont(font_px(12.5, 600))
        rect = QRectF(42, 0, self.width() - 58, self.height())
        elided = QFontMetricsF(painter.font()).elidedText(self._text, Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        painter.end()

class CheckChip(QWidget):
    """Compact checkbox pill used for the two sound decisions."""

    toggled = Signal(bool)

    def __init__(self, label: str, icon_name: str | None = None, checked: bool = False,
                 tooltip: str = "", height: int = 30, parent=None):
        super().__init__(parent)
        self.label = label
        self.icon_name = icon_name
        self._checked = bool(checked)
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._text_font = font_px(12.5, 600)
        self.setFont(self._text_font)
        fm = QFontMetricsF(self._text_font)
        width = 11 + 18 + 7 + (20 if icon_name else 0) + fm.horizontalAdvance(label) + 14
        self.setFixedSize(int(round(width)), height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAccessibleName(label)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, emit: bool = False):
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self.update()
        if emit:
            self.toggled.emit(self._checked)

    def setEnabled(self, enabled: bool):
        self._enabled = bool(enabled)
        super().setEnabled(self._enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus if enabled else Qt.FocusPolicy.NoFocus)
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self._pressed = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._enabled:
            self._pressed = True
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed and self._enabled:
            self._pressed = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                self._checked = not self._checked
                self.toggled.emit(self._checked)
        else:
            self._pressed = False
            self.update()
        event.accept()

    def keyPressEvent(self, event):
        if self._enabled and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._checked = not self._checked
            self.toggled.emit(self._checked)
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if not self._enabled:
            bg, border, fg = p["surface_2"], p["border"], p["muted"]
        elif self._checked:
            bg = p["accent_soft"] if not self._hover else p["accent_soft_2"]
            border, fg = qcolor(p["accent"], 115), p["accent_text"]
        else:
            bg = p["surface_2"] if self._hover else p["surface"]
            border, fg = p["border_strong"] if self._hover else p["border"], p["text_2"]
        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(qcolor(bg))
        painter.drawRoundedRect(r, 9, 9)

        box = QRectF(11, (self.height() - 17) / 2.0, 17, 17)
        if self._checked and self._enabled:
            painter.setPen(QPen(qcolor(p["accent"]), 1.2))
            painter.setBrush(qcolor(p["accent"]))
            painter.drawRoundedRect(box, 5, 5)
            paint_icon(painter, "check", box.adjusted(3.2, 3.2, -3.2, -3.2), "#FFFFFF")
        else:
            painter.setPen(QPen(qcolor(p["border_strong"] if self._enabled else p["border"]), 1.4))
            painter.setBrush(qcolor(p["surface"]))
            painter.drawRoundedRect(box, 5, 5)

        x = 11 + 17 + 7
        if self.icon_name:
            paint_icon(painter, self.icon_name, QRectF(x, (self.height() - 15) / 2.0, 15, 15), fg)
            x += 20
        painter.setFont(self._text_font)
        painter.setPen(qcolor(fg))
        painter.drawText(QRectF(x, 0, self.width() - x - 8, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.label)
        if self.hasFocus() and self._enabled:
            painter.setPen(QPen(qcolor(p["accent"], 150), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
        painter.end()