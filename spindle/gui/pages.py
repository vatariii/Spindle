"""Activity and Stats pages."""
from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyledItemDelegate, QWidget

from . import fonts, icons
from .atmosphere import qcolor
from .now import ACTIVITY_ICONS, friendly
from .theme import TEXT
from .widgets import Panel, Segmented, button, hbox, rule, text, tone_color, vbox

ROLE = Qt.ItemDataRole.UserRole + 7


class ActivityModel(QAbstractListModel):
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
        when, message, kind = self.entries[index.row()]
        if role == ROLE:
            return self.entries[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f'{when} {message}'
        return None


class ActivityDelegate(QStyledItemDelegate):
    def __init__(self, view, tokens):
        super().__init__(view)
        self.view, self.tokens = view, tokens
        self.fm = QFontMetrics(fonts.font('body'))

    def sizeHint(self, option, index):
        when, message, kind = index.data(ROLE)
        message = friendly(message)
        width = max(200, self.view.viewport().width() - 90)
        lines = min(4, max(1, -(-self.fm.horizontalAdvance(message) // width)))
        return QSize(width, lines * self.fm.lineSpacing() + 18)

    def paint(self, p, option, index):
        when, message, kind = index.data(ROLE)
        message = friendly(message)
        tk = self.tokens()
        r = QRectF(option.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(fonts.font('number_small'))
        p.setPen(qcolor(tk.faint))
        p.drawText(QRectF(r.left(), r.top() + 9, 50, 18), Qt.AlignmentFlag.AlignLeft, when)
        color = tone_color(tk, {'attention': 'bad', 'confirmed': 'ok'}.get(kind, 'muted'))
        icons.paint(p, ACTIVITY_ICONS.get(kind, 'activity'), QRectF(r.left() + 56, r.top() + 10, 15, 15), color, 1.4)
        p.setFont(fonts.font('body'))
        p.setPen(qcolor(TEXT, 0.9))
        p.drawText(QRectF(r.left() + 84, r.top() + 8, r.width() - 90, r.height() - 10),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), message)
        p.setPen(QPen(qcolor(TEXT, 0.06), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        p.restore()


class ActivityPage(QWidget):
    FILTERS = (('all', 'Everything'), ('requests', 'Requests'), ('attention', 'Needs attention'))

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = hbox(self, (40, 30, 36, 28), 32)
        left = vbox(spacing=10)
        left.addWidget(text('Activity', 'page'))
        left.addWidget(text('What Spindle has done since it opened. Kept on this PC only; nothing is uploaded.',
                            'small', 'muted', wrap=True))
        left.addSpacing(8)
        self.filter = Segmented(self.FILTERS, 'all', 'Show')
        self.filter.changed.connect(lambda _v: self.refresh())
        row = hbox()
        row.addWidget(self.filter)
        row.addStretch(1)
        left.addLayout(row)
        self.model = ActivityModel(self)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(ActivityDelegate(self.list, ctx.tokens))
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list.setUniformItemSizes(False)
        self.list.setAccessibleName('Activity')
        left.addWidget(self.list, 1)
        self.empty = text('Nothing yet. Requests, deliveries and anything that needs you will be listed here.',
                          'small', 'muted', wrap=True)
        left.addWidget(self.empty)
        outer.addLayout(left, 1)
        side = Panel()
        side.setMaximumWidth(380)
        side.setMinimumWidth(300)
        col = vbox(side, (22, 22, 22, 22), 10)
        col.addWidget(text('Diagnostics', 'body_strong'))
        col.addWidget(text('Inspect Apple Music saves a read-only, privacy-redacted report of its controls, so delivery '
                           'problems can be diagnosed. It never changes playback and nothing is uploaded.',
                           'small', 'muted', wrap=True))
        self.inspect_button = button('Inspect Apple Music', icon='inspect')
        self.folder_button = button('Open diagnostics folder', icon='folder')
        col.addWidget(self.inspect_button, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self.folder_button, 0, Qt.AlignmentFlag.AlignLeft)
        col.addSpacing(10)
        col.addWidget(rule())
        col.addSpacing(10)
        col.addWidget(text('Tonight so far', 'body_strong'))
        self.recap = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.recap)
        col.addStretch(1)
        outer.addWidget(side)

    def refresh(self):
        entries = self.ctx.activity_entries()
        mode = self.filter.value()
        if mode == 'requests':
            entries = [e for e in entries if e[2] in ('request', 'confirmed', 'playing')]
        elif mode == 'attention':
            entries = [e for e in entries if e[2] == 'attention']
        self.model.set_entries(entries)
        self.list.setVisible(bool(entries))
        self.empty.setVisible(not entries)
        self.recap.setText(self.ctx.recap_text())


class Bars(QWidget):
    """A short ranked list with proportional hairline bars."""

    def __init__(self, tokens, title, empty, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.title = title
        self.empty = empty
        self.items = []
        self.setMinimumHeight(200)

    def set_items(self, items):
        self.items = [(str(name or 'Unknown'), int(n)) for name, n in items]
        self.setAccessibleName(self.title + ': ' + (', '.join(f'{a} {n}' for a, n in self.items) or self.empty))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        p.setFont(fonts.font('body_strong'))
        p.setPen(qcolor(TEXT))
        p.drawText(QRectF(0, 0, self.width(), 22), Qt.AlignmentFlag.AlignLeft, self.title)
        if not self.items:
            p.setFont(fonts.font('small'))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(0, 30, self.width(), 40), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), self.empty)
            p.end()
            return
        top = max(n for _, n in self.items) or 1
        y = 34
        for name, n in self.items:
            p.setFont(fonts.font('body'))
            p.setPen(qcolor(TEXT, 0.9))
            p.drawText(QRectF(0, y, self.width() - 50, 20), Qt.AlignmentFlag.AlignLeft,
                       p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, self.width() - 50))
            p.setFont(fonts.font('number_small', 13))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(self.width() - 46, y, 46, 20), Qt.AlignmentFlag.AlignRight, str(n))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor(TEXT, 0.08))
            p.drawRoundedRect(QRectF(0, y + 23, self.width(), 3), 1.5, 1.5)
            p.setBrush(qcolor(tk.accent, 0.8))
            p.drawRoundedRect(QRectF(0, y + 23, max(4, self.width() * n / top), 3), 1.5, 1.5)
            y += 36
        p.end()


class StatsPage(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        tokens = ctx.tokens
        outer = vbox(self, (40, 30, 40, 28), 12)
        head = hbox()
        title = vbox(spacing=4)
        title.addWidget(text('Stats', 'page'))
        title.addWidget(text("Counted from Spindle's request history on this PC.", 'small', 'muted'))
        head.addLayout(title)
        head.addStretch(1)
        self.window_choice = Segmented((('This session', 'This session'), ('Last 7 days', 'Last 7 days'),
                                        ('All time', 'All time')), 'This session', 'Time window')
        self.window_choice.changed.connect(lambda _v: self.refresh())
        head.addWidget(self.window_choice, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(head)
        outer.addSpacing(18)
        numbers = hbox(spacing=0)
        self.values = {}
        for key, caption in (('received', 'requests received'), ('confirmed', 'confirmed in Apple Music'),
                             ('played', 'played'), ('removed', 'removed in Spindle'),
                             ('requesters', 'viewers requested songs')):
            cell = vbox(spacing=2)
            value = text('0', 'number', None)
            value.setFont(fonts.font('number', 44, 400))
            cell.addWidget(value)
            cell.addWidget(text(caption, 'small', 'muted'))
            numbers.addLayout(cell, 1)
            self.values[key] = value
        outer.addLayout(numbers)
        outer.addSpacing(14)
        outer.addWidget(rule())
        outer.addSpacing(14)
        lists = hbox(spacing=48)
        self.artists = Bars(tokens, 'Most requested artists', 'No requests in this time window.')
        self.requesters = Bars(tokens, 'Most active requesters', 'No viewer requests in this time window.')
        lists.addWidget(self.artists, 1)
        lists.addWidget(self.requesters, 1)
        outer.addLayout(lists, 1)
        outer.addWidget(text('“Confirmed” means Spindle read the song in Apple Music’s Playing Next after placing it. '
                             'Requests you add yourself are not counted as viewers.', 'caption', 'faint', wrap=True))

    def refresh(self):
        stats = self.ctx.stats_for(self.window_choice.value())
        for key, widget in self.values.items():
            widget.setText(str(getattr(stats, key)))
        self.artists.set_items(stats.top_artists)
        self.requesters.set_items([('@' + n if n else 'Unknown', c) for n, c in stats.top_requesters])
