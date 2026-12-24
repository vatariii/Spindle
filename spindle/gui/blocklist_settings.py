"""Settings: the blocklist (artists, songs and viewers whose requests are not taken).

The same rules moderators change with !block and !unblock in chat. Matching is exact after
normalising (spindle.policy), so the explanations here describe exactly what a rule catches.

The list is a Qt item model shown by a QListView, so 2,000 rules are 2,000 strings, not 2,000
widgets. The policy itself (spindle.policy.Blocklist) changes at once whatever is on screen; this
view only draws it, and only while it can be seen:

* a change from any thread (a moderator's !block in chat) marks the list stale and, if the list is
  on screen, asks for one update on the interface thread; changes that arrive together share it;
* while Settings (or the Blocklist group) is hidden nothing is redrawn: the list is brought up to
  date once, when it is shown again;
* an update changes only the rows that changed (inserted, removed or reworded runs), so the
  selection, the filter and the scroll position stay where they were. A very large change is
  drawn in one reset instead, and the selection and the top row are put back afterwards.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import (QAbstractListModel, QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QObject,
                            QPoint, QSize, Qt, QThread, QTimer, Signal)
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QLineEdit, QListView, QMenu, QWidget

from . import fonts
from .widgets import Segmented, button, hbox, plain_tip, text, vbox
from ..policy import KINDS, MAX_LABEL_CHARS, MAX_REASON_CHARS, BlocklistError, id_key, normalize, song_key

KIND_WORDS = {'artist': 'Artist', 'song': 'Song', 'viewer': 'Viewer'}
PLURALS = {'artist': 'artists', 'song': 'songs', 'viewer': 'viewers'}
PLACEHOLDERS = {'artist': 'Artist name, as the music service shows it',
                'song': 'Song title - artist',
                'viewer': 'Twitch name of a viewer who has chatted'}
EXPLAIN = ('Requests matching a rule are refused in chat, in the request box and for Channel Points, with the '
           'reason. An artist rule matches the whole artist or one of the names in a credit ("A & B", "feat. B"), '
           'never part of a word. A song rule matches the exact title and artist on any service. A viewer rule '
           'follows their Twitch account if they rename. A rule added later stops waiting requests before they are '
           'sent; songs already sent stay where they are. Your own requests follow artist and song rules too.')
MATCHING = ('Names are compared the way the blocklist matches them: capitals, accents on Latin letters and '
            'punctuation are ignored, so "Beyonce" finds "Beyoncé".')
# A change needing more than this many separate runs of rows is drawn as one reset (then the
# selection and the top row are put back): many small row moves cost more than one redraw.
MAX_RUNS = 64
_NORMALIZED_CACHE_LIMIT = 20_000
_DASH = re.compile(r'\s+[-—–]\s+')


def _sentence(phrase: str) -> str:
    """'artist Loud Band' -> 'Artist Loud Band' (str.capitalize would lower the name)."""
    return phrase[:1].upper() + phrase[1:]


def rule_line(rule) -> str:
    line = f'{KIND_WORDS[rule.kind]}: {rule.label}'
    extra = [x for x in (rule.reason, f'added by {rule.added_by}' if rule.added_by else '') if x]
    return line + (f'  ·  {"; ".join(extra)}' if extra else '')


def _sort_name(rule) -> str:
    # Artist and song keys are already the normalised name; a viewer's key is an account number.
    if rule.kind in ('artist', 'song') and rule.key and rule.key != id_key(rule.provider, rule.track_id):
        return rule.key
    return rule.label.casefold()


@dataclass(frozen=True)
class RuleRow:
    sort: tuple
    ident: tuple            # (kind, key, provider, track_id): which rule this is
    line: str
    rule: object


def make_row(rule) -> RuleRow:
    ident = (rule.kind, rule.key, rule.provider, rule.track_id)
    return RuleRow((KINDS.index(rule.kind), _sort_name(rule)) + ident, ident, rule_line(rule), rule)


class RuleModel(QAbstractListModel):
    """The rules shown, in order (artists, songs, viewers; then by name)."""

    IdentRole = Qt.ItemDataRole.UserRole
    RuleRole = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[RuleRow] = []
        self._index: dict | None = None
        self.resets = 0                 # whole-list redraws (tests and the benchmark read these)
        self.row_changes = 0            # runs of rows inserted, removed or reworded

    # Qt -----------------------------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return row.line
        if role == Qt.ItemDataRole.ToolTipRole:
            return plain_tip(row.line)
        if role == self.IdentRole:
            return row.ident
        if role == self.RuleRole:
            return row.rule
        return None

    # Reading --------------------------------------------------------------------------------
    def row_at(self, row: int) -> RuleRow:
        return self._rows[row]

    def lines(self) -> list[str]:
        return [r.line for r in self._rows]

    def row_of(self, ident) -> int:
        if self._index is None:
            self._index = {r.ident: i for i, r in enumerate(self._rows)}
        return self._index.get(ident, -1)

    # Changing -------------------------------------------------------------------------------
    def update(self, rows: list[RuleRow]) -> str:
        """Make the model show ``rows`` (sorted). Returns 'same', 'rows' or 'reset'."""
        old = self._rows
        if len(old) == len(rows) and all(a.sort == b.sort for a, b in zip(old, rows)):
            changed = [i for i, (a, b) in enumerate(zip(old, rows)) if a.line != b.line or a.rule != b.rule]
            if not changed:
                return 'same'
            self._rows = list(rows)
            self._index = None
            for start, end in _runs(changed):
                self.dataChanged.emit(self.index(start), self.index(end))
                self.row_changes += 1
            return 'rows'
        if not old or not rows or _count_runs(old, rows) > MAX_RUNS:
            self.beginResetModel()
            self._rows = list(rows)
            self._index = None
            self.endResetModel()
            self.resets += 1
            return 'reset'
        self._merge(rows)
        return 'rows'

    def _merge(self, new: list[RuleRow]) -> None:
        rows, pos, j = self._rows, 0, 0
        self._index = None
        reworded = []
        while pos < len(rows) or j < len(new):
            if pos < len(rows) and j < len(new) and rows[pos].sort == new[j].sort:
                if rows[pos].line != new[j].line or rows[pos].rule != new[j].rule:
                    rows[pos] = new[j]
                    reworded.append(pos)
                pos += 1
                j += 1
            elif j >= len(new) or (pos < len(rows) and rows[pos].sort < new[j].sort):
                end = pos
                while end < len(rows) and (j >= len(new) or rows[end].sort < new[j].sort):
                    end += 1
                self.beginRemoveRows(QModelIndex(), pos, end - 1)
                del rows[pos:end]
                self.endRemoveRows()
                self.row_changes += 1
            else:
                k = j
                while k < len(new) and (pos >= len(rows) or new[k].sort < rows[pos].sort):
                    k += 1
                self.beginInsertRows(QModelIndex(), pos, pos + (k - j) - 1)
                rows[pos:pos] = new[j:k]
                self.endInsertRows()
                self.row_changes += 1
                pos += k - j
                j = k
        # Rows reworded in place sit before every later insert or removal, so their indexes held.
        for start, end in _runs(reworded):
            self.dataChanged.emit(self.index(start), self.index(end))
            self.row_changes += 1


def _runs(indexes):
    run = None
    for i in indexes:
        if run is not None and i == run[1] + 1:
            run[1] = i
            continue
        if run is not None:
            yield tuple(run)
        run = [i, i]
    if run is not None:
        yield tuple(run)


def _count_runs(old, new) -> int:
    """How many separate insert/remove runs turning ``old`` into ``new`` takes (both sorted)."""
    i = j = runs = 0
    state = None
    while i < len(old) or j < len(new):
        if i < len(old) and j < len(new) and old[i].sort == new[j].sort:
            i, j, state = i + 1, j + 1, None
        elif j >= len(new) or (i < len(old) and old[i].sort < new[j].sort):
            runs += state != 'remove'
            i, state = i + 1, 'remove'
        else:
            runs += state != 'insert'
            j, state = j + 1, 'insert'
        if runs > MAX_RUNS:
            break
    return runs


class RuleView(QListView):
    """The list of rules. Qt lays every row out again after any change of stylesheet, and asks the model
    (Python) about each one: with 5,000 rules, more than 100 ms when another thread is busy. Album colours
    change no size, so a layout that still fits is kept and only drawn again."""

    def event(self, e):
        if e.type() == QEvent.Type.StyleChange and self._still_fits():
            self.viewport().update()
            return QAbstractScrollArea.event(self, e)       # all but QAbstractItemView's layout of every row
        return super().event(e)

    def _still_fits(self) -> bool:
        """Every row is as large as the last one (setUniformItemSizes): the rows laid out are exactly as many,
        as high and as wide as they would be now. Compared with what Qt laid out, not with a remembered size."""
        rows = self.model().rowCount() if self.model() is not None else 0
        if not rows:
            return False
        row = self.sizeHintForIndex(self.model().index(rows - 1, 0))
        return self.contentsSize() == QSize(row.width(), row.height() * rows)


class _Watcher(QObject):
    """Carries 'the blocklist changed' from any thread to the interface thread, and notices when
    the list's box is shown."""

    changed = Signal()

    def __init__(self, section):
        super().__init__()
        self.section = section

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show:
            self.section._shown()
        return False


class BlocklistSection:
    """Builds its rows into the settings page's Blocklist group."""

    def __init__(self, ctx, group, Row):
        self.ctx = ctx
        self.blocklist = ctx.blocklist
        self._refresh_pending = False
        self._queued = False            # a change from another thread is on its way to _on_changed
        self._dirty = True              # nothing drawn yet: drawn when first shown
        self._editing = None            # (kind, key) of the rule being edited
        self._normalized = {}
        self.refreshes = 0              # full list updates (tests and the benchmark read it)
        group.add(Row('How the blocklist works', EXPLAIN, None))
        box = QWidget()
        self.box = box
        col = vbox(box, (18, 12, 18, 14), 10)

        add_row = hbox(spacing=10)
        self.kind = Segmented((('artist', 'Artist'), ('song', 'Song'), ('viewer', 'Viewer')), 'artist',
                              'What to block')
        self.kind.changed.connect(self._kind_changed)
        self.entry = QLineEdit()
        self.entry.setFont(fonts.font('body'))
        self.entry.setAccessibleName('Name to block')
        self.entry.setMaxLength(MAX_LABEL_CHARS)
        self.entry.returnPressed.connect(self.add)
        self.entry.textEdited.connect(lambda _t: self._check_duplicate())
        self.reason = QLineEdit()
        self.reason.setFont(fonts.font('body'))
        self.reason.setPlaceholderText('Reason (optional)')
        self.reason.setAccessibleName('Reason for blocking (optional)')
        self.reason.setMaxLength(MAX_REASON_CHARS)
        self.reason.setMaximumWidth(220)
        self.reason.returnPressed.connect(self.add)
        self.add_button = button('Block')
        self.add_button.clicked.connect(self.add)
        self.cancel_edit_button = button('Cancel', 'quiet')
        self.cancel_edit_button.setAccessibleName('Cancel editing the rule')
        self.cancel_edit_button.clicked.connect(lambda: self.cancel_edit())
        self.cancel_edit_button.hide()
        add_row.addWidget(self.kind)
        add_row.addWidget(self.entry, 1)
        add_row.addWidget(self.reason)
        add_row.addWidget(self.add_button)
        add_row.addWidget(self.cancel_edit_button)
        col.addLayout(add_row)
        self.state = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.state)

        find_row = hbox(spacing=10)
        self.show_kind = Segmented((('all', 'All'), ('artist', 'Artists'), ('song', 'Songs'), ('viewer', 'Viewers')),
                                   'all', 'Show rules for')
        self.show_kind.changed.connect(lambda _v: self.refresh())
        self.find = QLineEdit()
        self.find.setFont(fonts.font('body'))
        self.find.setPlaceholderText('Find a rule')
        self.find.setAccessibleName('Find a blocklist rule')
        self.find.setToolTip(MATCHING)
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda _t: self.refresh())
        find_row.addWidget(self.show_kind)
        find_row.addWidget(self.find, 1)
        col.addLayout(find_row)
        counts_row = hbox(spacing=10)
        self.count = text('', 'small', 'faint')
        self.exact = text('', 'small', 'accent', wrap=True)
        self.exact.setAccessibleName('Exact match')
        counts_row.addWidget(self.count)
        counts_row.addWidget(self.exact, 1)
        col.addLayout(counts_row)

        self.model = RuleModel()
        self.view = RuleView()
        self.view.setModel(self.model)
        self.view.setAccessibleName('Blocked artists, songs and viewers')
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setUniformItemSizes(True)
        self.view.setFont(fonts.font('small'))
        self.view.setMinimumHeight(140)
        self.view.setMaximumHeight(320)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.doubleClicked.connect(lambda _i: self.start_edit())
        self.view.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        unblock = QAction('Unblock', self.view)
        unblock.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        unblock.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        unblock.triggered.connect(self.remove_selected)
        self.view.addAction(unblock)
        col.addWidget(self.view)
        self.empty = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.empty)

        actions = hbox(spacing=10)
        actions.addStretch(1)
        self.edit_button = button('Edit…')
        self.edit_button.setAccessibleName('Edit the selected rule')
        self.edit_button.setToolTip('Change the reason, or what an artist or song rule names')
        self.edit_button.clicked.connect(self.start_edit)
        self.remove_button = button('Unblock selected')
        self.remove_button.setToolTip('Delete the selected rules from the blocklist (Delete key)')
        self.remove_button.clicked.connect(self.remove_selected)
        actions.addWidget(self.edit_button)
        actions.addWidget(self.remove_button)
        col.addLayout(actions)
        group.extra.addWidget(box)

        self._kind_changed('artist')
        self._watcher = _Watcher(self)
        self._watcher.changed.connect(self._on_changed, Qt.ConnectionType.QueuedConnection)
        box.installEventFilter(self._watcher)
        self._timer = QTimer(box)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._refresh_now)
        self.blocklist.listeners.append(self._changed_elsewhere)
        if self.blocklist.load_problem:
            self.state.setText(self.blocklist.load_problem)
        self._selection_changed()
        if box.isVisible():
            self.refresh()

    # ------------------------------------------------------------------ keeping the list in step

    def _changed_elsewhere(self):
        """The blocklist changed (any thread: a moderator's !block in chat). The policy already
        applies; only the drawing is asked for here, on the interface thread. From another thread
        one queued call stands for any number of changes made before it is handled."""
        try:
            if QThread.currentThread() is self._watcher.thread():
                self._on_changed()
            elif not self._queued:
                self._queued = True
                self._watcher.changed.emit()
        except RuntimeError:
            pass                        # the page was destroyed meanwhile

    def _on_changed(self):
        self._queued = False
        self._dirty = True
        if self.box.isVisible() and not self._timer.isActive():
            self._refresh_pending = True
            self._timer.start()         # changes that come together are drawn once

    def _shown(self):
        if self._dirty and not self._timer.isActive():
            # Drawn before the first paint, so stale rows never flash; still one update.
            self._refresh_now()

    def _refresh_now(self):
        self._refresh_pending = False
        if not self.box.isVisible():
            return                      # hidden again meanwhile: drawn when next shown
        self.refresh()

    @property
    def stale(self) -> bool:
        """True while the list waits to be drawn (hidden since the blocklist last changed)."""
        return self._dirty

    def _norm(self, value: str) -> str:
        found = self._normalized.get(value)
        if found is None:
            if len(self._normalized) > _NORMALIZED_CACHE_LIMIT:
                self._normalized.clear()
            found = self._normalized[value] = normalize(value)
        return found

    def refresh(self):
        """Bring the list, the counts and the exact-match line up to date with the blocklist."""
        self._dirty = False
        self.refreshes += 1
        _revision, rules = self.blocklist.snapshot()
        counts = {kind: 0 for kind in KINDS}
        for r in rules:
            counts[r.kind] += 1
        total = len(rules)
        shown_kind = self.show_kind.value()
        query = self._norm(self.find.text())
        wanted = [r for r in rules if (shown_kind == 'all' or r.kind == shown_kind)
                  and (not query or query in self._norm(r.label) or (r.reason and query in self._norm(r.reason)))]
        rows = sorted((make_row(r) for r in wanted), key=lambda row: row.sort)
        selected = self.selected_idents()
        anchor = self._top_ident()
        mode = self.model.update(rows)
        if mode == 'reset' and (selected or anchor):
            self._restore(selected, anchor)
        self._show_counts(counts, total, len(rows), shown_kind, query)
        self._show_exact(rules, query)
        self.view.setVisible(bool(rows))
        if not total:
            self.empty.setText('Nothing blocked yet. Rules you add here and rules moderators add with !block in chat '
                               'show up in this list.')
        elif not rows:
            self.empty.setText('No rules match. Clear the search or show all kinds.')
        self.empty.setVisible(not rows)
        self._selection_changed()

    def _show_counts(self, counts, total, shown, kind, query):
        if not total:
            self.count.setText('Nothing blocked')
            return
        parts = ', '.join(f'{n:,} {KIND_WORDS[k].lower() if n == 1 else PLURALS[k]}' for k, n in counts.items() if n)
        line = f'{total:,} rule{"s" if total != 1 else ""}: {parts}'
        if kind != 'all' or query:
            line += f'  ·  showing {shown:,}'
        self.count.setText(line)

    def _show_exact(self, rules, query):
        """Say plainly when what was typed is itself blocked (compared as the blocklist matches)."""
        typed = self.find.text().strip()
        if not query:
            self.exact.setText('')
            return
        parts = _DASH.split(typed, maxsplit=1)
        key = song_key(*parts) if len(parts) == 2 else ''
        name = self._norm(typed.lstrip('@'))
        hits = [r for r in rules if (r.kind == 'artist' and r.key == query)
                or (r.kind == 'song' and key and r.key == key)
                or (r.kind == 'viewer' and self._norm(r.label) == name)]
        self.exact.setText(('Blocked exactly as typed: ' + '; '.join(r.phrase() for r in hits[:3]) + '.')
                           if hits else '')

    def _top_ident(self):
        if self.view.verticalScrollBar().value() <= 0 or not self.model.rowCount():
            return None
        index = self.view.indexAt(QPoint(4, 4))
        return index.data(RuleModel.IdentRole) if index.isValid() else None

    def _restore(self, selected, anchor):
        selection = QItemSelection()
        for ident in selected:
            row = self.model.row_of(ident)
            if row >= 0:
                selection.select(self.model.index(row), self.model.index(row))
        if not selection.isEmpty():
            self.view.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if anchor is not None:
            row = self.model.row_of(anchor)
            if row >= 0:
                self.view.doItemsLayout()       # a reset lays rows out later; scroll against the new rows
                self.view.scrollTo(self.model.index(row), QAbstractItemView.ScrollHint.PositionAtTop)

    # ------------------------------------------------------------------ selection

    def selected_idents(self) -> list:
        return [i.data(RuleModel.IdentRole) for i in self.view.selectionModel().selectedRows()]

    def selected_rules(self) -> list:
        return [i.data(RuleModel.RuleRole) for i in sorted(self.view.selectionModel().selectedRows(),
                                                             key=lambda i: i.row())]

    def select_rule(self, kind: str, key: str) -> bool:
        """Select (and scroll to) a rule, if the list as filtered now shows it."""
        for row in range(self.model.rowCount()):
            ident = self.model.row_at(row).ident
            if ident[0] == kind and ident[1] == key:
                index = self.model.index(row)
                # Explicit flags: the view's own setCurrentIndex reads the keyboard (Ctrl would toggle it off).
                self.view.selectionModel().setCurrentIndex(
                    index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                self.view.scrollTo(index)
                return True
        return False

    def _selection_changed(self):
        n = len(self.view.selectionModel().selectedRows())
        self.remove_button.setEnabled(n > 0)
        self.remove_button.setText(f'Unblock {n} selected' if n > 1 else 'Unblock selected')
        self.remove_button.setAccessibleName(self.remove_button.text())
        self.edit_button.setEnabled(n == 1)
        has_rows = self.model.rowCount() > 0
        self.remove_button.setVisible(has_rows)
        self.edit_button.setVisible(has_rows)

    def _menu(self, pos):
        index = self.view.indexAt(pos)
        if not index.isValid():
            return
        if not self.view.selectionModel().isSelected(index):
            self.view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        menu = QMenu(self.view)
        edit = menu.addAction('Edit…')
        edit.setEnabled(len(self.view.selectionModel().selectedRows()) == 1)
        edit.triggered.connect(self.start_edit)
        menu.addAction('Unblock').triggered.connect(self.remove_selected)
        menu.popup(self.view.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ adding

    def _kind_changed(self, kind):
        self.entry.setPlaceholderText(PLACEHOLDERS[kind])
        self._check_duplicate()

    @staticmethod
    def _key_for(kind, value):
        if kind == 'artist':
            return normalize(value)
        if kind == 'song':
            parts = _DASH.split(value, maxsplit=1)
            return song_key(*parts) if len(parts) == 2 else ''
        return ''

    def _check_duplicate(self):
        """While typing: say at once when that rule is already there (nothing would be added)."""
        if self._editing is not None:
            return
        value = ' '.join(self.entry.text().split())
        key = self._key_for(self.kind.value(), value) if value else ''
        existing = self.blocklist.find(self.kind.value(), key) if key else None
        if existing is not None:
            self.state.setText(f'{_sentence(existing.phrase())} is already blocked.')
        elif self.state.text().endswith('is already blocked.'):
            self.state.setText('')

    def _is_broadcaster(self, name: str, ids_seen: list) -> bool:
        engine = getattr(self.ctx, 'engine', None)
        own = set(getattr(engine, 'broadcaster_ids', ()) or ())
        client = getattr(self.ctx, 'twitch', None)
        login = str(getattr(client, 'user_name', '') or '')
        if login and login.casefold() == name.casefold():
            return True
        return bool(ids_seen) and all(i in own for i in ids_seen)

    def add(self):
        if self._editing is not None:
            self.save_edit()
            return
        kind, value = self.kind.value(), ' '.join(self.entry.text().split())
        if not value:
            self.state.setText('Type what to block first.')
            return
        try:
            if kind == 'artist':
                rule, added = self.blocklist.add('artist', value, reason=self.reason.text(), added_by='Spindle')
            elif kind == 'song':
                parts = _DASH.split(value, maxsplit=1)
                if len(parts) != 2 or not song_key(*parts):
                    self.state.setText('Type the song as: title - artist.')
                    return
                rule, added = self.blocklist.add('song', f'{parts[0]} — {parts[1]}', title=parts[0],
                                                 artist=parts[1], reason=self.reason.text(), added_by='Spindle')
            else:
                name = value.lstrip('@').strip()
                if not name:
                    self.state.setText('Type the viewer\'s Twitch name.')
                    return
                store = getattr(self.ctx, 'store', None)
                seen = store.viewer_ids_named(name.casefold()) if store is not None else []
                if self._is_broadcaster(name, seen):
                    self.state.setText('The broadcaster cannot be blocked. Your own requests already follow the '
                                       'artist and song rules.')
                    return
                ids = self.ctx.engine.viewer_ids_named(name)
                if not ids:
                    self.state.setText(f'Spindle has not seen @{name} in chat or in requests, so it cannot tell which '
                                       'Twitch account that is. Try again once they have chatted.')
                    return
                if len(ids) > 1:
                    self.state.setText(f'More than one Twitch account has used the name @{name} (someone renamed). '
                                       'Spindle will not guess which one to block.')
                    return
                rule, added = self.blocklist.add('viewer', name, key=ids[0], reason=self.reason.text(),
                                                 added_by='Spindle')
        except BlocklistError as exc:
            self.state.setText(str(exc))
            return
        if not added:
            # A duplicate: nothing is added or changed (not even the reason); the rule is shown instead.
            self.show_kind.set('all')
            self.find.blockSignals(True)
            self.find.clear()
            self.find.blockSignals(False)
            self.refresh()
            self.select_rule(rule.kind, rule.key)
            self.state.setText(f'{_sentence(rule.phrase())} is already blocked. Nothing was added.')
            return
        waiting = self.ctx.engine.waiting_matching(rule.kind, rule.key, rule.provider, rule.track_id)
        self.state.setText(f'Blocked {rule.phrase()}.' + (f' {len(waiting)} waiting request'
                                                          f'{"s" if len(waiting) != 1 else ""} will not be sent.'
                                                          if waiting else ''))
        self.entry.clear()
        self.reason.clear()
        self.refresh()
        self.ctx.refresh_queue()

    # ------------------------------------------------------------------ editing

    def start_edit(self):
        rules = self.selected_rules()
        if len(rules) != 1:
            return
        rule = rules[0]
        self._editing = (rule.kind, rule.key)
        self.kind.set(rule.kind)
        self.kind.setEnabled(False)
        self.entry.setPlaceholderText(PLACEHOLDERS[rule.kind])
        self.entry.setText(rule.label)
        # A viewer rule follows the Twitch account, so its name is not typed.
        self.entry.setReadOnly(rule.kind == 'viewer')
        self.reason.setText(rule.reason)
        self.add_button.setText('Save rule')
        self.add_button.setAccessibleName('Save the edited rule')
        self.cancel_edit_button.show()
        self.state.setText(f'Editing {rule.phrase()}.' + (' A viewer rule follows their Twitch account, so only '
                                                          'the reason can change.' if rule.kind == 'viewer' else ''))
        (self.reason if rule.kind == 'viewer' else self.entry).setFocus()

    def cancel_edit(self, message: str = ''):
        self._editing = None
        self.kind.setEnabled(True)
        self.entry.setReadOnly(False)
        self.entry.clear()
        self.reason.clear()
        self.add_button.setText('Block')
        self.add_button.setAccessibleName('Block')
        self.cancel_edit_button.hide()
        self.state.setText(message)

    def save_edit(self):
        if self._editing is None:
            return
        kind, key = self._editing
        value = ' '.join(self.entry.text().split())
        try:
            if kind == 'artist':
                if not value:
                    self.state.setText('Type an artist name.')
                    return
                rule = self.blocklist.edit(kind, key, label=value, reason=self.reason.text())
            elif kind == 'song':
                parts = _DASH.split(value, maxsplit=1)
                if len(parts) != 2 or not song_key(*parts):
                    self.state.setText('Type the song as: title - artist.')
                    return
                rule = self.blocklist.edit(kind, key, title=parts[0], artist=parts[1], reason=self.reason.text())
            else:
                rule = self.blocklist.edit(kind, key, reason=self.reason.text())
        except BlocklistError as exc:
            self.state.setText(str(exc))
            return
        self.cancel_edit(f'Saved {rule.phrase()}.')
        self.refresh()
        self.select_rule(rule.kind, rule.key)
        self.ctx.refresh_queue()

    # ------------------------------------------------------------------ removing

    def remove_selected(self):
        rules = self.selected_rules()
        if not rules:
            return
        if len(rules) > 1 and not self.ctx.confirm(
                f'Unblock {len(rules)} rules?',
                'Requests these rules stopped can be taken again. Requests set aside by a rule stay set aside until '
                'you send them again from Up next.', f'Unblock {len(rules)}',
                detail='The rules are deleted from the blocklist. Add them again to block those names again.'):
            return
        removed = 0
        for rule in rules:
            try:
                removed += self.blocklist.remove(rule.kind, rule.key) is not None
            except BlocklistError as exc:
                self.state.setText(str(exc))
                break
        else:
            self.state.setText(f'Unblocked {removed} rule{"s" if removed != 1 else ""}. Requests set aside by a rule '
                               'stay set aside until you send them again from Up next.' if removed else '')
        if self._editing is not None and not self.blocklist.find(*self._editing):
            self.cancel_edit(self.state.text())
        self.refresh()
        self.ctx.refresh_queue()
