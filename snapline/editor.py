"""Post-recording editor: preview, tactile trim timeline and native Save dialog."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

import cv2
from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import default_video_dir, remove_draft
from .dialogs import ConfirmModal, ProgressModal
from .icons import paint_icon
from .recorder import ClipExporter, probe_has_audio
from .theme import font_px, get_palette
from .utils import clamp, default_clip_name, format_time, sanitize_filename
from .widgets import BaseWindow, CheckChip, IconButton, KeyCap, ThemedButton, Toast, qcolor


def _bgr_to_qimage(frame) -> QImage:
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    return QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()


class VideoDocument:
    """Frame access, metadata and timeline thumbnails for one clip."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self.cap = cv2.VideoCapture(self.path, cv2.CAP_FFMPEG)
        if not self.cap.isOpened():
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = cv2.VideoCapture(self.path)
        self.opened = bool(self.cap.isOpened())
        self.width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0) if self.opened else 0
        self.height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0) if self.opened else 0
        fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0.0) if self.opened else 0.0
        self.fps = fps if 1.0 <= fps <= 240.0 else 30.0
        fc = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) if self.opened else 0
        self.frame_count = max(0, fc)
        self.duration = (self.frame_count / self.fps) if self.frame_count > 0 else 0.0
        self.thumbnails: list[QImage] = []
        if self.opened and self.frame_count > 0 and self.duration > 0:
            self._load_thumbnails()
            try:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            except Exception:
                pass

    def _load_thumbnails(self, count: int = 16) -> None:
        n = max(1, int(count))
        last = max(0, self.frame_count - 1)
        for i in range(n):
            idx = int(round((i / max(1, n - 1)) * last)) if n > 1 else 0
            idx = max(0, min(last, idx))
            try:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = self.cap.read()
            except Exception:
                ok, frame = False, None
            if ok and frame is not None:
                img = _bgr_to_qimage(frame)
                th = img.scaledToHeight(144, Qt.TransformationMode.SmoothTransformation)
                self.thumbnails.append(th)
            else:
                self.thumbnails.append(QImage())

    def frame_index_for_time(self, seconds: float) -> int:
        if self.frame_count <= 0:
            return 0
        return int(clamp(round(float(seconds) * self.fps), 0, self.frame_count - 1))

    def frame_at_time(self, seconds: float) -> QImage | None:
        return self.frame_at_index(self.frame_index_for_time(seconds))

    def frame_at_index(self, index: int) -> QImage | None:
        if not self.opened or self.frame_count <= 0:
            return None
        idx = max(0, min(self.frame_count - 1, int(index)))
        try:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = self.cap.read()
        except Exception:
            ok, frame = False, None
        if ok and frame is not None:
            return _bgr_to_qimage(frame)
        # Fallback seek by time.
        try:
            self.cap.set(cv2.CAP_PROP_POS_MSEC, idx / self.fps * 1000.0)
            ok, frame = self.cap.read()
            if ok and frame is not None:
                return _bgr_to_qimage(frame)
        except Exception:
            pass
        return None

    def start_sequence(self, start_index: int) -> QImage | None:
        """Position for sequential playback and return the first frame."""
        return self.frame_at_index(start_index)

    def read_next_frame(self) -> QImage | None:
        try:
            ok, frame = self.cap.read()
        except Exception:
            ok, frame = False, None
        if ok and frame is not None:
            return _bgr_to_qimage(frame)
        return None

    def close(self) -> None:
        try:
            self.cap.release()
        except Exception:
            pass


class Timeline(QWidget):
    """Custom-painted filmstrip with draggable in/out handles and a playhead."""

    scrubStarted = Signal()
    scrubbed = Signal(float)
    inChanged = Signal(float)
    outChanged = Signal(float)
    interactionEnded = Signal()

    MARGIN_X = 18.0
    STRIP_Y = 34.0
    STRIP_H = 68.0
    HANDLE_HALF = 5.5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0.0
        self.fps = 30.0
        self.in_t = 0.0
        self.out_t = 0.0
        self.playhead = 0.0
        self.min_gap = 0.25
        self.thumbnails: list[QImage] = []
        self._drag: str | None = None
        self._hover_handle: str | None = None
        self._hover_scrub = False
        self.setMinimumHeight(136)
        self.setMaximumHeight(136)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Trim timeline")

    def set_data(self, duration: float, fps: float, thumbnails: list[QImage]) -> None:
        self.duration = max(0.0, float(duration))
        self.fps = float(fps or 30.0)
        self.thumbnails = list(thumbnails or [])
        self.min_gap = max(1.0 / max(1.0, self.fps), min(0.25, self.duration / 2.4)) if self.duration > 0 else 0.05
        self.update()

    def set_trim(self, in_t: float, out_t: float) -> None:
        self.in_t = clamp(float(in_t), 0.0, self.duration)
        self.out_t = clamp(float(out_t), self.in_t, self.duration)
        self.update()

    def set_playhead(self, t: float) -> None:
        self.playhead = clamp(float(t), 0.0, self.duration)
        self.update()

    # ---- geometry -------------------------------------------------------
    def _track(self) -> tuple[float, float]:
        return self.MARGIN_X, max(self.MARGIN_X + 10.0, self.width() - self.MARGIN_X)

    def _x(self, t: float) -> float:
        l, r = self._track()
        if self.duration <= 0:
            return l
        return l + clamp(t / self.duration, 0.0, 1.0) * (r - l)

    def _t(self, x: float) -> float:
        l, r = self._track()
        if r <= l or self.duration <= 0:
            return 0.0
        return clamp((x - l) / (r - l), 0.0, 1.0) * self.duration

    def _handle_at(self, pos: QPoint) -> str | None:
        if self.duration <= 0:
            return None
        if pos.y() < 20 or pos.y() > 114:
            return None
        xi, xo = self._x(self.in_t), self._x(self.out_t)
        di, do = abs(pos.x() - xi), abs(pos.x() - xo)
        reach = 12.0 if self._hover_handle else 10.0
        if di <= reach and di <= do + 0.01:
            return "in"
        if do <= reach:
            return "out"
        return None

    def _in_strip(self, pos: QPoint) -> bool:
        return (20 <= pos.y() <= 110) and (self.MARGIN_X - 2 <= pos.x() <= self.width() - self.MARGIN_X + 2)

    # ---- interaction ----------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            event.accept()
            return
        pos = event.position().toPoint()
        hit = self._handle_at(pos)
        if hit:
            self._drag = hit
            self._hover_handle = hit
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.update()
            event.accept()
            return
        if self._in_strip(pos):
            self._drag = "scrub"
            self.scrubStarted.emit()
            t = self._t(event.position().x())
            self.playhead = t
            self.scrubbed.emit(t)
            self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag is None:
            hit = self._handle_at(pos.toPoint())
            if hit != self._hover_handle:
                self._hover_handle = hit
                self.update()
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit else Qt.CursorShape.PointingHandCursor)
            return
        x = event.position().x()
        if self._drag == "in":
            t = clamp(self._t(x), 0.0, max(0.0, self.out_t - self.min_gap))
            if abs(t - self.in_t) > 1e-5:
                self.in_t = t
                self.playhead = t
                self.inChanged.emit(t)
                self.update()
        elif self._drag == "out":
            t = clamp(self._t(x), min(self.duration, self.in_t + self.min_gap), self.duration)
            if abs(t - self.out_t) > 1e-5:
                self.out_t = t
                self.playhead = t
                self.outChanged.emit(t)
                self.update()
        elif self._drag == "scrub":
            t = self._t(x)
            self.playhead = t
            self.scrubbed.emit(t)
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag is not None:
            self._drag = None
            self.interactionEnded.emit()
            self.update()
            event.accept()
            return
        event.accept()

    def leaveEvent(self, event):
        if self._drag is None and self._hover_handle is not None:
            self._hover_handle = None
            self.update()

    # ---- painting -------------------------------------------------------
    def _nice_step(self) -> float:
        if self.duration <= 0:
            return 1.0
        if self.duration < 4.5:
            return 0.5
        target = self.duration / 6.5
        for step in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600):
            if step >= target:
                return float(step)
        return 3600.0

    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        l, r = self._track()
        strip_y, strip_h = self.STRIP_Y, self.STRIP_H
        strip = QRectF(l, strip_y, r - l, strip_h)

        if self.duration <= 0:
            painter.setPen(QPen(qcolor(p["border"]), 1))
            painter.setBrush(qcolor(p["surface_2"]))
            painter.drawRoundedRect(strip, 10, 10)
            painter.setPen(qcolor(p["muted"]))
            painter.setFont(font_px(12, 500))
            painter.drawText(strip, Qt.AlignmentFlag.AlignCenter, "Preview unavailable")
            painter.end()
            return

        # ---- Ruler ------------------------------------------------------
        step = self._nice_step()
        painter.setFont(font_px(10.5, 600, mono=True))
        fm = QFontMetricsF(painter.font())
        ticks: list[float] = []
        t = 0.0
        guard = 0
        while t <= self.duration + 1e-6 and guard < 64:
            ticks.append(min(t, self.duration))
            t += step
            guard += 1
        if not ticks or abs(ticks[-1] - self.duration) > step * 0.25:
            ticks.append(self.duration)
        # Deduplicate very close ticks.
        clean_ticks = []
        for t in ticks:
            if not clean_ticks or self._x(t) - self._x(clean_ticks[-1]) >= 38:
                clean_ticks.append(t)
        for t in clean_ticks:
            x = self._x(t)
            painter.setPen(QPen(qcolor(p["border_strong"], 180), 1))
            painter.drawLine(QPointF(x, 22), QPointF(x, 28))
            label = format_time(t, tenths=(step < 1.0))
            tw = fm.horizontalAdvance(label)
            tx = clamp(x - tw / 2, 4.0, w - tw - 4.0)
            painter.setPen(qcolor(p["muted"]))
            painter.drawText(QRectF(tx, 0, tw + 4, 19), Qt.AlignmentFlag.AlignCenter, label)

        # ---- Filmstrip --------------------------------------------------
        clip = QPainterPath()
        clip.addRoundedRect(strip, 10, 10)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(strip, qcolor(p["surface_3"]))

        n = len(self.thumbnails)
        if n:
            cell_w = strip.width() / n
            for i, img in enumerate(self.thumbnails):
                cell = QRectF(strip.left() + i * cell_w, strip.top(), cell_w + 0.7, strip.height())
                if img is None or img.isNull():
                    painter.fillRect(cell, qcolor(p["surface_3"]))
                    continue
                # Cover-crop the pre-scaled thumbnail to the cell.
                iw, ih = img.width(), img.height()
                target_ratio = cell.width() / max(1.0, cell.height())
                src_ratio = iw / max(1.0, ih)
                if src_ratio > target_ratio:
                    sw = ih * target_ratio
                    sh = ih
                else:
                    sw = iw
                    sh = iw / target_ratio
                sx = (iw - sw) / 2.0
                sy = (ih - sh) / 2.0
                painter.drawImage(cell, img, QRectF(sx, sy, sw, sh))
                if i > 0:
                    painter.setPen(QPen(QColor(0, 0, 0, 62), 1))
                    painter.drawLine(QPointF(cell.left(), cell.top()), QPointF(cell.left(), cell.bottom()))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            gg = QLinearGradient(strip.topLeft(), strip.bottomRight())
            gg.setColorAt(0.0, QColor("#243659"))
            gg.setColorAt(1.0, QColor("#17243D"))
            painter.fillRect(strip, gg)

        x_in, x_out = self._x(self.in_t), self._x(self.out_t)
        # Dim trimmed-away portions; the kept range stays bright.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(6, 9, 16, 156))
        if x_in > strip.left() + 0.5:
            painter.drawRect(QRectF(strip.left(), strip.top(), x_in - strip.left() + 1.0, strip.height()))
        if x_out < strip.right() - 0.5:
            painter.drawRect(QRectF(x_out - 1.0, strip.top(), strip.right() - x_out + 1.0, strip.height()))
        painter.restore()

        # Outer strip border.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(qcolor(p["border"]), 1))
        painter.drawRoundedRect(strip.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

        # Kept-range accent border.
        sel_rect = QRectF(x_in + 0.5, strip.top() + 0.5, max(4.0, x_out - x_in - 1.0), strip.height() - 1.0)
        painter.setPen(QPen(qcolor(p["accent"]), 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(sel_rect, 8, 8)

        # ---- Playhead ---------------------------------------------------
        xp = self._x(self.playhead)
        painter.setPen(QPen(QColor(4, 7, 13, 150), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(xp, strip_y + 3), QPointF(xp, strip_y + strip_h - 3))
        painter.setPen(QPen(QColor("#FFFFFF"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(xp, strip_y + 3), QPointF(xp, strip_y + strip_h - 3))
        knob = QRectF(xp - 5.5, strip_y - 6.0, 11, 7)
        painter.setPen(QPen(qcolor(p["border_strong"], 180), 1))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(knob, 3.5, 3.5)

        # ---- In / Out handles ------------------------------------------
        for which, x in (("in", x_in), ("out", x_out)):
            active = self._hover_handle == which or self._drag == which
            hr = QRectF(x - self.HANDLE_HALF, 27.0, self.HANDLE_HALF * 2, 82.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 46))
            painter.drawRoundedRect(hr.translated(0, 2), 5.5, 5.5)
            if active:
                painter.setPen(QPen(QColor(255, 255, 255, 235), 1.4))
                painter.setBrush(qcolor(p["accent"]))
            else:
                painter.setPen(QPen(qcolor(p["accent"]), 1.5))
                painter.setBrush(qcolor(p["surface"]))
            painter.drawRoundedRect(hr, 5.5, 5.5)
            grip = QColor("#FFFFFF") if active else qcolor(p["accent"])
            painter.setPen(QPen(grip, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(x, hr.top() + 33), QPointF(x, hr.top() + 40))
            painter.drawLine(QPointF(x, hr.top() + 43), QPointF(x, hr.top() + 50))

        # ---- IN / OUT value chips --------------------------------------
        fmt = lambda t: format_time(t, tenths=True)
        in_text, out_text = f"IN  {fmt(self.in_t)}", f"OUT  {fmt(self.out_t)}"
        painter.setFont(font_px(11.0, 700, mono=True))
        fm2 = QFontMetricsF(painter.font())
        iw = fm2.horizontalAdvance(in_text) + 17
        ow = fm2.horizontalAdvance(out_text) + 17
        chip_h = 21.0
        chip_y = 112.0
        ix = clamp(x_in - 3.0, 10.0, max(10.0, w - iw - 10.0))
        ox = clamp(x_out + 3.0 - ow, 10.0, max(10.0, w - ow - 10.0))
        if ox < ix + iw + 8:
            # Very tight selection: place the chips at opposite ends.
            ix = 10.0
            ox = max(ix + iw + 8, w - ow - 10.0)
        _chip(painter, QRectF(ix, chip_y, iw, chip_h), in_text, p["accent_soft"], p["accent_text"])
        _chip(painter, QRectF(ox, chip_y, ow, chip_h), out_text, p["accent_soft"], p["accent_text"])
        painter.end()


def _chip(painter: QPainter, rect: QRectF, text: str, bg: str, fg: str) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(qcolor(bg))
    painter.drawRoundedRect(rect, 6, 6)
    painter.setPen(qcolor(fg))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

class PreviewPane(QWidget):
    """Video surface with custom-painted transport controls."""

    togglePlay = Signal()
    stepBack = Signal()
    stepForward = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: QImage | None = None
        self._has_info = False
        self._unavailable = False
        self._playing = False
        self._playhead = 0.0
        self._in_t = 0.0
        self._out_t = 0.0
        self._duration = 0.0
        self._fps = 30.0
        self._vwidth = 0
        self._vheight = 0
        self._hover: str | None = None
        self._pressed: str | None = None
        self.setMinimumHeight(250)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("Video preview")

    def set_video_info(self, width: int, height: int, fps: float, duration: float) -> None:
        self._vwidth = int(width)
        self._vheight = int(height)
        self._fps = float(fps or 30.0)
        self._duration = float(duration)
        self._has_info = True
        self._unavailable = False
        self.update()

    def set_unavailable(self, unavailable: bool = True) -> None:
        self._unavailable = bool(unavailable)
        self._has_info = not unavailable
        if unavailable:
            self._image = None
            self._playing = False
        self.update()

    def set_frame(self, image: QImage | None) -> None:
        self._image = image
        self.update()

    def set_playing(self, playing: bool) -> None:
        if self._playing != bool(playing):
            self._playing = bool(playing)
            self.update()

    def set_times(self, playhead: float, in_t: float, out_t: float) -> None:
        self._playhead = max(0.0, float(playhead))
        self._in_t = max(0.0, float(in_t))
        self._out_t = max(self._in_t, float(out_t))
        self.update()

    # ---- geometry -------------------------------------------------------
    def _center_rect(self) -> QRectF:
        w, h = self.width(), self.height()
        return QRectF(w / 2.0 - 44.0, h / 2.0 - 44.0, 88.0, 88.0)

    def _controls(self) -> dict[str, QRectF]:
        w, h = self.width(), self.height()
        return {
            "center": self._center_rect(),
            "small": QRectF(14, h - 51, 40, 40),
            "back": QRectF(61, h - 46, 28, 30),
            "fwd": QRectF(92, h - 46, 28, 30),
        }

    def _control_at(self, pos: QPointF) -> str | None:
        c = self._controls()
        if not self._playing and c["center"].contains(pos):
            return "center"
        if c["small"].contains(pos):
            return "small"
        if c["back"].contains(pos):
            return "back"
        if c["fwd"].contains(pos):
            return "fwd"
        return None

    # ---- interaction ----------------------------------------------------
    def mouseMoveEvent(self, event):
        if self._unavailable:
            return
        ctrl = self._control_at(event.position())
        if ctrl != self._hover:
            self._hover = ctrl
            self.update()

    def leaveEvent(self, event):
        if self._hover is not None or self._pressed is not None:
            self._hover = None
            self._pressed = None
            self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._unavailable:
            event.accept()
            return
        ctrl = self._control_at(event.position()) or "surface"
        self._pressed = ctrl
        self._hover = ctrl
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.accept()
            return
        was = self._pressed
        self._pressed = None
        ctrl = self._control_at(event.position()) or "surface"
        self.update()
        if was is None:
            event.accept()
            return
        # Activating a control requires releasing on that same control; clicks
        # on the picture itself toggle playback like every familiar player.
        if ctrl == was or (was == "surface" and ctrl == "surface"):
            if ctrl in ("center", "small", "surface"):
                self.togglePlay.emit()
            elif ctrl == "back":
                self.stepBack.emit()
            elif ctrl == "fwd":
                self.stepForward.emit()
        event.accept()

    # ---- painting -------------------------------------------------------
    def paintEvent(self, event):
        p = get_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())
        canvas = QRectF(0, 0, w, h)
        clip = QPainterPath()
        clip.addRoundedRect(canvas, 18, 18)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(canvas, qcolor(p["canvas"]))

        # Subtle vignette so letterboxed video never looks flat.
        rg = QRadialGradient(QPointF(w * 0.5, h * 0.42), max(w, h) * 0.62)
        rg.setColorAt(0.0, QColor(40, 55, 92, 62))
        rg.setColorAt(0.65, QColor(17, 24, 40, 20))
        rg.setColorAt(1.0, QColor(4, 6, 11, 0))
        painter.fillRect(canvas, rg)

        if self._image is not None and not self._image.isNull():
            iw, ih = self._image.width(), self._image.height()
            scale = min(w / max(1, iw), h / max(1, ih))
            dw, dh = iw * scale, ih * scale
            dest = QRectF((w - dw) / 2.0, (h - dh) / 2.0, dw, dh)
            painter.drawImage(dest, self._image)
        elif self._unavailable or not self._has_info:
            icon = "film"
            title = "Preview unavailable" if self._unavailable else "Loading preview…"
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 14))
            painter.drawRoundedRect(QRectF(w / 2 - 30, h / 2 - 46, 60, 60), 18, 18)
            paint_icon(painter, icon, QRectF(w / 2 - 14, h / 2 - 30, 28, 28), "#AEBBD2")
            painter.setPen(QColor(230, 236, 247, 220))
            painter.setFont(font_px(13.0, 600))
            painter.drawText(QRectF(0, h / 2 + 20, w, 26), Qt.AlignmentFlag.AlignCenter, title)

        if self._has_info and not self._unavailable:
            # Bottom transport scrim.
            grad = QLinearGradient(0, h - 136, 0, h)
            grad.setColorAt(0.0, QColor(4, 6, 11, 0))
            grad.setColorAt(0.55, QColor(4, 6, 11, 128))
            grad.setColorAt(1.0, QColor(4, 6, 11, 226))
            painter.fillRect(QRectF(0, h - 136, w, 136), grad)

            # ---- Top pills ------------------------------------------------
            # Left: video format.
            info_text = f"{self._vwidth} × {self._vheight}  ·  {self._fps:g} fps"
            painter.setFont(font_px(11.2, 600, mono=True))
            fm = QFontMetricsF(painter.font())
            bw = fm.horizontalAdvance(info_text) + 24
            pill = QRectF(14, 14, bw, 27)
            _glass_pill(painter, pill)
            painter.setPen(QColor(244, 247, 253, 238))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, info_text)

            # Right: selected clip duration.
            clip_text = f"Clip  {format_time(max(0.0, self._out_t - self._in_t), tenths=True)}"
            cw = fm.horizontalAdvance(clip_text) + 38
            cpill = QRectF(w - 14 - cw, 14, cw, 27)
            _glass_pill(painter, cpill)
            paint_icon(painter, "scissors", QRectF(cpill.left() + 10, 20.0, 15, 15), "#AFC0FF")
            painter.setPen(QColor(244, 247, 253, 242))
            painter.drawText(QRectF(cpill.left() + 30, cpill.top(), cpill.width() - 36, cpill.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clip_text)

            # ---- Center play button (paused only) -------------------------
            if not self._playing:
                cr = self._center_rect()
                hover_center = self._hover in ("center", "surface")
                pressed_center = self._pressed in ("center", "surface")
                cy = cr.center().y()
                radius = 35.0 if hover_center else 33.0
                if pressed_center:
                    radius = 32.0
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, 85))
                painter.drawEllipse(QPointF(cr.center().x(), cy + 3), radius + 2.5, radius + 2.5)
                painter.setBrush(QColor(11, 16, 27, 218 if hover_center else 188))
                painter.setPen(QPen(QColor(255, 255, 255, 78 if hover_center else 46), 1.4))
                painter.drawEllipse(QPointF(cr.center().x(), cy), radius, radius)
                if hover_center and not pressed_center:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(QColor(124, 148, 255, 105), 1.5))
                    painter.drawEllipse(QPointF(cr.center().x(), cy), radius + 5.0, radius + 5.0)
                paint_icon(painter, "play", QRectF(cr.center().x() - 12.0, cy - 14.0, 28, 28), "#FFFFFF")

            # ---- Bottom transport bar -------------------------------------
            ctrl = self._controls()
            # Small play/pause button.
            sr = ctrl["small"]
            hover_small = self._hover == "small"
            pressed_small = self._pressed == "small"
            bg_alpha = 56 if pressed_small else (36 if hover_small else 22)
            painter.setPen(QPen(QColor(255, 255, 255, 44), 1))
            painter.setBrush(QColor(255, 255, 255, bg_alpha if not self._playing else 18))
            painter.drawEllipse(sr.center(), 18.0 if hover_small else 17.0, 18.0 if hover_small else 17.0)
            s_icon = "pause" if self._playing else "play"
            if self._playing:
                paint_icon(painter, s_icon, QRectF(sr.center().x() - 7, sr.center().y() - 7, 14, 14), "#F8FAFF")
            else:
                paint_icon(painter, s_icon, QRectF(sr.center().x() - 6, sr.center().y() - 8, 17, 17), "#F8FAFF")

            for key, icon_name in (("back", "rewind"), ("fwd", "forward")):
                rr = ctrl[key]
                hov = self._hover == key
                if hov:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 28))
                    painter.drawRoundedRect(rr, 8, 8)
                col = "#FFFFFF" if hov else "#D7DFEC"
                paint_icon(painter, icon_name, QRectF(rr.center().x() - 8.5, rr.center().y() - 8.5, 17, 17), col)

            # Time readout.
            current = format_time(self._playhead, tenths=True)
            total = format_time(self._duration, tenths=True)
            painter.setFont(font_px(12.6, 700, mono=True))
            fm_time = QFontMetricsF(painter.font())
            cur_w = fm_time.horizontalAdvance(current)
            base_y = h - 51
            painter.setPen(QColor(248, 250, 255, 250))
            painter.drawText(QRectF(128, base_y, cur_w + 6, 40), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, current)
            painter.setPen(QColor(255, 255, 255, 158))
            painter.drawText(QRectF(128 + cur_w + 7, base_y, 160, 40), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "/  " + total)

            # Keyboard hint on wide windows.
            if w > 720:
                painter.setFont(font_px(11.4, 600))
                hint_font = font_px(11.4, 500)
                hint = "play / pause"
                painter.setFont(font_px(10.5, 700, mono=True))
                key_label = "Space"
                key_w = QFontMetricsF(painter.font()).horizontalAdvance(key_label) + 16
                painter.setFont(hint_font)
                hint_w = QFontMetricsF(painter.font()).horizontalAdvance(hint)
                kx = w - 18 - hint_w - 7 - key_w
                ky = h - 43.0
                _glass_pill(painter, QRectF(kx, ky, key_w, 23), alpha=22, radius=6)
                painter.setPen(QColor(255, 255, 255, 212))
                painter.setFont(font_px(10.5, 700, mono=True))
                painter.drawText(QRectF(kx, ky, key_w, 23), Qt.AlignmentFlag.AlignCenter, key_label)
                painter.setFont(hint_font)
                painter.setPen(QColor(255, 255, 255, 164))
                painter.drawText(QRectF(kx + key_w + 7, ky, hint_w + 6, 23), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hint)

        painter.restore()
        # Crisp outer rim.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        painter.drawRoundedRect(canvas.adjusted(0.5, 0.5, -0.5, -0.5), 18, 18)
        painter.end()


def _glass_pill(painter: QPainter, rect: QRectF, alpha: int = 178, radius: float = 9.0) -> None:
    painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
    painter.setBrush(QColor(8, 12, 21, alpha))
    painter.drawRoundedRect(rect, radius, radius)


class EditorWindow(BaseWindow):
    """Trim the kept range, preview it, and save. Closing discards the draft."""

    back_home_requested = Signal()
    export_succeeded = Signal(dict)

    def __init__(self, path: str, info: dict):
        super().__init__(initial_size=(1202, 848), min_size=(980, 704))
        self.path = str(path)
        self.recording_info = dict(info or {})
        probed_audio = probe_has_audio(self.path)
        self.has_audio = bool(probed_audio) if probed_audio is not None else bool(self.recording_info.get("has_audio", False))
        self.include_audio = self.has_audio
        self.draft_path = self.path if self._is_our_draft(self.path) else None
        self._allow_close = False
        self._exporting = False
        self._export: ClipExporter | None = None
        self._progress_modal: ProgressModal | None = None
        self._confirm_modal: ConfirmModal | None = None

        self._playing = False
        self._play_timer = QTimer(self)
        self._play_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._play_timer.timeout.connect(self._tick_playback)
        self._play_clock = QElapsedTimer()
        self._play_start_idx = self._play_current_idx = self._play_last_idx = 0

        # ---- Header -----------------------------------------------------
        body = QVBoxLayout()
        body.setContentsMargins(24, 0, 24, 18)
        body.setSpacing(12)
        self.root.addLayout(body, 1)

        header = QWidget()
        hl = QHBoxLayout(header)
        hl.setContentsMargins(2, 0, 2, 0)
        hl.setSpacing(11)
        self.back_btn = IconButton("arrow-left", "Back to Home", size=36, icon_size=18, surface=True)
        self.back_btn.clicked.connect(self.request_back)
        hl.addWidget(self.back_btn)
        tcol = QVBoxLayout()
        tcol.setContentsMargins(0, 0, 0, 0)
        tcol.setSpacing(1)
        title = QLabel("Trim your recording")
        title.setStyleSheet("font-size: 18px; font-weight: 700; background: transparent;")
        self.meta_label = QLabel("")
        self.meta_label.setObjectName("Muted")
        self.meta_label.setStyleSheet("font-size: 12px; background: transparent;")
        tcol.addWidget(title)
        tcol.addWidget(self.meta_label)
        hl.addLayout(tcol, 1)
        self.sound_chip = CheckChip(
            "Include sound",
            icon_name="volume",
            checked=self.has_audio,
            tooltip=("Uncheck to save this clip without sound." if self.has_audio else "This clip has no recorded sound."),
        )
        self.sound_chip.toggled.connect(self._on_sound_toggled)
        hl.addWidget(self.sound_chip)
        hl.addSpacing(4)
        self.save_btn = ThemedButton("Save clip", "primary", "check", height=38)
        self.save_btn.setMinimumWidth(118)
        self.save_btn.clicked.connect(self.open_save_dialog)
        hl.addWidget(self.save_btn)
        body.addWidget(header)

        # ---- Preview ----------------------------------------------------
        self.preview = PreviewPane()
        self.preview.togglePlay.connect(self.toggle_playback)
        self.preview.stepBack.connect(lambda: self.step_playhead(-1.0))
        self.preview.stepForward.connect(lambda: self.step_playhead(1.0))
        body.addWidget(self.preview, 1)

        # ---- Trim strip -------------------------------------------------
        card = QFrame()
        card.setObjectName("SurfaceCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 12, 16, 11)
        cl.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 0, 0)
        top.setSpacing(9)
        ttitle = QLabel("Trim clip")
        ttitle.setStyleSheet("font-size: 14px; font-weight: 700; background: transparent;")
        top.addWidget(ttitle)
        thint = QLabel("Drag the handles, or set IN and OUT at the playhead.")
        thint.setObjectName("Muted")
        thint.setStyleSheet("font-size: 12px; background: transparent;")
        top.addWidget(thint)
        top.addStretch(1)
        self.range_chip = QLabel("Selection  00:00.0")
        self.range_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.range_chip.setStyleSheet(self._range_chip_qss())
        top.addWidget(self.range_chip)
        self.reset_btn = ThemedButton("Reset trim", "ghost", "reset", height=32)
        self.reset_btn.clicked.connect(self.reset_trim)
        top.addWidget(self.reset_btn)
        cl.addLayout(top)

        self.timeline = Timeline()
        self.timeline.scrubStarted.connect(self._on_scrub_started)
        self.timeline.scrubbed.connect(self._on_scrubbed)
        self.timeline.inChanged.connect(self._on_in_changed)
        self.timeline.outChanged.connect(self._on_out_changed)
        self.timeline.interactionEnded.connect(self._on_interaction_ended)
        cl.addWidget(self.timeline)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(2, 0, 2, 0)
        bottom.setSpacing(6)
        self.set_in_btn = ThemedButton("Set start", "soft", "arrow-left", height=32)
        self.set_in_btn.setToolTip("Set the clip start at the playhead (I)")
        self.set_in_btn.clicked.connect(self.set_in_at_playhead)
        bottom.addWidget(self.set_in_btn)
        bottom.addWidget(KeyCap("I"))
        bottom.addSpacing(8)
        self.set_out_btn = ThemedButton("Set end", "soft", "arrow-right", height=32)
        self.set_out_btn.setToolTip("Set the clip end at the playhead (O)")
        self.set_out_btn.clicked.connect(self.set_out_at_playhead)
        bottom.addWidget(self.set_out_btn)
        bottom.addWidget(KeyCap("O"))
        bottom.addStretch(1)

        for text, keys in (("Play / pause", ("Space",)), ("Nudge 0.1 s", ("←", "→"))):
            if len(keys) == 2:
                bottom.addSpacing(8)
            for k in keys:
                bottom.addWidget(KeyCap(k))
            lbl = QLabel(text)
            lbl.setObjectName("Muted")
            lbl.setStyleSheet("font-size: 11.5px; background: transparent;")
            bottom.addWidget(lbl)
            if len(keys) == 1:
                bottom.addSpacing(8)
        cl.addLayout(bottom)
        body.addWidget(card)
        self.toast = Toast(self.card)

        # ---- Load clip --------------------------------------------------
        self.doc = VideoDocument(self.path)
        self._load_failed = False
        info_fps = float(self.recording_info.get("fps", 30) or 30)
        info_w = int(self.recording_info.get("width", 0) or 0)
        info_h = int(self.recording_info.get("height", 0) or 0)
        if self.doc.opened and self.doc.frame_count > 0 and self.doc.duration > 0:
            self.video_width = self.doc.width or info_w
            self.video_height = self.doc.height or info_h
            self.fps = self.doc.fps or info_fps
            self.frame_count = self.doc.frame_count
            self.duration = self.doc.duration
        else:
            self._load_failed = True
            self.video_width, self.video_height = info_w, info_h
            self.fps = info_fps
            self.frame_count, self.duration = 0, 0.0

        self.in_t, self.out_t, self.playhead = 0.0, self.duration, 0.0
        self.min_gap = max(1.0 / max(1.0, self.fps), min(0.25, self.duration / 2.4)) if self.duration > 0 else 0.05
        self.timeline.min_gap = self.min_gap

        if self._load_failed:
            self.preview.set_unavailable(True)
            self.timeline.set_data(0.0, self.fps, [])
            self._set_meta("This clip could not be decoded. Go back and record again.")
        else:
            self.timeline.set_data(self.duration, self.fps, self.doc.thumbnails)
            self.preview.set_video_info(self.video_width, self.video_height, self.fps, self.duration)
            self.preview.set_frame(self.doc.frame_at_time(0.0))
            self._set_meta(
                f"Recorded just now  ·  {format_time(self.duration)}  ·  {self.video_width} × {self.video_height}  ·  {self.fps:g} fps"
            )
        self._refresh_trim_ui()

    @staticmethod
    def _is_our_draft(path: str) -> bool:
        try:
            from .config import DRAFTS_DIR

            return Path(path).resolve().parent == DRAFTS_DIR.resolve()
        except Exception:
            return False

    def _range_chip_qss(self) -> str:
        p = get_palette()
        return (
            "font-family: 'Cascadia Mono', Consolas, monospace; font-size: 11.5px; font-weight: 700; "
            f"color: {p['accent_text']}; background-color: {p['accent_soft']}; "
            f"border: 1px solid {p['accent_soft_2']}; border-radius: 8px; padding: 5px 9px;"
        )

    def _set_meta(self, text: str):
        fm = QFontMetricsF(self.meta_label.font())
        self.meta_label.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, 680))
        self.meta_label.setToolTip(text)

    def _on_sound_toggled(self, checked: bool):
        self.include_audio = bool(checked) and self.has_audio

    def _refresh_trim_ui(self):
        self.range_chip.setText(f"Selection  {format_time(max(0.0, self.out_t - self.in_t), tenths=True)}")
        trimmed = self.in_t > 0.012 or self.out_t < self.duration - 0.012
        editable = not self._load_failed and not self._exporting
        self.reset_btn.setEnabled(bool(trimmed) and editable)
        self.set_in_btn.setEnabled(editable)
        self.set_out_btn.setEnabled(editable)
        if hasattr(self, "sound_chip"):
            self.sound_chip.setEnabled(editable and self.has_audio)
        self.timeline.set_trim(self.in_t, self.out_t)
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)

    def show_toast(self, text: str, kind: str = "info", duration_ms: int = 2800):
        self.toast.show_message(text, kind, duration_ms)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._take_keyboard_focus)

    def _take_keyboard_focus(self):
        try:
            self.activateWindow()
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        except Exception:
            pass

    def _modal_open(self) -> bool:
        return self._progress_modal is not None or self._confirm_modal is not None

    # ---- seeking / trimming --------------------------------------------
    def _seek_display(self, t: float):
        if self._load_failed:
            return
        self.playhead = clamp(float(t), 0.0, self.duration)
        img = self.doc.frame_at_time(self.playhead)
        if img is not None:
            self.preview.set_frame(img)
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)

    def _on_scrub_started(self):
        self.pause_playback()

    def _on_scrubbed(self, t: float):
        if self._playing:
            self.pause_playback()
        self._seek_display(t)

    def _on_in_changed(self, t: float):
        if self._playing:
            self.pause_playback()
        new_in = clamp(float(t), 0.0, max(0.0, self.out_t - self.min_gap))
        if abs(new_in - self.in_t) > 1e-6:
            self.in_t = new_in
            self._seek_display(new_in)
            self._refresh_trim_ui()

    def _on_out_changed(self, t: float):
        if self._playing:
            self.pause_playback()
        new_out = clamp(float(t), min(self.duration, self.in_t + self.min_gap), self.duration)
        if abs(new_out - self.out_t) > 1e-6:
            self.out_t = new_out
            self._seek_display(new_out)
            self._refresh_trim_ui()

    def _on_interaction_ended(self):
        try:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        except Exception:
            pass

    def set_in_at_playhead(self):
        if self._load_failed:
            return
        self.pause_playback()
        new_in = clamp(self.playhead, 0.0, max(0.0, self.out_t - self.min_gap))
        if abs(new_in - self.in_t) > 1e-6:
            self.in_t = new_in
            self._seek_display(self.playhead)
            self._refresh_trim_ui()

    def set_out_at_playhead(self):
        if self._load_failed:
            return
        self.pause_playback()
        new_out = clamp(self.playhead, min(self.duration, self.in_t + self.min_gap), self.duration)
        if abs(new_out - self.out_t) > 1e-6:
            self.out_t = new_out
            self._seek_display(self.playhead)
            self._refresh_trim_ui()

    def reset_trim(self):
        if self._load_failed:
            return
        self.pause_playback()
        if self.in_t <= 1e-6 and self.out_t >= self.duration - 1e-6:
            return
        self.in_t, self.out_t = 0.0, self.duration
        self._seek_display(0.0)
        self._refresh_trim_ui()

    def step_playhead(self, delta: float):
        if self._load_failed:
            return
        self.pause_playback()
        self._seek_display(clamp(self.playhead + float(delta), 0.0, self.duration))

    def seek_to(self, t: float):
        if self._load_failed:
            return
        self.pause_playback()
        self._seek_display(t)

    # ---- preview playback ----------------------------------------------
    def _last_playable_index(self) -> int:
        if self.frame_count <= 0:
            return 0
        idx = int(math.ceil(self.out_t * self.fps - 1e-6)) - 1
        return max(0, min(self.frame_count - 1, idx))

    def toggle_playback(self):
        if self._load_failed or self.duration <= 0:
            return
        if self._playing:
            self.pause_playback()
            return
        start_t = self.playhead
        half = 0.5 / self.fps
        if start_t < self.in_t - 1e-4 or start_t >= self.out_t - half:
            start_t = self.in_t
        start_idx = self.doc.frame_index_for_time(start_t)
        last_idx = self._last_playable_index()
        if start_idx > last_idx:
            start_idx = self.doc.frame_index_for_time(self.in_t)
            last_idx = max(last_idx, start_idx)
        img = self.doc.start_sequence(start_idx)
        if img is None:
            self.show_toast("Could not read the video preview.", "error")
            return
        self._play_start_idx = self._play_current_idx = start_idx
        self._play_last_idx = last_idx
        self.playhead = start_idx / self.fps
        self.preview.set_frame(img)
        self.preview.set_playing(True)
        self._playing = True
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)
        self._play_clock.start()
        self._play_timer.start(max(8, int(round(500.0 / max(1.0, self.fps)))))

    def _tick_playback(self):
        if not self._playing:
            return
        elapsed = self._play_clock.nsecsElapsed() / 1_000_000_000.0
        target = self._play_start_idx + int(elapsed * self.fps)
        if target <= self._play_current_idx:
            if self._play_current_idx >= self._play_last_idx and elapsed >= (1.0 / self.fps):
                self._finish_playback()
            return
        target = min(target, self._play_last_idx)
        img = None
        while self._play_current_idx < target:
            img = self.doc.read_next_frame()
            self._play_current_idx += 1
            if img is None:
                break
        if img is None:
            img = self.doc.frame_at_index(self._play_current_idx)
        if img is not None:
            self.preview.set_frame(img)
        self.playhead = min(self.out_t, self._play_current_idx / self.fps)
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)
        if self._play_current_idx >= self._play_last_idx:
            self._finish_playback()

    def _finish_playback(self):
        self._play_timer.stop()
        self._playing = False
        self.preview.set_playing(False)
        self.playhead = self.out_t
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)

    def pause_playback(self):
        if not self._playing:
            return
        self._play_timer.stop()
        self._playing = False
        self.preview.set_playing(False)
        self.playhead = clamp(self._play_current_idx / self.fps, self.in_t, self.out_t)
        self.timeline.set_playhead(self.playhead)
        self.preview.set_times(self.playhead, self.in_t, self.out_t)

    # ---- keyboard shortcuts --------------------------------------------
    def keyPressEvent(self, event):
        if self._modal_open():
            super().keyPressEvent(event)
            return
        key, mods = event.key(), event.modifiers()
        if key == Qt.Key.Key_Space:
            self.toggle_playback()
        elif key == Qt.Key.Key_I:
            self.set_in_at_playhead()
        elif key == Qt.Key.Key_O:
            self.set_out_at_playhead()
        elif key == Qt.Key.Key_R:
            self.reset_trim()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            delta = 1.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 0.1
            self.step_playhead(-delta if key == Qt.Key.Key_Left else delta)
        elif key == Qt.Key.Key_Home:
            self.seek_to(self.in_t)
        elif key == Qt.Key.Key_End:
            self.seek_to(self.out_t)
        elif key == Qt.Key.Key_S and (mods & Qt.KeyboardModifier.ControlModifier):
            self.open_save_dialog()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    # ---- leaving / discard ---------------------------------------------
    def _ask_confirm(self, title: str, message: str, confirm_label: str, callback):
        if self._confirm_modal is not None:
            return
        modal = ConfirmModal(
            self, title=title, message=message, confirm_label=confirm_label,
            cancel_label="Keep editing", danger=True, icon_name="trash", tone="record",
        )
        self._confirm_modal = modal
        modal.confirmed.connect(callback)
        modal.dismissed.connect(lambda: setattr(self, "_confirm_modal", None))
        modal.destroyed.connect(lambda *_: setattr(self, "_confirm_modal", None))
        modal.show_modal()

    def request_back(self):
        if self._exporting or self._progress_modal is not None:
            return
        self.pause_playback()
        self._ask_confirm(
            "Discard this recording?",
            "This clip has not been saved yet. Closing now will permanently discard it.",
            "Discard",
            self.back_home_requested.emit,
        )

    def force_close(self):
        if self._allow_close:
            return
        self._allow_close = True
        self._play_timer.stop()
        if self._export is not None:
            try:
                self._export.cancel()
            except Exception:
                pass
            self._export = None
        for attr in ("_progress_modal", "_confirm_modal"):
            modal = getattr(self, attr, None)
            setattr(self, attr, None)
            if modal is not None:
                try:
                    modal.close_modal()
                except Exception:
                    pass
        self.doc.close()
        if self.draft_path:
            remove_draft(self.draft_path)
            self.draft_path = None
        self.close()

    def closeEvent(self, event):
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self.request_back()

    # ---- save flow ------------------------------------------------------
    def _reset_save_button(self):
        self.save_btn.setText("Save clip")
        self.save_btn.setEnabled(not self._load_failed and not self._exporting)
        self._refresh_trim_ui()

    def _close_progress_modal(self):
        modal, self._progress_modal = self._progress_modal, None
        if modal is not None:
            try:
                modal.close_modal()
            except Exception:
                pass

    def open_save_dialog(self):
        if self._exporting or self._load_failed or self._progress_modal is not None:
            return
        self.pause_playback()
        folder = default_video_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        stamp = self.recording_info.get("recorded_at")
        try:
            when = datetime.fromtimestamp(float(stamp)) if stamp else None
        except Exception:
            when = None
        initial = str(folder / default_clip_name(when))
        chosen, _ = QFileDialog.getSaveFileName(self, "Save recording", initial, "MP4 video (*.mp4)")
        if not chosen:
            return
        path = Path(chosen)
        if path.suffix.lower() != ".mp4":
            path = path.with_suffix(".mp4")
        path = path.with_name(sanitize_filename(path.name))
        self._start_export(str(path))

    def _start_export(self, output_path: str):
        if self._exporting or self._load_failed:
            return
        self.pause_playback()
        self._exporting = True
        self.save_btn.setText("Saving…")
        self.save_btn.setEnabled(False)
        self._refresh_trim_ui()

        is_copy = (
            self.in_t <= 0.004
            and self.out_t >= self.duration - max(0.02, 0.75 / max(1.0, self.fps))
        )
        pm = ProgressModal(self, Path(output_path).name, indeterminate=is_copy)
        pm.cancel_requested.connect(self._cancel_export)
        self._progress_modal = pm
        pm.show_modal()

        ex = ClipExporter(
            self.path, output_path, self.in_t, self.out_t, self.fps,
            self.video_width, self.video_height, source_duration=self.duration,
            include_audio=(self.include_audio and self.has_audio), parent=self,
        )
        ex.progress.connect(self._on_export_progress)
        ex.finished.connect(self._on_export_finished)
        ex.failed.connect(self._on_export_failed)
        ex.cancelled.connect(self._on_export_cancelled)
        self._export = ex
        ex.start()

    def _cancel_export(self):
        if self._export is not None:
            self._export.cancel()

    def _on_export_progress(self, value: int):
        if self._progress_modal is not None:
            self._progress_modal.set_progress(value)

    def _on_export_finished(self, path: str, info: dict):
        if not self._exporting:
            return
        self._close_progress_modal()
        self._exporting = False
        ex, self._export = self._export, None
        if ex is not None:
            ex.deleteLater()
        self.export_succeeded.emit(dict(info))

    def _on_export_failed(self, message: str):
        if not self._exporting:
            return
        self._close_progress_modal()
        self._exporting = False
        ex, self._export = self._export, None
        if ex is not None:
            ex.deleteLater()
        self._reset_save_button()
        if self._confirm_modal is not None:
            return
        modal = ConfirmModal(
            self, title="Saving failed",
            message=(message[:720] if message else "The clip could not be saved. Please try again."),
            confirm_label="Try again", cancel_label="Close", danger=False, icon_name="info", tone="record",
        )
        self._confirm_modal = modal
        modal.confirmed.connect(lambda: QTimer.singleShot(0, self.open_save_dialog))
        modal.dismissed.connect(lambda: setattr(self, "_confirm_modal", None))
        modal.destroyed.connect(lambda *_: setattr(self, "_confirm_modal", None))
        modal.show_modal()

    def _on_export_cancelled(self):
        if not self._exporting:
            return
        self._close_progress_modal()
        self._exporting = False
        ex, self._export = self._export, None
        if ex is not None:
            ex.deleteLater()
        self._reset_save_button()
        self.show_toast("Saving cancelled.", "info")