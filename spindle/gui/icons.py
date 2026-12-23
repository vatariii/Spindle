"""Line icons drawn on a 24-unit grid, so they stay crisp at every display scale.

Drawn with QPainterPath; no icon font or image files.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen


def _arc(path: QPainterPath, cx, cy, r, start, sweep):
    path.arcMoveTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start)
    path.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start, sweep)


@lru_cache(maxsize=None)
def _paths(name: str) -> tuple[QPainterPath, QPainterPath | None]:
    """(stroked path, filled path) for one icon."""
    p = QPainterPath()
    fill = None
    if name == 'now':
        p.moveTo(9, 17); p.lineTo(9, 5); p.lineTo(19, 3); p.lineTo(19, 15)
        p.addEllipse(QPointF(6.5, 17), 2.5, 2.2); p.addEllipse(QPointF(16.5, 15), 2.5, 2.2)
    elif name == 'studio':
        for y in (6, 12, 18):
            p.moveTo(4, y); p.lineTo(20, y)
        p.moveTo(14, 9); p.lineTo(20, 9)
    elif name == 'activity':
        p.moveTo(3, 12); p.lineTo(7, 12); p.lineTo(10, 5); p.lineTo(14, 19); p.lineTo(17, 12); p.lineTo(21, 12)
    elif name == 'stats':
        for x, top in ((6, 13), (12, 7), (18, 10)):
            p.moveTo(x, 20); p.lineTo(x, top)
    elif name == 'listen':
        p.addRoundedRect(QRectF(3, 4, 18, 12), 2, 2)
        p.moveTo(9, 20); p.lineTo(15, 20); p.moveTo(12, 16); p.lineTo(12, 20)
    elif name == 'mini':
        p.addRoundedRect(QRectF(7, 3, 10, 18), 2.2, 2.2)
        p.moveTo(10.5, 17.5); p.lineTo(13.5, 17.5)
    elif name == 'micro':
        p.addRoundedRect(QRectF(3, 8, 18, 8), 2, 2)
        p.moveTo(10, 12); p.lineTo(18, 12)
    elif name == 'settings':
        for i in range(8):
            a = math.radians(i * 45)
            p.moveTo(12 + math.cos(a) * 6.6, 12 + math.sin(a) * 6.6)
            p.lineTo(12 + math.cos(a) * 9, 12 + math.sin(a) * 9)
        p.addEllipse(QPointF(12, 12), 6.6, 6.6); p.addEllipse(QPointF(12, 12), 2.6, 2.6)
    elif name == 'search':
        p.addEllipse(QPointF(10.5, 10.5), 6, 6); p.moveTo(15, 15); p.lineTo(20, 20)
    elif name == 'open':
        p.moveTo(13, 4); p.lineTo(20, 4); p.lineTo(20, 11); p.moveTo(20, 4); p.lineTo(11, 13)
        p.moveTo(17, 14); p.lineTo(17, 19); p.lineTo(5, 19); p.lineTo(5, 7); p.lineTo(10, 7)
    elif name == 'check':
        p.moveTo(5, 12.5); p.lineTo(10, 17.5); p.lineTo(19, 7)
    elif name == 'close':
        p.moveTo(6, 6); p.lineTo(18, 18); p.moveTo(18, 6); p.lineTo(6, 18)
    elif name == 'retry':
        _arc(p, 12, 12, 7, 40, 290)
        p.moveTo(17.5, 3.8); p.lineTo(17.6, 8.4); p.lineTo(13, 8.3)
    elif name == 'pin':
        p.moveTo(9, 3); p.lineTo(15, 3); p.moveTo(10, 3); p.lineTo(10, 9); p.lineTo(7, 13); p.lineTo(17, 13)
        p.lineTo(14, 9); p.lineTo(14, 3); p.moveTo(12, 13); p.lineTo(12, 21)
    elif name == 'expand':
        p.moveTo(14, 4); p.lineTo(20, 4); p.lineTo(20, 10); p.moveTo(20, 4); p.lineTo(13.5, 10.5)
        p.moveTo(10, 20); p.lineTo(4, 20); p.lineTo(4, 14); p.moveTo(4, 20); p.lineTo(10.5, 13.5)
    elif name == 'back':
        p.moveTo(14, 6); p.lineTo(8, 12); p.lineTo(14, 18)
    elif name == 'chevron':
        p.moveTo(7, 10); p.lineTo(12, 15); p.lineTo(17, 10)
    elif name == 'fullscreen':
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            cx, cy = 12 - sx * 8, 12 - sy * 8
            p.moveTo(cx, cy + sy * 5); p.lineTo(cx, cy); p.lineTo(cx + sx * 5, cy)
    elif name == 'shield':
        p.moveTo(12, 3); p.lineTo(19, 6); p.lineTo(19, 11)
        p.cubicTo(19, 16, 16, 19, 12, 21); p.cubicTo(8, 19, 5, 16, 5, 11); p.lineTo(5, 6); p.closeSubpath()
    elif name == 'folder':
        p.moveTo(3, 7); p.lineTo(3, 18); p.lineTo(21, 18); p.lineTo(21, 9); p.lineTo(11.5, 9)
        p.lineTo(9.5, 6); p.lineTo(3, 6); p.lineTo(3, 7)
    elif name == 'chat':
        p.moveTo(4, 5); p.lineTo(20, 5); p.lineTo(20, 16); p.lineTo(10, 16); p.lineTo(6, 20)
        p.lineTo(6, 16); p.lineTo(4, 16); p.closeSubpath()
    elif name == 'rules':
        for y in (7, 12, 17):
            p.moveTo(4, y); p.lineTo(13, y)
        p.moveTo(17, 10); p.lineTo(17, 18); p.moveTo(13, 14); p.lineTo(21, 14)
    elif name == 'appearance':
        p.addRoundedRect(QRectF(4, 4, 16, 16), 3, 3)
        fill = QPainterPath(); fill.moveTo(10, 8.5); fill.lineTo(15.5, 12); fill.lineTo(10, 15.5); fill.closeSubpath()
    elif name == 'play':
        fill = QPainterPath(); fill.moveTo(8, 5); fill.lineTo(19, 12); fill.lineTo(8, 19); fill.closeSubpath()
    elif name == 'pause':
        fill = QPainterPath(); fill.addRoundedRect(QRectF(7, 5, 3.5, 14), 1, 1)
        fill.addRoundedRect(QRectF(13.5, 5, 3.5, 14), 1, 1)
    elif name == 'motion':
        p.addRoundedRect(QRectF(4, 4, 16, 16), 3, 3)
        fill = QPainterPath(); fill.moveTo(10, 8.5); fill.lineTo(15.5, 12); fill.lineTo(10, 15.5); fill.closeSubpath()
    elif name == 'inspect':
        p.addRoundedRect(QRectF(3, 4, 14, 11), 2, 2)
        p.addEllipse(QPointF(16, 15), 3.6, 3.6); p.moveTo(18.6, 17.6); p.lineTo(21, 20)
    elif name == 'copy':
        p.addRoundedRect(QRectF(8, 8, 12, 12), 2, 2)
        p.moveTo(5, 15); p.lineTo(4, 15); p.lineTo(4, 4); p.lineTo(15, 4); p.lineTo(15, 5)
    elif name == 'info':
        p.addEllipse(QPointF(12, 12), 9, 9); p.moveTo(12, 11); p.lineTo(12, 17)
        fill = QPainterPath(); fill.addEllipse(QPointF(12, 7.6), 1.2, 1.2)
    elif name == 'twitch':
        p.moveTo(5, 4); p.lineTo(20, 4); p.lineTo(20, 14); p.lineTo(16, 18); p.lineTo(12, 18)
        p.lineTo(9, 21); p.lineTo(9, 18); p.lineTo(5, 18); p.closeSubpath()
        p.moveTo(11, 8); p.lineTo(11, 12); p.moveTo(15, 8); p.lineTo(15, 12)
    elif name == 'delivery':
        p.moveTo(4, 12); p.lineTo(17, 12); p.moveTo(12, 7); p.lineTo(17, 12); p.lineTo(12, 17)
        p.moveTo(20, 5); p.lineTo(20, 19)
    elif name == 'about':
        p.addEllipse(QPointF(12, 12), 9, 9)
        _arc(p, 12, 12, 4.5, 90, 180)
    elif name == 'resolve':
        # Stop tracking: a ring with a level bar (Spindle lets go; nothing in the player changes).
        p.addEllipse(QPointF(12, 12), 8, 8); p.moveTo(8, 12); p.lineTo(16, 12)
    elif name == 'diamond':
        fill = QPainterPath(); fill.moveTo(12, 4); fill.lineTo(20, 12); fill.lineTo(12, 20); fill.lineTo(4, 12)
        fill.closeSubpath()
    return p, fill


def paint(p: QPainter, name: str, rect: QRectF, color: QColor, stroke: float = 1.6):
    """Draw icon `name` scaled into `rect`."""
    path, fill = _paths(name)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale = min(rect.width(), rect.height()) / 24.0
    p.translate(rect.center().x() - 12 * scale, rect.center().y() - 12 * scale)
    p.scale(scale, scale)
    pen = QPen(color, stroke / max(scale, 0.01))    # the same line weight at every icon size
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    if fill is not None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(fill)
    p.restore()


def icon(name: str, color: QColor, size: int = 20, stroke: float = 1.6):
    """A QIcon for menus and native controls."""
    from PySide6.QtGui import QIcon, QPixmap
    out = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(scale)
        painter = QPainter(pm)
        paint(painter, name, QRectF(0, 0, size, size), color, stroke)
        painter.end()
        out.addPixmap(pm)
    return out


# ------------------------------------------------------------ icons that follow the theme

INKED = 'spindleInk'        # the property that remembers which icon a control was given


def themed(name: str, alpha: float = 0.86, size: int = 16, role: str = 'button'):
    """A light icon for a native control. In a contrast theme it is drawn in the colour of the words
    beside it, one picture for each state that has its own: ``role`` 'button' (the button's face,
    its chosen fill, disabled), 'primary', 'plain' or 'label' (on the window) or 'menu' (the line chosen)."""
    from PySide6.QtGui import QIcon

    from . import theme
    from .atmosphere import qcolor
    hc = theme.contrast_tokens()
    if hc is None:
        return icon(name, QColor(18, 14, 22) if role == 'primary' else qcolor(theme.TEXT, alpha), size)
    mode, state = QIcon.Mode, QIcon.State
    words = {'primary': hc.select_text, 'button': hc.button_text}.get(role, hc.text)
    active = hc.select_text if role == 'menu' else words
    out = QIcon()
    chosen = hc.text if role == 'menu' else hc.select_text      # a ticked line lies on the window
    for modes, on, color in (((mode.Normal, mode.Selected), False, words), ((mode.Active,), False, active),
                             ((mode.Normal, mode.Selected), True, chosen), ((mode.Active,), True, hc.select_text),
                             ((mode.Disabled,), False, hc.disabled), ((mode.Disabled,), True, hc.disabled)):
        picture = icon(name, qcolor(color), size)
        for ratio in (1, 2):
            pm = picture.pixmap(QSize(size, size), ratio)
            for m in modes:
                out.addPixmap(pm, m, state.On if on else state.Off)
    return out


def give(target, name: str, alpha: float = 0.86, size: int = 16, role: str = 'button'):
    """Set ``target``'s icon (a button, a menu action, or a label with role 'label') so that
    ``follow_theme`` can draw it again when a contrast theme comes, changes or goes. Returns ``target``."""
    target.setProperty(INKED, [name, alpha, size, role])
    _put(target, name, alpha, size, role)
    return target


def _put(target, name, alpha, size, role):
    drawn = themed(name, alpha, size, role)
    if role == 'label':
        target.setPixmap(drawn.pixmap(size, size))
    else:
        target.setIcon(drawn)


def follow_theme() -> None:
    """Draw every icon given with ``give`` again, wherever it is: icons are pictures, so a stylesheet
    cannot recolour them. Walks the widgets that exist now; nothing is registered or kept."""
    from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
    for widget in QApplication.allWidgets():
        for target in (widget, *QWidget.actions(widget)):       # some of ours keep an ``actions`` of their own
            given = target.property(INKED)
            if given:
                _put(target, *given)
        if isinstance(widget, QLineEdit):
            _clear_button(widget)


def _clear_button(field):
    """The clear button Qt puts in a field has Qt's own grey icon: a contrast theme needs one in the
    field's text colour. Set on the button itself: a change of its action shows the button, and an
    empty field then loses the room for it. Afterwards the button takes its action's icon again."""
    from PySide6.QtWidgets import QToolButton

    from . import theme
    action = field.findChild(QAction, '_q_qlineeditclearaction')
    if action is None:
        return
    for button in field.findChildren(QToolButton):
        if button.defaultAction() is action:
            button.setIcon(themed('close', role='plain') if theme.CONTRAST.high else action.icon())
