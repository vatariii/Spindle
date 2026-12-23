"""The rail, and the Listen (immersive), mini and micro windows.

All windows draw from the one shared ArtworkSession and atmosphere: opening
them never starts another lookup, download, decoder or delivery worker.
Mini and micro never take focus: they are shown without activating, refuse
keyboard focus and have no text fields. Their keyboard route is the tray menu (the same recovery
menu, the song's link and the players) and the dashboard's shortcuts.

Every window names the service the song comes from in words (never a logo, never over the
artwork) and links back to the song's own page where Spindle knows it. A song change plays one
short, interruptible fade of the song's words; with motion reduced, or the window hidden, the
new words simply appear.
"""
from __future__ import annotations

import html
import sys
from collections import Counter

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QKeySequence, QLinearGradient, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import anim, brand, fonts, icons, theme
from .anim import MOTION
from .atmosphere import Field, qcolor
from .covers import CoverView, placeholder, rounded
from .now import TitleLabel
from .widgets import Badge, IconButton, Progress, SignalLine, Dot, button, hbox, plain_tip, text, vbox


def _player(ctx) -> str:
    return ctx.player_name() if hasattr(ctx, 'player_name') else 'Apple Music'


def provider_name(track) -> str:
    """The service a song belongs to, in words."""
    return 'Spotify' if getattr(track, 'provider', 'apple_music') == 'spotify' else 'Apple Music'


def song_identity(track):
    """What makes a song change for the track-change transition: its provider and words. A seek,
    a pause or a progress report of the same song is not a change."""
    if track is None:
        return None
    return (getattr(track, 'provider', 'apple_music'), track.title, track.artist, track.album)


def song_link(ctx, track) -> str:
    """The song's canonical page (Apple Music, or Spotify's track page built from its ID), or ''."""
    if track is None or not hasattr(ctx, 'current_song_link'):
        return ''
    return ctx.current_song_link(track) or ''


class ProviderCredit(QAbstractButton):
    """Which service the song and its cover come from, in words, and the way back to the song.

    "Apple Music" or "Spotify" with a small open-arrow when Spindle knows the song's own page;
    a click opens that page (only an Apple Music page or Spotify's canonical track page ever opens).
    The full sentence is the tooltip and the accessible name. In the compact players it never takes
    keyboard focus (the tray menu has the same link); in Listen it is a normal focusable control."""

    def __init__(self, ctx, parent=None, *, size=12, focusable=False, align=Qt.AlignmentFlag.AlignLeft,
                 long_words=False):
        super().__init__(parent)
        self.ctx = ctx
        self.size_px = size
        self.align = align
        self.long_words = long_words
        self.words = ''
        self.link = ''
        self.provider = ''
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if focusable else Qt.FocusPolicy.NoFocus)
        self.clicked.connect(self._open)
        self._keyboard_focus = False
        self.hide()

    def focusInEvent(self, event):
        # The ring is for keyboard users: shown when focus arrives by Tab or a shortcut.
        self._keyboard_focus = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                                                  Qt.FocusReason.ShortcutFocusReason)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._keyboard_focus = False
        super().focusOutEvent(event)

    def font_(self):
        return fonts.font('caption', self.size_px)

    def set_track(self, track):
        if track is None:
            self.words = self.link = self.provider = ''
            self.hide()
            return
        name = provider_name(track)
        self.provider = getattr(track, 'provider', 'apple_music')
        self.link = song_link(self.ctx, track)
        if self.provider == 'spotify':
            self.words = 'Song and cover from Spotify' if self.long_words else 'Spotify'
            sentence = 'Song and cover from Spotify'
        else:
            self.words = 'Playing in Apple Music' if self.long_words else 'Apple Music'
            sentence = 'Playing in Apple Music'
        action = f' Click to open this song in {name}.' if self.link else ''
        self.setToolTip(sentence + '.' + action)
        self.setAccessibleName(sentence + (f'. Open this song in {name}' if self.link else ''))
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.link else Qt.CursorShape.ArrowCursor)
        self.show()
        self.update()

    def natural_width(self) -> int:
        fm = QFontMetrics(self.font_())
        return fm.horizontalAdvance(self.words) + (self.size_px + 4 if self.link else 0) + 2

    def sizeHint(self):
        return QSize(self.natural_width(), max(18, QFontMetrics(self.font_()).height() + 4))

    def _open(self):
        if self.link and hasattr(self.ctx, 'open_url'):
            self.ctx.open_url(self.link)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.ctx.tokens()
        ring = self.hasFocus() and self._keyboard_focus
        hot = self.link and (self.underMouse() or ring)
        color = qcolor(theme.ink(0.96, tk)) if hot else qcolor(tk.muted)
        if tk.high_contrast and self.link:
            color, hot = qcolor(tk.link), True       # a link in the system's link colour, always underlined
        p.setFont(self.font_())
        fm = p.fontMetrics()
        words = fm.elidedText(self.words, Qt.TextElideMode.ElideRight, max(0, self.width() - 2
                                                                         - (self.size_px + 4 if self.link else 0)))
        width = fm.horizontalAdvance(words) + (self.size_px + 4 if self.link else 0)
        x = {Qt.AlignmentFlag.AlignRight: self.width() - width - 1,
             Qt.AlignmentFlag.AlignHCenter: (self.width() - width) / 2}.get(self.align, 1)
        p.setPen(color)
        p.drawText(QRectF(x, 0, width, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, words)
        if self.link:
            side = self.size_px - 2
            icons.paint(p, 'open', QRectF(x + fm.horizontalAdvance(words) + 4, (self.height() - side) / 2, side, side),
                        color, 1.3)
            if hot:     # underlined while pointed at or focused: a link, not only a colour change
                y = (self.height() + fm.ascent()) / 2 + 2
                p.setPen(QPen(color, 1))
                p.drawLine(QPointF(x, y), QPointF(x + fm.horizontalAdvance(words), y))
        if ring:
            p.setPen(QPen(qcolor(tk.focus), 2 if tk.high_contrast else 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(x - 4, 1, width + 8, self.height() - 2), 4, 4)
        p.end()


class TrackChange:
    """The one track-change transition a window plays: the song's words fade in once.

    A newer song while it runs restarts it from where it is (the words are always the newest
    song's); hiding the window or reduced motion ends it at once. The opacity effects are off at
    rest, so nothing is composited between song changes."""

    def __init__(self, window, widgets, duration=anim.TEXT):
        self.effects = []
        for w in widgets:
            fx = QGraphicsOpacityEffect(w)
            fx.setOpacity(1.0)
            fx.setEnabled(False)
            w.setGraphicsEffect(fx)
            self.effects.append(fx)
        self.identity = None
        self.transition = anim.Transition(window, duration, self._apply, visible=window.isVisible)

    def _apply(self, v):
        for fx in self.effects:
            fx.setOpacity(v)
            fx.setEnabled(v < 0.999)

    def song(self, identity) -> bool:
        """Note the song now shown; returns True (and fades its words in) when it changed."""
        previous, self.identity = self.identity, identity
        if identity == previous:
            return False
        if previous is not None and identity is not None:
            self.transition.start(min(self.transition.value, 0.3))
        else:
            self.transition.finish()
        return True

    def finish(self):
        self.transition.finish()

    @property
    def running(self) -> bool:
        return self.transition.running


def _badge(ctx, parent, short: bool = False, compact: bool = False):
    """The window's edition label (a development preview says so in every window), or None."""
    label = getattr(ctx, 'preview_label', None)
    if not label:
        return None
    shown = (getattr(ctx, 'preview_short', None) or 'Preview') if short else label
    badge = Badge(ctx.tokens, label, shown, parent, compact=compact)
    badge.show()
    return badge


def more_waiting(ctx, nxt) -> int:
    """Requests waiting besides ``nxt`` (the one that plays next)."""
    waiting = next((count for key, _state, count, _label in ctx.status_items() if key == 'waiting'), 0) \
        if hasattr(ctx, 'status_items') else 0
    if nxt is not None and nxt.key in ('line', 'placing', 'checking', 'off'):
        waiting -= 1
    return max(0, waiting)


def _next_label(ctx, v, background: bool) -> str:
    if v.key == 'next' and v.provider != 'apple_music':
        return f'Accepted by {_player(ctx)}'
    if v.key == 'next':
        return 'Next in Apple Music' if background else 'In Apple Music Up Next'
    return 'Up next in Spindle'


# ---------------------------------------------------------------------------- recovery (compact players)

RECOVERY_LIMIT = 8          # requests listed in a compact menu; the rest are in the Studio


def _menu_text(value: str) -> str:
    """Menu labels treat '&' as a keyboard accelerator: show it as written."""
    return (value or '').replace('&', '&&')


def unresolved_summary(items) -> str:
    """'2 requests need you (1 needs a look, 1 being checked)', for tooltips and spoken names."""
    looks = sum(v.key == 'look' for v in items)
    checking = sum(v.key == 'checking' for v in items)
    parts = ([f'{looks} {"needs" if looks == 1 else "need"} a look'] if looks else []) + (
        [f'{checking} being checked'] if checking else [])
    n = len(items)
    return f'{n} request{"s" if n != 1 else ""} {"needs" if n == 1 else "need"} you ({", ".join(parts)})'


def fill_recovery_menu(menu, ctx) -> list:
    """Add the requests that need the owner to ``menu``: one submenu each, with the actions Now and
    the Studio offer for that request (through the same handler), and "Open in Studio" for the full
    details. Returns the views listed. Held requests are not listed: they only wait."""
    items = list(ctx.unresolved_views()) if hasattr(ctx, 'unresolved_views') else []
    if not items:
        quiet = menu.addAction('Nothing needs you')
        quiet.setEnabled(False)
        return []
    # A plain disabled line, not addSection: the styled menu draws a section as a bare rule.
    heading = menu.addAction(unresolved_summary(items))
    heading.setEnabled(False)
    for v in items[:RECOVERY_LIMIT]:
        title = QFontMetrics(menu.font()).elidedText(v.title, Qt.TextElideMode.ElideRight, 220)
        sub = menu.addMenu(_menu_text(f'{title} · {v.short}'))
        icons.give(sub.menuAction(), 'diamond' if v.key == 'look' else 'search', role='menu')
        sub.setToolTipsVisible(True)
        who = f', {v.who}' if v.who else ''
        sub.menuAction().setToolTip(plain_tip(f'{v.title} by {v.artist}{who}. {v.label}'))
        sub.menuAction().setStatusTip(v.label)
        sub.setAccessibleName(f'{v.title}: {v.short}')
        for name, icon, label, tip, enabled in ctx.recovery_actions(v):
            act = icons.give(sub.addAction(_menu_text(label)), icon, role='menu')
            act.setToolTip(tip)
            act.setStatusTip(tip)
            act.setEnabled(enabled)
            act.setData(name)
            act.triggered.connect(lambda _=False, rid=v.id, n=name, shown=tuple(v.expect):
                                  ctx._request_action(rid, n, shown))
        sub.addSeparator()
        studio = icons.give(sub.addAction('Open in Studio'), 'studio', role='menu')
        studio.setToolTip('Show this request with its full details in the Studio')
        studio.setData('studio')
        studio.triggered.connect(lambda _=False, rid=v.id: ctx.open_request_in_studio(rid))
    if len(items) > RECOVERY_LIMIT:
        more = menu.addAction(f'{len(items) - RECOVERY_LIMIT} more in the Studio')
        more.triggered.connect(lambda: ctx.show_studio_tab('look'))
    return items[:RECOVERY_LIMIT]


def recovery_menu(ctx, parent, window=None):
    """The compact players' menu (right-click, or the attention control): what needs the owner, then
    the player's own controls. A plain QMenu: arrow keys move, Enter chooses, Esc closes."""
    menu = QMenu(parent)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    menu.setToolTipsVisible(True)
    menu.setAccessibleName('Spindle player menu')
    listed = fill_recovery_menu(menu, ctx)
    if listed:
        look = icons.give(menu.addAction('Open Needs a look in the Studio'), 'studio', role='menu')
        look.triggered.connect(lambda: ctx.show_studio_tab('look'))
    if window is not None:
        menu.addSeparator()
        add_song_link(menu, ctx)
        window.add_menu_actions(menu)
    menu.listed = listed
    return menu


def add_song_link(menu, ctx):
    """'Open this song in Apple Music' (or Spotify) when Spindle knows the song's own page."""
    track = ctx.current_track() if hasattr(ctx, 'current_track') else None
    link = song_link(ctx, track)
    if not link:
        return None
    action = icons.give(menu.addAction(f'Open this song in {provider_name(track)}'), 'open', role='menu')
    action.setData('song_link')
    action.triggered.connect(lambda _=False, url=link: ctx.open_url(url))
    return action


class AttentionButton(QAbstractButton):
    """Shown only while a request needs the owner: a diamond and a count. Opens the recovery menu.
    Like everything in the compact players it never takes keyboard focus (the game keeps it); the
    same menu is in the tray icon's menu for keyboard use."""

    def __init__(self, ctx, parent=None, height=22):
        super().__init__(parent)
        self.ctx = ctx
        self.count = 0
        self.tone = 'bad'
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(height)
        self.hide()

    def set_items(self, items):
        self.count = len(items)
        self.tone = 'bad' if any(v.key == 'look' for v in items) else 'wait'
        if not items:
            self.hide()
            return
        summary = unresolved_summary(items)
        self.setToolTip(f'{summary}. Click for actions, or right-click the player.')
        self.setAccessibleName(f'{summary}. Open the recovery menu')
        fm = QFontMetrics(fonts.font('number_small', 11))
        self.setFixedWidth(self.height() + 6 + fm.horizontalAdvance(str(min(self.count, 99))) + 2)
        self.show()
        self.update()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        from .widgets import tone_color
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.ctx.tokens()
        color = tone_color(tk, self.tone)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        fill = QColor(color)
        fill.setAlphaF(0.20 if (self.underMouse() or self.isDown()) else 0.12)
        p.setPen(QPen(color if tk.high_contrast else QColor(color.red(), color.green(), color.blue(), 110), 1))
        p.setBrush(Qt.BrushStyle.NoBrush if tk.high_contrast else fill)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        side = self.height() - 10
        icons.paint(p, 'diamond', QRectF(6, 5, side, side), color, 1.5)
        p.setFont(fonts.font('number_small', 11))
        p.setPen(qcolor(theme.ink(0.92, tk)))
        p.drawText(QRectF(6 + side + 3, 0, self.width() - side - 9, self.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(min(self.count, 99)))
        p.end()


# ---------------------------------------------------------------------------- rail

class RailButton(QAbstractButton):
    def __init__(self, icon_name, label, tokens, parent=None):
        super().__init__(parent)
        self.icon_name, self.label, self.tokens = icon_name, label, tokens
        self.setFixedSize(64, 54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.isChecked()
        hover = self.underMouse()
        alpha = 0.96 if active else (0.86 if hover else 0.72)
        tk = self.tokens()
        color = qcolor(theme.ink(alpha, tk))
        box = QRectF(6, 2, self.width() - 12, self.height() - 4)
        if tk.high_contrast and (active or hover):
            # The page shown is the system's selection; pointing at one outlines it.
            p.setPen(QPen(qcolor(tk.select_edge if active else tk.text), 1))
            p.setBrush(qcolor(tk.select) if active else Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box, 8, 8)
            color = qcolor(tk.select_text) if active else color
        icons.paint(p, self.icon_name, QRectF(22, 8, 20, 20), color, 1.5)
        p.setFont(fonts.font('rail'))
        p.setPen(color)
        p.drawText(QRectF(0, 31, self.width(), 16), Qt.AlignmentFlag.AlignCenter, self.label)
        if self.hasFocus() and tk.high_contrast:
            p.setPen(QPen(qcolor(tk.select_text if active else tk.focus), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box.adjusted(3, 3, -3, -3) if active else box.adjusted(1, 1, -1, -1), 6, 6)
        elif self.hasFocus():
            p.setPen(QPen(qcolor(self.tokens().focus), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(6, 2, self.width() - 12, self.height() - 4), 8, 8)
        p.end()


class MarkButton(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(64, 56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip('Spindle')
        self.setAccessibleName('Spindle, go to Now')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        brand.paint_mark(p, QRectF(18, 14, 28, 28), 'gradient', pixels=28, colours=brand.on_window())
        hc = theme.contrast_tokens()
        if hc is not None and self.hasFocus():
            p.setPen(QPen(qcolor(hc.focus), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(9, 5, self.width() - 18, self.height() - 10), 8, 8)
        p.end()


class Rail(QWidget):
    page = Signal(str)
    mode = Signal(str)

    PAGES = (('now', 'now', 'Now'), ('studio', 'studio', 'Studio'), ('activity', 'activity', 'Activity'),
             ('stats', 'stats', 'Stats'))
    MODES = (('listen', 'listen', 'Listen'), ('mini', 'mini', 'Mini'), ('settings', 'settings', 'Settings'))

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.setFixedWidth(64)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 4, 0, 12)
        col.setSpacing(2)
        mark = MarkButton()
        mark.clicked.connect(lambda: self.select('now'))
        col.addWidget(mark)
        col.addSpacing(10)
        self.buttons = {}
        for key, icon, label in self.PAGES:
            b = RailButton(icon, label, tokens)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.select(k))
            col.addWidget(b)
            self.buttons[key] = b
        col.addStretch(1)
        for key, icon, label in self.MODES:
            b = RailButton(icon, label, tokens)
            if key == 'settings':
                b.setCheckable(True)
                b.clicked.connect(lambda _=False, k=key: self.select(k))
                self.buttons[key] = b
            else:
                b.clicked.connect(lambda _=False, k=key: self.mode.emit(k))
            col.addWidget(b)
        self.current = 'now'
        self._indicator_y = 0.0
        self._indicator = anim.Transition(self, anim.TEXT, self._move_indicator, visible=self.isVisible)
        self.buttons['now'].setChecked(True)

    def _move_indicator(self, y):
        self._indicator_y = y
        self.update()

    def select(self, key):
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        start = self._indicator_y
        self.current = key
        target = self.buttons[key].y() + 14
        self._indicator.start(start or target, target)
        self.page.emit(key)

    def showEvent(self, event):
        super().showEvent(event)
        self._indicator_y = self.buttons[self.current].y() + 14

    def paintEvent(self, event):
        p = QPainter(self)
        tk = self.tokens()
        p.fillRect(self.rect(), qcolor(tk.base, 0.42))
        p.setPen(QPen(qcolor(theme.line(0.07, tk)), 1))
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor(tk.accent))
        p.drawRoundedRect(QRectF(0, self._indicator_y, 3, 26), 1.5, 1.5)
        p.end()


# ---------------------------------------------------------------------------- shared helpers

def round_corners(widget):
    """Windows 11 rounded corners for Spindle's own frameless windows."""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        value = ctypes.c_int(2)   # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(value), ctypes.sizeof(value))
    except (AttributeError, OSError, ValueError):
        pass


def restore_geometry(window, prefs, name, size: QSize):
    saved = prefs.geometry.get(name)
    rect = None
    if isinstance(saved, list) and len(saved) >= 4:
        rect = QRect(int(saved[0]), int(saved[1]), size.width(), size.height())
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        best = max(screens, key=lambda g: g.intersected(rect).width() * g.intersected(rect).height(), default=None)
        if best is None or best.intersected(rect).isEmpty():
            rect = None
        else:   # keep the whole window on that screen (monitors change; a 1 px sliver is not visible)
            x = min(max(rect.x(), best.left()), best.right() - rect.width() + 1)
            y = min(max(rect.y(), best.top()), best.bottom() - rect.height() + 1)
            rect.moveTo(x, y)
    if rect is None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        rect = QRect(screen.right() - size.width() - 24, screen.bottom() - size.height() - 24, size.width(), size.height())
    window.setGeometry(rect)


def remember_geometry(window, prefs, name, save):
    g = window.geometry()
    prefs.geometry[name] = [g.x(), g.y(), g.width(), g.height()]
    save()


class Wordmark(QWidget):
    """The outlined Spindle wordmark (no font needed)."""

    def __init__(self, size=15, parent=None):
        super().__init__(parent)
        self.size_px = size
        self.setFixedSize(int(size * 4.4), int(size * 1.6))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        word = brand.lockup_path()
        box = word.boundingRect()
        scale = self.size_px * 1.05 / box.height()
        p.translate(0, (self.height() - box.height() * scale) / 2)
        p.scale(scale, scale)
        p.translate(-box.left(), -box.top())
        p.fillPath(word, brand.on_window()[0])
        p.end()


# ---------------------------------------------------------------------------- Listen (immersive)

class ListenWindow(QWidget):
    """Second-monitor view: the cover, the song and who asked for it. Esc returns."""

    closed = Signal()
    geometryChanged = Signal()

    def __init__(self, ctx):
        super().__init__(None, Qt.WindowType.Window)
        self.ctx = ctx
        self._artist_full = self._album_full = ''
        self._has_next = False
        self.setWindowTitle('Spindle · Listen')
        self.setWindowIcon(brand.app_icon())
        self.setMinimumSize(900, 560)
        self.field = Field(ctx.atmosphere, self, surface='listen')
        self.field.light_at = lambda: QPointF(self.cover.geometry().center())
        self.field.rings_at = lambda: (QPointF(self.cover.geometry().center()), self.cover._cover_rect().width() * 0.62)
        self.field.cover_rect = lambda: self.cover._cover_rect().translated(QPointF(self.cover.pos()))
        self.field.text_rects = self._text_rects
        self.cover = CoverView(ctx.session, ctx.atmosphere, parent=self)
        self.title = TitleLabel('immersive', 104, 52, self, fit_height=True)
        self.artist = text('', 'artist_large')
        self.artist.setParent(self)
        self.album = text('', 'album', 'muted')
        self.album.setFont(fonts.font('album', 26))
        self.album.setParent(self)
        self.attribution = QLabel(self)
        self.attribution.setTextFormat(Qt.TextFormat.RichText)
        self.progress = Progress(ctx.tokens)
        self.progress.setParent(self)
        self.signals = SignalLine(ctx.tokens, keys=('twitch', 'delivery', 'attention'))
        self.signals.setParent(self)
        self.signals.items['attention'].clicked.connect(self._open_attention)
        self.next_box = QWidget(self)
        nrow = hbox(self.next_box, spacing=12)
        self.next_thumb = QLabel()
        self.next_thumb.setFixedSize(58, 58)
        nrow.addWidget(self.next_thumb)
        ncol = vbox(spacing=0)
        self.next_who = QLabel()
        self.next_who.setTextFormat(Qt.TextFormat.RichText)
        self.next_who.setFont(fonts.compact('small'))
        self.next_title = text('', 'song')
        self.next_title.setFont(fonts.compact('song'))
        self.next_artist = text('', 'small', 'muted')
        self.next_artist.setFont(fonts.compact('small'))
        for w in (self.next_who, self.next_title, self.next_artist):
            ncol.addWidget(w)
        nrow.addLayout(ncol)
        self.controls = QWidget(self)
        self.controls.setAccessibleName('Listen controls')
        crow = hbox(self.controls, spacing=10)
        self.back = button('Dashboard  Esc', icon='back', tip='Back to the dashboard (Esc)')
        self.full = button('Full screen  F11', icon='fullscreen', tip='Full screen (F11)')
        self.top = button('Keep on top', icon='pin', tip='Keep this window above other windows')
        self.top.setCheckable(True)
        for b in (self.back, self.full, self.top):
            crow.addWidget(b)
        self.back.clicked.connect(self.close)
        self.full.clicked.connect(self.toggle_full)
        self.top.toggled.connect(self.keep_on_top)
        # The service, in words, under the progress line; Tab reaches it (after the controls) and
        # Space opens the song's page.
        self.credit = ProviderCredit(ctx, self, size=15, focusable=True, long_words=True)
        self.fade = QGraphicsOpacityEffect(self.controls)
        self.fade.setOpacity(1.0)
        self.controls.setGraphicsEffect(self.fade)
        self._fading = anim.Transition(self, anim.CONTROLS, self.fade.setOpacity, visible=self.isVisible)
        self.change = TrackChange(self, (self.title, self.artist, self.album, self.attribution))
        self.idle = QTimer(self, singleShot=True, interval=anim.IDLE_CONTROLS)
        self.idle.timeout.connect(self._hide_controls)
        self.setMouseTracking(True)
        for w in self.findChildren(QWidget):
            w.setMouseTracking(True)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.close)
        QShortcut(QKeySequence(Qt.Key.Key_F11), self, activated=self.toggle_full)
        self._controls_visible = True
        self.badge = _badge(ctx, self)
        ctx.atmosphere.settled.connect(self.refresh)
        if ctx.thumbs is not None:
            ctx.thumbs.ready.connect(self._draw_next_cover)

    def _open_attention(self):
        """Needs a look: back to the dashboard, at the Studio's Needs a look list."""
        self.close()
        self.ctx.show_studio_tab('look')

    def _text_rects(self):
        parts = [w.geometry() for w in (self.title, self.artist, self.album, self.attribution, self.progress,
                                        self.credit) if w.isVisible() and w.width() > 0]
        if not parts:
            return []
        union = parts[0]
        for r in parts[1:]:
            union = union.united(r)
        return [QRectF(union)]

    def toggle_full(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keep_on_top(self, on):
        geometry = self.geometry()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.setGeometry(geometry)
        self.show()

    def _show_controls(self):
        if not self._controls_visible:
            self._controls_visible = True
            self._fading.start(self.fade.opacity(), 1.0)
            self.controls.setEnabled(True)
            self.unsetCursor()
        if self.isVisible():
            self.idle.start()

    def _hide_controls(self):
        if not self.isVisible():
            return
        if any(b.underMouse() or b.hasFocus() for b in (self.back, self.full, self.top)):
            self.idle.start()
            return
        self._controls_visible = False
        self._fading.start(self.fade.opacity(), 0.0)
        if self.isFullScreen():
            self.setCursor(Qt.CursorShape.BlankCursor)

    def mouseMoveEvent(self, event):
        self._show_controls()
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        self._show_controls()
        super().keyPressEvent(event)

    def event(self, e):
        if e.type() in (QEvent.Type.HoverMove, QEvent.Type.MouseMove):
            self._show_controls()
        return super().event(e)

    def showEvent(self, event):
        super().showEvent(event)
        from .system import dark_title_bar
        dark_title_bar(self, self.ctx.atmosphere.tokens.base)
        self._show_controls()
        self.refresh()

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        # Nothing keeps running for a closed Listen window: the idle timer, the controls' fade and a
        # song change end now (the controls are back for the next time it opens).
        self.idle.stop()
        self.change.finish()
        self._controls_visible = True
        self._fading.start(1.0, 1.0)        # ends at once, fully shown
        self.unsetCursor()
        self.field.release_images()   # a full-screen background is not kept while Listen is closed
        self.geometryChanged.emit()   # however it went, it covers nothing now

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.ActivationChange):
            self.geometryChanged.emit()     # minimised, or behind the dashboard: it may no longer cover it

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometryChanged.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.geometryChanged.emit()
        self.relayout()

    def relayout(self):
        """Side by side (the default editorial spread) or centered, at any size and scale."""
        w, h = self.width(), self.height()
        self.field.setGeometry(0, 0, w, h)
        centered = self.ctx.prefs.listen_layout == 'centered'
        left = Qt.AlignmentFlag.AlignLeft
        middle = Qt.AlignmentFlag.AlignHCenter
        for label in (self.artist, self.album, self.attribution):
            label.setAlignment((middle if centered else left) | Qt.AlignmentFlag.AlignVCenter)
        if centered:
            # The cover shrinks so the whole column (cover, a title of up to two lines, artist,
            # album, attribution, progress) fits the window; the column is then centered using
            # the height the title really needs.
            title_h = int(min(h * 0.16, 140))
            rows = 194                       # artist, album, attribution, progress and the credit below
            margin = int(h * 0.08)
            side = int(max(140, min(h * 0.48, w * 0.42, (h - 2 * margin - 8 - title_h - rows) / 1.12)))
            cx = w // 2
            bw = int(min(w * 0.8, max(side * 1.6, 520)))
            bx = cx - bw // 2
            self.title.setAlignment(Qt.AlignmentFlag.AlignTop | middle)
            self.title.max_px = max(40, min(84, int(h * 0.075)))
            self.title.setGeometry(bx, 0, bw, title_h)
            self.title.fit()
            used = min(title_h, self._title_height() + 4)
            total = int(side * 1.12) + 8 + used + rows
            top = max(margin, (h - total) // 2)
            self.cover.setGeometry(cx - int(side * 0.56), top, int(side * 1.12), int(side * 1.12))
            y = top + int(side * 1.12) + 8
            self.title.setGeometry(bx, y, bw, used)
            y += used
            self.artist.setGeometry(bx, y, bw, 40)
            self.album.setGeometry(bx, y + 40, bw, 32)
            self.attribution.setGeometry(bx, y + 80, bw, 30)
            pw = min(bw, 640)
            self.progress.setGeometry(cx - pw // 2, y + 124, pw, 34)
            self.credit.align = middle
            self.credit.setGeometry(cx - pw // 2, y + 162, pw, 28)
        else:
            side = int(min(h * 0.63, w * 0.37))
            margin_x = int(w * 0.12)
            cy = h // 2
            self.cover.setGeometry(margin_x - int(side * 0.06), cy - side // 2 - int(side * 0.06),
                                   int(side * 1.12), int(side * 1.12))
            bx = margin_x + side + int(w * 0.05)
            bw = max(300, w - bx - int(w * 0.07))
            self.title.setGeometry(bx, cy - int(side * 0.36), bw, int(side * 0.36))
            self.title.max_px = 104
            self.title.fit()
            self.title.setAlignment(Qt.AlignmentFlag.AlignBottom | left)
            y = cy + 6
            self.artist.setGeometry(bx, y, bw, 44)
            self.album.setGeometry(bx, y + 44, bw, 36)
            self.attribution.setGeometry(bx, y + 100, bw, 34)
            self.progress.setGeometry(bx, y + 160, min(bw, 640), 34)
            self.credit.align = left
            self.credit.setGeometry(bx - 4, y + 198, min(bw, 640), 28)
        self.controls.adjustSize()
        self.controls.move(40, 24)
        self.signals.setGeometry(w - 560, 26, 520, 24)
        if self.badge is not None:
            self.badge.move(40, h - self.badge.height() - 28)
            self.badge.raise_()
        self._fit_lines()
        self._place_next()
        self.field.geometry_changed()
        self.field.lower()

    def _title_height(self):
        fm = QFontMetrics(self.title.font())
        return fm.boundingRect(QRect(0, 0, max(1, self.title.width()), 4000), int(Qt.TextFlag.TextWordWrap),
                               self.title.text()).height()

    def _fit_lines(self):
        """Artist and album are single lines: shortened with an ellipsis (full text as a tooltip)."""
        _elide(self.artist, self._artist_full, self.artist.width())
        _elide(self.album, self._album_full, self.album.width())

    def _place_next(self):
        """Up next sits in the bottom corner; in a window too small to keep it clear of the
        progress line and attribution it is left out rather than drawn over them."""
        self.next_box.adjustSize()
        self.next_box.move(self.width() - self.next_box.width() - 44, self.height() - self.next_box.height() - 36)
        zone = self.next_box.geometry().adjusted(-16, -12, 16, 12)
        clear = not any(zone.intersects(w.geometry()) for w in (self.progress, self.attribution, self.credit))
        self.next_box.setVisible(self._has_next and clear)

    def _draw_next_cover(self):
        """What plays next is a picture of its own: drawn with its words, and again when covers land."""
        nxt = self.ctx.next_view()
        if self._has_next and nxt is not None:
            self.next_thumb.setPixmap(self.ctx.thumb_pixmap(nxt, 58))

    def refresh(self):
        ctx = self.ctx
        track = ctx.current_track()
        tk = ctx.tokens()
        retitled = ('Nothing playing' if track is None else track.title) != getattr(self.title, '_full', None)
        self.change.song(song_identity(track))
        self.credit.set_track(track)
        self.attribution.setToolTip('')     # an earlier song's requester
        if track is None:
            self.title.setText('Nothing playing')
            self._artist_full, self._album_full = f'Play something in {_player(ctx)}.', ''
            self.attribution.setText('')
        else:
            self.title.setText(track.title)
            self._artist_full, self._album_full = track.artist or '', track.album or ''
            if getattr(track, 'provider', 'apple_music') == 'spotify':    # credit Spotify's details and cover
                self._album_full = (f'{self._album_full} · from Spotify' if self._album_full
                                    else 'Song and cover from Spotify')
            att = ctx.current_attribution()
            serif = fonts.font('attribution', 22)
            handle = fonts.font('handle', 21)
            muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
            accent = 'rgb({},{},{})'.format(*tk.accent[:3])
            s = f"font-family:'{serif.family()}'; font-style:italic; font-size:{serif.pixelSize()}px; color:{muted};"
            hs = f"font-family:'{handle.family()}'; font-weight:600; font-size:{handle.pixelSize()}px; color:{accent};"
            if att.kind == 'viewer':
                who, room = att.who, self.attribution.width()
                if room > 1:        # a long handle is shortened to the line, never clipped
                    lead = QFontMetrics(serif).horizontalAdvance('requested by ')
                    who = QFontMetrics(handle).elidedText(who, Qt.TextElideMode.ElideRight, max(40, room - lead - 6))
                self.attribution.setToolTip(plain_tip(att.who) if who != att.who else '')
                self.attribution.setText(f'<span style="{s}">requested by </span>'
                                         f'<span style="{hs}">{html.escape(who)}</span>')
            elif att.kind == 'you':
                self.attribution.setText(f'<span style="{s}">added by </span><span style="{hs}">you</span>')
            else:
                self.attribution.setText('')
        self._fit_lines()
        nxt = ctx.next_view()
        self._has_next = nxt is not None
        if nxt is None:
            self.next_thumb.clear()         # hidden, but not kept: its cover may be gone from Spindle
            self.next_box.setAccessibleName('')
            for label in (self.next_who, self.next_title, self.next_artist):
                label.clear()
        else:
            accent = 'rgb({},{},{})'.format(*tk.accent[:3])
            muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
            who = f' for <span style="color:{accent}; font-weight:600">{html.escape(nxt.who)}</span>' if nxt.who else ''
            label = (f'Accepted by {_player(ctx)}' if nxt.key == 'next' and nxt.provider != 'apple_music'
                     else 'Next in Apple Music' if nxt.key == 'next' else 'Up next')
            more = more_waiting(ctx, nxt)
            extra = f'<span style="color:{muted}"> · {more} more waiting</span>' if more else ''
            self.next_who.setText(f'<span style="color:{muted}">{label}</span>{who}{extra}')
            self.next_title.setText(nxt.title)
            self.next_artist.setText(nxt.artist)
            self._draw_next_cover()
            self.next_box.setAccessibleName(f'{label}: {nxt.title} by {nxt.artist}'
                                            + (f', for {nxt.who}' if nxt.who else '')
                                            + (f'. {more} more waiting' if more else ''))
        if retitled and self.ctx.prefs.listen_layout == 'centered' and self.isVisible():
            self.relayout()         # the centered column follows the new title's height
        self._place_next()


# ---------------------------------------------------------------------------- mini and micro

class Compact(QWidget):
    """Base for the mini and micro players: frameless, never focused, draggable."""

    expand = Signal()
    smaller = Signal()

    def __init__(self, ctx, name: str, size: QSize):
        flags = (Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.ctx = ctx
        self.name = name
        self.setWindowTitle('Spindle')
        self.setWindowIcon(brand.app_icon())
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(size)
        self.field = Field(ctx.atmosphere, self, surface='compact')
        self.field.setGeometry(0, 0, size.width(), size.height())
        self._drag = None
        self.menu = None            # the last menu opened (right-click or the attention control)
        self.on_top = getattr(ctx.prefs, f'{name}_on_top', True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.on_top)

    def finish(self):
        for w in self.findChildren(QWidget):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.field.lower()

    def set_on_top(self, on):
        self.on_top = on
        setattr(self.ctx.prefs, f'{self.name}_on_top', on)
        self.ctx.save_prefs()
        geometry = self.geometry()
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.setGeometry(geometry)
        if visible:
            self.show()
            round_corners(self)       # changing flags recreates the native window

    def open(self):
        restore_geometry(self, self.ctx.prefs, self.name, self.size())
        self.show()
        round_corners(self)
        self.refresh()

    def hideEvent(self, event):
        self.change.finish()            # nothing animates for a hidden player
        self.field.release_images()     # nor is its background kept; showing it builds it before the first frame
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            remember_geometry(self, self.ctx.prefs, self.name, self.ctx.save_prefs)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.expand.emit()

    def lights(self):
        return self.ctx.light_states()

    # Recovery: the same requests and actions as Now and the Studio, without a dashboard here.
    def contextMenuEvent(self, event):
        self.show_menu(event.globalPos())

    def show_menu(self, pos=None):
        """Open the player's menu at ``pos`` (global), or under the attention control."""
        menu = recovery_menu(self.ctx, self, window=self)
        if hasattr(self.ctx, 'style_dialog'):
            self.ctx.style_dialog(menu)
        if pos is None:
            anchor = self.attention if self.attention.isVisible() else self
            pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 2))
        self.menu = menu
        menu.popup(pos)
        return menu

    def add_menu_actions(self, menu):
        top = icons.give(menu.addAction('Keep on top'), 'pin', role='menu')
        top.setData('on_top')
        top.setCheckable(True)
        top.setChecked(self.on_top)
        top.toggled.connect(self.pin.setChecked)
        icons.give(menu.addAction('Open the dashboard', self.expand.emit), 'expand', role='menu')

    def _place_attention(self, items):
        self.attention.set_items(items)


class StatusStrip(QWidget):
    """Twitch, delivery, requests waiting and attention, as shapes with tooltips, not colour alone.

    With ``counts`` off (the compact players) no number is drawn: the attention control is the one
    count on screen, and how many requests wait is in each icon's tooltip and the spoken name."""

    ICONS = {'twitch': 'twitch', 'delivery': 'delivery', 'waiting': 'studio', 'attention': 'diamond'}

    def __init__(self, ctx, parent=None, size=16, skip=(), counts=True):
        super().__init__(parent)
        self.ctx = ctx
        self.size_px = size
        self.skip = tuple(skip)     # items another control shows (the compact players' attention control)
        self.counts = counts
        self.items = []
        self.setMouseTracking(True)

    def _count_width(self, count):
        return 12 if (count and self.counts) else 0

    def refresh(self):
        self.items = [item for item in self.ctx.status_items() if item[0] not in self.skip]
        names = '; '.join(label for _key, _state, _count, label in self.items)
        self.setAccessibleName('Status: ' + names)
        width = sum(self.size_px + self._count_width(count) + 8 for _k, _s, count, _l in self.items)
        self.setFixedSize(max(1, width), self.size_px + 6)
        self.update()

    def _regions(self):
        x = 0
        for key, state, count, label in self.items:
            w = self.size_px + self._count_width(count)
            yield QRectF(x, 3, w, self.size_px), key, state, count, label
            x += w + 8

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            from PySide6.QtWidgets import QToolTip
            for rect, _key, _state, _count, label in self._regions():
                if rect.contains(QPointF(e.pos())):
                    QToolTip.showText(e.globalPos(), label, self)
                    return True
            QToolTip.hideText()
            return True
        return super().event(e)

    def paintEvent(self, event):
        from .widgets import state_shape, tone_color
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.ctx.tokens()
        for rect, key, state, count, _label in self._regions():
            color = tone_color(tk, {'ok': 'ok', 'wait': 'wait', 'bad': 'bad'}.get(state, 'muted'))
            icon_rect = QRectF(rect.left(), rect.top(), self.size_px, self.size_px)
            icons.paint(p, self.ICONS[key], icon_rect, color, 1.5)
            if state == 'bad' and key == 'twitch':
                p.setPen(QPen(color, 1.6))
                p.drawLine(icon_rect.bottomLeft() + QPointF(1, -1), icon_rect.topRight() + QPointF(-1, 1))
            if tk.high_contrast and state in ('wait', 'bad'):
                # The states share a colour here: waiting and needs-you add their own small shape.
                corner = icon_rect.bottomRight() + QPointF(-2.5, -2.5)
                p.setPen(QPen(qcolor(tk.base), 2))
                p.setBrush(qcolor(tk.base))
                p.drawEllipse(corner, 4.5, 4.5)
                state_shape(p, corner, 2.6, state, color)
            if count and self.counts:
                p.setFont(fonts.font('number_small', 11))
                p.setPen(color)
                p.drawText(QRectF(icon_rect.right() + 1, rect.top(), 12, rect.height()),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(min(count, 99)))
        p.end()


class BrandLine(QWidget):
    """The approved Spindle lockup: Lead-in mark and outlined wordmark."""

    def __init__(self, size=15, parent=None):
        super().__init__(parent)
        self.size_px = size
        self.setFixedSize(int(size * 6.0), int(size * 1.6))
        self.setAccessibleName('Spindle')

    def paintEvent(self, event):
        p = QPainter(self)
        height = self.height() * 0.92
        brand.paint_lockup(p, QRectF(0, (self.height() - height) / 2, brand.lockup_width(height), height),
                           word=brand.on_window()[0], colours=brand.on_window())
        p.end()


def _byline(ctx, track, width, font):
    """Artist and requester; the service is named by the player's own credit, not repeated here."""
    try:
        return ctx.byline_html(track, width, font, credit=False)
    except TypeError:           # a context without the credit choice
        return ctx.byline_html(track, width, font)


def _elide(label, value, width):
    label.setText(label.fontMetrics().elidedText(value or '', Qt.TextElideMode.ElideRight, int(width)))
    label.setToolTip(plain_tip(value) if label.text() != value else '')


class MiniWindow(Compact):
    """Artwork first: the cover, the song and who asked for it, what plays next, and status."""

    WIDTH, HEIGHT = 320, 480

    def __init__(self, ctx):
        super().__init__(ctx, 'mini', QSize(self.WIDTH, self.HEIGHT))
        tokens = ctx.tokens
        self.brand = BrandLine(14, self)
        self.brand.move(14, 9)
        self.pin = IconButton('pin', 'Keep on top', 28, self, checkable=True)
        self.pin.setChecked(self.on_top)
        self.pin.toggled.connect(self.set_on_top)
        self.micro = IconButton('micro', 'Switch to the micro player', 28, self)
        self.micro.clicked.connect(self.smaller.emit)
        self.big = IconButton('expand', 'Open the dashboard', 28, self)
        self.big.clicked.connect(self.expand.emit)
        self.x = IconButton('close', 'Close the mini player and open the dashboard', 28, self)
        self.x.clicked.connect(self.expand.emit)
        for i, b in enumerate((self.pin, self.micro, self.big, self.x)):
            b.move(self.WIDTH - 12 - 28 * (4 - i) - 4 * (3 - i), 7)
        self.cover = CoverView(ctx.session, ctx.atmosphere, motion=ctx.prefs.compact_animation, radius=0.04,
                               parent=self)
        self.cover.setGeometry(16, 38, 288, 288)
        self.title = text('', 'mini_title')
        self.title.setFont(fonts.font('mini_title', 25))
        self.title.setParent(self)
        self.title.setGeometry(22, 330, 276, 34)
        self.sub = QLabel(self)
        self.sub.setTextFormat(Qt.TextFormat.RichText)
        self.sub.setFont(fonts.font('body', 14))
        self.sub.setGeometry(22, 364, 276, 20)
        self.album = text('', 'album_small', 'muted')
        self.album.setFont(fonts.compact('album_small'))
        self.album.setParent(self)
        self.album.setGeometry(22, 384, 276, 18)
        self.progress = Progress(tokens)
        self.progress.setParent(self)
        self.progress.setGeometry(22, 404, 276, 30)
        # The service, centred between the two times under the progress line.
        self.credit = ProviderCredit(ctx, self, size=12, align=Qt.AlignmentFlag.AlignHCenter)
        self.credit.setGeometry(22 + 62, 404 + 9, 276 - 124, 18)
        self.next_line = NextLine(ctx, self)
        self.next_line.setGeometry(14, 436, 292, 38)
        self.status = StatusStrip(ctx, self, skip=('attention',), counts=False)
        self.attention = AttentionButton(ctx, self)
        self.attention.clicked.connect(lambda: self.show_menu())
        self.badge = _badge(ctx, self, short=True)
        if self.badge is not None:
            self.badge.move(104, 11)
        self.change = TrackChange(self, (self.title, self.sub, self.album))
        self.finish()
        self.field.cover_rect = lambda: self.cover._cover_rect().translated(QPointF(self.cover.pos()))
        ctx.atmosphere.settled.connect(self.refresh)

    def refresh(self):
        ctx = self.ctx
        track = ctx.current_track()
        self.change.song(song_identity(track))
        if track is None:
            self.title.setText('Nothing playing')
            self.title.setToolTip('')
            self.title.setAccessibleName('Nothing playing')
            self.sub.setText('')
            self.album.setText('')
        else:
            _elide(self.title, track.title, 276)
            self.title.setAccessibleName(f'{track.title} by {track.artist}' if track.artist else track.title)
            self.sub.setText(_byline(ctx, track, 276, self.sub.font()))
            _elide(self.album, track.album, 276)       # shown only when the player reports one
        self.progress.setVisible(track is not None)
        self.credit.set_track(track)
        self.status.refresh()
        self._place_attention(ctx.unresolved_views() if hasattr(ctx, 'unresolved_views') else [])
        reserved = self.status.width() + (self.attention.width() + 6 if self.attention.isVisible() else 0)
        self.next_line.refresh(reserved)
        self.status.move(self.WIDTH - 16 - self.status.width(), 436 + (38 - self.status.height()) // 2)
        self.attention.move(self.status.x() - 6 - self.attention.width(), 436 + (38 - self.attention.height()) // 2)

    def add_menu_actions(self, menu):
        super().add_menu_actions(menu)
        icons.give(menu.addAction('Micro player', self.smaller.emit), 'micro', role='menu')


def nothing_next(ctx) -> str:
    """What to say when no request is about to play: none is waiting, or why the waiting ones are not next."""
    counts = Counter(v.key for v in ctx.request_views()) if hasattr(ctx, 'request_views') else {}
    if counts.get('off'):
        return f"{counts['off']} waiting, sending paused"
    if counts.get('held'):
        return f"{counts['held']} held for the other service"
    if counts.get('look'):
        return f"{counts['look']} {'needs' if counts['look'] == 1 else 'need'} a look"
    return 'No requests waiting'


class NextLine(QWidget):
    """What plays next, on the same surface as the rest of the player (a hairline, not a panel)."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.view = None
        self.reserved = 0
        if ctx.thumbs is not None:
            ctx.thumbs.ready.connect(self.update)       # a cover that lands late is drawn here too

    def refresh(self, reserved=0):
        self.view = self.ctx.next_view()
        self.reserved = reserved
        self.setAccessibleName(f'Next: {self.view.title}' if self.view else nothing_next(self.ctx))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.ctx.tokens()
        p.setPen(QPen(qcolor(theme.line(0.09, tk)), 1))
        p.drawLine(QPointF(8, 0.5), QPointF(self.width() - 8, 0.5))
        v = self.view
        right = self.width() - self.reserved - 14
        if v is None:
            p.setFont(fonts.compact('small'))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(8, 2, right - 8, self.height() - 2), Qt.AlignmentFlag.AlignVCenter,
                       nothing_next(self.ctx))
            p.end()
            return
        thumb = QRectF(8, 7, 28, 28)
        image = self.ctx.thumbs.image(v.art_key) if self.ctx.thumbs else None
        if image is not None:
            p.save()
            p.setClipPath(rounded(thumb, 4))
            p.drawImage(thumb, image)
            p.restore()
        else:
            placeholder(p, thumb, tk, v.title, 4)
        x = thumb.right() + 9
        label = _next_label(self.ctx, v, self.ctx.background_line())
        p.setFont(fonts.compact('caption'))
        p.setPen(qcolor(tk.muted))
        # F-UI-1: ends with an ellipsis beside the attention pill instead of being cut mid-word.
        p.drawText(QRectF(x, 5, right - x, 15), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(right - x)))
        p.setFont(fonts.compact('song_small'))
        p.setPen(qcolor(theme.ink(1.0, tk)))
        p.drawText(QRectF(x, 19, right - x, 18), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(v.title, Qt.TextElideMode.ElideRight, int(right - x)))
        p.end()


class MicroWindow(Compact):
    """An edge-of-screen bar: cover, song, requester, next, time and status."""

    WIDTH, HEIGHT = 380, 120
    TEXT_X, TITLE_RIGHT, LINE_RIGHT, EDGE = 122, 328, 336, 372

    def __init__(self, ctx):
        super().__init__(ctx, 'micro', QSize(self.WIDTH, self.HEIGHT))
        tokens = ctx.tokens
        self.cover = CoverView(ctx.session, ctx.atmosphere, motion=ctx.prefs.compact_animation, radius=0.08,
                               shadow=False, parent=self)
        self.cover.setGeometry(12, 12, 96, 96)
        self.title = text('', 'micro_title')
        self.title.setParent(self)
        self.title.setGeometry(122, 10, 206, 26)
        self.sub = QLabel(self)
        self.sub.setTextFormat(Qt.TextFormat.RichText)
        self.sub.setFont(fonts.font('body', 13))
        self.sub.setGeometry(122, 36, 214, 20)
        self.next = QLabel(self)
        self.next.setTextFormat(Qt.TextFormat.RichText)
        self.next.setFont(fonts.font('small', 12))
        self.next.setGeometry(122, 57, 214, 18)
        self.progress = Progress(tokens, compact=True)
        self.progress.setParent(self)
        self.progress.setGeometry(122, 84, 160, 10)
        self.times = text('', 'number_small', 'muted')
        self.times.setFont(fonts.compact('number_small'))
        self.times.setParent(self)
        self.times.setGeometry(288, 78, 84, 20)
        self.status = StatusStrip(ctx, self, size=14, skip=('attention',), counts=False)
        self.attention = AttentionButton(ctx, self, height=20)
        # The service, at the right end of the status row (12 px words, never over the cover).
        self.credit = ProviderCredit(ctx, self, size=12, align=Qt.AlignmentFlag.AlignRight)
        self.attention.clicked.connect(lambda: self.show_menu())
        self.pin = IconButton('pin', 'Keep on top', 26, self, checkable=True)
        self.pin.setChecked(self.on_top)
        self.pin.toggled.connect(self.set_on_top)
        self.pin.move(346, 8)
        self.big = IconButton('expand', 'Open the dashboard', 26, self)
        self.big.clicked.connect(self.expand.emit)
        self.big.move(346, 36)
        self._clock = QTimer(self, interval=1000)
        self._clock.timeout.connect(self._tick_times)
        # A development build's badge: at the end of the title row (the status row keeps the credit).
        self.badge = _badge(ctx, self, short=True, compact=True)
        self.title_width = self.TITLE_RIGHT - self.TEXT_X
        if self.badge is not None:
            self.badge.move(self.TITLE_RIGHT - self.badge.width(), 10 + (26 - self.badge.height()) // 2)
            self.title_width = self.badge.x() - 6 - self.TEXT_X
            self.title.setGeometry(self.TEXT_X, 10, self.title_width, 26)
        self.change = TrackChange(self, (self.title, self.sub, self.next))
        self.finish()
        self.field.cover_rect = lambda: QRectF(self.cover.geometry())
        ctx.atmosphere.settled.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_clock()

    def hideEvent(self, event):
        self._clock.stop()
        super().hideEvent(event)

    def _sync_clock(self):
        """The times move once a second, only while the song plays and the player is shown."""
        if self.isVisible() and self.progress.playing and self.progress.duration_ms:
            if not self._clock.isActive():
                self._clock.start()
        else:
            self._clock.stop()

    def _tick_times(self):
        from .widgets import fmt_time
        pr = self.progress
        if pr.duration_ms and self.ctx.current_track() is not None:
            self.times.setText(f'{fmt_time(pr.current())} / {fmt_time(pr.duration_ms)}')
            self.times.setAccessibleName(f'{fmt_time(pr.current())} of {fmt_time(pr.duration_ms)}')
        else:
            self.times.setText('')
        self._sync_clock()

    def refresh(self):
        ctx = self.ctx
        track = ctx.current_track()
        tk = ctx.tokens()
        self.change.song(song_identity(track))
        if track is None:
            self.title.setText('Nothing playing')
            self.title.setToolTip('')
            self.title.setAccessibleName('Nothing playing')
            self.sub.setText('')
        else:
            _elide(self.title, track.title, self.title_width)
            # The full title, always: the micro player is where it is most often shortened.
            full = f'{track.title} by {track.artist}' if track.artist else track.title
            self.title.setToolTip(plain_tip(full))
            self.title.setAccessibleName(full)
            self.sub.setText(_byline(ctx, track, 214, self.sub.font()))
        nxt = ctx.next_view()
        muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], max(tk.muted[3], 0.78))
        if nxt is not None:
            fm = self.next.fontMetrics()
            title = html.escape(fm.elidedText(nxt.title, Qt.TextElideMode.ElideRight, 168))
            self.next.setText(f'<span style="color:{muted}">Next: </span><b>{title}</b>')
        else:
            self.next.setText(f'<span style="color:{muted}">{nothing_next(ctx)}</span>')
        self.progress.setVisible(track is not None)
        self.status.refresh()
        self.status.move(self.TEXT_X, 98)
        self._place_attention(ctx.unresolved_views() if hasattr(ctx, 'unresolved_views') else [])
        self.attention.move(self.TEXT_X + self.status.width() + 2, 98)
        self.credit.set_track(track)
        left = (self.attention.geometry().right() if self.attention.isVisible() else self.status.geometry().right()) + 8
        self.credit.setGeometry(left, 98, max(0, self.EDGE - left), 20)
        self._tick_times()

    def add_menu_actions(self, menu):
        super().add_menu_actions(menu)
        if hasattr(self.ctx, 'open_mini'):
            icons.give(menu.addAction('Mini player', self.ctx.open_mini), 'mini', role='menu')
