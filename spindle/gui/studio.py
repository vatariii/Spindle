"""Studio: managing requests, with an inspector that shows each request's real journey."""
from __future__ import annotations

import html

from PySide6.QtCore import QAbstractListModel, QEvent, QModelIndex, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QLabel, QLineEdit, QListView, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QWidget)

from ..request_mode import how_viewers_request
from . import data as requests_data, fonts, icons, theme
from .atmosphere import qcolor
from .covers import CoverView, placeholder, rounded
from .data import action_text, duration_text, player_of, way_forgotten
from .points_attention import PointsAttention, RequestPointsLine
from .theme import TEXT
from .thread import ACTION_LABELS, VIEW_ROLE, RequestModel, request_menu, spoken, status_tone
from .widgets import (ElidedLabel, Panel, Progress, Segmented, SignalLine, button, clear_scroll, discard, flow_row,
                      hbox, plain_tip, rule, text, tone_color, vbox)

COLUMNS = (('#', 34), ('Song', -1), ('Requested by', 150), ('Length', 64), ('Status', 230), ('More', 30))
STATUS_ICON = {'next': 'check', 'look': 'retry', 'checking': 'retry', 'placing': 'delivery'}


# Narrowest each column may get before the window is too small for the table at all. Status is
# wide enough for every short status ("Matching track seen") beside its icon.
MIN_WIDTH = {'#': 34, 'Song': 120, 'Requested by': 96, 'Length': 0, 'Status': 170, 'More': 0}
ROOMY_SONG = 200        # below this, Length gives way first
SNUG_SONG = 180         # below this, Requested by shrinks, then Status (never under MIN_WIDTH)


# Every short status a row can show; the Status column is made wide enough for the longest one.
SHORT_STATUSES = ('In Apple Music', 'In line', 'Waiting', 'Placing', 'Confirming', 'Needs a look', 'Held',
                  'Accepted', 'Matching track seen', 'Sending', 'Checking')
_floor_cache = {}


def _status_floor() -> int:
    """The narrowest Status column that shows every short status whole beside its icon, in the
    font in use (falls back to MIN_WIDTH before there is an application to measure with)."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return MIN_WIDTH['Status']
    font = fonts.font('small')
    key = (font.family(), font.pointSizeF(), font.pixelSize())
    if key not in _floor_cache:
        fm = QFontMetrics(font)
        _floor_cache[key] = max(MIN_WIDTH['Status'], max(fm.horizontalAdvance(t) for t in SHORT_STATUSES) + 30)
    return _floor_cache[key]


def _columns(width):
    """Column (name, x, width) for a table ``width`` wide. Status always stays on screen: Length is
    dropped first, then Requested by shrinks, then Status, toward their minimum widths, and the
    row's actions button gives way last (the menu stays on right-click and the keyboard). A
    dropped column has width 0 and is neither drawn nor given a heading."""
    avail = max(0, width - 24)
    widths = {name: w for name, w in COLUMNS}
    # The Status floor: every short status whole, unless the table is too narrow even for that.
    floor = min(_status_floor(), max(MIN_WIDTH['Status'],
                                     avail - widths['#'] - MIN_WIDTH['Song'] - MIN_WIDTH['Requested by']))
    widths['Status'] = max(widths['Status'], floor)
    fixed = sum(w for w in widths.values() if w > 0)
    if avail - fixed < ROOMY_SONG:
        fixed -= widths['Length']
        widths['Length'] = 0
    song = avail - fixed
    if song < SNUG_SONG:
        room = max(0, avail - SNUG_SONG - widths['#'] - widths['More'])   # what the two can share
        widths['Requested by'] = max(MIN_WIDTH['Requested by'],
                                     min(widths['Requested by'], room - widths['Status']))
        widths['Status'] = max(floor, min(widths['Status'], room - widths['Requested by']))
        rest = widths['#'] + widths['More'] + widths['Requested by'] + widths['Status']
        if avail - rest < MIN_WIDTH['Song']:
            widths['More'] = 0
            rest -= COLUMNS[-1][1]
        song = max(MIN_WIDTH['Song'], avail - rest)
    x = 12
    out = []
    for name, w in COLUMNS:
        w = song if w < 0 else widths[name]
        out.append((name, x, w))
        x += w
    return out


def status_text(fm: QFontMetrics, v, width: int) -> str:
    """The status shown in a row: the full sentence when it fits, otherwise the request's short
    status ("In line", "Needs a look"), which always fits the narrowest Status column. The full
    sentence is in the row's tooltip, its accessible text and the Inspector."""
    label = v.label
    if v.key == 'line' and 'goes in when ' in label:
        label = 'Waits for ' + label.split('goes in when ', 1)[1].replace(' starts playing', ' to start')
    if fm.horizontalAdvance(label) <= width:
        return label
    return fm.elidedText(v.short or label, Qt.TextElideMode.ElideRight, int(width))


class TableHeader(QWidget):
    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.setFixedHeight(30)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setFont(fonts.font('caption', 13))
        tk = self.tokens()
        p.setPen(qcolor(tk.muted))
        for name, x, w in _columns(self.width()):
            if w <= 0 or name == 'More':
                continue
            p.drawText(QRectF(x, 0, w, self.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        p.setPen(QPen(qcolor(theme.line(0.08, tk)), 1))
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
        focused = option.state & QStyle.StateFlag.State_HasFocus and self.view.hasFocus()
        if tk.high_contrast:
            if selected or hovered:
                p.setPen(QPen(qcolor(tk.select_edge if selected else tk.text), 1))
                p.setBrush(qcolor(tk.select) if selected else Qt.BrushStyle.NoBrush)
                p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
            if selected:
                tk = theme.on_selection(tk)     # the whole row in the selection's own text colour
            if focused:
                p.setPen(QPen(qcolor(tk.focus), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r.adjusted(4, 4, -4, -4))
        elif selected:
            p.fillRect(r, qcolor(TEXT, 0.06))
            p.fillRect(QRectF(r.left(), r.top(), 2, r.height()), qcolor(tk.accent))
        elif hovered:
            p.fillRect(r, qcolor(theme.wash(0.035, tk)))
        if focused and not tk.high_contrast:
            p.setPen(QPen(qcolor(tk.focus), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r.adjusted(1, 1, -1, -1))
        p.setPen(QPen(qcolor(theme.line(0.06, tk)), 1))
        lift = QPointF(0, theme.rule_lift(tk))
        p.drawLine(r.bottomLeft() - lift, r.bottomRight() - lift)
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
        p.setPen(qcolor(theme.ink(1.0, tk)))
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
        icon = STATUS_ICON.get(v.key)
        if v.key == 'next' and getattr(v, 'provider', 'apple_music') != 'apple_music':
            icon = 'delivery'           # sent and accepted, never the confirmed check
        offset = 0
        if icon:
            icons.paint(p, icon, QRectF(x, mid - 7, 14, 14), tone, 1.5)
            offset = 20
        p.setFont(fonts.font('small'))
        p.setPen(tone)
        room = int(w - offset - 8)
        p.drawText(QRectF(x + offset, r.top(), w - offset - 8, r.height()), Qt.AlignmentFlag.AlignVCenter,
                   status_text(p.fontMetrics(), v, room))
        x, w = cols['More']
        if w > 0 and (selected or hovered):
            # The row's actions, also on right-click, the Menu key and Shift+F10.
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(theme.ink(0.72 if selected else 0.5, tk)))
            cx = x + w / 2
            for dx in (-6, 0, 6):
                p.drawEllipse(QRectF(cx + dx - 1.6, mid - 1.6, 3.2, 3.2))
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
        self.setToolTip(plain_tip(value))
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


class StudioModel(RequestModel):
    """The Studio's requests, updated in place: rows that left are removed, new ones inserted and
    changed ones redrawn, so a status change never resets the list (which would lose the selection,
    the keyboard focus and the scroll position). Only a change of order resets it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.resets = 0             # how often the list had to be reset (only on a reorder)

    def set_views(self, views):
        views = list(views)
        plan = requests_data.diff_rows([v.id for v in self.views], [v.id for v in views])
        if plan is None:
            self.beginResetModel()
            self.views = views
            self.endResetModel()
            self.resets += 1
            return
        removed, inserted = plan
        work = list(self.views)
        self.views = work
        for first, last in reversed(requests_data.runs(removed)):
            self.beginRemoveRows(QModelIndex(), first, last)
            del work[first:last + 1]
            self.endRemoveRows()
        for first, last in requests_data.runs(inserted):
            self.beginInsertRows(QModelIndex(), first, last)
            work[first:first] = views[first:last + 1]
            self.endInsertRows()
        changed = [row for row, (was, now) in enumerate(zip(work, views)) if was != now]
        self.views = views
        for first, last in requests_data.runs(changed):
            self.dataChanged.emit(self.index(first), self.index(last))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.ToolTipRole and index.isValid() and index.row() < len(self.views):
            return plain_tip(spoken(self.views[index.row()])
                             + '\nActions: right-click, the Menu key or Shift+F10.')
        return super().data(index, role)


class RequestTable(QListView):
    selected = Signal(object)
    action = Signal(int, str, object)    # request id, action, state shown

    def __init__(self, tokens, thumbs, parent=None):
        super().__init__(parent)
        self.model_ = StudioModel(self)
        self.setModel(self.model_)
        self.setItemDelegate(RowDelegate(self, tokens, thumbs))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setAccessibleName('Requests')
        self.setAccessibleDescription('Arrow keys move between requests. The Menu key or Shift+F10 opens the '
                                      'actions for the selected request.')
        self._shown = None               # the view the inspector was last given
        if thumbs is not None:
            thumbs.ready.connect(self.viewport().update)
        self.selectionModel().currentChanged.connect(lambda cur, _p: self._show(cur.data(VIEW_ROLE)
                                                                                if cur.isValid() else None))

    def _show(self, v, force=False):
        if force or v != self._shown:
            self._shown = v
            self.selected.emit(v)

    def _anchor(self):
        """(request id, top) of the first row on screen that may survive an update: the rows the
        owner is looking at stay where they are when rows above them come or go."""
        top = self.indexAt(QPoint(4, 2))
        if not top.isValid():
            return []
        rows = []
        row = top.row()
        while row < self.model_.rowCount():
            rect = self.visualRect(self.model_.index(row))
            if rect.top() > self.viewport().height():
                break
            rows.append((self.model_.views[row].id, rect.top()))
            row += 1
        return rows

    def set_views(self, views):
        current = self.currentIndex()
        current_id = self._shown.id if self._shown is not None else None
        current_row = current.row() if current.isValid() else -1
        anchor = self._anchor()
        bar = self.verticalScrollBar()
        self.model_.set_views(views)
        ids = [v.id for v in views]
        if not views:
            self._show(None)
            return
        kept = current_id in ids
        if kept:
            row = ids.index(current_id)
        else:
            # The selected request left the list: the one now in its place is selected instead.
            row = min(max(current_row, 0), len(views) - 1)
        if self.currentIndex().row() != row:
            self.setCurrentIndex(self.model_.index(row))
        # Keep the rows on screen where they were (unless the selection had to move).
        for request_id, top in anchor if kept or current_id is None else ():
            if request_id in ids:
                now = self.visualRect(self.model_.index(ids.index(request_id))).top()
                if now != top:
                    bar.setValue(bar.value() + (now - top))
                break
        # The same row can have a new state (placing -> next): the inspector follows it.
        self._show(views[row])

    def _more_hit(self, pos) -> bool:
        cols = {name: (x, w) for name, x, w in _columns(self.viewport().width())}
        x, w = cols['More']
        return w > 0 and x <= pos.x() <= x + w

    def mouseReleaseEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if (event.button() == Qt.MouseButton.LeftButton and index.isValid()
                and self._more_hit(event.position().toPoint())):
            super().mouseReleaseEvent(event)
            v = index.data(VIEW_ROLE)
            rect = self.visualRect(index)
            request_menu(self, v, self.action.emit).exec(self.viewport().mapToGlobal(
                QPoint(rect.right() - 30, rect.bottom())))
            return
        super().mouseReleaseEvent(event)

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
    """Chat lines, newest first. New lines are inserted and old ones removed in place, and a reply
    added to a line redraws that line only: the list is never reset as chat comes in."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self._seen = []          # what each row showed: a reply is added to its chat line in place
        self.resets = 0

    @staticmethod
    def _snapshot(e):
        return (e.get('when'), e.get('who'), e.get('message'), e.get('reply'))

    def set_entries(self, entries):
        entries = list(entries)
        seen = [self._snapshot(e) for e in entries]
        plan = requests_data.diff_rows([id(e) for e in self.entries], [id(e) for e in entries])
        if plan is None:
            self.beginResetModel()
            self.entries, self._seen = entries, seen
            self.endResetModel()
            self.resets += 1
            return
        removed, inserted = plan
        work, shown = list(self.entries), list(self._seen)
        self.entries, self._seen = work, shown
        for first, last in reversed(requests_data.runs(removed)):
            self.beginRemoveRows(QModelIndex(), first, last)
            del work[first:last + 1]
            del shown[first:last + 1]
            self.endRemoveRows()
        for first, last in requests_data.runs(inserted):
            self.beginInsertRows(QModelIndex(), first, last)
            work[first:first] = entries[first:last + 1]
            shown[first:first] = seen[first:last + 1]
            self.endInsertRows()
        changed = [row for row, (was, now) in enumerate(zip(shown, seen)) if was != now]
        self.entries, self._seen = entries, seen
        for first, last in requests_data.runs(changed):
            self.dataChanged.emit(self.index(first), self.index(last))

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
        p.setPen(qcolor(theme.ink(0.94, tk)))
        p.drawText(QRectF(x + hw, r.top() + 8, r.width() - hw - 60, line), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(e['message'], Qt.TextElideMode.ElideRight, int(r.width() - hw - 60)))
        if e.get('reply'):
            p.setFont(fonts.font('small'))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(x, r.top() + 8 + line + 2, r.width() - 60, p.fontMetrics().height()), Qt.AlignmentFlag.AlignLeft,
                       p.fontMetrics().elidedText(e['reply'], Qt.TextElideMode.ElideRight, int(r.width() - 60)))
        p.setPen(QPen(qcolor(theme.line(0.06, tk)), 1))
        lift = QPointF(0, theme.rule_lift(tk))
        p.drawLine(r.bottomLeft() - lift, r.bottomRight() - lift)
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
            color = {'done': qcolor(tk.ok), 'current': qcolor(theme.ink(0.85, tk)),
                     'bad': qcolor(tk.bad)}.get(state, qcolor(theme.ink(0.35, tk)))
            if state == 'done':
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawEllipse(QRectF(2, cy - 6, 12, 12))
            elif state == 'bad':
                p.setPen(QPen(color, 1.4))
                p.setBrush(qcolor(tk.bad, 1.0 if tk.high_contrast else 0.2))
                p.save()
                p.translate(8, cy)
                p.rotate(45)
                p.drawRect(QRectF(-4.5, -4.5, 9, 9))
                p.restore()
            else:
                p.setPen(QPen(color, 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QRectF(2.5, cy - 5.5, 11, 11))
                if state == 'current' and tk.high_contrast:     # now, against still to come: a dot, not a shade
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(color)
                    p.drawEllipse(QRectF(5.5, cy - 2.5, 5, 5))
            p.setFont(fonts.font('body_strong' if state in ('current', 'bad') else 'body'))
            p.setPen(qcolor(theme.ink(1.0, tk)) if state != 'todo' else qcolor(tk.faint))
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


def came_with_points(ctx, v) -> bool:
    """True when the request on this row came from a Channel Points redemption."""
    paid = getattr(ctx, 'paid_with_points', None)
    return bool(v is not None and callable(paid) and paid(v.id))


def _received(v, paid: bool):
    """A request's first step. ``paid``: it came from a Channel Points redemption."""
    how = ('Requested in Spindle' if not v.who.startswith('@') else
           'Redeemed with Channel Points' if paid else
           'Requested on Twitch' if way_forgotten(v.arrived) else 'Received in Twitch chat')
    return ('done', how, '', v.created)


def journey_steps(v, background: bool, paid: bool = False):
    if v is None:
        return []
    if v.provider != 'apple_music':
        return _append_journey(v, paid)
    received = _received(v, paid)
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


def _append_journey(v, paid: bool = False):
    """An append-only provider: an add can be accepted, never confirmed, and playing is never proven."""
    player = player_of(v)
    received = _received(v, paid)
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


def inspector_reason(v) -> str:
    """Why a request is where it is, in full: the status sentence for a request that waits, needs a
    look or is being checked, followed by the backend's own latest reason when there is one."""
    if v is None:
        return ''
    if v.key in ('look', 'checking', 'held', 'off'):
        label = v.label.rstrip('.') + '.'
        return label + (f' {v.detail}' if v.detail and v.detail not in label else '')
    return v.detail or ''


class PlayingLine(QLabel):
    """Under the playing title: the artist, and who asked for the song. Short of room, the artist ends
    with an ellipsis first, so the requester stays readable; the whole line is the accessible name."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.artist, self.who = '', ''
        self.setFont(fonts.font('small'))
        self.setTextFormat(Qt.TextFormat.RichText)

    def show_line(self, artist: str, who: str = ''):
        self.artist, self.who = ' '.join((artist or '').split()), who
        self.setAccessibleName(self.artist + (f' for {who}' if who else ''))
        self._fit()
        self.updateGeometry()

    def _who_width(self, who: str) -> int:
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        return (self.fontMetrics().horizontalAdvance(' for ') + QFontMetrics(bold).horizontalAdvance(who) + 2
                if who else 0)

    def _fit(self):
        fm, room = self.fontMetrics(), self.width()
        who = self.who
        if who and self._who_width(who) > room * 0.7:           # a very long name shares the line
            bold = QFont(self.font())
            bold.setWeight(QFont.Weight.DemiBold)
            who = QFontMetrics(bold).elidedText(who, Qt.TextElideMode.ElideRight,
                                                int(max(0, room * 0.7 - fm.horizontalAdvance(' for ') - 2)))
        artist = fm.elidedText(self.artist, Qt.TextElideMode.ElideRight, max(0, room - self._who_width(who) - 2))
        tk = self.tokens()
        accent = 'rgb({},{},{})'.format(*tk.accent[:3])
        muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
        extra = f' for <span style="color:{accent}; font-weight:600">{html.escape(who)}</span>' if who else ''
        shown = f'<span style="color:{muted}">{html.escape(artist)}</span>{extra}' if artist or extra else ''
        if shown != self.text():
            self.setText(shown)
        cut = (artist, who) != (self.artist, self.who)
        self.setToolTip(plain_tip(self.accessibleName()) if cut else '')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self.artist) + self._who_width(self.who) + 4, fm.height())

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance('…') + 4, self.fontMetrics().height())


class Inspector(Panel):
    TITLE_LINES, CHAT_LINES = 6, 4      # beyond these, the rest is in the tooltip and the accessible name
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
        # However long a title, an artist or an album is, it ends inside the panel; the length after
        # the album is always whole.
        self.title = ElidedLabel('inspector', lines=self.TITLE_LINES)
        self.artist = ElidedLabel('body')
        self.album = ElidedLabel('album_small', 'muted')
        self.who = QLabel()
        self.who.setFont(fonts.font('small'))
        self.who.setTextFormat(Qt.TextFormat.RichText)
        self.who.setWordWrap(True)
        self.who.setMinimumWidth(1)
        for w in (self.title, self.artist, self.album):
            info.addWidget(w)
        info.addSpacing(4)
        info.addWidget(self.who)
        head.addLayout(info, 1)
        col.addLayout(head)
        self.chat = ElidedLabel('small', 'muted', lines=self.CHAT_LINES)      # a pasted link has no spaces
        col.addWidget(self.chat)
        col.addSpacing(4)
        self.journey_title = text('Request journey', 'body_strong')
        col.addWidget(self.journey_title)
        self.journey = Journey(tokens)
        col.addWidget(self.journey)
        self.points_line = RequestPointsLine(ctx)       # Channel Points: this request's points, if paid
        col.addWidget(self.points_line)
        # Why it is where it is: the backend's own latest reason, in full (the journey shortens it).
        self.reason_title = text('Why', 'body_strong')
        col.addWidget(self.reason_title)
        self.reason = text('', 'small', 'muted', wrap=True, selectable=True)
        self.reason.setMinimumWidth(1)          # one long word never widens the panel past its column
        col.addWidget(self.reason)
        col.addSpacing(4)
        self.actions_title = text('What you can do', 'body_strong')
        col.addWidget(self.actions_title)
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
        col.addStretch(1)                # the actions follow the journey; spare room stays below
        if ctx.thumbs is not None:
            ctx.thumbs.ready.connect(self.repaint_thumb)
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
        self.actions_title.setVisible(has and bool(v.actions))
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
            self.reason_title.setVisible(False)
            self.reason.setVisible(False)
            # Hidden, but not kept: the request, or its cover, may be gone from Spindle.
            self.thumb.clear()
            for words in (self.title, self.artist, self.album, self.who, self.chat, self.reason):
                words.setText('')
                words.setAccessibleName('')
                words.setToolTip('')
            self.journey.set_steps([])
            return
        tk = self.ctx.tokens()
        self.title.setText(v.title)
        self.artist.setText(v.artist)
        # The length collapses out of a narrow table; it is always here.
        length = duration_text(v.duration_ms)
        self.album.setText(v.album, keep=f' · {length}' if v.album and length else length)
        self.album.setVisible(bool(self.album.full or self.album.keep))
        self._show_who()
        message = self.ctx.chat_message_for(v)
        self.chat.setText(f'Chat message: {message}' if message else '')
        self.chat.setVisible(bool(message))
        self.journey.set_steps(journey_steps(v, self.ctx.background_line(), came_with_points(self.ctx, v)))
        self.repaint_thumb()
        self.note.setText(inspector_note(v))
        why = inspector_reason(v)
        self.reason.setText(why)
        self.reason.setAccessibleName(f'Why: {why}')
        self.reason_title.setVisible(bool(why))
        self.reason.setVisible(bool(why))

    def _show_who(self):
        """Who asked for it: a very long name is shortened to the panel, never cut by its edge."""
        v = self.view
        if v is None:
            return
        if v.who.startswith('@'):
            accent = 'rgb({},{},{})'.format(*self.ctx.tokens().accent[:3])
            bold = QFont(self.who.font())
            bold.setWeight(QFont.Weight.DemiBold)
            margins = self.layout().contentsMargins()
            room = self.width() - margins.left() - margins.right() - self.thumb.width() - 16 - 4
            who = QFontMetrics(bold).elidedText(v.who, Qt.TextElideMode.ElideRight, max(60, room))
            when = f' at {v.created}' if v.created else ''
            shown = f'Requested by <span style="color:{accent}; font-weight:600">{html.escape(who)}</span>{when}'
            self.who.setToolTip(plain_tip(v.who) if who != v.who else '')
            self.who.setAccessibleName(f'Requested by {v.who}{when}')
        else:
            shown = 'Added by you in Spindle' if v.who == 'you' else ''
            self.who.setToolTip('')
            self.who.setAccessibleName(shown)
        if self.who.text() != shown:
            self.who.setText(shown)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_who()

    def repaint_thumb(self):
        """The cover is a picture of its own: drawn with the request, and again when covers land or go."""
        v = self.view
        if v is not None:
            self._paint_thumb(self.ctx.thumbs.image(v.art_key) if self.ctx.thumbs else None, v)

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
        self.head_row = QWidget()
        head = hbox(self.head_row, spacing=self.HEAD_SPACING)
        self.mini_cover = CoverView(ctx.session, ctx.atmosphere, motion=False, shadow=False, radius=0.1)
        self.mini_cover.setFixedSize(54, 54)
        head.addWidget(self.mini_cover)
        song = vbox(spacing=0)
        self.song = ElidedLabel('song')
        self.song.setFont(fonts.font('song', 17))
        self.song.setText('Nothing playing')
        self.song_sub = PlayingLine(tokens)
        song.addWidget(self.song)
        song.addWidget(self.song_sub)
        head.addLayout(song)
        self.progress = Progress(tokens, caption=False, compact=True)
        self.progress.setMaximumWidth(self.BAR_WIDTH)
        head.addSpacing(18)
        head.addWidget(self.progress)
        head.addStretch(1)
        # Twitch and delivery; whether requests are taken is in the controls right below.
        self.signals = SignalLine(tokens, keys=('twitch', 'delivery'))
        head.addWidget(self.signals)
        left.addWidget(self.head_row)
        # Request controls, by purpose: taking requests, sending them, clearing the waiting ones,
        # and moderation. Each pair shows its state in words beside the one button that changes it.
        self.controls_row, controls = flow_row(spacing=self.CONTROLS_SPACING)
        intake_group, intake = self._group('Taking requests')
        self.intake_state = text('', 'body_strong')
        self.intake_button = button('Pause requests', tip='Stop taking new requests. Waiting ones still go out.')
        self.intake_button.clicked.connect(lambda: ctx.set_intake_open(not ctx.settings.requests_enabled))
        intake.addWidget(self.intake_state)
        intake.addWidget(self.intake_button)
        sending_group, sending = self._group('Sending')
        self.sending_state = text('', 'body_strong')
        self.sending_button = button('Pause sending', tip='Stop sending waiting requests to the music service. '
                                                          'New requests are still taken.')
        self.sending_button.clicked.connect(lambda: ctx.set_sending(not ctx.settings.native_queue_enabled))
        sending.addWidget(self.sending_state)
        sending.addWidget(self.sending_button)
        self.clear_button = button('Clear waiting…', tip='Remove requests that have not been sent yet. You see '
                                                         'them listed and confirm first. Nothing already sent, '
                                                         'being sent or uncertain is touched.')
        self.clear_button.clicked.connect(lambda: ctx.clear_waiting())
        self.blocklist_button = button('Blocklist', icon='shield', kind='quiet',
                                       tip='Open Settings, Blocklist: artists, songs and viewers whose requests '
                                           'are not taken.')
        self.blocklist_button.setAccessibleName('Open the blocklist in Settings')
        self.blocklist_button.clicked.connect(self._open_blocklist)
        for w in (intake_group, sending_group, self.clear_button, self.blocklist_button):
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
        self.source_filter = 'all'
        self.status_filter = 'all'
        self.filter_button = button('Filter', kind='quiet',
                                    tip='Show requests from one source (Twitch chat, added by you, Channel '
                                        'Points) or in one state.')
        self.filter_menu = QMenu(self.filter_button)
        self.filter_menu.setToolTipsVisible(True)
        self.filter_button.setMenu(self.filter_menu)
        self.filter_menu.aboutToShow.connect(self._fill_filter_menu)
        tabs.addWidget(self.filter_button)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a request or a viewer')
        self.search.setAccessibleName('Find a request or a viewer')
        self.search.setFont(fonts.font('body'))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(230)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(lambda _t: self.refresh())
        glass = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        icons.give(glass, 'search', 0.55, role='plain')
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
        self.inspector.setMinimumWidth(320)     # inside its scroll area (340-440), room left for the bar
        # Channel Points redemptions that need the streamer: one line under the inspector, shown in
        # its place on request (hidden while Channel Points are off and nothing needs attention).
        right = vbox(spacing=8)
        # On a short window the Inspector's journey and actions need more height than the column
        # has; they scroll inside the panel's place instead of being drawn over each other. The
        # scroll area follows the Inspector's own visibility (Channel Points shows in its place).
        self.inspector_scroll = QScrollArea()
        self.inspector_scroll.setWidget(self.inspector)
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_scroll.setMinimumWidth(340)
        self.inspector_scroll.setMaximumWidth(440)
        clear_scroll(self.inspector_scroll)
        self.inspector.installEventFilter(self)
        right.addWidget(self.inspector_scroll, 1)
        self.points_attention = PointsAttention(ctx, companion=self.inspector)
        right.addWidget(self.points_attention)
        outer.addLayout(right)
        self.table.selected.connect(lambda _v: self.points_attention.collapse())   # the request's details again
        self.table.selected.connect(self.inspector.show_view)
        self.current_tab = 'next'
        self.tab_buttons['next'].setChecked(True)
        self.tab_buttons['held'].setVisible(False)
        # When a row of controls would wrap, it gives way in place instead (see _fit_rows), so a
        # 1100x700 window keeps the request list and both Delivery buttons on screen.
        self._controls_compact = None
        self._controls_said = None      # what set_controls last showed, while the words still measure the same
        self._diag_compact = None
        self.head_row.installEventFilter(self)
        self.controls_row.installEventFilter(self)
        self._diag_row.installEventFilter(self)

    RULES_MIN_HEIGHT = 820
    HEAD_SPACING = 16
    BAR_WIDTH, BAR_LEAST = 240, 80      # the playing song's progress bar
    SONG_LEAST = 220                    # the playing title keeps this much before the strip shortens
    CONTROLS_SPACING = 22
    GROUP_SPACING = 10

    @staticmethod
    def _group(name):
        holder = QWidget()
        holder.setAccessibleName(name)
        row = hbox(holder, spacing=StudioPage.GROUP_SPACING)
        return holder, row

    @staticmethod
    def _full_width(btn, label):
        """A button's width with its words, also while it shows only its icon."""
        width = btn.sizeHint().width()
        return width if btn.text().strip() else width + QFontMetrics(btn.font()).horizontalAdvance(' ' + label)

    @staticmethod
    def _show_words(btn, label, on):
        want = ' ' + label if on else ''
        if btn.text() != want:
            btn.setText(want)

    def _fit_head(self):
        """The playing song shares its row with the status strip. The strip's room is set aside first
        (whole sentences when there is room for both, short names otherwise, and what needs the owner
        in words for as long as possible); the title and artist get the rest and end with an
        ellipsis. The progress bar takes only what the title leaves, or leaves the row."""
        width = self.head_row.contentsRect().width()
        if width <= 0:
            return
        room = width - self.mini_cover.width() - 2 * self.HEAD_SPACING - 18 - self.HEAD_SPACING
        song = max(self.song.sizeHint().width(), self.song_sub.sizeHint().width())
        least = min(song, self.SONG_LEAST)
        widths = self.signals.reserved_widths()
        strip = next((w for w in widths if w <= room - least), widths[-1])
        # Exactly that room: asking for its whole sentences, it would squeeze a short title out.
        self.signals.setFixedWidth(min(strip, max(0, room)))
        bar = room - strip - song - self.HEAD_SPACING
        self.progress.setVisible(bar >= self.BAR_LEAST)
        self.progress.setFixedWidth(max(self.BAR_LEAST, min(self.BAR_WIDTH, bar)))

    def _fit_controls(self):
        """Narrow windows: the state words step aside (each button still names what it changes, and
        its tooltip and description say the state) and the Blocklist link keeps only its shield, so
        the controls stay on one line instead of pushing the list down."""
        avail = self.controls_row.contentsRect().width()
        if avail <= 0:
            return
        inner = self.GROUP_SPACING
        need = (self.intake_state.sizeHint().width() + inner + self.intake_button.sizeHint().width()
                + self.sending_state.sizeHint().width() + inner + self.sending_button.sizeHint().width()
                + self.clear_button.sizeHint().width() + self._full_width(self.blocklist_button, 'Blocklist')
                + 3 * self.CONTROLS_SPACING)
        compact = need > avail
        if compact == self._controls_compact:
            return
        self._controls_compact = compact
        self.intake_state.setVisible(not compact)
        self.sending_state.setVisible(not compact)
        self._show_words(self.blocklist_button, 'Blocklist', not compact)

    def _fit_diag(self):
        """Inspect and attempt records show only their icons when both would not fit on one line."""
        avail = self._diag_row.contentsRect().width()
        if avail <= 0:
            return
        shown = [(b, label) for b, label in ((self.inspect_button, 'Inspect Apple Music'),
                                             (self.records_button, 'Open attempt records')) if not b.isHidden()]
        need = sum(self._full_width(b, label) for b, label in shown) + 8 * max(0, len(shown) - 1)
        compact = need > avail
        if compact != self._diag_compact:
            self._diag_compact = compact
            for b, label in shown:
                self._show_words(b, label, not compact)
        # The box layout never asks a wrapping row for its height, so it is reserved here, or a
        # short window clips a button.
        need = self._diag_flow.heightForWidth(max(1, self._diag_row.width()))
        if need > 0 and need != self._diag_row.minimumHeight():
            self._diag_row.setMinimumHeight(need)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._controls_said = None      # the same words may take another width now

    def _fit_rows(self):
        self._fit_head()
        self._fit_controls()
        self._fit_diag()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and obj in (self.head_row, self.controls_row, self._diag_row):
            self._fit_rows()
        elif event.type() == QEvent.Type.LayoutRequest and obj is self.head_row:
            self._fit_head()             # the strip or the song has other words now
        elif obj is getattr(self, 'inspector', None) and event.type() in (QEvent.Type.ShowToParent,
                                                                          QEvent.Type.HideToParent):
            self.inspector_scroll.setVisible(event.type() == QEvent.Type.ShowToParent)
        return super().eventFilter(obj, event)

    def _open_blocklist(self):
        show = getattr(self.ctx, 'show_settings_section', None)
        if callable(show):
            show('blocklist')

    # ------------------------------------------------------------------ filters

    def _points_ids(self):
        read = getattr(self.ctx, 'points_request_ids', None)
        return read() if callable(read) else None

    def _fill_filter_menu(self):
        """Built when opened, from what is readable now: Channel Points is offered only when its
        ledger can be read, and the status choices only on Up next (the other tabs are a status)."""
        menu = self.filter_menu
        menu.clear()
        player = self.ctx.player_name() if hasattr(self.ctx, 'player_name') else 'Apple Music'
        points = self._points_ids()
        menu.addSection('From')
        group = QActionGroup(menu)
        for key, label in requests_data.SOURCES:
            if key == 'points' and points is None:
                continue
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(key == self.source_filter)
            group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self.set_filters(source=k))
        if self.current_tab == 'next':
            menu.addSection('Status')
            group = QActionGroup(menu)
            for key, _label in requests_data.STATUS_GROUPS:
                act = menu.addAction(requests_data.status_group_label(key, player))
                act.setCheckable(True)
                act.setChecked(key == self.status_filter)
                group.addAction(act)
                act.triggered.connect(lambda _=False, k=key: self.set_filters(status=k))
        menu.addSeparator()
        clear = menu.addAction('Show everything')
        clear.setEnabled(self.source_filter != 'all' or self.status_filter != 'all')
        clear.triggered.connect(lambda: self.set_filters(source='all', status='all'))

    def set_filters(self, source=None, status=None):
        if source is not None:
            self.source_filter = source
        if status is not None:
            self.status_filter = status
        self._label_filter_button()
        self.refresh()

    def _label_filter_button(self):
        player = self.ctx.player_name() if hasattr(self.ctx, 'player_name') else 'Apple Music'
        parts = []
        if self.source_filter != 'all':
            parts.append(dict(requests_data.SOURCES)[self.source_filter])
        if self.status_filter != 'all' and self.current_tab == 'next':
            parts.append(requests_data.status_group_label(self.status_filter, player))
        shown = 'Filter: ' + ', '.join(parts) if parts else 'Filter'
        if self.filter_button.text().strip() != shown:
            self.filter_button.setText(shown)
        self.filter_button.setAccessibleName('Filter requests: ' + (', '.join(parts) if parts else 'showing everything'))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # On a short window the explanations give way (the rules are in Settings, the order note is
        # general), so the table and Delivery keep whole lines instead of overlapping.
        roomy = self.height() >= self.RULES_MIN_HEIGHT
        self.rules_box.setVisible(roomy)
        self.foot.setVisible(roomy)
        self._fit_rows()

    def _tab(self, key):
        self.current_tab = key
        self.stack.setCurrentIndex(1 if key == 'chat' else 0)
        self.refresh()

    def show_apple_diagnostics(self, shown: bool):
        self.inspect_button.setVisible(shown)
        self._diag_compact = None
        self._fit_diag()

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
        self.filter_button.setVisible(self.current_tab != 'chat')
        self._label_filter_button()
        if self.current_tab == 'chat':
            entries = [e for e in chat if not query or query in e['who'].lower() or query in e['message'].lower()]
            self.chat_full.model_.set_entries(entries)
            # The request beside the chat, and the list behind it, stay true: what changed shows, and a
            # request that was deleted goes. No other request joins the list until its tab is back.
            now = {v.id: v for v in (*everything_past, *active)}
            self.table.set_views([now[v.id] for v in self.table.model_.views if v.id in now])
        else:
            player = ctx.player_name() if hasattr(ctx, 'player_name') else 'Apple Music'
            status = self.status_filter if self.current_tab == 'next' else 'all'
            points = self._points_ids() if self.source_filter != 'all' else None
            narrowed = requests_data.filter_requests(sets[self.current_tab], self.source_filter, status, points)
            views = [v for v in narrowed if matches(v)]
            had_focus = self.table.hasFocus()
            self.table.set_views(views)
            self.table.setVisible(bool(views))
            if had_focus and not views:
                self.search.setFocus(Qt.FocusReason.OtherFocusReason)   # focus never falls out of the page
            settings = getattr(ctx, 'settings', None)
            empty = requests_data.studio_empty_text(
                self.current_tab, source=self.source_filter, status=status, query=self.search.text().strip(),
                tab_has_rows=bool(sets[self.current_tab]), filtered_has_rows=bool(narrowed), player=player,
                intake_open=getattr(settings, 'requests_enabled', True),
                sending_on=getattr(settings, 'native_queue_enabled', True), how=ctx.how_viewers_request() if hasattr(ctx, 'how_viewers_request')
                else how_viewers_request(settings))
            if group != 'all' and self.current_tab in ('played', 'removed') and not sets[self.current_tab]:
                empty = HISTORY_EMPTY[group][self.current_tab]
            self.empty.setText(empty)
            self.empty.setVisible(not views)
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

    def lines_deleted(self):
        """Replies and delivery steps were deleted: no list or row keeps their words, on screen or not."""
        for chat in (self.chat, self.chat_full):
            chat.model_.set_entries(chat.model_.entries)
        self._refresh_delivery()

    def _refresh_delivery(self):
        ctx = self.ctx
        self.mode.setText(ctx.delivery_mode_text())
        steps = ctx.delivery_steps()[:len(self.step_rows)]
        self.steps_empty.setVisible(not steps)
        for i, row in enumerate(self.step_rows):
            row.set_step(*(steps[i] if i < len(steps) else ('', '', '')))       # hidden: keeps no words
            row.setVisible(i < len(steps))
        rules = list(ctx.rules_summary())
        if rules == getattr(self, '_rules_shown', None):
            return                                # unchanged: keep the rows that are there
        self._rules_shown = rules
        while self.rules.count():
            item = self.rules.takeAt(0)
            widget = item.widget()
            if widget is not None:
                discard(widget)
        for name, value in rules:
            row = QWidget()
            line = hbox(row)
            line.addWidget(text(name, 'small', 'muted'))
            line.addStretch(1)
            line.addWidget(text(value, 'small'))
            self.rules.addWidget(row)

    def set_controls(self, intake_open: bool, sending_on: bool, waiting: int, player: str) -> None:
        """Show whether requests are taken and sent, and how many could be cleared."""
        told = (intake_open, sending_on, waiting, player)
        if told == self._controls_said:
            return                             # the same again, as at almost every redraw of the queue
        self._controls_said = told
        self.intake_state.setText('Taking requests' if intake_open else 'Requests paused')
        tone = 'ok' if intake_open else 'wait'
        if self.intake_state.property('tone') != tone:
            self.intake_state.setProperty('tone', tone)
            self.intake_state.style().unpolish(self.intake_state)    # a changed property needs a repolish
            self.intake_state.style().polish(self.intake_state)
        self.intake_button.setText('Pause requests' if intake_open else 'Open requests')
        self.intake_button.setAccessibleName(self.intake_button.text())
        self.intake_button.setAccessibleDescription(self.intake_state.text())
        self.intake_button.setToolTip(self.intake_state.text() + '. ' + (
            'Stop taking new requests. Waiting ones still go out.' if intake_open else
            'Take new requests from chat again.'))
        self.sending_state.setText('Sending on' if sending_on else 'Sending paused')
        tone = 'ok' if sending_on else 'wait'
        if self.sending_state.property('tone') != tone:
            self.sending_state.setProperty('tone', tone)
            self.sending_state.style().unpolish(self.sending_state)
            self.sending_state.style().polish(self.sending_state)
        # Short words keep the controls on one line at the minimum width; the player is named in the
        # accessible name and the tooltip.
        self.sending_button.setText('Pause sending' if sending_on else 'Resume sending')
        self.sending_button.setAccessibleName('Pause sending' if sending_on else f'Resume sending to {player}')
        self.sending_button.setAccessibleDescription(self.sending_state.text())
        self.sending_button.setToolTip(self.sending_state.text() + '. ' + (
            f'Stop sending waiting requests to {player}. New requests are still taken.'
            if sending_on else f'Send waiting requests to {player} again.'))
        self.clear_button.setEnabled(waiting > 0)
        self.clear_button.setText(f'Clear {waiting} waiting…' if waiting else 'Clear waiting…')
        self.clear_button.setAccessibleName(self.clear_button.text())
        self.clear_button.setToolTip(f'Remove the {waiting} request{"s" if waiting != 1 else ""} not sent to {player} '
                                     'yet. You see them listed and confirm first. Requests already sent, being sent '
                                     'or uncertain are never touched.' if waiting else
                                     f'No request is waiting to be sent to {player}.')
        self._controls_compact = None          # the words changed width: measure again
        self._fit_controls()
        self._fit_head()                       # and so may the status strip's

    def set_song(self, track, attribution):
        if track is None:
            self.song.setText('Nothing playing')
            self.song_sub.show_line('')
            self._fit_head()
            return
        self.song.setText(track.title)
        self.song_sub.show_line(track.artist, attribution.who if attribution.kind == 'viewer' else
                                'you' if attribution.kind == 'you' else '')
        self._fit_head()
