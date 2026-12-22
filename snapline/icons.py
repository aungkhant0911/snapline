"""Crisp vector icons rendered from tiny inline SVGs."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QBrush
from PySide6.QtSvg import QSvgRenderer

_ICONS: dict[str, str] = {
    "play": '<path d="M8.2 5.4c0-.9 1-1.5 1.8-1L18.6 11c.8.5.8 1.6 0 2.1L10 19.6c-.8.5-1.8-.1-1.8-1V5.4z" fill="{c}" stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>',
    "pause": '<rect x="6.5" y="5" width="4" height="14" rx="1.3" fill="{c}"/><rect x="13.5" y="5" width="4" height="14" rx="1.3" fill="{c}"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2.6" fill="{c}"/>',
    "record-ring": '<circle cx="12" cy="12" r="8.5" stroke="{c}" stroke-width="1.8"/><circle cx="12" cy="12" r="4.4" fill="{c}"/>',
    "volume": '<path d="M4 9.5v5h3.5l4.5 3.6V5.9L7.5 9.5H4z" fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/><path d="M15.5 9.1a4.3 4.3 0 0 1 0 5.8M18.2 6.6a8 8 0 0 1 0 10.8" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>',
    "arrow-left": '<path d="M19 12H5M11 18l-6-6 6-6" stroke="{c}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>',
    "arrow-right": '<path d="M5 12h14M13 6l6 6-6 6" stroke="{c}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>',
    "minimize": '<path d="M5.5 12h13" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
    "maximize": '<rect x="5.5" y="5.5" width="13" height="13" rx="2.2" stroke="{c}" stroke-width="1.7"/>',
    "restore": '<rect x="8" y="8" width="10.5" height="10.5" rx="2" stroke="{c}" stroke-width="1.7"/><path d="M5.5 15.5V7.3c0-1 .8-1.8 1.8-1.8h8.2" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
    "close": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>',
    "folder": '<path d="M3.5 7.7c0-1.1.9-2 2-2h4l2 2.1h7c1.1 0 2 .9 2 2v7.5c0 1.1-.9 2-2 2h-13c-1.1 0-2-.9-2-2V7.7z" stroke="{c}" stroke-width="1.7" stroke-linejoin="round"/>',
    "check": '<path d="M5 12.6l4.3 4.2L19.2 7" stroke="{c}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
    "scissors": '<circle cx="7" cy="7" r="2.5" stroke="{c}" stroke-width="1.7"/><circle cx="7" cy="17" r="2.5" stroke="{c}" stroke-width="1.7"/><path d="M9.1 8.5L19.5 17M9.1 15.5L19.5 7" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
    "reset": '<path d="M4.5 8.5V4.8M4.5 4.8h3.7M4.9 5.2A8 8 0 1 1 4.2 13" stroke="{c}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    "rewind": '<path d="M11.2 6.8L5.8 11l5.4 4.2V6.8zM18.2 6.8L12.8 11l5.4 4.2V6.8z" fill="{c}" stroke="{c}" stroke-width="1.2" stroke-linejoin="round"/>',
    "forward": '<path d="M5.8 6.8L11.2 11l-5.4 4.2V6.8zM12.8 6.8L18.2 11l-5.4 4.2V6.8z" fill="{c}" stroke="{c}" stroke-width="1.2" stroke-linejoin="round"/>',
    "info": '<circle cx="12" cy="12" r="8.5" stroke="{c}" stroke-width="1.7"/><path d="M12 10.7v5.1" stroke="{c}" stroke-width="1.9" stroke-linecap="round"/><circle cx="12" cy="7.8" r="1.1" fill="{c}"/>',
    "film": '<rect x="3.5" y="5.5" width="17" height="13" rx="2.5" stroke="{c}" stroke-width="1.7"/><path d="M8 5.5v13M16 5.5v13M3.5 9.5h4.5M3.5 14.5h4.5M16 9.5h4.5M16 14.5h4.5" stroke="{c}" stroke-width="1.5"/>',
    "trash": '<path d="M5 7.5h14M9.2 7.5V5.7c0-.7.6-1.2 1.2-1.2h3.2c.7 0 1.2.6 1.2 1.2v1.8M7 7.5l.7 10.3c.1.9.8 1.7 1.8 1.7h5c.9 0 1.7-.8 1.8-1.7L17 7.5M10 11v4.5M14 11v4.5" stroke="{c}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
}

_SVG_WRAP = '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'


@lru_cache(maxsize=256)
def _renderer(name: str, color: str) -> QSvgRenderer:
    body = _ICONS.get(name, _ICONS["info"]).replace("{c}", color)
    return QSvgRenderer(QByteArray(_SVG_WRAP.format(body=body).encode("utf-8")))


def pixmap(name: str, color: str, size: int = 20, dpr: float = 1.0) -> QPixmap:
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _renderer(name, color).render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str, size: int = 20, active_color: str | None = None) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size, 1.0), QIcon.Mode.Normal, QIcon.State.Off)
    ic.addPixmap(pixmap(name, active_color or color, size, 1.0), QIcon.Mode.Active, QIcon.State.Off)
    ic.addPixmap(pixmap(name, active_color or color, size, 1.0), QIcon.Mode.Normal, QIcon.State.On)
    return ic


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: str) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _renderer(name, color).render(painter, rect)
    painter.restore()


def brand_pixmap(size: int = 64, dpr: float = 1.0) -> QPixmap:
    """Snapline mark: viewfinder corners with a play pulse on a blue lens."""
    px = max(2, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = px / 64.0
    grad = QLinearGradient(QPointF(4 * s, 4 * s), QPointF(60 * s, 60 * s))
    grad.setColorAt(0.0, QColor("#4F46E5"))
    grad.setColorAt(0.55, QColor("#3367F6"))
    grad.setColorAt(1.0, QColor("#12A8E8"))
    path = QPainterPath()
    path.addRoundedRect(QRectF(4 * s, 4 * s, 56 * s, 56 * s), 17 * s, 17 * s)
    p.fillPath(path, QBrush(grad))
    hi = QLinearGradient(QPointF(0, 4 * s), QPointF(0, 32 * s))
    hi.setColorAt(0.0, QColor(255, 255, 255, 42))
    hi.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(path, QBrush(hi))
    p.setPen(QPen(QColor(255, 255, 255, 242), 4.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline([QPointF(20 * s, 27 * s), QPointF(20 * s, 20 * s), QPointF(27 * s, 20 * s)])
    p.drawPolyline([QPointF(37 * s, 20 * s), QPointF(44 * s, 20 * s), QPointF(44 * s, 27 * s)])
    p.drawPolyline([QPointF(44 * s, 37 * s), QPointF(44 * s, 44 * s), QPointF(37 * s, 44 * s)])
    p.drawPolyline([QPointF(27 * s, 44 * s), QPointF(20 * s, 44 * s), QPointF(20 * s, 37 * s)])
    tri = QPainterPath()
    tri.moveTo(28.5 * s, 25.5 * s)
    tri.lineTo(39.5 * s, 32 * s)
    tri.lineTo(28.5 * s, 38.5 * s)
    tri.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.fillPath(tri, QColor(255, 255, 255, 245))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm