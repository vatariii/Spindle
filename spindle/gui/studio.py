"""Studio: managing requests, with an inspector that shows each request's real journey."""
from __future__ import annotations

import html

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QLabel, QLineEdit, QListView, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QWidget)

from . import data as requests_data, fonts, icons
from .atmosphere import qcolor
from .covers import CoverView, placeholder, rounded
from .data import action_text, duration_text, player_of
from .points_attention import PointsAttention, RequestPointsLine
from .theme import TEXT
from .thread import ACTION_LABELS, VIEW_ROLE, RequestModel, request_menu, spoken, status_tone
from .widgets import (Panel, Progress, Segmented, SignalLine, button, clear_scroll, flow_row, hbox, rule, text,
                      tone_color, vbox)

COLUMNS = (('#', 34), ('Song', -1), ('Requested by', 150), ('Length', 64), ('Status', 230))
STATUS_ICON = {'next': 'check', 'look': 'retry', 'checking': 'retry', 'placing': 'delivery'}


# Narrowest each column may get before the window is too small for the table at all.
MIN_WIDTH = {'#': 34, 'Song': 140, 'Requested by': 96, 'Length': 0, 'Status': 150}
ROOMY_SONG = 200        # below this, Length gives way first
SNUG_SONG = 180         # below this, Requested by and Status shrink (never under MIN_WIDTH)


def _columns(width):
    """Column (name, x, width) for a table ``width`` wide. Status always stays on screen: Length is
    dropped first, then Requested by and Status shrink toward their minimum widths. A dropped
    column has width 0 and is neither drawn nor given a heading."""
    avail = max(0, width - 24)
    widths = {name: w for name, w in COLUMNS}
    fixed = sum(w for w in widths.values() if w > 0)
    if avail - fixed < ROOMY_SONG:
        fixed -= widths['Length']
        widths['Length'] = 0
    song = avail - fixed
    if song < SNUG_SONG:
        flexible = ('Requested by', 'Status')
        room = max(0, avail - SNUG_SONG - widths['#'])            # what the two can share
        floor = sum(MIN_WIDTH[n] for n in flexible)
        preferred = sum(widths[n] for n in flexible)
        if room <= floor:
            for n in flexible:
                widths[n] = MIN_WIDTH[n]
        else:
            for n in flexible:
                widths[n] = max(MIN_WIDTH[n], int(widths[n] * room / preferred))
        song = max(MIN_WIDTH['Song'], avail - widths['#'] - sum(widths[n] for n in flexible))
    x = 12
    out = []
    for name, w in COLUMNS:
        w = song if w < 0 else widths[name]
        out.append((name, x, w))
        x += w
    return out


class TableHeader(QWidget):
    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.setFixedHeight(30)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setFont(fonts.font('caption', 13))
        p.setPen(qcolor(self.tokens().muted))
        for name, x, w in _columns(self.width()):
            if w <= 0:
                continue
            p.drawText(QRectF(x, 0, w, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        p.setPen(QPen(qcolor(TEXT, 0.08), 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class RowDelegate(QStyledItemDelegate):
    def __init__(self, view, tokens, thumbs):
        super().__init__(view)
        self.view, self.tokens, self.thumbs = view, tokens, thumbs

    def sizeHint(self, option, index):
        return QSize(max(400, self.view.viewport().width()), 66)

    def paint(self, p, option, index):
        v = index.data(VIEW_ROLE)
        tk = self.tokens()
        r = QRectF(option.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            p.fillRect(r, qcolor(TEXT, 0.06))
            p.fillRect(QRectF(r.left(), r.top(), 2, r.height()), qcolor(tk.accent))
        elif hovered:
            p.fillRect(r, qcolor(TEXT, 0.035))
        if option.state & QStyle.StateFlag.State_HasFocus and self.view.hasFocus():
            p.setPen(QPen(qcolor(tk.focus), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r.adjusted(1, 1, -1, -1))
        p.setPen(QPen(qcolor(TEXT, 0.06), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        cols = {name: (x, w) for name, x, w in _columns(int(r.width()))}
        mid = r.top() + r.height() / 2
        p.setFont(fonts.font('number_small'))
        p.setPen(qcolor(tk.muted))
        x, w = cols['#']
        if v.position:
            p.drawText(QRectF(x, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter, str(v.position))
        x, w = cols['Song']
        thumb = QRectF(x, mid - 20, 40, 40)
        image = self.thumbs.image(v.art_key) if self.thumbs else None
        if image is not None:
            p.save()
            p.setClipPath(rounded(thumb, 5))
            p.drawImage(thumb, image)
            p.restore()
        else:
            placeholder(p, thumb, tk, v.title, 5)
        tx = x + 54
        p.setFont(fonts.font('song'))
        p.setPen(qcolor(TEXT))
        fm = p.fontMetrics()
        title_h = fm.height()
        top = mid - (title_h + 2 + QFontMetrics(fonts.font('small')).height()) / 2
        p.drawText(QRectF(tx, top, w - 62, title_h), Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(v.title, Qt.TextElideMode.ElideRight, int(w - 62)))
        p.setFont(fonts.font('small'))
        p.setPen(qcolor(tk.muted))
        fm = p.fontMetrics()
        p.drawText(QRectF(tx, top + title_h + 2, w - 62, fm.height()), Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(v.artist, Qt.TextElideMode.ElideRight, int(w - 62)))
        x, w = cols['Requested by']
        p.setFont(fonts.font('handle'))
        p.setPen(qcolor(tk.accent))
        p.drawText(QRectF(x, r.top(), w - 8, r.height()), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(v.who or '—', Qt.TextElideMode.ElideRight, int(w - 8)))
        x, w = cols['Length']
        if w > 0:
            p.setFont(fonts.font('number_small', 14))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(x, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter, duration_text(v.duration_ms))
        x, w = cols['Status']
        tone = tone_color(tk, status_tone(v))
        label = v.label
        if v.key == 'line' and 'goes in when ' in label:
            label = 'Waits for ' + label.split('goes in when ', 1)[1].replace(' starts playing', ' to start')
        icon = STATUS_ICON.get(v.key)
        if v.key == 'next' and getattr(v, 'provider', 'apple_music') != 'apple_music':
            icon = 'delivery'           # sent and accepted, never the confirmed check
        offset = 0
        if icon:
            icons.paint(p, icon, QRectF(x, mid - 7, 14, 14), tone, 1.5)
            offset = 20
        p.setFont(fonts.font('small'))
        p.setPen(tone)
        p.drawText(QRectF(x + offset, r.top(), w - offset - 8, r.height()), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(w - offset - 8)))
        p.restore()


def two_lines(fm: QFontMetrics, value: str, width: int) -> str:
    """``value`` wrapped at word boundaries into at most two lines of ``width`` pixels, the second
    elided with an ellipsis if the text is longer."""
    width = max(20, int(width))
    words = value.split()
    first, i = '', 0
    while i < len(words) and fm.horizontalAdvance((first + ' ' + words[i]).strip()) <= width:
        first = (first + ' ' + words[i]).strip()
        i += 1
    if i == 0:
        return fm.elidedText(value, Qt.TextElideMode.ElideRight, width)
    rest = ' '.join(words[i:])
    return first if not rest else first + '\n' + fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)


class TwoLineLabel(QLabel):
    """Plain text in at most two lines; the full text is the tooltip and the accessible name."""

    def __init__(self, role='small'):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setFont(fonts.font(role))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ''

    def set_full(self, value: str):
        if value == self._full:
            return
        self._full = value
        self.setToolTip(value)
        self.setAccessibleName(value)
        self._fit()

    def full(self) -> str:
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        fitted = two_lines(self.fontMetrics(), self._full, self.width())
        if fitted != self.text():
            self.setText(fitted)


class StepRow(QWidget):
    """One delivery step: a tone dot, the message in at most two lines, and the time."""

    def __init__(self):
        super().__init__()
        line = hbox(self, spacing=10)
        self.dot = QLabel('●')
        self.dot.setFont(fonts.font('caption'))
        line.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        self.message = TwoLineLabel('small')
        line.addWidget(self.message, 1)
        self.when = text('', 'number_small', 'faint')
        line.addWidget(self.when, 0, Qt.AlignmentFlag.AlignTop)
        self._tone = None

    def set_step(self, when, message, kind):
        tone = 'bad' if kind == 'attention' else 'ok' if kind == 'confirmed' else 'muted'
        if tone != self._tone:
            self._tone = tone
            self.dot.setProperty('tone', tone)
            self.dot.style().unpolish(self.dot)
            self.dot.style().polish(self.dot)
        self.message.set_full(message)
        self.when.setText(when)


class RequestTable(QListView):
    selected = Signal(object)
    action = Signal(int, str, object)    # request id, action, state shown

    def __init__(self, tokens, thumbs, parent=None):
        super().__init__(parent)
        self.model_ = RequestModel(self)
        self.setModel(self.model_)
        self.setItemDelegate(RowDelegate(self, tokens, thumbs))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName('Requests')
        if thumbs is not None:
            thumbs.ready.connect(self.viewport().update)
        self.selectionModel().currentChanged.connect(
            lambda cur, _p: self.selected.emit(cur.data(VIEW_ROLE) if cur.isValid() else None))

    def set_views(self, views):
        current = self.currentIndex().data(VIEW_ROLE) if self.currentIndex().isValid() else None
        self.model_.set_views(views)
        ids = [v.id for v in views]
        if current is not None and current.id in ids:
            row = ids.index(current.id)
        elif views:
            row = 0
        else:
            self.selected.emit(None)
            return
        self.setCurrentIndex(self.model_.index(row))
        # The same row can have a new state (placing -> next): always refresh the inspector.
        self.selected.emit(views[row])

    def contextMenuEvent(self, event):
        index = self.indexAt(event.pos())
        v = index.data(VIEW_ROLE) if index.isValid() else None
        if v is None:
            return
        request_menu(self, v, self.action.emit).exec(event.globalPos())

    def keyPressEvent(self, event):
        # The menu key (or Shift+F10) opens the same menu for the selected request.
        index = self.currentIndex()
        v = index.data(VIEW_ROLE) if index.isValid() else None
        if v is not None and (event.key() == Qt.Key.Key_Menu or (
                event.key() == Qt.Key.Key_F10 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            rect = self.visualRect(index)
            request_menu(self, v, self.action.emit).exec(self.viewport().mapToGlobal(rect.center()))
            return
        super().keyPressEvent(event)


class ChatModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []

    def set_entries(self, entries):
        self.beginResetModel()
        self.entries = list(entries)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        e = self.entries[index.row()]
        if role == VIEW_ROLE:
            return e
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"{e['when']} @{e['who']}: {e['message']}" + (f". Spindle replied: {e['reply']}" if e.get('reply') else '')
        return None


class ChatDelegate(QStyledItemDelegate):
    def __init__(self, view, tokens):
        super().__init__(view)
        self.view, self.tokens = view, tokens

    def sizeHint(self, option, index):
        e = index.data(VIEW_ROLE)
        line = QFontMetrics(fonts.font('body')).height()
        reply = QFontMetrics(fonts.font('small')).height()
        return QSize(300, 8 + line + (2 + reply if e.get('reply') else 0) + 10)

    def paint(self, p, option, index):
        e = index.data(VIEW_ROLE)
        tk = self.tokens()
        r = QRectF(option.rect)
        p.save()
        line = QFontMetrics(fonts.font('body')).height()
        p.setFont(fonts.font('number_small'))
        p.setPen(qcolor(tk.muted))
        p.drawText(QRectF(r.left(), r.top() + 8, 50, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   e['when'])
        x = r.left() + 56
        p.setFont(fonts.font('handle'))
        p.setPen(qcolor(tk.accent))
        handle = '@' + e['who']
        hw = p.fontMetrics().horizontalAdvance(handle + ' ')
        p.drawText(QRectF(x, r.top() + 8, hw, line), Qt.AlignmentFlag.AlignLeft, handle)
        p.setFont(fonts.font('body'))
        p.setPen(qcolor(TEXT, 0.94))
        p.drawText(QRectF(x + hw, r.top() + 8, r.width() - hw - 60, line), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(e['message'], Qt.TextElideMode.ElideRight, int(r.width() - hw - 60)))
        if e.get('reply'):
            p.setFont(fonts.font('small'))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(x, r.top() + 8 + line + 2, r.width() - 60, p.fontMetrics().height()), Qt.AlignmentFlag.AlignLeft,
                       p.fontMetrics().elidedText(e['reply'], Qt.TextElideMode.ElideRight, int(r.width() - 60)))
        p.setPen(QPen(qcolor(TEXT, 0.06), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        p.restore()


class ChatView(QListView):
    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.model_ = ChatModel(self)
        self.setModel(self.model_)
        self.setItemDelegate(ChatDelegate(self, tokens))
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setAccessibleName('Live chat')


class Journey(QWidget):
    """Request journey: only steps that really happened are marked done."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.steps = []          # (state: done|current|bad|todo, title, detail, when)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

    def _title_lines(self, title, state):
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(fonts.font('body_strong' if state in ('current', 'bad') else 'body'))
        return 2 if fm.horizontalAdvance(title) > max(120, self.width() - 100) else 1

    @staticmethod
    def _metrics():
        """(title line spacing, detail height), from the current type sizes."""
        return QFontMetrics(fonts.font('body')).lineSpacing(), QFontMetrics(fonts.font('small')).height()

    def _step_height(self, state, title, detail):
        line, detail_h = self._metrics()
        return line * self._title_lines(title, state) + 2 + (detail_h if detail else 0) + 8

    def set_steps(self, steps):
        self.steps = steps
        self.setMinimumHeight(int(sum(self._step_height(s, t, d) for s, t, d, _ in steps)))
        self.setAccessibleName('Request journey: ' + '; '.join(
            f"{t}{' (done)' if s == 'done' else ' (now)' if s in ('current', 'bad') else ''}" for s, t, _, _ in steps))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_steps(self.steps)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        y = 0
        line, detail_h = self._metrics()
        for state, title, detail, when in self.steps:
            cy = y + line / 2 + 1
            color = {'done': qcolor(tk.ok), 'current': qcolor(TEXT, 0.85), 'bad': qcolor(tk.bad)}.get(state, qcolor(TEXT, 0.35))
            if state == 'done':
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawEllipse(QRectF(2, cy - 6, 12, 12))
            elif state == 'bad':
                p.setPen(QPen(color, 1.4))
                p.setBrush(qcolor(tk.bad, 0.2))
                p.save()
                p.translate(8, cy)
                p.rotate(45)
                p.drawRect(QRectF(-4.5, -4.5, 9, 9))
                p.restore()
            else:
                p.setPen(QPen(color, 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QRectF(2.5, cy - 5.5, 11, 11))
            p.setFont(fonts.font('body_strong' if state in ('current', 'bad') else 'body'))
            p.setPen(qcolor(TEXT) if state != 'todo' else qcolor(tk.faint))
            lines = self._title_lines(title, state)
            p.drawText(QRectF(26, y + 1, self.width() - 100, line * lines + 2),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), title)
            if when:
                p.setFont(fonts.font('number_small'))
                p.setPen(qcolor(tk.muted))
                p.drawText(QRectF(self.width() - 70, y + 1, 70, line), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, when)
            y += line * lines + 2
            if detail:
                p.setFont(fonts.font('small'))
                p.setPen(qcolor(tk.muted) if state != 'bad' else qcolor(tk.bad))
                p.drawText(QRectF(26, y, self.width() - 30, detail_h), Qt.AlignmentFlag.AlignLeft,
                           p.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, self.width() - 30))
                y += detail_h
            y += 8
        p.end()


def journey_steps(v, background: bool):
    if v is None:
        return []
    if v.provider != 'apple_music':
        return _append_journey(v)
    received = ('done', 'Received in Twitch chat' if v.who.startswith('@') else 'Requested in Spindle', '', v.created)
    matched = ('done', "Matched in Apple's catalog", 'Exact title and artist', '')
    placed_title = 'Placed with Play Next and confirmed in Playing Next' if background else 'Added to Up Next and confirmed'
    if v.phase == 'owner_resolved':
        return [received, matched, ('done', 'Marked resolved by you', 'Spindle stopped tracking it. Nothing was '
                                    'cancelled in Apple Music.', '')]
    if v.key == 'removed':
        return [received, matched, ('done', 'Removed from Spindle', v.detail, '')]
    if v.phase == 'owner_played':
        return [received, matched, ('done', 'Marked played by you', 'Your decision; Spindle did not see it play.', '')]
    if v.key == 'played':
        return [received, matched, ('done', placed_title if v.phase == 'verified' else 'In Apple Music', '', ''),
                ('done', 'Played', '', '')]
    look_detail = (v.detail or 'It may be in Playing Next. Check, then mark it played or resolved.'
                   if v.phase == 'quarantined' else
                   v.detail or 'Nothing was added. Check Playing Next, then mark it played or remove it.')
    waiting = {
        'line': ('current', f"Waiting in Spindle's line, position {v.position}", v.label, 'now'),
        'off': ('current', 'Waiting: automatic requests are off', 'Turn them on in Settings, Delivery.', 'now'),
        'placing': ('current', 'Being placed with Play Next' if background else 'Being added to Apple Music', '', 'now'),
        'checking': ('current', 'Sent to Apple Music, confirming', 'Spindle reads Playing Next and never sends it twice.', 'now'),
        'look': ('bad', 'Needs a look', look_detail, 'now'),
        'held': ('current', 'Held while another provider is active', v.label, 'now'),
    }
    if v.key == 'next':
        return [received, matched, ('done', placed_title, '', ''), ('todo', 'Played', '', '')]
    return [received, matched, waiting.get(v.key, waiting['line']), ('todo', placed_title, '', ''), ('todo', 'Played', '', '')]


def _append_journey(v):
    """An append-only provider: an add can be accepted, never confirmed, and playing is never proven."""
    player = player_of(v)
    received = ('done', 'Received in Twitch chat' if v.who.startswith('@') else 'Requested in Spindle', '', v.created)
    matched = ('done', f'Matched in {player}', 'Exact song from its catalog', '')
    accepted = ('done', f'Accepted by {player}', 'Not proof it is in the queue or plays next', '')
    if v.phase == 'owner_resolved':
        return [received, matched, ('done', 'Marked resolved by you', f'Spindle stopped tracking it. Nothing was '
                                    f'cancelled in {player}.', '')]
    if v.phase == 'expired_unobserved':
        return [received, matched, accepted, ('done', 'No longer tracked', 'Never seen playing.', '')]
    if v.phase == 'observed_retired':
        return [received, matched, accepted, ('done', 'Matching track seen playing', 'Not proof this copy played.', '')]
    if v.phase == 'owner_played':
        return [received, matched, ('done', 'Marked played by you', 'Your decision; Spindle did not see it play.', '')]
    if v.key == 'removed':
        return [received, matched, ('done', 'Removed from Spindle', v.detail, '')]
    if v.key == 'played':
        return [received, matched, ('done', 'Played', '', '')]
    if v.key == 'next':
        seen = 'Matching track seen' in v.short
        return [received, matched, accepted,
                ('done' if seen else 'todo', 'Matching track seen playing' if seen else 'Played',
                 'Not proof this copy is the one playing' if seen else '', '')]
    waiting = {
        'line': ('current', f"Waiting in Spindle's line, position {v.position}", v.label, 'now'),
        'off': ('current', 'Waiting: automatic requests are off', 'Turn them on in Settings, Delivery.', 'now'),
        'placing': ('current', f'Being sent to {player}', '', 'now'),
        'checking': ('current', f'Sent to {player}, checking', 'Spindle reads the queue and never sends it twice.',
                     'now'),
        'look': ('bad', 'Needs a look', v.detail or f'It may be in {player}. Check, then mark it played or resolved.',
                 'now'),
        'held': ('current', 'Held while another provider is active', v.label, 'now'),
    }
    return [received, matched, waiting.get(v.key, waiting['line']), ('todo', f'Accepted by {player}', '', ''),
            ('todo', 'Played', '', '')]


def inspector_note(v) -> str:
    """What the owner's actions on this request do, and what they never do."""
    player = player_of(v)
    apple = v.provider == 'apple_music'
    if v.phase in ('add_in_flight', 'quarantined') and v.status == 'verifying':
        return (f'It may already be in {player}. Mark resolved stops tracking it in Spindle; nothing is cancelled '
                f'in {player}.' + (' Retry anyway can add it twice.' if v.phase == 'quarantined' else ''))
    if v.phase == 'claimed':
        return f'An attempt is starting. Actions come back once {player} has answered.'
    if v.key == 'held':
        return f'Held for {player}. It goes out when {player} is the active provider again.'
    if v.key == 'next':
        if apple:
            return "Removing it here doesn't take it out of Apple Music's Playing Next."
        return f"Removing it here doesn't take it out of {player}'s queue."
    if v.key in ('line', 'off', 'look'):
        if apple:
            return ("Removing it here doesn't touch Apple Music. It hasn't been sent there yet."
                    if v.key != 'look' else "Nothing was added to Apple Music for this request.")
        return (f"Removing it here doesn't touch {player}. It hasn't been sent there yet."
                if v.key != 'look' else f'Nothing was added to {player} for this request.')
    if v.key in ('placing', 'checking'):
        if apple:
            return 'Spindle confirms what Apple Music shows before marking it; it never sends it twice.'
        return f'Spindle never sends it to {player} twice on its own.'
    return ''


class Inspector(Panel):
    action = Signal(int, str, object)    # request id, action, state shown

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        tokens = ctx.tokens
        self.view = None
        col = vbox(self, (22, 22, 22, 20), 12)
        head = hbox(spacing=16)
        self.thumb = QLabel()
        self.thumb.setFixedSize(96, 96)
        head.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignTop)
        info = vbox(spacing=2)
        self.title = text('', 'inspector', wrap=True)
        self.artist = text('', 'body')
        self.album = text('', 'album_small', 'muted')
        self.who = QLabel()
        self.who.setFont(fonts.font('small'))
        self.who.setTextFormat(Qt.TextFormat.RichText)
        self.who.setWordWrap(True)
        for w in (self.title, self.artist, self.album):
            info.addWidget(w)
        info.addSpacing(4)
        info.addWidget(self.who)
        head.addLayout(info, 1)
        col.addLayout(head)
        self.chat = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.chat)
        col.addSpacing(4)
        self.journey_title = text('Request journey', 'body_strong')
        col.addWidget(self.journey_title)
        self.journey = Journey(tokens)
        col.addWidget(self.journey)
        self.points_line = RequestPointsLine(ctx)       # Channel Points: this request's points, if paid
        col.addWidget(self.points_line)
        col.addStretch(1)
        self.buttons = {}
        # Action rows wrap when the panel is narrow, so no button is ever cut off.
        grid_row, grid = flow_row(spacing=8)
        for name, label, icon in (('open', 'Open in Apple Music', 'open'), ('wake', 'Wake delivery', 'retry'),
                                  ('check', 'Check Playing Next', 'search'), ('played', 'Mark played', 'check')):
            b = button(label, icon=icon, tip=ACTION_LABELS[name][1])
            b.clicked.connect(lambda _=False, n=name: self._act(n))
            self.buttons[name] = b
            grid.addWidget(b)
        col.addWidget(grid_row)
        row2_row, row2 = flow_row(spacing=8)
        for name, label, icon in (('retry', 'Retry anyway', 'retry'), ('resolve', 'Mark resolved (stop tracking)',
                                                                       'resolve'),
                                  ('remove', 'Remove from Spindle', 'close')):
            b = button(label, icon=icon, tip=ACTION_LABELS[name][1])
            b.clicked.connect(lambda _=False, n=name: self._act(n))
            self.buttons[name] = b
            row2.addWidget(b)
        col.addWidget(row2_row)
        self.note = text('', 'caption', 'faint', wrap=True)
        col.addWidget(self.note)
        self.empty = text('Select a request to see its journey and actions.', 'small', 'muted', wrap=True)
        col.addWidget(self.empty)
        self.show_view(None)

    def _act(self, name):
        if self.view is not None:
            self.action.emit(self.view.id, name, tuple(self.view.expect))

    def show_view(self, v):
        self.view = v
        has = v is not None
        for w in (self.thumb, self.title, self.artist, self.album, self.who, self.chat, self.journey_title,
                  self.journey, self.note):
            w.setVisible(has)
        self.empty.setVisible(not has)
        self.points_line.show_request(v)
        for name, b in self.buttons.items():
            b.setVisible(has and name in v.actions)
            if has and name in v.actions:
                _icon, label, tip = action_text(v, name)
                if b.text().strip() != label:
                    b.setText(' ' + label)
                    b.setAccessibleName(label)
                b.setToolTip(tip)
        if not has:
            return
        tk = self.ctx.tokens()
        self.title.setText(v.title)
        self.artist.setText(v.artist)
        self.album.setText(v.album)
        self.album.setVisible(bool(v.album))
        accent = 'rgb({},{},{})'.format(*tk.accent[:3])
        if v.who.startswith('@'):
            when = f' at {v.created}' if v.created else ''
            self.who.setText(f'Requested by <span style="color:{accent}; font-weight:600">{html.escape(v.who)}</span>{when}')
        elif v.who == 'you':
            self.who.setText('Added by you in Spindle')
        else:
            self.who.setText('')
        message = self.ctx.chat_message_for(v)
        self.chat.setText(f'Chat message: {message}' if message else '')
        self.chat.setVisible(bool(message))
        self.journey.set_steps(journey_steps(v, self.ctx.background_line()))
        image = self.ctx.thumbs.image(v.art_key) if self.ctx.thumbs else None
        self._paint_thumb(image, v)
        self.note.setText(inspector_note(v))

    def _paint_thumb(self, image, v):
        from PySide6.QtGui import QPixmap
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(96 * dpr), int(96 * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(0, 0, 96, 96)
        if image is not None:
            p.setClipPath(rounded(r, 8))
            p.drawImage(r, image)
        else:
            placeholder(p, r, self.ctx.tokens(), v.title, 8)
        p.end()
        self.thumb.setPixmap(pm)


# What an empty history tab says under each filter: where such requests are, and never that
# "seen" or "expired" means played.
HISTORY_EMPTY = {
    'played': {'played': 'No request has been seen playing after Spindle placed it yet.',
               'removed': 'Played requests are listed under Played.'},
    'yours': {'played': 'You have not marked any request played.',
              'removed': 'You have not marked any request resolved.'},
    'seen': {'played': 'No request was retired after a matching track was seen playing. Seen is not proof it played.',
             'removed': 'Requests seen but not attributed are listed under Played, as seen (not proof).'},
    'expired': {'played': 'Expired requests were never confirmed playing, so they are listed under Removed.',
                'removed': 'No accepted request expired unobserved.'},
}


def history_tab_text(key: str, label: str, counts: dict) -> tuple[str, str]:
    """(button text, accessible name) for the Played or Removed tab. The number follows the rules
    Stats counts by; seen or expired requests are named beside it, never added to it."""
    n = counts[key]
    extra_key, extra_word = ('seen', 'seen') if key == 'played' else ('expired', 'expired')
    extra = counts[extra_key]
    shown = f'{label}   {n}' if n else label
    if extra:
        shown += f' + {extra} {extra_word}'
    if key == 'played':
        name = f'Played: {n} played or marked played by you'
        if extra:
            name += f'; {extra} more seen playing, not proof'
    else:
        name = f'Removed: {n} removed from Spindle or marked resolved'
        if extra:
            name += f'; {extra} more expired unobserved'
    return shown, name


class StudioPage(QWidget):
    TABS = (('next', 'Up next'), ('look', 'Needs a look'), ('held', 'Held'), ('played', 'Played'), ('removed', 'Removed'),
            ('chat', 'Chat'))

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        tokens = ctx.tokens
        outer = hbox(self, (40, 24, 36, 24), 28)
        left = vbox(spacing=12)
        head = hbox(spacing=16)
        self.mini_cover = CoverView(ctx.session, ctx.atmosphere, motion=False, shadow=False, radius=0.1)
        self.mini_cover.setFixedSize(54, 54)
        head.addWidget(self.mini_cover)
        song = vbox(spacing=0)
        self.song = text('Nothing playing', 'song', None)
        self.song.setFont(fonts.font('song', 17))
        self.song_sub = QLabel()
        self.song_sub.setFont(fonts.font('small'))
        self.song_sub.setTextFormat(Qt.TextFormat.RichText)
        song.addWidget(self.song)
        song.addWidget(self.song_sub)
        head.addLayout(song)
        self.progress = Progress(tokens, caption=False, compact=True)
        self.progress.setMaximumWidth(240)
        head.addSpacing(18)
        head.addWidget(self.progress)
        head.addStretch(1)
        self.signals = SignalLine(tokens, keys=('twitch', 'delivery', 'requests'))
        head.addWidget(self.signals)
        left.addLayout(head)
        # Request controls: taking requests and sending them are separate, and each says what it does.
        self.controls_row, controls = flow_row(spacing=10)
        self.intake_state = text('', 'body_strong')
        self.intake_state.setAccessibleName('Requests')
        self.intake_button = button('Pause requests', tip='Stop taking new requests. Waiting ones still go out.')
        self.intake_button.clicked.connect(lambda: ctx.set_intake_open(not ctx.settings.requests_enabled))
        self.sending_button = button('Pause sending', tip='Stop sending waiting requests to the music service. '
                                                          'New requests are still taken.')
        self.sending_button.clicked.connect(lambda: ctx.set_sending(not ctx.settings.native_queue_enabled))
        self.clear_button = button('Clear waiting…', tip='Remove requests that have not been sent yet. You see '
                                                         'them listed and confirm first. Nothing already sent is '
                                                         'touched.')
        self.clear_button.clicked.connect(lambda: ctx.clear_waiting())
        for w in (self.intake_state, self.intake_button, self.sending_button, self.clear_button):
            controls.addWidget(w)
        left.addWidget(self.controls_row)
        left.addSpacing(6)
        # The search sits at the right end of the tabs, and moves under them when the window is narrow.
        self.tab_row, tabs = flow_row(spacing=22, push_last_right=True)
        self.tab_group = QButtonGroup(self)
        self.tab_buttons = {}
        for key, label in self.TABS:
            b = QPushButton(label)
            b.setProperty('tab', True)
            b.setCheckable(True)
            b.setFont(fonts.font('body'))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.tab_group.addButton(b)
            self.tab_buttons[key] = b
            tabs.addWidget(b)
            b.toggled.connect(lambda on, k=key: on and self._tab(k))
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a request or a viewer')
        self.search.setAccessibleName('Find a request or a viewer')
        self.search.setFont(fonts.font('body'))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(230)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.search.addAction(icons.icon('search', qcolor(TEXT, 0.55), 16), QLineEdit.ActionPosition.LeadingPosition)
        tabs.addWidget(self.search)
        left.addWidget(self.tab_row)
        # History filter (Played and Removed): narrows the rows already loaded; nothing is re-read.
        self.history_row = QWidget()
        hrow = hbox(self.history_row, spacing=10)
        # '&&' shows a literal '&' on a button (a single one would be read as a shortcut mark).
        choices = [(key, label.replace('&', '&&')) for key, label, _tip in requests_data.HISTORY_FILTERS]
        self.history_filter = Segmented(choices, 'all', 'Show history')
        for key, label, tip in requests_data.HISTORY_FILTERS:
            self.history_filter.buttons[key].setToolTip(tip)
            self.history_filter.buttons[key].setAccessibleName(f'Show history: {label}')
        self.history_filter.changed.connect(lambda _v: self.refresh())
        hrow.addWidget(self.history_filter)
        hrow.addStretch(1)
        self.history_row.hide()
        left.addWidget(self.history_row)
        self.stack = QStackedWidget()
        table_page = QWidget()
        tcol = vbox(table_page, spacing=0)
        tcol.addWidget(TableHeader(tokens))
        self.table = RequestTable(tokens, ctx.thumbs)
        tcol.addWidget(self.table, 1)
        self.empty = text('', 'small', 'muted', wrap=True)
        self.empty.setContentsMargins(12, 18, 12, 18)
        tcol.addWidget(self.empty)
        self.foot = text('', 'small', 'faint', wrap=True)
        self.foot.setContentsMargins(12, 10, 12, 0)
        tcol.addWidget(self.foot)
        self.stack.addWidget(table_page)
        self.chat_full = ChatView(tokens)
        self.stack.addWidget(self.chat_full)
        left.addWidget(self.stack, 3)
        lower = hbox(spacing=28)
        chat_col = vbox(spacing=8)
        ch = hbox()
        ch.addWidget(text('Live chat', 'body_strong'))
        ch.addStretch(1)
        self.chat_hint = text('requests and Spindle’s replies', 'caption', 'faint')
        ch.addWidget(self.chat_hint)
        chat_col.addLayout(ch)
        self.chat = ChatView(tokens)
        chat_col.addWidget(self.chat, 1)
        lower.addLayout(chat_col, 1)
        delivery_col = vbox(spacing=8)
        dh = hbox()
        dh.addWidget(text('Delivery', 'body_strong'))
        dh.addStretch(1)
        self.mode = text('', 'caption', 'faint')
        dh.addWidget(self.mode)
        delivery_col.addLayout(dh)
        # Steps and rules scroll inside the column, so a short window never makes them overlap.
        flow = QWidget()
        flow_col = vbox(flow, spacing=0)
        self.steps_box = vbox(spacing=4)
        flow_col.addLayout(self.steps_box)
        flow_col.addSpacing(6)
        # The request rules repeat Settings; on a short window they give way so nothing overlaps.
        self.rules_box = QWidget()
        self.rules = vbox(self.rules_box, spacing=3)
        flow_col.addWidget(self.rules_box)
        flow_col.addStretch(1)
        self.delivery_scroll = QScrollArea()
        self.delivery_scroll.setWidget(flow)
        self.delivery_scroll.setWidgetResizable(True)
        self.delivery_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        clear_scroll(self.delivery_scroll)
        delivery_col.addWidget(self.delivery_scroll, 1)
        self.step_rows = []
        self.steps_empty = text('Delivery steps for the latest request appear here.', 'small', 'muted', wrap=True)
        self.steps_box.addWidget(self.steps_empty)
        for _ in range(5):                       # made once and reused: no widgets rebuilt per event
            row = StepRow()
            self.step_rows.append(row)
            self.steps_box.addWidget(row)
        self.provider_box = vbox(spacing=0)       # provider diagnostics (only while another provider is active)
        delivery_col.addLayout(self.provider_box)
        diag_row, diag = flow_row(spacing=8)
        self.inspect_button = button('Inspect Apple Music', icon='inspect',
                                     tip='Save a read-only, privacy-redacted report of Apple Music controls. '
                                         'Nothing is uploaded automatically.')
        self.records_button = button('Open attempt records', icon='folder',
                                     tip='Open the folder with delivery attempt records and inspection reports.')
        diag.addWidget(self.inspect_button)
        diag.addWidget(self.records_button)
        # The two buttons wrap onto two lines on all but wide windows. The box layout never asks a
        # wrapping row for its height, so resizeEvent reserves it, or a short window clips a button.
        self._diag_row, self._diag_flow = diag_row, diag
        delivery_col.addWidget(diag_row)
        lower.addLayout(delivery_col, 1)
        # Chat and delivery share what the request list leaves: their own preferred height is
        # ignored (each keeps 64 px and scrolls), so at 1100x700 the list keeps about three rows.
        for pane in (self.chat, self.delivery_scroll):
            policy = pane.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Policy.Ignored)
            pane.setSizePolicy(policy)
            pane.setMinimumHeight(64)
        left.addLayout(lower, 2)
        outer.addLayout(left, 1)
        self.inspector = Inspector(ctx)
        self.inspector.setMinimumWidth(360)
        self.inspector.setMaximumWidth(440)
        # Channel Points redemptions that need the streamer: one line under the inspector, shown in
        # its place on request (hidden while Channel Points are off and nothing needs attention).
        right = vbox(spacing=8)
        right.addWidget(self.inspector, 1)
        self.points_attention = PointsAttention(ctx, companion=self.inspector)
        right.addWidget(self.points_attention)
        outer.addLayout(right)
        self.table.selected.connect(lambda _v: self.points_attention.collapse())   # the request's details again
        self.table.selected.connect(self.inspector.show_view)
        self.current_tab = 'next'
        self.tab_buttons['next'].setChecked(True)
        self.tab_buttons['held'].setVisible(False)

    RULES_MIN_HEIGHT = 820

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # On a short window the explanations give way (the rules are in Settings, the order note is
        # general), so the table and Delivery keep whole lines instead of overlapping.
        roomy = self.height() >= self.RULES_MIN_HEIGHT
        self.rules_box.setVisible(roomy)
        self.foot.setVisible(roomy)
        need = self._diag_flow.heightForWidth(max(1, self._diag_row.width()))
        if need > 0 and need != self._diag_row.minimumHeight():
            self._diag_row.setMinimumHeight(need)

    def _tab(self, key):
        self.current_tab = key
        self.stack.setCurrentIndex(1 if key == 'chat' else 0)
        self.refresh()

    def show_apple_diagnostics(self, shown: bool):
        self.inspect_button.setVisible(shown)

    def set_provider_panel(self, panel):
        self.provider_box.addWidget(panel)

    def select_request(self, request_id: int) -> bool:
        """Select a request in the table (the inspector follows), if it is in the current tab."""
        model = self.table.model_
        for row, v in enumerate(model.views):
            if v.id == request_id:
                self.table.setCurrentIndex(model.index(row))
                self.table.scrollTo(model.index(row))
                return True
        return False

    def show_tab(self, key):
        self.tab_buttons[key].setChecked(True)

    def refresh(self):
        ctx = self.ctx
        query = self.search.text().strip().lower()

        def matches(v):
            return not query or query in v.title.lower() or query in v.artist.lower() or query in v.viewer.lower() \
                or query in v.who.lower()
        active = ctx.request_views()
        group = self.history_filter.value() or 'all'
        everything_past = ctx.past_views()
        counts = requests_data.history_counts(everything_past)
        past = requests_data.filter_history(everything_past, group)
        self.history_row.setVisible(self.current_tab in ('played', 'removed'))
        sets = {
            'next': [v for v in active if v.key not in ('look', 'held')],
            'look': [v for v in active if v.key == 'look'],
            'held': [v for v in active if v.key == 'held'],
            'played': [v for v in past if v.key == 'played'],
            'removed': [v for v in past if v.key == 'removed'],
        }
        chat = ctx.chat_entries()
        for key, label in self.TABS:
            if key in ('played', 'removed'):
                # Whatever the filter shows, the number follows the rules Stats counts by.
                shown, name = history_tab_text(key, label, counts)
                self.tab_buttons[key].setText(shown)
                self.tab_buttons[key].setAccessibleName(name)
                continue
            n = len(chat) if key == 'chat' else len(sets[key])
            self.tab_buttons[key].setText(f'{label}   {n}' if n else label)
        # Held requests (another provider's, waiting) have a tab only while there are some.
        self.tab_buttons['held'].setVisible(bool(sets['held']) or self.current_tab == 'held')
        if self.current_tab == 'held' and not sets['held']:
            self.tab_buttons['next'].setChecked(True)
            return
        if self.current_tab == 'chat':
            entries = [e for e in chat if not query or query in e['who'].lower() or query in e['message'].lower()]
            self.chat_full.model_.set_entries(entries)
        else:
            views = [v for v in sets[self.current_tab] if matches(v)]
            self.table.set_views(views)
            self.table.setVisible(bool(views))
            empty = {'next': 'No requests waiting. Viewers can use !sr in chat, or request a song from Now.',
                     'look': 'Nothing needs a look.',
                     'held': 'No requests are held for another provider.',
                     'played': 'Played requests appear here.',
                     'removed': 'Requests removed from Spindle appear here.'}[self.current_tab]
            if group != 'all' and self.current_tab in ('played', 'removed') and not sets[self.current_tab]:
                empty = HISTORY_EMPTY[group][self.current_tab]
            self.empty.setText(('No requests match “%s”.' % self.search.text()) if query and sets[self.current_tab] else empty)
            self.empty.setVisible(not views)
            player = ctx.player_name() if hasattr(ctx, 'player_name') else 'Apple Music'
            if self.current_tab == 'next' and views and player != 'Apple Music':
                self.foot.setText(f'Requests go to {player} in this order. Its queue order is approximate: '
                                  'other songs added there can come first.')
            elif self.current_tab == 'next' and views:
                self.foot.setText('Spindle places one request at a time with Play Next, so songs play in this order '
                                  'right after the current one.' if ctx.background_line() else
                                  'Requests go to Apple Music in this order.')
            elif self.current_tab == 'held' and views:
                self.foot.setText('Held requests wait for their own provider. Nothing is moved or converted; switching '
                                  'back picks them up where they were.')
            else:
                self.foot.setText('')
        self.chat.model_.set_entries(chat[:20])
        self._refresh_delivery()

    def _refresh_delivery(self):
        ctx = self.ctx
        self.mode.setText(ctx.delivery_mode_text())
        steps = ctx.delivery_steps()[:len(self.step_rows)]
        self.steps_empty.setVisible(not steps)
        for i, row in enumerate(self.step_rows):
            if i < len(steps):
                row.set_step(*steps[i])
            row.setVisible(i < len(steps))
        rules = list(ctx.rules_summary())
        if rules == getattr(self, '_rules_shown', None):
            return                                # unchanged: keep the rows that are there
        self._rules_shown = rules
        while self.rules.count():
            item = self.rules.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for name, value in rules:
            row = QWidget()
            line = hbox(row)
            line.addWidget(text(name, 'small', 'muted'))
            line.addStretch(1)
            line.addWidget(text(value, 'small'))
            self.rules.addWidget(row)

    def set_controls(self, intake_open: bool, sending_on: bool, waiting: int, player: str) -> None:
        """Show whether requests are taken and sent, and how many could be cleared."""
        self.intake_state.setText('Taking requests' if intake_open else 'Requests paused')
        tone = 'ok' if intake_open else 'wait'
        if self.intake_state.property('tone') != tone:
            self.intake_state.setProperty('tone', tone)
            self.intake_state.style().unpolish(self.intake_state)    # a changed property needs a repolish
            self.intake_state.style().polish(self.intake_state)
        self.intake_button.setText('Pause requests' if intake_open else 'Open requests')
        self.intake_button.setAccessibleName(self.intake_button.text())
        # Short words keep the controls on one line at the minimum width; the player is named in the
        # accessible name and the tooltip.
        self.sending_button.setText('Pause sending' if sending_on else 'Resume sending')
        self.sending_button.setAccessibleName('Pause sending' if sending_on else f'Resume sending to {player}')
        self.sending_button.setToolTip(f'Stop sending waiting requests to {player}. New requests are still taken.'
                                       if sending_on else f'Send waiting requests to {player} again.')
        self.clear_button.setEnabled(waiting > 0)
        self.clear_button.setText(f'Clear {waiting} waiting…' if waiting else 'Clear waiting…')
        self.clear_button.setAccessibleName(self.clear_button.text())

    def set_song(self, track, attribution):
        if track is None:
            self.song.setText('Nothing playing')
            self.song_sub.setText('')
            return
        self.song.setText(track.title)
        tk = self.ctx.tokens()
        accent = 'rgb({},{},{})'.format(*tk.accent[:3])
        muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
        who = attribution.who if attribution.kind == 'viewer' else ('you' if attribution.kind == 'you' else '')
        extra = f' for <span style="color:{accent}; font-weight:600">{html.escape(who)}</span>' if who else ''
        self.song_sub.setText(f'<span style="color:{muted}">{html.escape(track.artist or "")}</span>{extra}')
