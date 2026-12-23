"""The Spindle mark: Lead-in.

Two forms on a 96-unit grid: the waiting request (the crescent) and the record
that is playing (the disc with its centre). The approved geometry lives in
brand_paths.py, generated from the brand kit's canonical SVGs. Sizes of 24 px
and below use the small-size master; the Windows icon sizes 16 to 32 px are
hand pixel-fitted PNGs in assets/brand, drawn from that master.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPixmap

from . import brand_paths as P

GRID = 96.0
ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'brand'

OBSIDIAN = QColor('#141318')
IVORY = QColor('#f4efe6')
COPPER = QColor('#e0ae8d')
DEEP_COPPER = QColor('#b9714f')      # the playing record on light grounds
# Kept for older callers; the identity no longer uses the apricot to lavender pair.
APRICOT = COPPER
LAVENDER = IVORY

TILE_RADIUS = 0.225                  # corner radius as a share of the tile side
TILE_SCALE = 0.64                    # the mark's share of the tile


_TOKEN = re.compile(r'[MLCQZ]|-?\d*\.?\d+(?:e-?\d+)?')


@lru_cache(maxsize=None)
def path_from_svg(d: str) -> QPainterPath:
    """Absolute M, L, C, Q and Z commands (the only ones the brand files use)."""
    tokens = _TOKEN.findall(d)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    i, cmd = 0, ''
    take = lambda k: [float(t) for t in tokens[i:i + k]]
    while i < len(tokens):
        t = tokens[i]
        if t in 'MLCQZ':
            cmd = t
            i += 1
            if t == 'Z':
                path.closeSubpath()
            continue
        if cmd == 'M':
            x, y = take(2); path.moveTo(x, y); i += 2; cmd = 'L'
        elif cmd == 'L':
            x, y = take(2); path.lineTo(x, y); i += 2
        elif cmd == 'C':
            a = take(6); path.cubicTo(*a); i += 6
        elif cmd == 'Q':
            a = take(4); path.quadTo(*a); i += 4
        else:
            i += 1
    return path


def _parts(pixels: float):
    if pixels <= 24:
        return path_from_svg(P.SMALL_WAITING), path_from_svg(P.SMALL_PLAYING)
    return path_from_svg(P.MARK_WAITING), path_from_svg(P.MARK_PLAYING)


def _colours(mode: str, accent: QColor | None):
    if mode == 'white':
        return IVORY, IVORY
    if mode == 'obsidian':
        return OBSIDIAN, OBSIDIAN
    if mode == 'gradient-light':              # light grounds
        return OBSIDIAN, DEEP_COPPER
    if mode == 'accent' and accent is not None:
        return IVORY, QColor(accent)
    return IVORY, COPPER                      # 'gradient': the brand colour on dark grounds


def on_window(mode: str = 'gradient'):
    """(waiting, playing) for a mark drawn straight on one of Spindle's windows. A contrast theme's
    window can be any colour, so there the mark takes the theme's own text and accent colours."""
    from . import theme
    hc = theme.contrast_tokens()
    if hc is None:
        return _colours(mode, None)
    return QColor(*hc.text), QColor(*(hc.text if mode == 'white' else hc.accent))


def paint_mark(p: QPainter, rect: QRectF, mode: str = 'gradient', pixels: float | None = None,
               rings: bool | None = None, accent: QColor | None = None, colours=None):
    """Draw the mark into a square rect.

    mode: 'gradient' (ivory and copper, dark grounds), 'gradient-light' (obsidian and
    deep copper, light grounds), 'white', 'obsidian', or 'accent' (the playing record
    in the given colour). `colours` (see on_window) replaces the mode's own pair.
    `rings` is accepted for older callers and ignored.
    """
    pixels = pixels or rect.width()
    waiting, playing = _parts(pixels)
    c_wait, c_play = colours or _colours(mode, accent)
    scale = rect.width() / GRID
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.topLeft())
    p.scale(scale, scale)
    p.setPen(Qt.PenStyle.NoPen)
    p.fillPath(waiting, c_wait)
    p.fillPath(playing, c_play)
    p.restore()


def paint_tile(p: QPainter, rect: QRectF, mark: bool = True):
    """The app tile: flat obsidian with the mark at 64 percent (one background, no glow)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    radius = rect.width() * TILE_RADIUS
    tile = QPainterPath()
    tile.addRoundedRect(rect, radius, radius)
    p.fillPath(tile, OBSIDIAN)
    p.restore()
    if mark:
        side = rect.width() * TILE_SCALE
        inner = QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)
        paint_mark(p, inner, 'gradient', pixels=rect.width())


@lru_cache(maxsize=1)
def lockup_path() -> QPainterPath:
    """Mark plus wordmark in lockup units (see brand_paths.LOCKUP_VIEWBOX)."""
    path = QPainterPath()
    path.addPath(path_from_svg(P.WORDMARK))
    return path


def paint_lockup(p: QPainter, rect: QRectF, word: QColor | None = None, mode: str = 'gradient',
                 colours=None):
    """The horizontal lockup, fitted to rect's height and aligned left."""
    x0, y0, w, h = P.LOCKUP_VIEWBOX
    scale = rect.height() / h
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(rect.left() - x0 * scale, rect.top() - y0 * scale)
    p.scale(scale, scale)
    p.setPen(Qt.PenStyle.NoPen)
    c_wait, c_play = colours or _colours(mode, None)
    p.fillPath(path_from_svg(P.MARK_WAITING) if rect.height() > 24 else path_from_svg(P.SMALL_WAITING), c_wait)
    p.fillPath(path_from_svg(P.MARK_PLAYING) if rect.height() > 24 else path_from_svg(P.SMALL_PLAYING), c_play)
    p.fillPath(lockup_path(), word or (OBSIDIAN if mode == 'gradient-light' else IVORY))
    p.restore()


def lockup_width(height: float) -> float:
    x0, y0, w, h = P.LOCKUP_VIEWBOX
    return w * height / h


def icon_image(size: int, tile: bool = True) -> QImage:
    """The app icon at one size: the pixel-fitted asset when there is one."""
    asset = ASSETS / f'icon-{size}.png'
    if tile and asset.exists():
        image = QImage(str(asset))
        if not image.isNull():
            return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    if tile:
        paint_tile(p, QRectF(0, 0, size, size))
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
