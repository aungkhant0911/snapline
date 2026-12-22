"""Rectangle selection and the lightweight recording overlays."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

from .config import new_draft_path, remove_draft
from .icons import paint_icon
from .recorder import ScreenRecorder
from .theme import font_px
from .utils import clamp, format_clock
from .winutil import exclude_from_capture, monitor_rect_for_hwnd

FPS = 30
_MIN_W, _MIN_H = 84, 60


def _rounded(painter: QPainter, rect: QRectF, color: QColor, radius: float, border: QColor | None = None, border_width: float = 1.0):
    painter.setPen(QPen(border, border_width) if border else Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(rect, radius, radius)


def _dot(painter: QPainter, center: QPointF, radius: float, color: QColor):
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(center, radius, radius)


class SelectionOverlay(QWidget):
    """Dimmed full-screen overlay where the user drags out the recording region."""

    selectionFinished = Signal(QRect, object)
    dragStarted = Signal(object)
    cancelRequested = Signal()

    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.screen = screen
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._bg = None
        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._dragging = False
        self._hint_text = ""
        self._hint_token = 0
        self._monitor_phys: dict | None = None

    def prepare(self) -> None:
        try:
            pm = self.screen.grabWindow(0)
            if pm is not None and not pm.isNull():
                pm.setDevicePixelRatio(float(self.screen.devicePixelRatio() or 1.0))
                self._bg = pm
        except Exception:
            self._bg = None

    def open_overlay(self) -> None:
        self.setGeometry(self.screen.geometry())
        self.show()
        self.raise_()
        try:
            self._monitor_phys = monitor_rect_for_hwnd(int(self.winId()))
        except Exception:
            self._monitor_phys = None
        self.update()

    def activate_for_pointer(self) -> None:
        try:
            self.raise_()
            self.activateWindow()
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        except Exception:
            pass

    def close_overlay(self) -> None:
        try:
            if self._dragging:
                self.releaseMouse()
        except Exception:
            pass
        self._dragging = False
        self.hide()
        self.close()

    def _clamp_point(self, pt: QPoint) -> QPoint:
        return QPoint(int(clamp(pt.x(), 0, max(0, self.width() - 1))), int(clamp(pt.y(), 0, max(0, self.height() - 1))))

    def _selection_rect(self) -> QRect | None:
        if self._origin is None or self._current is None:
            return None
        x0, y0, x1, y1 = self._origin.x(), self._origin.y(), self._current.x(), self._current.y()
        return QRect(min(x0, x1), min(y0, y1), abs(x1 - x0) + 1, abs(y1 - y0) + 1)

    def _phys_size(self, rect: QRect) -> tuple[int, int]:
        dpr = float(self.screen.devicePixelRatio() or 1.0)
        return max(1, int(round(rect.width() * dpr))), max(1, int(round(rect.height() * dpr)))

    def _phys_cursor(self, pt: QPoint) -> tuple[int, int]:
        dpr = float(self.screen.devicePixelRatio() or 1.0)
        m = self._monitor_phys or {"left": 0, "top": 0}
        return int(m.get("left", 0) + round(pt.x() * dpr)), int(m.get("top", 0) + round(pt.y() * dpr))

    def _flash_hint(self, text: str) -> None:
        self._hint_text = text
        self._hint_token += 1
        token = self._hint_token
        self.update()
        QTimer.singleShot(1700, lambda: self._clear_hint(token))

    def _clear_hint(self, token: int) -> None:
        if token == self._hint_token:
            self._hint_text = ""
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.activate_for_pointer()
            self._origin = self._clamp_point(event.position().toPoint())
            self._current = QPoint(self._origin)
            self._dragging = True
            self._hint_text = ""
            self.dragStarted.emit(self)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and self._origin is not None:
            self._current = self._clamp_point(event.position().toPoint())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._current = self._clamp_point(event.position().toPoint())
            self._dragging = False
            rect = self._selection_rect()
            self.update()
            event.accept()
            if rect is None or rect.width() < _MIN_W or rect.height() < _MIN_H:
                self._origin = None
                self._current = None
                self._flash_hint("Drag a little farther to select a recording area")
                return
            self.selectionFinished.emit(rect, self)
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    # ---- painting -------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(7, 10, 18, 150))
        rect = self._selection_rect()
        if self._dragging and rect is not None:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(QRectF(rect), Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

            rf = QRectF(rect).adjusted(0.0, 0.0, -1.0, -1.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 235), 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawRoundedRect(rf.adjusted(-2.0, -2.0, 2.0, 2.0), 3, 3)
            painter.setPen(QPen(QColor("#4F70FF"), 2.4))
            painter.drawRoundedRect(rf, 2, 2)
            self._draw_corner_marks(painter, rf)
            self._draw_size_badge(painter, rect)
            self._draw_lens(painter, self._current or self._origin or QPoint(0, 0))
        elif not self._dragging:
            self._draw_instructions(painter, w)
        if self._hint_text:
            self._draw_hint(painter, w, h)
        painter.end()

    def _draw_corner_marks(self, painter: QPainter, rf: QRectF):
        arm, inset = 13.0, 5.0
        if rf.width() <= 2 * arm + 2 * inset or rf.height() <= 2 * arm + 2 * inset:
            return
        painter.setPen(QPen(QColor(255, 255, 255, 245), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        l, t, r, b = rf.left() + inset, rf.top() + inset, rf.right() - inset, rf.bottom() - inset
        painter.drawPolyline([QPointF(l, t + arm), QPointF(l, t), QPointF(l + arm, t)])
        painter.drawPolyline([QPointF(r - arm, t), QPointF(r, t), QPointF(r, t + arm)])
        painter.drawPolyline([QPointF(r, b - arm), QPointF(r, b), QPointF(r - arm, b)])
        painter.drawPolyline([QPointF(l + arm, b), QPointF(l, b), QPointF(l, b - arm)])

    def _draw_size_badge(self, painter: QPainter, rect: QRect):
        pw, ph = self._phys_size(rect)
        text = f"{pw} × {ph}"
        font = font_px(12.5, 700, mono=True)
        painter.setFont(font)
        fm = QFontMetricsF(font)
        bw, bh = max(86.0, fm.horizontalAdvance(text) + 26.0), 28.0
        x = rect.right() - bw - 8
        y = rect.bottom() - bh - 8
        if rect.width() < int(bw) + 24:
            x = rect.center().x() - bw / 2
        if rect.height() < 56:
            y = rect.top() - bh - 10 if rect.top() - bh - 10 >= 6 else rect.top() + 8
        x = float(clamp(x, 8.0, max(8.0, self.width() - bw - 8.0)))
        y = float(clamp(y, 8.0, max(8.0, self.height() - bh - 8.0)))
        badge = QRectF(x, y, bw, bh)
        _rounded(painter, badge, QColor(11, 15, 25, 238), 9, QColor(255, 255, 255, 40))
        painter.setPen(QColor(255, 255, 255, 248))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _lens_center(self, cursor: QPoint) -> QPointF:
        r, off = 50.0, 76.0
        cx, cy = cursor.x() + off, cursor.y() + off
        if cx + r + 10 > self.width():
            cx = cursor.x() - off
        if cy + r + 42 > self.height():
            cy = cursor.y() - off
        cx = clamp(cx, r + 8, max(r + 8, self.width() - r - 8))
        cy = clamp(cy, r + 8, max(r + 8, self.height() - r - 46))
        return QPointF(cx, cy)

    def _draw_lens(self, painter: QPainter, cursor: QPoint):
        center = self._lens_center(cursor)
        radius = 50.0
        circle = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 95))
        painter.drawEllipse(circle.translated(0, 5))
        path = QPainterPath()
        path.addEllipse(circle)
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(circle, QColor("#1A2232"))
        if self._bg is not None:
            zoom = 2.5
            painter.translate(center.x() - cursor.x() * zoom, center.y() - cursor.y() * zoom)
            painter.scale(zoom, zoom)
            painter.drawPixmap(0, 0, self._bg)
        else:
            painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
            step = 16
            cx0, cy0 = int(cursor.x() // step) * step, int(cursor.y() // step) * step
            for i in range(-6, 7):
                px = center.x() + (cx0 + i * step - cursor.x()) * 2.5
                py = center.y() + (cy0 + i * step - cursor.y()) * 2.5
                painter.drawLine(QPointF(px, circle.top()), QPointF(px, circle.bottom()))
                painter.drawLine(QPointF(circle.left(), py), QPointF(circle.right(), py))
        painter.restore()

        # Crosshair.
        for width, color in ((3.4, QColor(255, 255, 255, 225)), (1.8, QColor("#4F70FF"))):
            painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for a, b in (
                (QPointF(center.x() - 13, center.y()), QPointF(center.x() - 4, center.y())),
                (QPointF(center.x() + 4, center.y()), QPointF(center.x() + 13, center.y())),
                (QPointF(center.x(), center.y() - 13), QPointF(center.x(), center.y() - 4)),
                (QPointF(center.x(), center.y() + 4), QPointF(center.x(), center.y() + 13)),
            ):
                painter.drawLine(a, b)
        painter.setPen(QPen(QColor("#4F70FF"), 2.0))
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawRoundedRect(QRectF(center.x() - 3.5, center.y() - 3.5, 7, 7), 1.5, 1.5)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(10, 14, 24, 210), 6.0))
        painter.drawEllipse(circle.adjusted(-2.5, -2.5, 2.5, 2.5))
        painter.setPen(QPen(QColor(255, 255, 255, 245), 2.6))
        painter.drawEllipse(circle)

        px, py = self._phys_cursor(cursor)
        text = f"{px}, {py}"
        font = font_px(11.5, 600, mono=True)
        painter.setFont(font)
        fm = QFontMetricsF(font)
        bw, bh = fm.horizontalAdvance(text) + 20, 25.0
        by = center.y() + radius + 9
        if by + bh > self.height() - 4:
            by = center.y() - radius - bh - 9
        bx = clamp(center.x() - bw / 2, 6.0, max(6.0, self.width() - bw - 6.0))
        pill = QRectF(bx, by, bw, bh)
        _rounded(painter, pill, QColor(11, 15, 25, 240), 8, QColor(255, 255, 255, 44))
        painter.setPen(QColor(255, 255, 255, 242))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_instructions(self, painter: QPainter, w: int):
        title = "Drag to select an area to record"
        font = font_px(14.0, 600)
        painter.setFont(font)
        tw = QFontMetricsF(font).horizontalAdvance(title)
        bw, bh = tw + 72.0, 44.0
        bx, by = (w - bw) / 2.0, 34.0
        pill = QRectF(bx, by, bw, bh)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 65))
        painter.drawRoundedRect(pill.translated(0, 5), 15, 15)
        _rounded(painter, pill, QColor(11, 15, 25, 234), 14, QColor(255, 255, 255, 34))
        _dot(painter, QPointF(bx + 25, by + bh / 2), 9.0, QColor(240, 68, 82, 38))
        _dot(painter, QPointF(bx + 25, by + bh / 2), 5.0, QColor(255, 82, 94))
        painter.setPen(QColor(248, 250, 255, 250))
        painter.drawText(QRectF(bx + 42, by, tw + 14, bh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        sub = "Press Esc to cancel"
        painter.setFont(font_px(11.5, 500))
        sw = QFontMetricsF(painter.font()).horizontalAdvance(sub) + 20
        painter.setPen(QColor(255, 255, 255, 205))
        painter.drawText(QRectF((w - sw) / 2.0, by + bh + 10, sw, 24), Qt.AlignmentFlag.AlignCenter, sub)

    def _draw_hint(self, painter: QPainter, w: int, h: int):
        font = font_px(12.5, 600)
        painter.setFont(font)
        bw = QFontMetricsF(font).horizontalAdvance(self._hint_text) + 54.0
        bh = 38.0
        bx, by = (w - bw) / 2.0, h - 86.0
        pill = QRectF(bx, by, bw, bh)
        _rounded(painter, pill, QColor(11, 15, 25, 244), 12, QColor(242, 180, 76, 150))
        _dot(painter, QPointF(bx + 20, by + bh / 2), 4.0, QColor("#F2B44C"))
        painter.setPen(QColor(255, 255, 255, 244))
        painter.drawText(QRectF(bx + 34, by, bw - 44, bh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._hint_text)

class RegionBorder(QWidget):
    """Non-interactive red frame kept outside the captured pixels."""

    MARGIN = 14

    def __init__(self, logical_region: QRect):
        flags = (
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
        )
        super().__init__(None, flags)
        self._region = QRect(logical_region)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(logical_region.adjusted(-self.MARGIN, -self.MARGIN, self.MARGIN, self.MARGIN))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        m = float(self.MARGIN)
        frame = QRectF(m - 3.5, m - 3.5, self._region.width() + 7.0, self._region.height() + 7.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(8, 10, 18, 180), 5.0))
        painter.drawRoundedRect(frame, 4, 4)
        painter.setPen(QPen(QColor("#FF4D5B"), 2.6))
        painter.drawRoundedRect(frame, 4, 4)
        painter.end()


class RecordingHUD(QWidget):
    """Floating pill: live timer, Cancel, and Stop (F9)."""

    cancelRequested = Signal()
    stopRequested = Signal()

    WIDTH = 308
    HEIGHT = 64
    PILL = QRectF(6, 6, 296, 52)
    CANCEL_RECT = QRectF(112, 13, 66, 38)
    STOP_RECT = QRectF(184, 13, 108, 38)

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setMouseTracking(True)
        self._elapsed = 0.0
        self._finishing = False
        self._finishing_label = "Finishing clip…"
        self._hover = 0
        self._pressed = 0
        self._pulse = QTimer(self)
        self._pulse.setInterval(70)
        self._pulse.timeout.connect(self._on_pulse)
        self._pulse.start()

    def _on_pulse(self):
        if not self._finishing:
            self.update()

    def set_elapsed(self, seconds: float):
        self._elapsed = max(0.0, float(seconds))
        self.update()

    def set_finishing(self, label: str = "Finishing clip…"):
        self._finishing = True
        self._finishing_label = label
        self._hover = 0
        self._pressed = 0
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def _button_at(self, pos: QPointF) -> int:
        if self._finishing:
            return 0
        if self.CANCEL_RECT.contains(pos):
            return 1
        if self.STOP_RECT.contains(pos):
            return 2
        return 0

    def mouseMoveEvent(self, event):
        idx = self._button_at(event.position())
        if idx != self._hover:
            self._hover = idx
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        self._hover = 0
        self._pressed = 0
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._button_at(event.position())
            if idx:
                self._pressed = idx
                self.update()
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            was = self._pressed
            self._pressed = 0
            self.update()
            if was and self._button_at(event.position()) == was:
                if was == 1:
                    self.cancelRequested.emit()
                elif was == 2:
                    self.stopRequested.emit()
            event.accept()

    def _draw_keycap(self, painter: QPainter, rect: QRectF, label: str):
        _rounded(painter, rect, QColor(255, 255, 255, 58), 6, QColor(255, 255, 255, 68))
        painter.setFont(font_px(10.0, 700, mono=True))
        painter.setPen(QColor(255, 255, 255, 232))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pill = self.PILL

        painter.setPen(Qt.PenStyle.NoPen)
        for grow, dy, alpha in ((5, 5, 18), (3, 4, 30), (1, 3, 42)):
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(pill.adjusted(-grow, -grow + dy, grow, grow + dy), 18, 18)

        grad = QLinearGradient(0, pill.top(), 0, pill.bottom())
        grad.setColorAt(0.0, QColor(22, 29, 46, 247))
        grad.setColorAt(1.0, QColor(10, 15, 26, 249))
        painter.setBrush(grad)
        painter.setPen(QPen(QColor(255, 255, 255, 32), 1.0))
        painter.drawRoundedRect(pill, 17, 17)
        painter.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
        painter.drawLine(QPointF(pill.left() + 18, pill.top() + 1.5), QPointF(pill.right() - 18, pill.top() + 1.5))

        cy = pill.center().y()
        _dot(painter, QPointF(25, cy), 5.2, QColor("#8E9AB0") if self._finishing else QColor("#FF5260"))
        if not self._finishing:
            pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 5.6)
            _dot(painter, QPointF(25, cy), 8.0 + 3.0 * pulse, QColor(255, 77, 91, int(66 - 38 * pulse)))

        if self._finishing:
            painter.setFont(font_px(13.0, 600))
            painter.setPen(QColor(237, 242, 251, 238))
            painter.drawText(QRectF(40, pill.top(), 250, pill.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._finishing_label)
            painter.end()
            return

        painter.setFont(font_px(15.6, 700, mono=True))
        painter.setPen(QColor(248, 250, 255, 250))
        painter.drawText(QRectF(39, pill.top(), 66, pill.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, format_clock(self._elapsed))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        painter.drawLine(QPointF(106.5, pill.top() + 14), QPointF(106.5, pill.bottom() - 14))

        # Cancel (discard) button.
        cr = self.CANCEL_RECT
        if self._pressed == 1:
            _rounded(painter, cr, QColor(255, 255, 255, 38), 10)
        elif self._hover == 1:
            _rounded(painter, cr, QColor(255, 255, 255, 22), 10)
        cfont = font_px(12.2, 600)
        painter.setFont(cfont)
        cw = QFontMetricsF(cfont).horizontalAdvance("Cancel")
        total_c = 10 + 5 + cw
        cx = cr.center().x() - total_c / 2.0
        paint_icon(painter, "close", QRectF(cx, cr.center().y() - 5.5, 11, 11), "#DCE3EF")
        painter.setPen(QColor(226, 232, 243, 238))
        painter.drawText(QRectF(cx + 15, cr.top(), cw + 4, cr.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Cancel")

        # Stop & edit button.
        r = self.STOP_RECT
        if self._pressed == 2:
            stop_col = QColor("#D63543")
        elif self._hover == 2:
            stop_col = QColor("#FF5D6A")
        else:
            stop_col = QColor("#F04452")
        _rounded(painter, r, stop_col, 10, QColor(255, 255, 255, 26))
        sfont = font_px(12.5, 700)
        painter.setFont(sfont)
        sw = QFontMetricsF(sfont).horizontalAdvance("Stop")
        total = 11 + 6 + sw + 7 + 24
        sx = r.center().x() - total / 2.0
        paint_icon(painter, "stop", QRectF(sx, r.center().y() - 5.5, 11, 11), "#FFFFFF")
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRectF(sx + 17, r.top(), sw + 4, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Stop")
        self._draw_keycap(painter, QRectF(sx + 17 + sw + 7, r.center().y() - 9.5, 24, 19), "F9")
        painter.end()


class CaptureController(QObject):
    """Small state machine: choose -> record -> finish."""

    selectionCancelled = Signal()
    recordingStarted = Signal()
    recordingReady = Signal(str, dict)
    recordingFailed = Signal(str)
    recordingCancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "idle"
        self._record_audio = False
        self._cancel_requested = False
        self._overlays: list[SelectionOverlay] = []
        self._selection_info: dict | None = None
        self._border: RegionBorder | None = None
        self._hud: RecordingHUD | None = None
        self._recorder: ScreenRecorder | None = None
        self._draft_path = None
        self._hud_inside = False

    def _set_state(self, state: str) -> None:
        self.state = state

    # ---- selection ------------------------------------------------------
    def begin_selection(self, record_audio: bool | None = None) -> bool:
        if self.state != "idle":
            return False
        if record_audio is not None:
            self._record_audio = bool(record_audio)
        self._set_state("selecting")
        self._selection_info = None
        overlays = [SelectionOverlay(screen) for screen in QApplication.screens()]
        for ov in overlays:
            ov.prepare()
        for ov in overlays:
            ov.selectionFinished.connect(self._on_selection_finished)
            ov.cancelRequested.connect(self.cancel_selection)
            ov.dragStarted.connect(self._on_drag_started)
            ov.open_overlay()
        self._overlays = overlays
        pointer_screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if pointer_screen is not None:
            target = next((ov for ov in overlays if ov.screen is pointer_screen), None)
            if target is None:
                pg = pointer_screen.geometry()
                target = next((ov for ov in overlays if ov.screen.geometry() == pg), None)
            if target is not None:
                QTimer.singleShot(0, target.activate_for_pointer)
        return True

    def _on_drag_started(self, active_overlay):
        for ov in self._overlays:
            if ov is not active_overlay:
                ov.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _on_selection_finished(self, rect: QRect, overlay: SelectionOverlay):
        if self.state != "selecting":
            return
        screen, geom = overlay.screen, overlay.geometry()
        logical = QRect(geom.x() + rect.x(), geom.y() + rect.y(), rect.width(), rect.height())
        dpr = float(screen.devicePixelRatio() or 1.0)
        mon = monitor_rect_for_hwnd(int(overlay.winId()))
        if mon is None:
            sg = screen.geometry()
            mon = {"left": int(round(sg.x() * dpr)), "top": int(round(sg.y() * dpr)),
                   "width": int(round(sg.width() * dpr)), "height": int(round(sg.height() * dpr))}
        lw = max(2, min(int(round(rect.width() * dpr)), int(mon["width"])))
        lh = max(2, min(int(round(rect.height() * dpr)), int(mon["height"])))
        lx = int(clamp(round(rect.x() * dpr), 0, max(0, int(mon["width"]) - lw)))
        ly = int(clamp(round(rect.y() * dpr), 0, max(0, int(mon["height"]) - lh)))
        physical = {"left": int(mon["left"]) + lx, "top": int(mon["top"]) + ly, "width": lw, "height": lh}
        self._selection_info = {"physical": physical, "logical": logical, "avail": QRect(screen.availableGeometry())}
        self._set_state("transition")
        self._close_overlays()
        QTimer.singleShot(130, self._start_recording)

    def _close_overlays(self):
        overlays, self._overlays = self._overlays, []
        for ov in overlays:
            try:
                ov.close_overlay()
            except Exception:
                pass

    # ---- recording ------------------------------------------------------
    def _start_recording(self):
        if self.state != "transition" or not self._selection_info:
            return
        info = self._selection_info
        draft = new_draft_path()
        self._draft_path = draft
        self._hud_inside = False
        self._cancel_requested = False
        rec = ScreenRecorder(info["physical"], FPS, draft, record_audio=self._record_audio, parent=self)
        rec.elapsed.connect(self._on_elapsed)
        rec.finished.connect(self._on_recording_done)
        rec.failed.connect(self._on_recording_failed)
        self._recorder = rec

        border = RegionBorder(info["logical"])
        self._border = border
        border.show()
        border.raise_()
        try:
            exclude_from_capture(int(border.winId()))
        except Exception:
            pass

        hud = RecordingHUD()
        hud.cancelRequested.connect(self.cancel_recording)
        hud.stopRequested.connect(self.stop_recording)
        self._hud = hud
        self._place_hud(hud, info)
        hud.show()
        hud.raise_()
        try:
            hwnd = int(hud.winId())
            exclude_from_capture(hwnd)
            QTimer.singleShot(90, lambda h=hwnd: exclude_from_capture(h))
        except Exception:
            pass

        self._set_state("recording")
        rec.start()
        self.recordingStarted.emit()

    def _place_hud(self, hud: RecordingHUD, info: dict):
        region: QRect = info["logical"]
        avail: QRect = info["avail"]
        w, margin, pill_h, gap = hud.width(), 6.0, 52.0, 14.0
        x = region.center().x() - w // 2
        below_y = region.bottom() + 1 + gap - margin
        above_y = region.top() - gap - pill_h - margin
        if below_y + margin + pill_h <= avail.bottom() + 1:
            y, self._hud_inside = below_y, False
        elif above_y + margin >= avail.top():
            y, self._hud_inside = above_y, False
        else:
            y, self._hud_inside = region.bottom() - gap - pill_h - margin, True
        x_min, x_max = avail.left() + 6, avail.right() + 1 - w - 6
        x = x_min if x_max < x_min else int(clamp(x, x_min, x_max))
        if self._hud_inside:
            ix_min, ix_max = region.left() + 8 - int(margin), region.right() + 1 - w - 8 + int(margin)
            if ix_max >= ix_min:
                x = int(clamp(x, ix_min, ix_max))
        y_min, y_max = avail.top() - int(margin) + 2, avail.bottom() + 1 - int(hud.height() - margin) - 2
        y = y_min if y_max < y_min else int(clamp(y, y_min, y_max))
        hud.move(int(x), int(y))

    def _on_elapsed(self, seconds: float):
        if self._hud is not None:
            self._hud.set_elapsed(seconds)

    def stop_recording(self):
        if self.state != "recording" or self._recorder is None:
            return
        self._set_state("finishing")
        if self._hud is not None:
            self._hud.set_finishing("Finishing clip…")
        self._recorder.stop()

    def cancel_recording(self):
        if self.state != "recording" or self._recorder is None:
            return
        self._cancel_requested = True
        self._set_state("finishing")
        if self._hud is not None:
            self._hud.set_finishing("Cancelling…")
        self._recorder.stop()

    def _cleanup_recording_overlays(self):
        for name in ("_hud", "_border"):
            w = getattr(self, name)
            setattr(self, name, None)
            if w is not None:
                try:
                    w.hide()
                    w.close()
                    w.deleteLater()
                except Exception:
                    pass

    def _on_recording_done(self, path: str, info: dict):
        self._cleanup_recording_overlays()
        self._recorder = None
        self._selection_info = None
        self._set_state("idle")
        if self._cancel_requested:
            self._cancel_requested = False
            draft = self._draft_path
            self._draft_path = None
            remove_draft(path)
            if draft and str(draft) != str(path):
                remove_draft(draft)
            self.recordingCancelled.emit()
            return
        info = dict(info)
        info["draft"] = True
        self.recordingReady.emit(path, info)

    def _on_recording_failed(self, message: str):
        self._cleanup_recording_overlays()
        self._recorder = None
        self._selection_info = None
        was_cancel = self._cancel_requested
        self._cancel_requested = False
        draft, self._draft_path = self._draft_path, None
        if draft:
            remove_draft(draft)
        self._set_state("idle")
        if was_cancel:
            self.recordingCancelled.emit()
        else:
            self.recordingFailed.emit(message)

    # ---- cancel / hotkeys ----------------------------------------------
    def cancel_selection(self):
        if self.state in ("selecting", "transition"):
            self._set_state("idle")
            self._close_overlays()
            self._selection_info = None
            self.selectionCancelled.emit()
        elif self.state == "recording":
            self.stop_recording()

    def handle_hotkey(self, name: str) -> bool:
        if name == "new":
            return self.begin_selection(self._record_audio) if self.state == "idle" else False
        if name == "stop":
            if self.state in ("selecting", "transition"):
                self.cancel_selection()
                return True
            if self.state == "recording":
                self.stop_recording()
                return True
        return False

    def abort_all(self):
        self._set_state("quitting")
        self._cancel_requested = False
        self._close_overlays()
        if self._recorder is not None:
            try:
                self._recorder.shutdown()
            except Exception:
                pass
            self._recorder = None
        self._cleanup_recording_overlays()
        draft, self._draft_path = self._draft_path, None
        if draft:
            remove_draft(draft)
        self._selection_info = None
        self._set_state("idle")