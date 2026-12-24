"""Activity and Stats pages."""
from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QListView, QSizePolicy, QStyledItemDelegate,
                               QWidget)

from . import data as requests_data, fonts, icons, theme
from .atmosphere import qcolor
from .now import ACTIVITY_ICONS, friendly
from .theme import TEXT
from .widgets import Panel, Segmented, button, hbox, rule, text, tone_color, vbox

ROLE = Qt.ItemDataRole.UserRole + 7


APPLE_FOOTNOTE = ('“Confirmed” means Spindle read the song in Apple Music’s Playing Next after placing it; '
                  '“seen playing” means Spindle then saw it play. “Marked played by you” is your decision, not '
                  'something Spindle saw. Requests refused in chat are not stored, so they are not counted. '
                  'Requests you add yourself are not counted as viewers.')


def other_footnote(name: str) -> str:
    return (f'Counts for {name} only. {name} only accepts adds, so its requests are never counted as confirmed, '
            'and a matching song seen playing is not proof the request played. “Marked played by you” is your '
            'decision. Requests refused in chat are not stored, so they are not counted. Requests you add '
            'yourself are not counted as viewers.')


class ActivityModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []

        self.resets = 0

    def set_entries(self, entries):
        """New lines are inserted at the top and old ones dropped at the end, in place: the list
        is not reset (and its scroll position kept) as activity comes in."""
        entries = list(entries)
        plan = requests_data.diff_rows([id(e) for e in self.entries], [id(e) for e in entries])
        if plan is None:
            self.beginResetModel()
            self.entries = entries
            self.endResetModel()
            self.resets += 1
            return
        removed, inserted = plan
        work = list(self.entries)
        self.entries = work
        for first, last in reversed(requests_data.runs(removed)):
            self.beginRemoveRows(QModelIndex(), first, last)
            del work[first:last + 1]
            self.endRemoveRows()
        for first, last in requests_data.runs(inserted):
            self.beginInsertRows(QModelIndex(), first, last)
            work[first:first] = entries[first:last + 1]
            self.endInsertRows()
        self.entries = entries

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        when, message, kind = self.entries[index.row()]
        if role == ROLE:
            return self.entries[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            shown = requests_data.activity_kind(message, kind)
            return f'{when}, {requests_data.ACTIVITY_KINDS[shown]}: {friendly(message)}'
        return None


KIND_TONE = {'attention': 'bad', 'confirmed': 'ok', 'owner': 'accent'}
KIND_ICON = dict(ACTIVITY_ICONS, owner='resolve')


class ActivityDelegate(QStyledItemDelegate):
    """Time, an icon and the kind in words (never colour alone), then the backend's own sentence."""

    KIND_WIDTH = 104

    def __init__(self, view, tokens):
        super().__init__(view)
        self.view, self.tokens = view, tokens
        self.fm = QFontMetrics(fonts.font('body'))
        self._lines, self._measured = {}, 0      # hash of a message -> its lines at that width (no words kept)

    def _text_left(self):
        return 84 + self.KIND_WIDTH

    def sizeHint(self, option, index):
        when, message, kind = index.data(ROLE)
        width = max(200, self.view.viewport().width() - self._text_left() - 6)
        # Qt asks for every row again whenever the album's colours change. Lines that left the list go in time.
        if width != self._measured or len(self._lines) > 2 * index.model().rowCount() + 64:
            self._lines, self._measured = {}, width
        key = hash(message)
        lines = self._lines.get(key)
        if lines is None:
            # Measured as it is painted, wrapped between words: a row one line short drops the sentence's end.
            wrapped = self.fm.boundingRect(QRect(0, 0, width, 4000), int(Qt.TextFlag.TextWordWrap), friendly(message))
            lines = self._lines[key] = min(4, max(1, -(-wrapped.height() // self.fm.lineSpacing())))
        return QSize(width, lines * self.fm.lineSpacing() + 18)

    def paint(self, p, option, index):
        when, message, kind = index.data(ROLE)
        message = friendly(message)
        kind = requests_data.activity_kind(message, kind)
        tk = self.tokens()
        r = QRectF(option.rect)
        line = self.fm.lineSpacing()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(fonts.font('number_small'))
        p.setPen(qcolor(tk.muted))
        p.drawText(QRectF(r.left(), r.top() + 8, 50, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   when)
        color = tone_color(tk, KIND_TONE.get(kind, 'muted'))
        icons.paint(p, KIND_ICON.get(kind, 'activity'), QRectF(r.left() + 56, r.top() + 8 + (line - 15) / 2, 15, 15),
                    color, 1.4)
        p.setFont(fonts.font('caption'))
        p.setPen(color if kind in KIND_TONE else qcolor(tk.muted))
        label = requests_data.ACTIVITY_KINDS[kind]
        p.drawText(QRectF(r.left() + 80, r.top() + 8, self.KIND_WIDTH - 8, line),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, self.KIND_WIDTH - 8))
        left = r.left() + self._text_left()
        p.setFont(fonts.font('body'))
        p.setPen(qcolor(theme.ink(0.94, tk)))
        p.drawText(QRectF(left, r.top() + 8, r.width() - self._text_left() - 6, r.height() - 10),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), message)
        p.setPen(QPen(qcolor(theme.line(0.06, tk)), 1))
        lift = QPointF(0, theme.rule_lift(tk))
        p.drawLine(r.bottomLeft() - lift, r.bottomRight() - lift)
        p.restore()


class ActivityPage(QWidget):
    FILTERS = requests_data.ACTIVITY_FILTERS

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = hbox(self, (40, 30, 36, 28), 32)
        left = vbox(spacing=10)
        left.addWidget(text('Activity', 'page'))
        left.addWidget(text('What Spindle has done since it opened, newest first. Each line says what kind of '
                            'event it was. Kept on this PC only; nothing is uploaded.', 'small', 'muted', wrap=True))
        left.addSpacing(8)
        self.filter = Segmented(self.FILTERS, 'all', 'Show')
        self.filter.changed.connect(lambda _v: self.refresh())
        # Its own height whatever the page has to spare: with no list to take the room, it was stretched.
        self.filter.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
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
        # Row heights follow the width (wrapped lines): lay the rows out again when it changes.
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setAccessibleName('Activity')
        left.addWidget(self.list, 1)
        self.empty = text('Nothing yet. Requests, deliveries and anything that needs you will be listed here.',
                          'small', 'muted', wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        left.addWidget(self.empty, 1)       # in the list's place: the spare room is under its words
        outer.addLayout(left, 1)
        side = Panel()
        side.setMaximumWidth(380)
        side.setMinimumWidth(300)
        col = vbox(side, (22, 22, 22, 22), 10)
        col.addWidget(text('Diagnostics', 'body_strong'))
        self.inspect_note = text('Inspect Apple Music saves a read-only, privacy-redacted report of its controls, so '
                                 'delivery problems can be diagnosed. It never changes playback and nothing is uploaded.',
                                 'small', 'muted', wrap=True)
        col.addWidget(self.inspect_note)
        self.inspect_button = button('Inspect Apple Music', icon='inspect')
        self.folder_button = button('Open diagnostics folder', icon='folder')
        col.addWidget(self.inspect_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.provider_box = vbox(spacing=0)       # provider diagnostics (only while another provider is active)
        col.addLayout(self.provider_box)
        col.addWidget(self.folder_button, 0, Qt.AlignmentFlag.AlignLeft)
        col.addSpacing(10)
        col.addWidget(rule())
        col.addSpacing(10)
        col.addWidget(text('Tonight so far', 'body_strong'))
        # The session's numbers, each named for what it means; the same counts as Stats.
        self.recap = QWidget()
        grid = QGridLayout(self.recap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        self.recap_rows = {}
        for i, key in enumerate(('received', 'requesters', 'delivered', 'played', 'owner_played', 'removed')):
            name = text('', 'small', 'muted', wrap=True)
            value = text('', 'number_small', None)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name, i, 0)
            grid.addWidget(value, i, 1)
            self.recap_rows[key] = (name, value)
        col.addWidget(self.recap)
        self.recap_note = text('', 'caption', 'faint', wrap=True)
        col.addWidget(self.recap_note)
        col.addStretch(1)
        outer.addWidget(side)

    def show_apple_diagnostics(self, shown: bool):
        self.inspect_note.setVisible(shown)
        self.inspect_button.setVisible(shown)

    def set_provider_panel(self, panel):
        self.provider_box.addWidget(panel)

    EMPTY = {'all': 'Nothing yet. Requests, deliveries and anything that needs you will be listed here.',
             'requests': 'No requests have arrived since Spindle opened.',
             'delivery': 'Nothing has been placed, accepted or seen playing since Spindle opened.',
             'owner': 'You have not marked, removed or cleared any request since Spindle opened.',
             'attention': 'Nothing has needed you since Spindle opened.'}

    def refresh(self):
        entries = self.ctx.activity_entries()
        mode = self.filter.value() or 'all'
        if mode != 'all':
            entries = [e for e in entries
                       if requests_data.activity_matches(mode, requests_data.activity_kind(e[1], e[2]))]
        self.model.set_entries(entries)
        self.list.setVisible(bool(entries))
        self.empty.setText(self.EMPTY.get(mode, self.EMPTY['all']))
        self.empty.setVisible(not entries)
        self._recap()

    def _recap(self):
        name = getattr(self.ctx, 'player_name', lambda: 'Apple Music')()
        read = getattr(self.ctx, 'stats_for', None)
        stats = read('This session') if callable(read) else None
        apple = name == 'Apple Music'
        rows = {
            'received': ("Taken into Spindle's line", 'received'),
            'requesters': ('Viewers who requested', 'requesters'),
            'delivered': (('Confirmed in Apple Music', 'confirmed') if apple else
                          (f'Accepted by {name} (not proof)', 'accepted')),
            'played': (('Seen playing by Spindle', 'seen_played') if apple else
                       ('Matching song seen (not proof)', 'observed')),
            'owner_played': ('Marked played by you', 'owner_played'),
            'removed': ('Removed in Spindle', 'removed'),
        }
        known = stats is not None and stats.available
        for key, (label, field_) in rows.items():
            name_label, value = self.recap_rows[key]
            name_label.setText(label)
            value.setText(requests_data.number_text(getattr(stats, field_) if known else None))
        self.recap_note.setText(f'{name} only, this session.' if known else
                                'The request history could not be read just now: the numbers are unknown, not zero.')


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
        rows = len(self.items) * (QFontMetrics(fonts.font('body')).height() + 20)
        self.setMinimumHeight(max(200, QFontMetrics(fonts.font('body_strong')).height() + 12 + rows))
        self.setAccessibleName(self.title + ': ' + (', '.join(f'{a} {n}' for a, n in self.items) or self.empty))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        p.setFont(fonts.font('body_strong'))
        p.setPen(qcolor(theme.ink(1.0, tk)))
        title_h = p.fontMetrics().height()
        p.drawText(QRectF(0, 0, self.width(), title_h), Qt.AlignmentFlag.AlignLeft, self.title)
        if not self.items:
            p.setFont(fonts.font('small'))
            p.setPen(qcolor(tk.muted))
            p.drawText(QRectF(0, 30, self.width(), 40), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), self.empty)
            p.end()
            return
        top = max(n for _, n in self.items) or 1
        line = QFontMetrics(fonts.font('body')).height()
        y = title_h + 12
        for name, n in self.items:
            # Name and count share one baseline; the bar sits under both.
            p.setFont(fonts.font('body'))
            p.setPen(qcolor(theme.ink(0.94, tk)))
            p.drawText(QRectF(0, y, self.width() - 56, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                       p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, self.width() - 56))
            p.setFont(fonts.font('number', 17, 500))
            p.setPen(qcolor(theme.ink(0.94, tk)))
            p.drawText(QRectF(self.width() - 52, y, 52, line), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                       str(n))
            p.setPen(Qt.PenStyle.NoPen)
            if tk.high_contrast:        # a thick bar on a thin line: the length is a shape, not a shade
                p.setBrush(qcolor(tk.hair))
                p.drawRect(QRectF(0, y + line + 6, self.width(), 1))
                p.setBrush(qcolor(tk.accent))
                p.drawRect(QRectF(0, y + line + 4, max(4, self.width() * n / top), 5))
                y += line + 20
                continue
            p.setBrush(qcolor(TEXT, 0.10))
            p.drawRoundedRect(QRectF(0, y + line + 4, self.width(), 3), 1.5, 1.5)
            p.setBrush(qcolor(tk.accent, 0.85))
            p.drawRoundedRect(QRectF(0, y + line + 4, max(4, self.width() * n / top), 3), 1.5, 1.5)
            y += line + 20
        p.end()


class StatsPage(QWidget):
    """Counts from the request history, grouped by what they mean (requests, delivery, playback,
    your decisions) and kept per provider: Apple Music and another provider are never added
    together. A number that cannot be known is a dash, never 0."""

    KEYS = ('received', 'requesters', 'confirmed', 'accepted', 'seen_played', 'observed', 'expired',
            'owner_played', 'removed')
    # Each number keeps its place: the group it belongs to and its order there.
    PLACES = (('received', 'requesters'), ('accepted', 'confirmed'), ('seen_played', 'observed', 'expired'),
              ('owner_played', 'removed'))

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        tokens = ctx.tokens
        outer = vbox(self, (40, 30, 40, 28), 12)
        head = hbox()
        title = vbox(spacing=4)
        title.addWidget(text('Stats', 'page'))
        self.subtitle = text("Counted from Spindle's request history on this PC.", 'small', 'muted')
        title.addWidget(self.subtitle)
        head.addLayout(title)
        head.addStretch(1)
        # Which provider's counts: offered only when more than one has requests in the window.
        self.provider_holder = QWidget()
        self.provider_row = hbox(self.provider_holder, spacing=0)
        self.provider_choice = None
        self._providers = ()
        self.provider = ''
        head.addWidget(self.provider_holder, 0, Qt.AlignmentFlag.AlignBottom)
        head.addSpacing(12)
        self.window_choice = Segmented((('This session', 'This session'), ('Last 7 days', 'Last 7 days'),
                                        ('All time', 'All time')), 'This session', 'Time window')
        self.window_choice.changed.connect(lambda _v: self.refresh())
        head.addWidget(self.window_choice, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(head)
        outer.addSpacing(14)
        groups = hbox(spacing=28)
        self.values = {}
        self.captions = {}
        self.cells = {}
        self.group_titles = []
        self.group_boxes = []
        for _ in range(4):
            box = QWidget()
            col = vbox(box, spacing=6)
            heading = text('', 'body_strong')
            col.addWidget(heading)
            self.group_titles.append(heading)
            self.group_boxes.append(col)
            groups.addWidget(box, 1, Qt.AlignmentFlag.AlignTop)
        for key in (k for place in self.PLACES for k in place):
            cell = QWidget()
            cell_col = vbox(cell, spacing=0)
            value = text('0', 'number', None)
            value.setFont(fonts.font('number', 38, 400))
            caption = text('', 'small', 'muted', wrap=True)
            cell_col.addWidget(value)
            cell_col.addWidget(caption)
            self.values[key], self.captions[key], self.cells[key] = value, caption, cell
            group = next(i for i, place in enumerate(self.PLACES) if key in place)
            self.group_boxes[group].addWidget(cell)
        for col in self.group_boxes:
            col.addStretch(1)
        outer.addLayout(groups)
        self.state_note = text('', 'small', 'wait', wrap=True)
        self.state_note.hide()
        outer.addWidget(self.state_note)
        outer.addSpacing(10)
        outer.addWidget(rule())
        outer.addSpacing(14)
        lists = hbox(spacing=48)
        self.artists = Bars(tokens, 'Most requested artists', 'No requests in this time window.')
        self.requesters = Bars(tokens, 'Most active requesters', 'No viewer requests in this time window.')
        lists.addWidget(self.artists, 1)
        lists.addWidget(self.requesters, 1)
        outer.addLayout(lists, 1)
        self.footnote = text(APPLE_FOOTNOTE, 'caption', 'faint', wrap=True)
        outer.addWidget(self.footnote)

    def _player(self, provider):
        from ..providers.session import display_name
        return display_name(provider) if provider else 'Apple Music'

    def _sync_providers(self, window):
        """The provider choice: shown only when the window holds requests of more than one provider.
        It starts on the active provider, and follows it when that changes."""
        active = getattr(self.ctx, 'active_provider', lambda: 'apple_music')()
        read = getattr(self.ctx, 'providers_with_history', None)
        providers = tuple(read(window)) if callable(read) else ()
        if active not in providers:
            providers = tuple(sorted(set(providers) | {active}, key=lambda p: (p != 'apple_music', p)))
        if providers != self._providers:
            self._providers = providers
            if self.provider_choice is not None:
                self.provider_choice.setParent(None)
                self.provider_choice.deleteLater()
            self.provider_choice = Segmented([(p, self._player(p)) for p in providers], active, 'Provider')
            self.provider_choice.changed.connect(lambda _v: self.refresh())
            self.provider_row.addWidget(self.provider_choice)
        if getattr(self, '_active_seen', None) != active:
            self._active_seen = active          # a provider switch shows the new provider's counts
            self.provider_choice.set(active)
        self.provider_holder.setVisible(len(providers) > 1)
        return self.provider_choice.value() or active

    def refresh(self):
        window = self.window_choice.value()
        provider = self._sync_providers(window)
        self.provider = provider
        name = self._player(provider)
        apple = provider == 'apple_music'
        stats = self.ctx.stats_for(window, provider) if _takes_provider(self.ctx.stats_for) else \
            self.ctx.stats_for(window)
        groups = requests_data.stats_groups(stats, name, provider)
        shown = set()
        for (title, cells), heading, col in zip(groups, self.group_titles, self.group_boxes):
            heading.setText(title)
            for key, value, caption in cells:
                shown.add(key)
                self.values[key].setText(requests_data.number_text(value))
                self.values[key].setAccessibleName(f'{caption}: {"not available" if value is None else value}')
                self.captions[key].setText(caption)
        for key, cell in self.cells.items():
            cell.setVisible(key in shown)
        self.subtitle.setText(f"Counted from Spindle's request history on this PC, for {name}.")
        self.footnote.setText(APPLE_FOOTNOTE if apple else other_footnote(name))
        if not stats.available:
            self.state_note.setText('Spindle could not read its request history just now. The numbers are '
                                    'unknown, not zero; they come back on their own.')
            self.state_note.show()
            self.artists.empty = self.requesters.empty = 'The history could not be read just now.'
            self.artists.set_items([])
            self.requesters.set_items([])
            return
        self.state_note.hide()
        self.artists.empty = 'No requests in this time window.'
        self.requesters.empty = 'No viewer requests in this time window.'
        self.artists.set_items(stats.top_artists)
        self.requesters.set_items([('@' + n if n else 'Unknown', c) for n, c in stats.top_requesters])


def _takes_provider(read) -> bool:
    import inspect
    try:
        return len(inspect.signature(read).parameters) >= 2
    except (TypeError, ValueError):
        return False
