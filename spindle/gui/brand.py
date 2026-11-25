"""The Spindle mark: one continuous thread.

An S whose top and bottom terminals sweep out into a partial outer ring (the
resonance), passing through a central bead (the spindle). Defined on a 48-unit
grid so it can be drawn crisply at any size and exported as vector masters.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)

GRID = 48.0
CENTER = 24.0
OUTER = 17.0          # radius of the outer ring
INNER = OUTER / 2     # radius of the two S arcs
TAIL = 110.0          # degrees of outer ring each terminal sweeps
BEAD = 2.8            # radius of the central bead
APRICOT = QColor('#f5b78e')
LAVENDER = QColor('#b9a5f0')
# Deeper pair for light grounds, where the pastel gradient would be too faint.
APRICOT_DEEP = QColor('#d27c4f')
LAVENDER_DEEP = QColor('#7d63cf')
TILE_TOP = QColor('#1d1629')
TILE_BOTTOM = QColor('#0e0b15')


def _point_on_ring(radius: float, qt_degrees: float) -> QPointF:
    rad = math.radians(qt_degrees)
    return QPointF(CENTER + radius * math.cos(rad), CENTER - radius * math.sin(rad))


def thread_path() -> QPainterPath:
    """The continuous S thread in grid units (Qt angles: counterclockwise positive)."""
    outer = QRectF(CENTER - OUTER, CENTER - OUTER, 2 * OUTER, 2 * OUTER)
    upper = QRectF(CENTER - INNER, CENTER - OUTER, 2 * INNER, 2 * INNER)
    lower = QRectF(CENTER - INNER, CENTER, 2 * INNER, 2 * INNER)
    path = QPainterPath(_point_on_ring(OUTER, 90 - TAIL))
    path.arcTo(outer, 90 - TAIL, TAIL)        # right rim, rising to the top
    path.arcTo(upper, 90, 180)                # upper bowl, bulging left
    path.arcTo(lower, 90, -180)               # lower bowl, bulging right
    path.arcTo(outer, -90, -TAIL)             # left rim, rising from the bottom
    return path


def svg_thread_d() -> str:
    """The same thread as an SVG path (y down, grid units)."""
    start = _point_on_ring(OUTER, 90 - TAIL)
    end = _point_on_ring(OUTER, 180 + (90 - TAIL))
    top = (CENTER, CENTER - OUTER)
    bottom = (CENTER, CENTER + OUTER)
    f = lambda v: f'{v:.3f}'.rstrip('0').rstrip('.')
    return (f'M{f(start.x())} {f(start.y())} A{f(OUTER)} {f(OUTER)} 0 0 0 {f(top[0])} {f(top[1])} '
            f'A{f(INNER)} {f(INNER)} 0 0 0 {f(CENTER)} {f(CENTER)} '
            f'A{f(INNER)} {f(INNER)} 0 0 1 {f(bottom[0])} {f(bottom[1])} '
            f'A{f(OUTER)} {f(OUTER)} 0 0 1 {f(end.x())} {f(end.y())}')


def stroke_width(pixels: float) -> float:
    """Grid-unit stroke: heavier at small sizes so the thread stays legible."""
    if pixels <= 16:
        return 4.6
    if pixels <= 24:
        return 4.0
    if pixels <= 32:
        return 3.6
    return 3.2


def _brush(rect: QRectF, mode: str) -> QBrush:
    if mode == 'white':
        return QBrush(QColor('#f6f1ea'))
    if mode == 'obsidian':
        return QBrush(QColor('#15111d'))
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    deep = mode == 'gradient-light'
    gradient.setColorAt(0.0, APRICOT_DEEP if deep else APRICOT)
    gradient.setColorAt(1.0, LAVENDER_DEEP if deep else LAVENDER)
    return QBrush(gradient)


def paint_mark(p: QPainter, rect: QRectF, mode: str = 'gradient', pixels: float | None = None,
               rings: bool | None = None, accent: QColor | None = None):
    """Draw the mark into rect (square). mode: gradient, white, obsidian or accent."""
    pixels = pixels or rect.width()
    scale = rect.width() / GRID
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.topLeft())
    p.scale(scale, scale)
    grid = QRectF(0, 0, GRID, GRID)
    brush = QBrush(accent) if (mode == 'accent' and accent is not None) else _brush(grid, mode)
    show_rings = (pixels >= 48) if rings is None else rings
    if show_rings:
        faint = QColor(brush.color() if brush.style() == Qt.BrushStyle.SolidPattern else LAVENDER)
        faint.setAlphaF(.28)
        p.setPen(QPen(faint, 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(CENTER, CENTER), 12.6, 12.6)
    pen = QPen(brush, stroke_width(pixels), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(thread_path())
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(brush)
    bead = BEAD + (0.6 if pixels <= 24 else 0)
    p.drawEllipse(QPointF(CENTER, CENTER), bead, bead)
    p.restore()


def paint_tile(p: QPainter, rect: QRectF):
    """The Windows app tile: deep midnight with quiet apricot and lavender light."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    radius = rect.width() * 0.23
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    base = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    base.setColorAt(0, TILE_TOP)
    base.setColorAt(1, TILE_BOTTOM)
    p.fillPath(path, base)
    for color, cx, cy, alpha in ((APRICOT, .22, .18, .30), (LAVENDER, .85, .9, .34)):
        glow = QRadialGradient(QPointF(rect.left() + rect.width() * cx, rect.top() + rect.height() * cy),
                               rect.width() * .7)
        c = QColor(color)
        c.setAlphaF(alpha)
        glow.setColorAt(0, c)
        c2 = QColor(color)
        c2.setAlphaF(0)
        glow.setColorAt(1, c2)
        p.fillPath(path, glow)
    if rect.width() >= 32:
        edge = QColor(255, 255, 255, 30)
        p.setPen(QPen(edge, max(1.0, rect.width() / 128)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
    p.restore()


def icon_image(size: int, tile: bool = True) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    if tile:
        paint_tile(p, QRectF(0, 0, size, size))
        inset = size * (0.08 if size <= 20 else 0.11 if size <= 32 else 0.16)
        paint_mark(p, QRectF(inset, inset, size - 2 * inset, size - 2 * inset), pixels=size)
    else:
        paint_mark(p, QRectF(0, 0, size, size), pixels=size)
    p.end()
    return image


ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def app_icon() -> QIcon:
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(icon_image(size)))
    return icon
