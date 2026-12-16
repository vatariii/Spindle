"""Settings: the blocklist (artists, songs and viewers whose requests are not taken).

The same rules moderators change with !block and !unblock in chat. Matching is exact after
normalising (spindle.policy), so the explanations here describe exactly what a rule catches.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QListWidget, QListWidgetItem, QWidget

from . import fonts
from .widgets import Segmented, button, hbox, text, vbox
from ..policy import BlocklistError, normalize, song_key

KIND_WORDS = {'artist': 'Artist', 'song': 'Song', 'viewer': 'Viewer'}
PLACEHOLDERS = {'artist': 'Artist name, as the music service shows it',
                'song': 'Song title - artist',
                'viewer': 'Twitch name of a viewer who has chatted'}
EXPLAIN = ('Requests matching a rule are refused in chat, in the request box and for Channel Points, with the '
           'reason. An artist rule matches the whole artist or one of the names in a credit ("A & B", "feat. B"), '
           'never part of a word. A song rule matches the exact title and artist on any service. A viewer rule '
           'follows their Twitch account if they rename. A rule added later stops waiting requests before they are '
           'sent; songs already sent stay where they are. Your own requests follow artist and song rules too.')


def rule_line(rule) -> str:
    line = f'{KIND_WORDS[rule.kind]}: {rule.label}'
    extra = [x for x in (rule.reason, f'added by {rule.added_by}' if rule.added_by else '') if x]
    return line + (f'  ·  {"; ".join(extra)}' if extra else '')


class BlocklistSection:
    """Builds its rows into the settings page's Blocklist group."""

    def __init__(self, ctx, group, Row):
        self.ctx = ctx
        self.blocklist = ctx.blocklist
        self._refresh_pending = False
        group.add(Row('How the blocklist works', EXPLAIN, None))
        box = QWidget()
        col = vbox(box, (18, 12, 18, 14), 10)
        add_row = hbox(spacing=10)
        self.kind = Segmented((('artist', 'Artist'), ('song', 'Song'), ('viewer', 'Viewer')), 'artist',
                              'What to block')
        self.kind.changed.connect(self._kind_changed)
        self.entry = QLineEdit()
        self.entry.setFont(fonts.font('body'))
        self.entry.setAccessibleName('Name to block')
        self.entry.returnPressed.connect(self.add)
        self.reason = QLineEdit()
        self.reason.setFont(fonts.font('body'))
        self.reason.setPlaceholderText('Reason (optional)')
        self.reason.setAccessibleName('Reason for blocking (optional)')
        self.reason.setMaximumWidth(220)
        self.add_button = button('Block')
        self.add_button.clicked.connect(self.add)
        add_row.addWidget(self.kind)
        add_row.addWidget(self.entry, 1)
        add_row.addWidget(self.reason)
        add_row.addWidget(self.add_button)
        col.addLayout(add_row)
        self.state = text('', 'small', 'muted', wrap=True)
        self.state.setAccessibleName('Blocklist message')
        col.addWidget(self.state)
        find_row = hbox(spacing=10)
        self.find = QLineEdit()
        self.find.setFont(fonts.font('body'))
        self.find.setPlaceholderText('Find a rule')
        self.find.setAccessibleName('Find a blocklist rule')
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda _t: self.refresh())
        self.count = text('', 'small', 'faint')
        find_row.addWidget(self.find, 1)
        find_row.addWidget(self.count)
        col.addLayout(find_row)
        self.list = QListWidget()
        self.list.setAccessibleName('Blocked artists, songs and viewers')
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setFont(fonts.font('small'))
        self.list.setMinimumHeight(140)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        col.addWidget(self.list)
        remove_row = hbox(spacing=10)
        remove_row.addStretch(1)
        self.remove_button = button('Unblock selected')
        self.remove_button.clicked.connect(self.remove_selected)
        remove_row.addWidget(self.remove_button)
        col.addLayout(remove_row)
        group.extra.addWidget(box)
        self._kind_changed('artist')
        self.blocklist.listeners.append(self._changed_elsewhere)
        if self.blocklist.load_problem:
            self.state.setText(self.blocklist.load_problem)
        self.refresh()

    # ------------------------------------------------------------------ behaviour

    def _changed_elsewhere(self):
        """A moderator changed the blocklist in chat (any thread): refresh on the interface thread.
        Changes that come together are drawn once: a rebuild reads the whole list, so one rebuild
        per change made a long run of changes cost the square of the list's length."""
        from PySide6.QtCore import QTimer
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self.list, self._refresh_now)

    def _refresh_now(self):
        self._refresh_pending = False       # first, so a change during the rebuild asks for another
        self.refresh()

    def _kind_changed(self, kind):
        self.entry.setPlaceholderText(PLACEHOLDERS[kind])

    def _selection_changed(self):
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def refresh(self):
        rules = self.blocklist.search(self.find.text())
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        for rule in sorted(rules, key=lambda r: (r.kind, normalize(r.label))):
            item = QListWidgetItem(rule_line(rule))
            item.setData(Qt.ItemDataRole.UserRole, (rule.kind, rule.key, rule.provider, rule.track_id))
            item.setToolTip(rule_line(rule))
            self.list.addItem(item)
        self.list.setUpdatesEnabled(True)
        counts = self.blocklist.counts()
        total = sum(counts.values())
        self.count.setText('Nothing blocked' if not total else
                           ', '.join(f'{n} {k}{"s" if n != 1 else ""}' for k, n in counts.items() if n))
        self.list.setVisible(total > 0)
        self.remove_button.setVisible(total > 0)
        self._selection_changed()

    def add(self):
        kind, value = self.kind.value(), ' '.join(self.entry.text().split())
        if not value:
            self.state.setText('Type what to block first.')
            return
        try:
            if kind == 'artist':
                rule, added = self.blocklist.add('artist', value, reason=self.reason.text(), added_by='Spindle')
            elif kind == 'song':
                parts = re.split(r'\s+[-—–]\s+', value, maxsplit=1)
                if len(parts) != 2 or not song_key(*parts):
                    self.state.setText('Type the song as: title - artist.')
                    return
                rule, added = self.blocklist.add('song', f'{parts[0]} — {parts[1]}', title=parts[0],
                                                 artist=parts[1], reason=self.reason.text(), added_by='Spindle')
            else:
                name = value.lstrip('@')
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
        waiting = self.ctx.engine.waiting_matching(rule.kind, rule.key, rule.provider, rule.track_id) if added else []
        self.state.setText((f'Blocked {rule.phrase()}.' if added else f'{rule.phrase().capitalize()} was already '
                            'blocked.') + (f' {len(waiting)} waiting request{"s" if len(waiting) != 1 else ""} will '
                                           'not be sent.' if waiting else ''))
        self.entry.clear()
        self.reason.clear()
        self.refresh()
        self.ctx.refresh_queue()

    def remove_selected(self):
        items = self.list.selectedItems()
        removed = 0
        for item in items:
            kind, key, provider, track_id = item.data(Qt.ItemDataRole.UserRole)
            try:
                removed += self.blocklist.remove(kind, key) is not None
            except BlocklistError as exc:
                self.state.setText(str(exc))
                return
        self.state.setText(f'Unblocked {removed} rule{"s" if removed != 1 else ""}. Requests set aside by a rule '
                           'stay set aside until you send them again from Up next.' if removed else '')
        self.refresh()
        self.ctx.refresh_queue()
