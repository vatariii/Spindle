"""Shared controls for every Spindle window, tinted by the album atmosphere."""
from __future__ import annotations

import html
import re
import time

from PySide6 import QtGui
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import anim, fonts, icons, theme
from .anim import MOTION
from .atmosphere import qcolor

TEXT = theme.TEXT


def tone_color(tk, tone: str) -> QColor:
    return {
        'text': qcolor(theme.ink(1.0, tk)), 'muted': qcolor(tk.muted), 'faint': qcolor(tk.faint),
        'accent': qcolor(tk.accent),
        'ok': qcolor(tk.ok), 'wait': qcolor(tk.wait), 'bad': qcolor(tk.bad), 'hair': qcolor(tk.hair),
    }.get(tone, qcolor(theme.ink(1.0, tk)))


def compact(css: str) -> str:
    """The same stylesheet without the spaces it does not need. Qt keeps the list of words of every sheet it
    was given, spaces included: 5 MB with Settings open, and half of that with this and theme.css()."""
    return re.sub(r'\s*([{};,:>])\s*', r'\1', re.sub(r'\s+', ' ', css)).strip()


def stylesheet(tk) -> str:
    """Application stylesheet for one album's tokens. Fonts are set in code, never here."""
    def ink(alpha):
        return theme.css(theme.ink(alpha, tk))

    def line(alpha):
        return theme.css(theme.line(alpha, tk))

    def wash(alpha):
        return theme.css(theme.wash(alpha, tk))
    text = theme.css(tk.text)
    muted = theme.css(tk.muted)
    faint = theme.css(tk.faint)
    accent = theme.css(tk.accent)
    accent_soft = theme.css(tk.accent, 0.16)
    accent_line = theme.css(tk.accent, 0.55)
    hair = line(0.10)
    hair_strong = line(0.18)
    panel = wash(0.035)
    panel_hover = wash(0.07)
    base = theme.css(tk.base)
    menu = theme.css(theme.over(theme.wash(0.06, tk), tk.base))
    # A chosen row of a plain list, and chosen text in a text box. Without it Qt uses its own bright blue.
    chosen = theme.css(theme.over(tk.accent + (0.30,), tk.base))
    return compact(f'''
QWidget {{ color: {text}; }}
QLabel {{ background: transparent; }}
QLabel[tone="muted"] {{ color: {muted}; }}
QLabel[tone="faint"] {{ color: {faint}; }}
QLabel[tone="accent"] {{ color: {accent}; }}
QLabel[tone="ok"] {{ color: {theme.css(tk.ok)}; }}
QLabel[tone="wait"] {{ color: {theme.css(tk.wait)}; }}
QLabel[tone="bad"] {{ color: {theme.css(tk.bad)}; }}
QToolTip {{ background: {menu}; color: {text}; border: 1px solid {hair_strong}; padding: 6px 8px; border-radius: 6px; }}
QPushButton {{ background: {panel}; border: 1px solid {hair_strong}; border-radius: 8px; padding: 7px 13px; color: {text}; }}
QPushButton:hover {{ background: {panel_hover}; border-color: {line(0.28)}; }}
QPushButton:pressed {{ background: {wash(0.10)}; }}
QPushButton:focus {{ border: 1px solid {accent}; }}
QPushButton:disabled {{ color: {faint}; border-color: {hair}; background: transparent; }}
QPushButton[kind="primary"] {{ background: {accent}; color: {base}; border: 1px solid {accent}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {theme.css(tk.accent_hi)}; border-color: {theme.css(tk.accent_hi)}; }}
QPushButton[kind="primary"]:focus {{ border: 1px solid {text}; }}
QPushButton[kind="quiet"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[kind="quiet"]:hover {{ background: {panel_hover}; border-color: {hair}; }}
QPushButton[kind="quiet"]:focus {{ border: 1px solid {accent_line}; }}
QPushButton[segment="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 6px 11px; color: {muted}; }}
QPushButton[segment="true"]:hover {{ color: {text}; background: {panel}; }}
QPushButton[segment="true"]:checked {{ background: {accent_soft}; border: 1px solid {accent_line}; color: {text}; }}
QPushButton[segment="true"]:focus {{ border: 1px solid {accent}; }}
QFrame[segments="true"] {{ background: {theme.css(tk.base, 0.45)}; border: 1px solid {hair}; border-radius: 8px; }}
QPushButton[tab="true"] {{ background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 8px 4px; color: {muted}; }}
QPushButton[tab="true"]:hover {{ color: {text}; }}
QPushButton[tab="true"]:checked {{ color: {text}; border-bottom: 2px solid {accent}; }}
QPushButton[tab="true"]:focus {{ color: {text}; }}
QPushButton[nav="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 8px 12px; text-align: left; color: {muted}; }}
QPushButton[nav="true"]:hover {{ color: {text}; background: {panel}; }}
QPushButton[nav="true"]:checked {{ color: {text}; background: {panel_hover}; border-color: {hair}; }}
QLineEdit, QSpinBox {{ background: {theme.css(tk.base, 0.55)}; border: 1px solid {hair_strong}; border-radius: 8px; padding: 7px 10px; color: {text};
    selection-background-color: {theme.css(tk.accent, 0.45)}; selection-color: {text}; }}
QLineEdit:hover, QSpinBox:hover {{ border-color: {line(0.26)}; }}
QLineEdit:focus, QSpinBox:focus {{ border: 1px solid {accent}; }}
QLineEdit[search="true"] {{ padding-left: 34px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QScrollArea, QAbstractScrollArea {{ background: transparent; border: none; }}
QAbstractScrollArea > QWidget {{ background: transparent; }}
QPlainTextEdit {{ border: 1px solid {ink(0.4)}; border-radius: 8px; padding: 6px; }}
QPlainTextEdit:focus {{ border: 1px solid {ink(0.85)}; }}
QListView {{ background: transparent; border: none; outline: none; }}
QListView, QPlainTextEdit {{ selection-background-color: {chosen}; selection-color: {text}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {ink(0.16)}; border-radius: 3px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {ink(0.28)}; }}
QScrollArea[guide="true"] > QWidget > QScrollBar::handle:vertical {{ background: {ink(0.42)}; }}
QScrollArea[guide="true"] > QWidget > QScrollBar::handle:vertical:hover {{ background: {ink(0.60)}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ height: 0; }}
QMenu {{ background: {menu}; border: 1px solid {hair_strong}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 5px; color: {text}; }}
QMenu::item:selected {{ background: {panel_hover}; }}
QMenu::item:disabled {{ color: {faint}; }}
QMenu::separator {{ height: 1px; background: {hair}; margin: 4px 6px; }}
QDialog {{ background: {base}; }}
QFrame[panel="true"] {{ background: {panel}; border: 1px solid {hair}; border-radius: 12px; }}
QFrame[rule="true"] {{ background: {hair}; border: none; max-height: 1px; min-height: 1px; }}
QCheckBox {{ spacing: 9px; color: {text}; }}
QCheckBox::indicator {{ width: 8px; height: 8px; padding: 3px; border: 1px solid {ink(0.6)}; border-radius: 4px; background: transparent;
    background-clip: content; }}
QCheckBox::indicator:hover {{ border-color: {ink(0.85)}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
''' + (theme.contrast_rules(tk) if tk.high_contrast else '') + theme.focus_rules(tk))   # last: a ring on every kind


def text(value: str = '', role: str = 'body', tone: str | None = None, wrap: bool = False,
         selectable: bool = False) -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)    # names, titles and chat are never interpreted as HTML
    label.setFont(fonts.font(role))
    if tone:
        label.setProperty('tone', tone)
    if wrap:
        label.setWordWrap(True)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def plain_tip(words: str) -> str:
    """``words`` as a tooltip that shows them as written. Qt lays a tooltip out as rich text when it looks
    like it, so a tag in a song title, a name or a chat line would be obeyed (an image even fetched).
    Whatever Qt takes for plain text ("I <3 You") stays as it is: a screen reader is given a control's
    tooltip as its description, and would read the escapes out."""
    words = words or ''
    if not QtGui.Qt.mightBeRichText(words):
        return words
    return '<qt>' + html.escape(words).replace('\n', '<br>') + '</qt>'


def wrapped_lines(text, font, width, max_lines):
    """`text` wrapped at `width` into at most `max_lines` lines; the last one ends with an ellipsis
    when the text goes on."""
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    spans = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    parts = [text[start:start + length].rstrip() for start, length in spans]
    if len(parts) > max_lines:
        start = spans[max_lines - 1][0]
        tail = QFontMetrics(font).elidedText(text[start:].strip(), Qt.TextElideMode.ElideRight, int(width))
        parts = parts[:max_lines - 1] + [tail]
    return parts


class ElidedLabel(QLabel):
    """A song's words in the room they are given: at most ``lines`` lines, the last one ending with
    an ellipsis when the text goes on, never cut mid-letter. The label asks for the whole text's
    width but gives way to its neighbours, however long one unbroken word is. The full text is
    always the accessible name, and the tooltip while some of it is not shown. ``lines=0`` is for
    a sentence rather than a name: it wraps, whole, however many lines that takes."""

    def __init__(self, role: str = 'body', tone: str | None = None, lines: int = 1, parent=None):
        super().__init__(parent)
        self.full = ''              # the whole text, whatever is shown
        self.keep = ''              # an ending that is always shown whole (one line only)
        self.lines = lines
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(lines != 1)
        self.setFont(fonts.font(role))
        if tone:
            self.setProperty('tone', tone)

    def setText(self, value: str, keep: str = '', lines: int | None = None):
        self.full, self.keep = ' '.join((value or '').split()), keep
        if lines is not None:
            self.lines = lines
            self.setWordWrap(lines != 1)
        self.setAccessibleName(self.full + self.keep)
        self._fit()
        self.updateGeometry()

    def _wide(self, words: str) -> int:
        fm = self.fontMetrics()
        return max(fm.horizontalAdvance(words), fm.boundingRect(words).width()) + 2      # italics lean out

    def _shown_at(self, width: int) -> str:
        if not self.lines:
            return self.full
        if self.lines > 1:
            return '\n'.join(wrapped_lines(self.full, self.font(), max(1, width - 2), self.lines))
        if self._wide(self.full + self.keep) <= width:
            return self.full + self.keep
        room = width - (self._wide(self.keep) if self.keep else 2)
        return self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, max(0, room)) + self.keep

    def _fit(self):
        shown = self._shown_at(self.width())
        if shown != self.text():
            super().setText(shown)
        # Lines broken inside a word have no space between them, so spaces are left out to compare.
        whole = ''.join(shown.split()) == ''.join((self.full + self.keep).split())
        self.setToolTip('' if whole else plain_tip(self.full + self.keep))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def hasHeightForWidth(self):
        return self.lines != 1

    def heightForWidth(self, width):
        if self.lines == 1:
            return -1
        if not self.lines:
            return super().heightForWidth(width)
        fm = self.fontMetrics()
        return fm.height() + self._shown_at(width).count('\n') * fm.lineSpacing()

    def sizeHint(self):
        return QSize(self._wide(self.full + self.keep), self.fontMetrics().height())

    def minimumSizeHint(self):
        return QSize(self._wide('…' + self.keep), self.fontMetrics().height())


def discard(widget):
    """Take a part out of its window for good. Hidden first: Qt shows a part added to a layout a moment later,
    and one that is on its own by then would appear as a window and take the focus."""
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


def clear_scroll(scroll):
    """Let the atmosphere show through a scroll area (Qt fills its contents by default)."""
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.viewport().setAutoFillBackground(False)
    if scroll.widget() is not None:
        scroll.widget().setAutoFillBackground(False)
    return scroll


def rule() -> QFrame:
    line = QFrame()
    line.setProperty('rule', True)
    return line


def button(label: str, kind: str = 'ghost', icon: str | None = None, tip: str = '') -> QPushButton:
    b = QPushButton(label)
    b.setProperty('kind', kind)
    b.setFont(fonts.font('body_strong' if kind == 'primary' else 'body'))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon:
        b.setText(' ' + label)   # a little air between the icon and the words
        icons.give(b, icon, 0.86, 16, {'primary': 'primary', 'quiet': 'plain'}.get(kind, 'button'))
        b.setIconSize(QSize(16, 16))
    if tip:
        b.setToolTip(tip)
    b.setAccessibleName(label or tip)
    return b


class IconButton(QPushButton):
    """A square, quiet button with a painted icon and a spoken name."""

    def __init__(self, icon_name: str, tip: str, size: int = 30, parent=None, checkable=False):
        super().__init__(parent)
        self.icon_name = icon_name
        self.setProperty('kind', 'quiet')
        self.setProperty('toggle', bool(checkable))     # a contrast theme fills it while it is on
        self.setFixedSize(size, size)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.accent = None

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        hc = theme.contrast_tokens()
        color = qcolor(TEXT, 0.92 if (self.underMouse() or self.isChecked()) else 0.70)
        if self.isChecked() and self.accent is not None:
            color = self.accent
        if not self.isEnabled():
            color = qcolor(TEXT, 0.3)
        if hc is not None:
            color = qcolor(hc.disabled if not self.isEnabled() else hc.select_text if self.isChecked()
                           else hc.text)
        side = min(self.width(), self.height()) * 0.56
        icons.paint(p, self.icon_name, QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side),
                    color, 1.5)
        p.end()


class Segmented(QFrame):
    """A small exclusive choice (Off, Subtle, Rich)."""

    changed = Signal(str)

    def __init__(self, choices, current: str, name: str, parent=None):
        super().__init__(parent)
        self.setProperty('segments', True)
        self.setAccessibleName(name)
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for value, label in choices:
            b = QPushButton(label)
            b.setProperty('segment', True)
            b.setCheckable(True)
            b.setFont(fonts.font('small'))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAccessibleName(f'{name}: {label}')
            self.group.addButton(b)
            self.buttons[value] = b
            row.addWidget(b)
            b.toggled.connect(lambda on, v=value: on and self.changed.emit(v))
        self.set(current)

    def set(self, value: str):
        b = self.buttons.get(value)
        if b is not None and not b.isChecked():
            b.blockSignals(True)
            b.setChecked(True)
            b.blockSignals(False)

    def value(self) -> str:
        for value, b in self.buttons.items():
            if b.isChecked():
                return value
        return ''

    def keyPressEvent(self, event):
        keys = list(self.buttons)
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and keys:
            i = keys.index(self.value()) if self.value() in keys else 0
            i = (i + (1 if event.key() == Qt.Key.Key_Right else -1)) % len(keys)
            self.buttons[keys[i]].setChecked(True)
            self.buttons[keys[i]].setFocus()
            return
        super().keyPressEvent(event)


class Switch(QCheckBox):
    """An on/off switch. A QCheckBox underneath, so it reads and behaves like one."""

    accent = QColor(242, 181, 140)

    def __init__(self, label: str = '', parent=None):
        super().__init__(label, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 1.0 if self.isChecked() else 0.0
        self.toggled.connect(self._animate)
        self.setAccessibleName(label)

    def sizeHint(self):
        width = 44
        if self.text():
            width += 10 + self.fontMetrics().horizontalAdvance(self.text())
        return QSize(width, 26)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def _animate(self, on):
        start = self._pos
        MOTION.run(self, MOTION.ms(anim.FAST), lambda v: (setattr(self, '_pos', v), self.update()),
                   start=start, end=1.0 if on else 0.0)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, (self.height() - 22) / 2, 42, 22)
        hc = theme.contrast_tokens()
        if hc is not None:
            self._paint_contrast(p, hc, track)
            p.end()
            return
        on_color = QColor(self.accent)
        off_color = qcolor(TEXT, 0.14)
        t = self._pos
        color = QColor(int(off_color.red() + (on_color.red() - off_color.red()) * t),
                       int(off_color.green() + (on_color.green() - off_color.green()) * t),
                       int(off_color.blue() + (on_color.blue() - off_color.blue()) * t),
                       int(off_color.alpha() + (255 - off_color.alpha()) * t))
        p.setPen(QPen(qcolor(TEXT, 0.22 * (1 - t)), 1))
        p.setBrush(color)
        p.drawRoundedRect(track, 11, 11)
        knob = 16
        x = track.left() + 3 + (track.width() - knob - 6) * t
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(24, 18, 28) if t > 0.5 else qcolor(TEXT, 0.82))
        p.drawEllipse(QRectF(x, track.top() + 3, knob, knob))
        if self.hasFocus():
            p.setPen(QPen(on_color, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(track.adjusted(-2.5, -2.5, 2.5, 2.5), 13, 13)
        if self.text():
            p.setPen(qcolor(TEXT))
            p.setFont(self.font())
            p.drawText(QRectF(track.right() + 10, 0, self.width() - track.right() - 10, self.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        p.end()


    def _paint_contrast(self, p, tk, track):
        """On is the selection's fill with the knob at the right; off is an empty outline with the knob
        at the left; one that cannot be used is dashed. The ring is outside, on the window."""
        on, usable = self._pos > 0.5, self.isEnabled()
        words = qcolor(tk.text if usable else tk.disabled)
        ring = track.adjusted(3, 3, -3, -3)
        p.setPen(QPen(qcolor(tk.select_edge) if on and usable else words, 1.4,
                      Qt.PenStyle.SolidLine if usable else Qt.PenStyle.DashLine))
        p.setBrush(qcolor(tk.select) if on and usable else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(ring, ring.height() / 2, ring.height() / 2)
        knob = 9
        x = ring.left() + 4 + (ring.width() - knob - 8) * self._pos
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor(tk.select_text) if on and usable else words)
        p.drawEllipse(QRectF(x, ring.center().y() - knob / 2, knob, knob))
        if self.hasFocus():
            p.setPen(QPen(qcolor(tk.focus), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(track, 11, 11)
        if self.text():
            p.setPen(words)
            p.setFont(self.font())
            p.drawText(QRectF(track.right() + 10, 0, self.width() - track.right() - 10, self.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


class Dot(QWidget):
    """A status light. Breathes only while Twitch is reconnecting."""

    COLORS = {'ok': 'ok', 'wait': 'wait', 'bad': 'bad', 'off': 'faint', 'accent': 'accent'}

    def __init__(self, tokens, state='off', size=8, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.state = state
        self.breathing = False
        self._phase = 0.0
        self._timer = QTimer(self, interval=60)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size + 6, size + 6)
        self.size_px = size

    def set(self, state: str, breathing: bool = False):
        changed = (state, breathing) != (self.state, self.breathing)
        self.state = state
        self.breathing = breathing and not MOTION.reduced
        if self.breathing and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        if changed:
            self.update()

    def _tick(self):
        self._phase = (self._phase + 60 / anim.BREATH) % 1.0
        self.update()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.breathing:
            self._timer.start()

    def paintEvent(self, event):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = tone_color(self.tokens(), self.COLORS.get(self.state, 'faint'))
        center = QPointF(self.width() / 2, self.height() / 2)
        r = self.size_px / 2
        if self.breathing:
            k = 0.5 - 0.5 * math.cos(self._phase * 2 * math.pi)
            halo = QColor(color)
            halo.setAlphaF(0.35 * k)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(center, r + 3 * k, r + 3 * k)
            color.setAlphaF(0.55 + 0.45 * k)
        if theme.contrast_tokens(self.tokens()) is not None:
            state_shape(p, center, r, self.state, color)
            p.end()
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(center, r, r)
        p.end()


def state_shape(p, center: QPointF, r: float, state: str, color: QColor):
    """A status light in a contrast theme, where the states share one colour: each has its own shape.
    Fine is a full disc, waiting a half-full one, needs you a diamond, off an empty ring."""
    p.setPen(QPen(color, 1.5))
    if state == 'bad':
        diamond = QPainterPath(center + QPointF(0, -r - 1))
        for x, y in ((r + 1, 0), (0, r + 1), (-r - 1, 0)):
            diamond.lineTo(center + QPointF(x, y))
        diamond.closeSubpath()
        p.setBrush(color)
        p.drawPath(diamond)
        return
    p.setBrush(color if state in ('ok', 'accent') else Qt.BrushStyle.NoBrush)
    p.drawEllipse(center, r - 0.25, r - 0.25)
    if state == 'wait':
        p.setBrush(color)
        p.drawPie(QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r), 90 * 16, 180 * 16)


class Signal_(QWidget):
    """One signal: a light and a short sentence (optionally a link)."""

    clicked = Signal()

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.dot = Dot(tokens)
        self.label = text('', 'small', 'muted')
        row.addWidget(self.dot)
        row.addWidget(self.label)
        self._link = False
        self.state = 'off'
        self.message = ''
        self.short = ''             # one or two words kept beside the light when the row is short of room
        self.compact = False
        self.dropped = False        # left out of a row too short even for the short name

    def _label_width(self, words: str) -> int:
        if words == self.label.text():
            return self.label.sizeHint().width()
        fm = self.label.fontMetrics()
        return max(fm.horizontalAdvance(words), fm.boundingRect(words).width()) + 4

    def full_width(self) -> int:
        return self.dot.width() + 4 + self._label_width(self.message)

    def compact_width(self) -> int:
        return self.dot.width() + 4 + self._label_width(self.short or self.message)

    def set_compact(self, on: bool):
        """Short of room, the light keeps a short name ("Twitch", "Delivery") and the sentence moves
        to the tooltip: a light is never shown without words (its colour alone says nothing)."""
        if on != self.compact:
            self.compact = on
        shown = (self.short or self.message) if on else self.message
        if self.label.text() != shown:
            self.label.setText(shown)
        self.setToolTip(self.message if on else '')

    def set(self, state: str, message: str, link: bool = False, breathing: bool = False, short: str = ''):
        self.state, self.message = state, message
        self.short = short or self.short
        self.dot.set(state, breathing)
        self.label.setText((self.short or message) if self.compact else message)
        self.setToolTip(message if self.compact else '')
        self._link = link
        tone = 'bad' if (link and state == 'bad') else 'muted'
        if self.label.property('tone') != tone:      # re-polish only when the look changes
            self.label.setProperty('tone', tone)
            self.label.style().unpolish(self.label)
            self.label.style().polish(self.label)
        self.setCursor(Qt.CursorShape.PointingHandCursor if link else Qt.CursorShape.ArrowCursor)
        self.setAccessibleName(message)
        self.setVisible(bool(message) and not self.dropped)

    def set_dropped(self, on: bool):
        if on != self.dropped:
            self.dropped = on
        self.setVisible(bool(self.message) and not on)

    def mouseReleaseEvent(self, event):
        if self._link and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class SignalLine(QWidget):
    """Twitch, Apple Music, delivery and attention, quiet until something needs you.

    When the row is short of room, signals that are fine shrink to their light first (the
    sentence stays in the tooltip and the accessible name); a signal that needs you keeps its
    words longest.
    """

    SPACING = 18
    # Which words give way first when the row is short of room.
    KEEP = {'off': 0, 'ok': 1, 'accent': 1, 'wait': 2, 'bad': 3}

    def __init__(self, tokens, keys=('twitch', 'apple', 'delivery', 'attention'), parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(self.SPACING)
        row.addStretch(1)
        self.items = {}
        self._elsewhere = set()     # signals another control on the same page already says in words
        self._said = {}             # what each signal was last told, while its words still measure the same
        for key in keys:
            item = Signal_(tokens)
            item.setVisible(False)
            self.items[key] = item
            row.addWidget(item)

    # The word a signal keeps when the row is short of room (its full sentence is the tooltip).
    SHORT = {'twitch': 'Twitch', 'apple': 'Music', 'delivery': 'Delivery', 'requests': 'Requests'}

    def set(self, key, state, message, link=False, breathing=False, short=''):
        if key in self.items:
            told = (state, message, link, breathing, short or self.SHORT.get(key, ''))
            if self._said.get(key) == (told, MOTION.reduced):       # reduced motion decides whether a light breathes
                return              # the same again, as at almost every redraw of the queue
            self._said[key] = (told, MOTION.reduced)
            self.items[key].set(*told)
            self.updateGeometry()
            self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._said.clear()      # the same words may take another width now: fitted again when next told

    def said_elsewhere(self, key, on: bool):
        """Leave a signal out while another control on the page says the same thing (Now's Sending
        paused pill), so one state is never shown twice side by side."""
        if key in self.items and (key in self._elsewhere) != on:
            (self._elsewhere.add if on else self._elsewhere.discard)(key)
            self.updateGeometry()
            self._fit()

    def _shown(self):
        return [item for key, item in self.items.items() if item.message and key not in self._elsewhere]

    def _width(self, compact, dropped=()):
        shown = [item for item in self._shown() if item not in dropped]
        if not shown:
            return 0
        return (sum(item.compact_width() if item in compact else item.full_width() for item in shown)
                + self.SPACING * (len(shown) - 1))

    def sizeHint(self):
        return QSize(self._width(()), super().sizeHint().height())

    def reserved_widths(self):
        """(every sentence whole, sentences only where something needs you, short names only): the
        widths a page chooses from when it shares a row between this line and something longer."""
        fine = [item for item in self._shrinkable() if self.KEEP.get(item.state, 1) <= 1]
        return self._width(()), self._width(fine), self._width(self._shrinkable())

    def _shrinkable(self):
        """Signals that have a shorter form to give way to (a signal without one keeps its words)."""
        return [item for item in self._shown() if item.compact_width() < item.full_width()]

    def minimumSizeHint(self):
        # Fine signals can leave the row altogether (see _fit); one that needs you never does.
        keep = [item for item in self._shown() if self.KEEP.get(item.state, 1) > 1]
        return QSize(self._width(self._shrinkable(), [i for i in self._shown() if i not in keep]),
                     super().minimumSizeHint().height())

    def _fit(self):
        """Short of room: fine signals first keep a short name beside their light, then, if even
        that does not fit, leave the row (a light is never shown without words). A signal that
        needs you keeps its words longest and never leaves. The whole line's tooltip and
        accessible name always hold every sentence."""
        shown = self._shown()
        order = sorted(reversed(shown), key=lambda item: self.KEEP.get(item.state, 1))
        compact, dropped = [], []
        for item in order:
            if self._width(compact) <= self.width():
                break
            if item.compact_width() < item.full_width():
                compact.append(item)
        for item in order:
            if self._width(compact, dropped) <= self.width():
                break
            if self.KEEP.get(item.state, 1) <= 1:
                dropped.append(item)
        for key, item in self.items.items():
            item.set_compact(item in compact)
            item.set_dropped(item in dropped or key in self._elsewhere)
        summary = '; '.join(item.message for item in shown)
        self.setToolTip(summary if dropped else '')
        self.setAccessibleName(summary)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


def fmt_time(ms: float) -> str:
    seconds = max(0, int(ms // 1000))
    return f'{seconds // 60}:{seconds % 60:02d}'


class Progress(QWidget):
    """Where the song is. Truthful: estimated from Windows' own timeline report."""

    def __init__(self, tokens, caption: bool = True, compact: bool = False, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.position_ms = 0
        self.duration_ms = 0
        self.updated = None
        self.playing = False
        self.caption = ''
        self.show_caption = caption
        self.compact = compact
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self.update)
        self.setMinimumHeight(10 if compact else 34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def sizeHint(self):
        return QSize(300, 10 if self.compact else 34)

    def set_timeline(self, position_ms, duration_ms, updated, playing):
        self.position_ms = position_ms or 0
        self.duration_ms = duration_ms or 0
        self.updated = updated
        self.playing = bool(playing)
        self._sync_timer()
        self.update()

    def clear(self):
        self.set_timeline(0, 0, None, False)

    def set_caption(self, caption: str):
        if caption != self.caption:
            self.caption = caption
            self.update()

    def _sync_timer(self):
        if self.playing and self.duration_ms and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def current(self) -> float:
        position = float(self.position_ms)
        if self.playing and self.updated:
            position += max(0.0, time.time() - self.updated) * 1000
        if self.duration_ms:
            position = min(position, self.duration_ms)
        return position

    def paintEvent(self, event):
        if self.width() < 48:       # squeezed out by a narrow window: a sliver would read as a stray dot
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        y = 4 if not self.compact else self.height() / 2
        w = self.width()
        p.setPen(Qt.PenStyle.NoPen)
        # In a contrast theme what is left is a thin line and what has played a thick one, so the
        # position is a shape: the two colours may be the same, or differ only a little.
        left, played = (1, 5) if tk.high_contrast else (3, 3)
        p.setBrush(qcolor(theme.ink(0.16, tk)))
        p.drawRoundedRect(QRectF(0, y - left / 2, w, left), left / 2, left / 2)
        if self.duration_ms:
            done = self.current() / self.duration_ms
            p.setBrush(qcolor(tk.accent))
            p.drawRoundedRect(QRectF(0, y - played / 2, max(3.0, w * done), played), played / 2, played / 2)
            if not self.compact:
                p.setFont(fonts.font('number_small'))
                p.setPen(qcolor(tk.muted))
                p.drawText(QRectF(0, y + 8, 80, 18), Qt.AlignmentFlag.AlignLeft, fmt_time(self.current()))
                p.drawText(QRectF(w - 80, y + 8, 80, 18), Qt.AlignmentFlag.AlignRight,
                           '−' + fmt_time(self.duration_ms - self.current()))
                self.setAccessibleName(f'Playback position {fmt_time(self.current())} of {fmt_time(self.duration_ms)}')
        if self.show_caption and self.caption and not self.compact:
            p.setFont(fonts.font('caption'))
            metrics = p.fontMetrics()
            width = metrics.horizontalAdvance(self.caption) + 18
            x = (w - width) / 2
            icons.paint(p, 'motion', QRectF(x, y + 9, 13, 13), qcolor(tk.faint), 1.3)
            p.setPen(qcolor(tk.faint))
            p.drawText(QRectF(x + 18, y + 8, width, 18), Qt.AlignmentFlag.AlignLeft, self.caption)
        p.end()


class Avatar(QWidget):
    """A requester's initial in a small accent-ringed circle."""

    def __init__(self, tokens, size=34, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.letter = ''
        self.setFixedSize(size, size)

    def set_letter(self, letter: str):
        self.letter = (letter or '').strip()[:1].upper()
        self.update()

    def paintEvent(self, event):
        if not self.letter:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(QPen(qcolor(tk.accent, 1.0 if tk.high_contrast else 0.7), 1.2))
        p.setBrush(qcolor(tk.base, 1.0 if tk.high_contrast else 0.85))
        p.drawEllipse(r)
        p.setPen(qcolor(theme.ink(1.0, tk)))
        p.setFont(fonts.font('body_strong', self.height() * 0.38))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.letter)
        p.end()


class Panel(QFrame):
    """The single raised surface level (no cards inside cards)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty('panel', True)


class FlowLayout(QLayout):
    """Left to right, wrapping onto a new line only when the row runs out of room.

    With ``push_last_right`` the last item sits at the right end while everything fits on one
    line (Studio's search beside its tabs), and starts the next line when it does not.
    """

    def __init__(self, parent=None, spacing=8, push_last_right=False):
        super().__init__(parent)
        self._items = []
        self._gap = spacing
        self.push_last_right = push_last_right
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self):
        shown = [item for item in self._items if not item.isEmpty()]
        width = sum(item.sizeHint().width() for item in shown) + self._gap * max(0, len(shown) - 1)
        height = max((item.sizeHint().height() for item in shown), default=0)
        return QSize(width, height)

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _lines(self, width):
        lines, used = [[]], 0
        for item in (item for item in self._items if not item.isEmpty()):
            w = item.sizeHint().width()
            if lines[-1] and used + self._gap + w > width:
                lines.append([])
                used = 0
            used += (self._gap if lines[-1] else 0) + w
            lines[-1].append(item)
        return [line for line in lines if line]

    def _place(self, rect, apply):
        lines = self._lines(rect.width())
        y = rect.y()
        for n, line in enumerate(lines):
            height = max(item.sizeHint().height() for item in line)
            x = rect.x()
            for item in line:
                hint = item.sizeHint()
                w = min(hint.width(), rect.width())
                if (self.push_last_right and n == 0 and len(lines) == 1 and item is line[-1]
                        and len(line) > 1):
                    room = rect.right() + 1 - x
                    w = max(w, min(item.maximumSize().width(), room))
                    x = rect.right() + 1 - w
                if apply:
                    h = min(item.maximumSize().height(), hint.height())
                    item.setGeometry(QRect(x, y + (height - h) // 2, w, h))
                x += w + self._gap
            y += height + (self._gap if n < len(lines) - 1 else 0)
        return y - rect.y()


def flow_row(spacing=8, push_last_right=False):
    """A widget whose children sit in a row that wraps when it runs out of room."""
    holder = QWidget()
    holder.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    layout = FlowLayout(holder, spacing, push_last_right)
    return holder, layout


def vbox(widget=None, margins=(0, 0, 0, 0), spacing=8) -> QVBoxLayout:
    box = QVBoxLayout(widget) if widget is not None else QVBoxLayout()
    box.setContentsMargins(*margins)
    box.setSpacing(spacing)
    return box


def hbox(widget=None, margins=(0, 0, 0, 0), spacing=8) -> QHBoxLayout:
    box = QHBoxLayout(widget) if widget is not None else QHBoxLayout()
    box.setContentsMargins(*margins)
    box.setSpacing(spacing)
    return box


def elide(painter_or_metrics, value: str, width: float) -> str:
    metrics = painter_or_metrics.fontMetrics() if hasattr(painter_or_metrics, 'fontMetrics') else painter_or_metrics
    return metrics.elidedText(value, Qt.TextElideMode.ElideRight, int(max(0, width)))


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


class Badge(QWidget):
    """A small, still label that says what kind of window this is (for example a development
    build). Painted on the surface it sits on, in the album's own tones; it never moves or blinks.
    The full sentence is its tooltip and accessible name, whichever text is shown."""

    def __init__(self, tokens, label: str, shown: str | None = None, parent=None, compact: bool = False):
        super().__init__(parent)
        self.tokens = tokens
        self.label = label
        self.shown = shown or label
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(fonts.font('caption'))
        height = max(16, fm.height() + 3) if compact else max(20, fm.height() + 8)
        self.setFixedSize(fm.horizontalAdvance(self.shown) + 30, height)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(qcolor(theme.line(0.18, tk)), 1))
        p.setBrush(qcolor(tk.base, 1.0 if tk.high_contrast else 0.72))
        p.drawPath(rounded_path(r, r.height() / 2))
        # A hollow diamond in the waiting tone: "not the real thing", without alarm.
        c = QPointF(12, r.center().y())
        diamond = QPainterPath()
        diamond.moveTo(c.x(), c.y() - 4)
        diamond.lineTo(c.x() + 4, c.y())
        diamond.lineTo(c.x(), c.y() + 4)
        diamond.lineTo(c.x() - 4, c.y())
        diamond.closeSubpath()
        p.setPen(QPen(tone_color(tk, 'wait'), 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(diamond)
        p.setFont(fonts.font('caption'))
        p.setPen(qcolor(theme.ink(0.86, tk)))
        p.drawText(QRectF(21, 0, self.width() - 26, self.height()), Qt.AlignmentFlag.AlignVCenter, self.shown)
        p.end()
