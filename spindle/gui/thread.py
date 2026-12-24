"""The thread: Up next hangs on a line spooling from the cover.

Each node carries the request's real state: next in Apple Music (sage), being
placed (a soft pulse), sent and confirming (a ring), in Spindle's line
(hollow), needs a look (coral diamond). Hover, the keyboard or the context
menu reach the same actions the old buttons did, through the same handlers.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QMenu, QStyle, QStyledItemDelegate

from . import anim, fonts, icons, theme
from .anim import MOTION
from .atmosphere import qcolor
from .covers import placeholder, rounded
from .data import ACTION_ORDER, action_text, duration_text, runs
from .theme import TEXT
from .widgets import plain_tip

VIEW_ROLE = Qt.ItemDataRole.UserRole + 1
# Apple Music wording, for callers that have no request at hand. Per-request wording (another
# provider's name, what removing does) comes from data.action_text.
ACTION_LABELS = {
    'open': ('open', 'Open in the player'),
    'wake': ('retry', 'Wake delivery (never sends it twice)'),
    'check': ('search', 'Check Playing Next (read only, never sends it again)'),
    'played': ('check', 'Mark played'),
    'retry': ('retry', 'Retry anyway'),
    'resolve': ('resolve', 'Mark resolved (stop tracking)'),
    'remove': ('close', 'Remove from Spindle'),
}


def request_menu(parent, v, emit):
    """The context menu of one request: its own actions, worded for its provider."""
    menu = QMenu(parent)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    for name in ACTION_ORDER:
        if name in v.actions:
            icon, label, tip = action_text(v, name)
            act = icons.give(menu.addAction(label), icon, role='menu')
            act.setToolTip(tip)
            act.setStatusTip(tip)
            # The state shown is bound now, so an action compares against what the menu showed,
            # not against a redraw that happened while it was open.
            act.triggered.connect(lambda _=False, n=name, shown=tuple(v.expect): emit(v.id, n, shown))
    menu.setToolTipsVisible(True)
    return menu
STATUS_TONE = {'next': 'ok', 'look': 'bad', 'checking': 'wait', 'placing': 'wait', 'off': 'faint',
               'line': 'muted', 'played': 'muted', 'removed': 'faint', 'held': 'faint'}


def status_tone(v) -> str:
    """The colour role of a request's status. A request another service only accepted (Spotify) is
    not shown in the confirmed green: accepted is not proof it is in the queue."""
    if v.key == 'next' and getattr(v, 'provider', 'apple_music') != 'apple_music':
        return 'muted'
    return STATUS_TONE.get(v.key, 'muted')


def now_status(v) -> tuple[str, str]:
    """(kind, words) for a request's line on Now's thread: what is actually known, in a few words.
    The full sentence stays the row's tooltip and accessible text.

    Kinds are kept apart, as everywhere in Spindle: 'confirmed' (Spindle read it back in Apple
    Music), 'accepted' (another service acknowledged the add: not proof of where it landed), 'seen'
    (a matching song was seen playing: not proof it was this copy), 'couldnt' (nothing was added),
    'uncertain' (it may have reached the player: check before anything else), and the waiting kinds."""
    from .data import player_of
    provider = getattr(v, 'provider', 'apple_music') or 'apple_music'
    player = player_of(v)
    if v.key == 'next' and provider != 'apple_music':
        if v.short == 'Matching track seen':
            return 'seen', f'Matching track seen in {player}, not proof'
        return 'accepted', f'Accepted by {player}, not confirmed'
    if v.key == 'next':
        return 'confirmed', v.label
    if v.key == 'look':
        where = 'Playing Next' if provider == 'apple_music' else f"{player}'s queue"
        if getattr(v, 'status', '') == 'pending':
            if 'different' in v.label:
                return 'couldnt', f'Taken with another {player} sign-in. Nothing was sent'
            return 'couldnt', "Couldn't be added. Nothing was sent"
        return 'uncertain', f'Uncertain: check {where} before anything else'
    if v.key == 'checking':
        return 'checking', f'Sent to {player}. Checking, never sent twice'
    if v.key == 'off':
        return 'off', 'Waiting: sending is paused'
    return v.key, v.label


def status_lines(words: str, font, width: float, lines: int = 2) -> list[str]:
    """``words`` wrapped to ``width``, at most ``lines`` lines; the last ends with an ellipsis when
    it goes on, so nothing is ever cut through."""
    from PySide6.QtGui import QFontMetrics, QTextLayout, QTextOption
    layout = QTextLayout(words, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    spans = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(20.0, width))
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    parts = [words[a:a + n].rstrip() for a, n in spans] or ['']
    if len(parts) > lines:
        start = spans[lines - 1][0]
        tail = QFontMetrics(font).elidedText(words[start:].strip(), Qt.TextElideMode.ElideRight, int(width))
        parts = parts[:lines - 1] + [tail]
    return parts


def spoken(v) -> str:
    who = f', requested by {v.who}' if v.who.startswith('@') else (', added by you' if v.who == 'you' else '')
    detail = f'. {v.detail}' if v.detail else ''
    return f'{v.title} by {v.artist}{who}. {v.label}{detail}'


class RequestModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.views = []

    def set_views(self, views):
        old = [v.id for v in self.views]
        new = [v.id for v in views]
        if old == new:
            was, self.views = self.views, list(views)
            for first, last in runs([n for n, (a, b) in enumerate(zip(was, self.views)) if a != b]):
                self.dataChanged.emit(self.index(first), self.index(last))
            return
        self.beginResetModel()
        self.views = list(views)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.views)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.views):
            return None
        v = self.views[index.row()]
        if role == VIEW_ROLE:
            return v
        if role == Qt.ItemDataRole.DisplayRole:
            return v.title
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return spoken(v)
        if role == Qt.ItemDataRole.ToolTipRole:
            return plain_tip(spoken(v))
        return None


class ThreadDelegate(QStyledItemDelegate):
    def __init__(self, view, tokens, thumbs, compact=False, past=False):
        super().__init__(view)
        self.view = view
        self.tokens = tokens
        self.thumbs = thumbs
        self.compact = compact
        self.past = past
        self._wrapped = {}          # request id -> (status words, {width: their lines}): rows in the list only
        self._fixed = None          # (title and artist height, status line height), measured once

    DURATION_FROM = 340     # a narrower Up next gives the length's room to the title (the Inspector keeps it)

    # -------------------------------------------------------------- geometry

    def _thumb_side(self):
        return 34 if self.past else (40 if self.compact else 46)

    def _text_left(self):
        return (0 if self.past else 34) + self._thumb_side() + 14        # where paint() starts the words

    def past_row_height(self) -> int:
        """An Earlier tonight row: the thumbnail, or the title and one line, whichever is taller."""
        from PySide6.QtGui import QFontMetrics
        text_h = 10 + QFontMetrics(fonts.font('song_small')).height() + 1 + QFontMetrics(fonts.font('small')).height()
        return max(12 + self._thumb_side() + 8, text_h + 10)

    def status_of(self, v, width) -> list[str]:
        """The status of one request wrapped to ``width``, measured again only when its words or the
        width change: a list lays out every row at every change of the queue."""
        words = now_status(v)[1]
        kept = self._wrapped.get(v.id)
        if kept is None or kept[0] != words or len(kept[1]) > 4:      # paint and the row height: two widths
            kept = self._wrapped[v.id] = (words, {})
        lines = kept[1].get(width)
        if lines is None:
            lines = kept[1][width] = status_lines(words, fonts.font('small'), width)
        return lines

    def forget_all_but(self, ids):
        for gone in self._wrapped.keys() - ids:
            del self._wrapped[gone]             # its words may name a song: not kept after it left

    def row_height(self, v, width: int) -> int:
        """Title, artist line and status line, as paint() lays them out, or the thumbnail if taller."""
        if self._fixed is None:
            from PySide6.QtGui import QFontMetrics
            fm = QFontMetrics(fonts.font('small'))
            self._fixed = (10 + QFontMetrics(fonts.font('song')).height() + 1 + fm.height() + 2, fm.lineSpacing())
        text_h = self._fixed[0] + len(self.status_of(v, width - self._text_left() - 14)) * self._fixed[1]
        thumb_h = 12 + self._thumb_side() + 12
        return max(thumb_h, text_h + 10) + (0 if self.compact else 4)

    def row_width(self) -> int:
        return max(200, self.view.viewport().width())

    def sizeHint(self, option, index):
        width = self.row_width()
        if self.past:
            return QSize(width, self.past_row_height())
        return QSize(width, self.row_height(self.view.model_.views[index.row()], width))

    def action_rects(self, rect: QRectF, v):
        names = [a for a in ACTION_ORDER if a in v.actions]
        size = 28
        rects = []
        x = rect.right() - 8 - size * len(names) - 4 * (len(names) - 1)
        y = rect.top() + 12
        for name in names:
            rects.append((name, QRectF(x, y, size, size)))
            x += size + 4
        return rects

    # -------------------------------------------------------------- painting

    def paint(self, p: QPainter, option, index):
        v = index.data(VIEW_ROLE)
        tk = self.tokens()
        rect = QRectF(option.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus) and self.view.hasFocus()
        on_card = tk            # what is drawn on the row's card, which a contrast theme fills
        if tk.high_contrast and selected and not self.past:
            on_card = theme.on_selection(tk)
        appear = self.view.effect_progress(v.id, 'appear')
        if appear < 1.0:
            p.setOpacity(appear)
            p.translate(0, (1 - appear) * 10)
        row_left = 0 if self.past else 28
        card = rect.adjusted(row_left - 6 if not self.past else 0, 3, -2, -3)
        if tk.high_contrast:
            card = card.adjusted(24 if not self.past else 0, 0, 0, 0)      # beside the thread, not under it
        if (hovered or selected) and not self.past:
            if tk.high_contrast:
                p.setPen(QPen(qcolor(tk.select_edge if selected else tk.text), 1))
                p.setBrush(qcolor(tk.select) if selected else Qt.BrushStyle.NoBrush)
            else:
                p.setPen(QPen(qcolor(TEXT, 0.10), 1))
                p.setBrush(qcolor(TEXT, 0.05 if hovered else 0.04))
            p.drawPath(rounded(card, 10))
        if focused:
            p.setPen(QPen(qcolor(on_card.focus), 2 if tk.high_contrast else 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            inset = 3 if tk.high_contrast else 1
            p.drawPath(rounded(card.adjusted(inset, inset, -inset, -inset), 10))
        if not self.past:
            self._paint_thread(p, rect, index, v, tk)
        tk = on_card
        side = self._thumb_side()
        thumb = QRectF(rect.left() + row_left + (6 if not self.past else 0), rect.top() + 12, side, side)
        image = self.thumbs.image(v.art_key) if self.thumbs else None
        if image is not None:
            p.save()
            p.setClipPath(rounded(thumb, 6))
            p.drawImage(thumb, image)
            p.restore()
            p.setPen(QPen(qcolor(theme.line(0.08, tk)), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(rounded(thumb, 6))
        else:
            placeholder(p, thumb, tk, v.title, radius=6)
        left = thumb.right() + 14
        show_actions = (hovered or selected) and not self.past and self.view.actions_enabled
        right = rect.right() - 12
        actions = self.action_rects(rect, v) if show_actions else []
        if actions:
            right = actions[0][1].left() - 8
        elif not self.past and v.duration_ms and rect.width() >= self.DURATION_FROM:
            p.setFont(fonts.font('number_small'))
            p.setPen(qcolor(tk.faint))
            p.drawText(QRectF(rect.right() - 60, rect.top() + 12, 48, 18),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, duration_text(v.duration_ms))
            right = rect.right() - 62
        width = right - left
        y = rect.top() + 10
        p.setFont(fonts.font('song_small' if self.past else 'song'))
        p.setPen(qcolor(theme.ink(1.0, tk)))
        fm = p.fontMetrics()
        p.drawText(QRectF(left, y, width, fm.height()), Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(v.title, Qt.TextElideMode.ElideRight, int(width)))
        y += fm.height() + 1
        p.setFont(fonts.font('small'))
        fm = p.fontMetrics()
        if self.past:
            line = (f'{v.label} at {v.settled}' if v.settled else v.label)     # not the time it was asked for
            line += f' for {v.who}' if v.who.startswith('@') else (' from you' if v.who == 'you' else '')
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(left, y, width, fm.height()), Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(line, Qt.TextElideMode.ElideRight, int(width)))
        else:
            artist = v.artist + (' for ' if v.who else '')
            p.setPen(qcolor(tk.muted))
            artist_w = min(fm.horizontalAdvance(artist), width)
            p.drawText(QRectF(left, y, artist_w, fm.height()), Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(artist, Qt.TextElideMode.ElideRight, int(width)))
            if v.who and artist_w < width:
                p.setFont(fonts.font('handle', fonts.font('small').pixelSize()))
                fm2 = p.fontMetrics()
                p.setPen(qcolor(tk.accent))
                p.drawText(QRectF(left + artist_w, y, width - artist_w, fm.height()), Qt.AlignmentFlag.AlignLeft,
                           fm2.elidedText(v.who, Qt.TextElideMode.ElideRight, int(width - artist_w)))
            y += fm.height() + 2
            p.setFont(fonts.font('small'))
            from .widgets import tone_color
            p.setPen(tone_color(tk, status_tone(v)))
            status_w = rect.right() - 14 - left
            for n, part in enumerate(self.status_of(v, status_w)):
                p.drawText(QRectF(left, y + n * fm.lineSpacing(), status_w, fm.lineSpacing()),
                           int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), part)
        p.setOpacity(1.0)
        for name, r in actions:
            p.setPen(QPen(qcolor(theme.line(0.16, tk)), 1))
            p.setBrush(qcolor(tk.base, 1.0 if tk.high_contrast else 0.6))
            p.drawPath(rounded(r, 7))
            icons.paint(p, action_text(v, name)[0], r.adjusted(7, 7, -7, -7), qcolor(theme.ink(0.86, tk)), 1.5)
        p.restore()

    def _paint_thread(self, p, rect, index, v, tk):
        x = rect.left() + 11
        node_y = rect.top() + 12 + self._thumb_side() / 2
        last = index.row() == self.view.model().rowCount() - 1
        first = index.row() == 0
        pen = QPen(qcolor(theme.line(0.16, tk)), 1.2)
        p.setPen(pen)
        top = rect.top() if not first else node_y
        bottom = rect.bottom() + 1 if not last else node_y
        if bottom > top:
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
        center = QPointF(x, node_y)
        key = v.key
        pulse = self.view.pulse_phase if key == 'placing' else 0.0
        ripple = self.view.effect_progress(v.id, 'confirm')
        attention = self.view.effect_progress(v.id, 'attention')
        kind = now_status(v)[0]
        if kind in ('accepted', 'seen'):
            # Another service accepted it (or a matching song was seen): a ring of its own in the
            # neutral tone, never the filled confirmed light.
            p.setPen(QPen(qcolor(theme.ink(0.7, tk)), 1.3))
            p.setBrush(qcolor(tk.base))
            p.drawEllipse(center, 6.5, 6.5)
            p.setPen(QPen(qcolor(theme.ink(0.7, tk)), 1.1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, 3.2, 3.2)
        elif kind == 'uncertain':
            p.setPen(QPen(qcolor(tk.bad), 1.4))
            p.setBrush(qcolor(tk.base))
            p.save()
            p.translate(center)
            p.rotate(45)
            p.drawRect(QRectF(-4.8, -4.8, 9.6, 9.6))
            p.restore()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(tk.bad))
            p.drawEllipse(center, 1.8, 1.8)
        elif key == 'next':
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(tk.ok))
            p.drawEllipse(center, 6.5, 6.5)
            if ripple < 1.0:
                p.setPen(QPen(qcolor(tk.ok, 0.6 * (1 - ripple)), 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                r = 6.5 + ripple * 12
                p.drawEllipse(center, r, r)
        elif key == 'look':
            size = 6.5 * (1 + 0.18 * math.sin(attention * math.pi * 4)) if attention < 1.0 else 6.5
            p.setPen(QPen(qcolor(tk.bad), 1.4))
            p.setBrush(qcolor(tk.bad, 1.0 if tk.high_contrast else 0.22))
            path_rect = QRectF(center.x() - size, center.y() - size, size * 2, size * 2)
            p.save()
            p.translate(center)
            p.rotate(45)
            p.translate(-center)
            p.drawRect(path_rect.adjusted(1.8, 1.8, -1.8, -1.8))
            p.restore()
        elif key in ('placing', 'checking'):
            p.setPen(QPen(qcolor(tk.wait), 1.6))
            p.setBrush(qcolor(tk.base))
            p.drawEllipse(center, 6, 6)
            if key == 'placing' and pulse:
                k = 0.5 - 0.5 * math.cos(pulse * 2 * math.pi)
                p.setPen(QPen(qcolor(tk.wait, 0.45 * (1 - k)), 1.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, 6 + 7 * k, 6 + 7 * k)
            if key == 'checking':
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qcolor(tk.wait))
                p.drawEllipse(center, 2.2, 2.2)
        else:
            p.setPen(QPen(qcolor(theme.ink(0.55 if key == 'line' else 0.3, tk)), 1.4))
            p.setBrush(qcolor(tk.base))
            p.drawEllipse(center, 5.5, 5.5)

    # -------------------------------------------------------------- clicks

    def editorEvent(self, event, model, option, index):
        from PySide6.QtCore import QEvent
        if self.past or event.type() != QEvent.Type.MouseButtonRelease:
            return False
        v = index.data(VIEW_ROLE)
        for name, r in self.action_rects(QRectF(option.rect), v):
            if r.contains(event.position()):
                self.view.action.emit(v.id, name, tuple(v.expect))   # the row as drawn
                return True
        return False

    def helpEvent(self, event, view, option, index):
        v = index.data(VIEW_ROLE)
        if v is not None and not self.past:
            for name, r in self.action_rects(QRectF(option.rect), v):
                if r.contains(QPointF(event.pos())):
                    from PySide6.QtWidgets import QToolTip
                    _icon, label, tip = action_text(v, name)
                    QToolTip.showText(event.globalPos(), tip if tip != label else label, view)
                    return True
        return super().helpEvent(event, view, option, index)


class ThreadView(QListView):
    """A list of requests drawn as the thread (or as past requests)."""

    action = Signal(int, str, object)    # request id, action, state shown
    selected = Signal(object)

    def __init__(self, tokens, thumbs=None, compact=False, past=False, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.past = past
        self.actions_enabled = not past
        self.model_ = RequestModel(self)
        self.setModel(self.model_)
        self.delegate = ThreadDelegate(self, tokens, thumbs, compact, past)
        self.setItemDelegate(self.delegate)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if not past else Qt.FocusPolicy.NoFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.setAccessibleName('Past requests' if past else 'Up next')
        self.setProperty('past', past)      # never focused, so a contrast theme leaves it no room for a ring
        self.effects = {}             # (request id, kind) -> start time
        self.pulse_phase = 0.0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)
        self._known = None
        self._keys = {}
        self._layout_due = False      # rows changed while nobody could see them: see lay_out()
        if thumbs is not None:
            thumbs.ready.connect(self.viewport().update)
        self.selectionModel().currentChanged.connect(
            lambda cur, _prev: self.selected.emit(cur.data(VIEW_ROLE) if cur.isValid() else None))

    def set_views(self, views, seen: bool = True):
        """Show these requests. With ``seen`` off (the list is on no screen) the model, the selection
        and what is remembered of each row are current at once; laying the rows out waits for
        lay_out(), and nothing is animated: on return the rows are simply there."""
        views = list(views)
        was = self.model_.views
        if self._known is not None and views == was and not (seen and self._layout_due):
            self._sync_timer()
            return
        ids = [v.id for v in views]
        now = time.monotonic()
        present = set(ids)
        for key in [k for k in self.effects if k[0] not in present]:
            del self.effects[key]                 # effects of requests that left the list
        if self._known is not None and not MOTION.reduced and seen:
            for v in views:
                if v.id not in self._known:
                    self.effects[(v.id, 'appear')] = now
                elif self._keys.get(v.id) != v.key:
                    if v.key == 'next':
                        self.effects[(v.id, 'confirm')] = now
                    elif v.key == 'look':
                        self.effects[(v.id, 'attention')] = now
        self._known = present
        self._keys = {v.id: v.key for v in views}
        due = self._layout_due or ids != [v.id for v in was] or self._height_changed(was, views)
        self.delegate.forget_all_but(present)
        current = self.currentIndex().data(VIEW_ROLE) if self.currentIndex().isValid() else None
        self.model_.set_views(views)
        if current is not None and current.id in ids:
            self.setCurrentIndex(self.model_.index(ids.index(current.id)))
        self._layout_due = due
        if seen:
            self.lay_out()
        self._sync_timer()

    def _height_changed(self, was, views) -> bool:
        """The same requests in the same order: is any row taller or shorter than it was?"""
        if self.past:
            return False
        width = self.delegate.row_width()
        return any(a != b and self.delegate.row_height(a, width) != self.delegate.row_height(b, width)
                   for a, b in zip(was, views))

    def lay_out(self):
        """Place the rows, if they changed in a way that moves them."""
        if self._layout_due:
            self._layout_due = False
            self.doItemsLayout()

    def effect_progress(self, request_id, kind) -> float:
        start = self.effects.get((request_id, kind))
        if start is None:
            return 1.0
        length = {'appear': anim.BASE, 'confirm': anim.BASE, 'attention': anim.PULSE * 2}[kind] / 1000
        t = (time.monotonic() - start) / length
        if t >= 1.0:
            self.effects.pop((request_id, kind), None)
            return 1.0
        return max(0.0, t)

    def _placing(self):
        return any(v.key == 'placing' for v in self.model_.views)

    def _expire_effects(self):
        """Effects end on time, whether or not their row was ever painted. Its row is drawn once more
        whoever ends it: a redraw of the queue that came before the next frame would otherwise leave
        the row as its last frame showed it, part of the way in."""
        now = time.monotonic()
        lengths = {'appear': anim.BASE, 'confirm': anim.BASE, 'attention': anim.PULSE * 2}
        ended = [key for key, start in self.effects.items() if now - start >= lengths[key[1]] / 1000]
        for key in ended:
            del self.effects[key]
        self._redraw_rows({key[0] for key in ended})

    def _redraw_rows(self, ids):
        if not ids or self._layout_due or not self.isVisible():
            return                    # the whole list is drawn when it is laid out or shown
        viewport = self.viewport()
        for row, v in enumerate(self.model_.views):
            if v.id in ids:
                rect = self.visualRect(self.model_.index(row))
                if rect.intersects(viewport.rect()):
                    viewport.update(rect.adjusted(0, 0, 0, 12))     # an appearing row starts 10 px lower

    def _sync_timer(self):
        self._expire_effects()
        active = bool(self.effects) or (self._placing() and not MOTION.reduced)
        if active and self.isVisible() and not self.window().isMinimized():
            self._timer.start()
        else:
            self._timer.stop()
            if self.pulse_phase:
                self.pulse_phase = 0.0          # and no half-grown ring stays where a row was pulsing
                self._redraw_rows({v.id for v in self.model_.views if v.key == 'placing'})

    def _tick(self):
        self._expire_effects()
        if self._placing():
            self.pulse_phase = (self.pulse_phase + 16 / anim.PULSE) % 1.0
        # Only the rows that move: a new request appearing below the fold used to redraw every row on
        # screen sixty times a second.
        self._redraw_rows({key[0] for key in self.effects} | {v.id for v in self.model_.views if v.key == 'placing'})
        if not self.effects and not self._placing():
            self._sync_timer()
        elif self.window().isMinimized():
            self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.doItemsLayout()

    def keyPressEvent(self, event):
        index = self.currentIndex()
        v = index.data(VIEW_ROLE) if index.isValid() else None
        if v is not None and not self.past:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 'open' in v.actions:
                self.action.emit(v.id, 'open', ())
                return
            if event.key() == Qt.Key.Key_Menu or (event.key() == Qt.Key.Key_F10
                                                   and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                rect = self.visualRect(index)
                self._menu(v, self.viewport().mapToGlobal(rect.center()))
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        index = self.indexAt(event.pos())
        v = index.data(VIEW_ROLE) if index.isValid() else None
        if v is not None and not self.past:
            self.setCurrentIndex(index)
            self._menu(v, event.globalPos())

    def _menu(self, v, where):
        request_menu(self, v, self.action.emit).exec(where)

    def content_height(self) -> int:
        total = 0
        for row in range(self.model_.rowCount()):
            total += self.sizeHintForRow(row)
        return total
