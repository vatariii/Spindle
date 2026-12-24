"""Studio: Channel Points redemptions that need the streamer, and the points line of a request.

Everything shown here is read from the one Channel Points ledger (spindle.channel_points), in two
bounded queries per reload (the redemptions of the listed requests, one page of the attention
list). Reloads are coalesced and happen only when the ledger says it changed, when Twitch's state
changes, or when a request not seen yet is inspected; nothing is read while painting.

A choice (Refund, Complete, Leave to me) is sent with the state and identity it was shown with,
so a stale dialog, a reconnect, another account or another reward is refused by the engine and
nothing is changed. Refund and Complete are confirmed first: Twitch does not let either be undone.
The decision is saved on a worker thread and leaves through the ledger's outbox. "Dismiss here" is
not one of them: it only takes a refused redemption of a reward Spindle does not manage off the list.
"""
from __future__ import annotations

import sqlite3
import threading

from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QScrollArea, QSizePolicy, QWidget

from ..channel_points import Decision, PointsStatus, points_status, reward_queue_url
from .widgets import Panel, button, clear_scroll, discard, flow_row, hbox, plain_tip, text, vbox

RELOAD_MS = 150             # changes that arrive together are read once
PAGE = 20                   # attention cases shown at first; "Show more" adds a page
EXTRA = 64                  # requests looked up only because an inspector asked for them


def open_url(url: str) -> None:
    """Open Twitch in the browser. Only ever called from a click."""
    QDesktopServices.openUrl(QUrl(url))


def start_worker(ctx, body, name: str) -> None:
    """Run ``body`` on its own thread, one the window knows about: it may use the request database."""
    start = getattr(ctx, 'start_worker', None)
    if start is not None:
        start(body, name)
    else:                           # no window around the panel (tests)
        threading.Thread(target=body, daemon=True, name=name).start()


def _feed(ctx):
    return getattr(ctx, 'points_feed', None)


class PointsFeed(QObject):
    """A read-only snapshot of the ledger for the interface, reloaded (coalesced) when it changes."""

    updated = Signal()
    _poke = Signal()                # from any thread: the ledger changed

    def __init__(self, points, ctx, parent=None):
        super().__init__(parent if parent is not None else (ctx if isinstance(ctx, QObject) else None))
        self.points = points
        self.ctx = ctx
        self.identity = points.identity()
        self.by_request = {}        # request id -> Redemption
        self.items = []             # [(Redemption, request present: bool | None)]
        self.total = 0
        self.limit = PAGE
        self.loaded = False
        self._asked = set()         # request ids looked up (found or not)
        self._extra = {}            # ids an inspector asked for that were not in the lists, last asked last
        self._timer = QTimer(self, singleShot=True, interval=RELOAD_MS)
        self._timer.timeout.connect(self.reload)
        self._poke.connect(self._timer.start)
        poke = self._poke

        def listener():
            poke.emit()             # RuntimeError once this object is gone: the ledger ignores it
        self._listener = listener
        points.add_listener(listener)
        self.destroyed.connect(lambda *_a, p=points, f=listener: p.remove_listener(f))
        self._timer.start()

    def stop(self) -> None:
        """Spindle is closing: the ledger no longer tells this feed anything, and nothing is read again."""
        self.points.remove_listener(self._listener)
        self._timer.stop()

    def schedule(self) -> None:
        self._timer.start()

    def show_more(self) -> None:
        self.limit += PAGE
        self.reload()

    def _request_ids(self):
        ids = set(self._extra)
        for name in ('request_views', 'past_views'):
            getter = getattr(self.ctx, name, None)
            try:
                for v in (getter() if callable(getter) else None) or ():
                    ids.add(v.id)
            except AttributeError:          # the window has not listed its requests yet
                continue
        return ids

    def reload(self) -> None:
        """Two bounded SELECTs; nothing is written."""
        self._timer.stop()
        ids = self._request_ids()
        ledger = self.points.ledger
        try:
            by_request = ledger.for_requests(ids)
            self.items, self.total = ledger.attention(limit=self.limit)
        except sqlite3.Error:                   # the database closed with the window: keep what is shown
            return
        self.by_request = by_request
        self.identity = self.points.identity()
        self._asked = set(ids)
        self.loaded = True
        self.updated.emit()

    def status_for_request(self, request_id) -> PointsStatus | None:
        """The points status of one request, from the snapshot; None when it was not paid with
        Channel Points. A request not looked up yet is fetched in the next reload (never here)."""
        if request_id is None:
            return None
        known = request_id in self._asked
        if not known or request_id in self._extra:
            # Asked again at every change while it is on show, so only one long out of sight is let go.
            self._extra.pop(request_id, None)
            self._extra[request_id] = None
            if len(self._extra) > EXTRA:
                del self._extra[next(iter(self._extra))]
        if not known:
            self.schedule()
            return None
        row = self.by_request.get(request_id)
        return points_status(row, self.identity, request_present=True) if row is not None else None


def request_status(ctx, request_id) -> PointsStatus | None:
    """The request's Channel Points status from the snapshot, or None (not paid with points)."""
    feed = _feed(ctx)
    return feed.status_for_request(request_id) if feed is not None else None


def request_line(ctx, request_id) -> str | None:
    """One short line for the Inspector, or None. The full sentence is ``request_status().sentence``."""
    status = request_status(ctx, request_id)
    if status is None:
        return None
    feed = _feed(ctx)
    row = feed.by_request.get(request_id)
    cost = f' · {row.cost} points' if row is not None and row.cost else ''
    return f'Channel Points: {status.label}{cost}'


def request_label(ctx, request_id) -> str | None:
    """The short points label of a request (for a table row), or None. Reads the snapshot only."""
    feed = _feed(ctx)
    status = feed.status_for_request(request_id) if feed is not None else None
    return status.label if status is not None else None


class RequestPointsLine(QWidget):
    """The Inspector's points line; follows the snapshot for the request on show."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.request_id = None
        col = vbox(self, spacing=0)
        self.label = text('', 'small', 'muted')
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(self.label)
        feed = _feed(ctx)
        if feed is not None:
            feed.updated.connect(self._render)
        self.hide()

    def show_request(self, v) -> None:
        self.request_id = getattr(v, 'id', None) if v is not None else None
        self._render()

    def _render(self):
        line = request_line(self.ctx, self.request_id) if self.request_id is not None else None
        status = request_status(self.ctx, self.request_id) if line else None
        self.label.setText(line or '')
        sentence = status.sentence if status is not None else ''
        self.label.setToolTip(plain_tip(sentence))
        self.label.setAccessibleDescription(sentence)      # the whole sentence for a screen reader
        self.setVisible(bool(line))


class _Bridge(QObject):
    done = Signal(object, str, object)      # key, decision, Decision


class CaseRow(QWidget):
    """One redemption that needs the streamer: who, what is known, and the valid choices."""

    def __init__(self, owner, row, present, status: PointsStatus, busy: bool):
        super().__init__()
        self.row = row
        col = vbox(self, (0, 8, 0, 8), 4)
        pts = f'{row.cost} points' if row.cost else 'points'
        who = f'@{row.user_name or "viewer"}'
        song = (row.user_input or '').strip()
        head = hbox(spacing=8)
        self.who = text(f'{who} · {pts}', 'body_strong')
        head.addWidget(self.who)
        head.addStretch(1)
        self.state = text(status.label[:1].upper() + status.label[1:], 'small', status.tone)
        self.state.setAccessibleName(f'Status: {status.label}')
        head.addWidget(self.state)
        col.addLayout(head)
        if song:
            asked = text(f'“{song[:120]}”', 'small', 'muted', wrap=True)
            col.addWidget(asked)
        self.sentence = text(status.sentence, 'small', None, wrap=True)
        col.addWidget(self.sentence)
        self.buttons = {}
        holder, flow = flow_row(spacing=8)
        specs = {
            'refund': (f'Refund {pts}…', f'Refund {pts} to {who}',
                       'Ask Twitch to return the points. Asks first; cannot be undone in Twitch.'),
            'fulfil': ('Complete…', f'Complete the redemption of {who}',
                       'Ask Twitch to mark it complete, so the points stay spent. Asks first; cannot be undone.'),
            'leave': ('Leave to me', f'Leave the redemption of {who} to me',
                      'Spindle stops changing this redemption. Nothing changes in Twitch; complete or refund it '
                      'there.'),
        }
        for name in ('refund', 'fulfil', 'leave'):
            if name not in status.actions:
                continue
            label, accessible, tip = specs[name]
            b = button(label, tip=tip)
            b.setAccessibleName(accessible)
            b.setEnabled(not busy)
            b.clicked.connect(lambda _=False, n=name, r=row: owner.decide(r, n))
            self.buttons[name] = b
            flow.addWidget(b)
        if status.dismissable:
            b = button('Dismiss here', tip='Take it off this list. Nothing changes in Twitch. Handle the points in Twitch.')
            b.setAccessibleName(f'Dismiss the redemption of {who} here')
            b.setEnabled(not busy)
            b.clicked.connect(lambda _=False, r=row: owner.dismiss(r))
            self.buttons['dismiss'] = b
            flow.addWidget(b)
        if status.twitch_link:
            b = button('Open Twitch reward queue', icon='open',
                       tip='Open your Twitch reward queue in the browser, to complete or refund it there.')
            b.setAccessibleName(f'Open your Twitch reward queue for the redemption of {who}')
            b.clicked.connect(owner.open_twitch)
            self.buttons['twitch'] = b
            flow.addWidget(b)
        if self.buttons:
            col.addWidget(holder)
        if busy:
            note = text('Saving your choice…', 'caption', 'faint')
            col.addWidget(note)


class PointsAttention(Panel):
    """Studio's Channel Points section: redemptions that need the streamer, with or without a
    request. Hidden while Channel Points are off and nothing needs attention. Folded it is one line
    (the count, and Show); shown, it takes the place of ``companion`` (the Inspector) so even the
    smallest window keeps whole lines, and selecting a request brings the Inspector back. Only while it
    is shown does it have rows: each takes about 140 KB, and folded nobody can see them."""

    decided = Signal(object)        # the Decision, once saved (or refused)

    def __init__(self, ctx, companion=None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.feed = _feed(ctx)
        self.companion = companion
        self.expanded = False
        self._busy = set()
        self._asking = False        # a confirmation is open
        self._shown = None
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)
        self.setMinimumWidth(360)
        self.setMaximumWidth(440)
        self.setAccessibleName('Channel Points redemptions')
        col = vbox(self, (22, 6, 14, 6), 8)
        head = hbox(spacing=8)
        head.addWidget(text('Channel Points', 'body_strong'))
        self.count = text('', 'caption', 'faint')
        self.count.setAccessibleName('Channel Points redemptions that need you')
        head.addWidget(self.count, 1)
        self.toggle_button = button('Show', tip='Show the Channel Points redemptions in place of the request details')
        self.toggle_button.clicked.connect(self.toggle)
        head.addWidget(self.toggle_button)
        col.addLayout(head)
        self.body = QWidget()
        col.addWidget(self.body, 1)
        col = vbox(self.body, spacing=8)
        self.state = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.state)
        self.result = text('', 'small', None, wrap=True)
        self.result.hide()
        col.addWidget(self.result)
        self.cases = QWidget()
        self.case_box = vbox(self.cases, spacing=0)
        self.case_box.addStretch(1)                 # cases keep their own height, at the top
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.cases)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        clear_scroll(self.scroll)
        col.addWidget(self.scroll, 1)
        self.more = button('Show more', tip='Show the next redemptions that need you')
        self.more.setAccessibleName('Show more Channel Points redemptions')
        self.more.clicked.connect(lambda: self.feed is not None and self.feed.show_more())
        col.addWidget(self.more)
        self.rows = []
        if self.feed is not None:
            self.feed.updated.connect(self.render)
        self._fold()
        self.render()

    # ------------------------------------------------------------------ showing

    def toggle(self):
        if self.expanded:
            self.collapse()
        else:
            self.expand()

    def expand(self):
        if not self.expanded:
            self.expanded = True
            self.render()                   # the rows, made now
            self._fold()

    def collapse(self):
        if self.expanded:
            self.expanded = False
            self._fold()                    # first: the keyboard leaves a row before the row goes
            self._drop(self.rows)
            self.rows = []
            self._shown = None

    def _fold(self):
        open_ = self.expanded
        self.body.setVisible(open_)
        if self.companion is not None:
            self.companion.setVisible(not open_)
        self.setSizePolicy(QSizePolicy.Policy.Preferred,
                           QSizePolicy.Policy.Expanding if open_ else QSizePolicy.Policy.Maximum)
        self.toggle_button.setText('Hide' if open_ else 'Show')
        self.toggle_button.setAccessibleName('Hide Channel Points redemptions and show the request details'
                                             if open_ else 'Show Channel Points redemptions')

    def showEvent(self, event):
        super().showEvent(event)
        if self.feed is not None:
            self.feed.schedule()            # Twitch may have connected or dropped meanwhile

    def _connected(self) -> bool:
        client = getattr(self.ctx, 'twitch', None)
        return bool(client is not None and getattr(client, 'running', False)
                    and getattr(client, 'rewards', None) is not None and self.feed.identity.broadcaster_id)

    def state_sentence(self) -> str:
        feed = self.feed
        settings = self.ctx.settings
        points = feed.points
        provider_note = ''
        if points.provider() != 'apple_music' and feed.total:
            provider_note = ' Redemptions taken with Apple Music are kept and handled as before.'
        if not settings.channel_points_enabled:
            return ('Channel Points requests are off. These redemptions came in earlier and are kept until they are '
                    'handled.') + provider_note
        state = points.availability()
        if state.state not in ('ready', 'ready_external'):
            return state.sentence + provider_note
        if not self._connected():
            return ('Twitch is not connected with Channel Points: redemptions wait, and Spindle handles its own '
                    "reward's points when it reconnects.")
        if feed.total:
            return ("Spindle completes and refunds its own reward's redemptions by itself; the ones below need you or "
                    'are being checked.')
        if state.state == 'ready_external':
            title = settings.channel_points_reward_title or 'your reward'
            return f'Nothing needs you here. Complete or refund redemptions of "{title}" in your Twitch reward queue.'
        return "Nothing needs you. Spindle completes or refunds its own reward's redemptions by itself."

    def render(self) -> None:
        feed = self.feed
        if feed is None:
            self.hide()
            return
        wanted = bool(self.ctx.settings.channel_points_enabled) or feed.total > 0
        self.setVisible(wanted)
        if not wanted:
            self.collapse()                 # the Inspector comes back
            return
        sentence = self.state_sentence()
        self.state.setText(sentence)
        self.state.setAccessibleName(f'Channel Points status: {sentence}')
        self.count.setToolTip(plain_tip(sentence))
        decide = sum(1 for row, present in feed.items
                     if points_status(row, feed.identity, request_present=present).actions)
        if feed.total:
            words = f'{feed.total} to look at' + (f', {decide} need your choice' if decide else '')
        else:
            words = 'nothing needs you'
        self.count.setText(words)
        self.count.setAccessibleName(f'Channel Points: {words}')
        shown = (feed.identity, tuple((r.key, r.version, present) for r, present in feed.items),
                 frozenset(self._busy))
        if self.expanded and shown != self._shown:
            self._shown = shown
            self._rebuild()
        self.scroll.setVisible(bool(feed.items))
        self.more.setVisible(feed.total > len(feed.items))

    @staticmethod
    def _drop(rows):
        for row in rows:
            discard(row)

    def _rebuild(self):
        """The rows of the list. One that shows the same as before stays, down to the first new one; from
        there all are made again, as Tab and a screen reader follow the order the rows were made in."""
        identity = self.feed.identity
        wanted = [(item, present, (identity, item.key, item.version, present, item.key in self._busy))
                  for item, present in self.feed.items]
        before = {row.shows: row for row in self.rows}
        kept = []
        for _item, _present, shows in wanted:
            if shows not in before:
                break
            kept.append(before[shows])
        going = [row for row in self.rows if row not in kept]
        held = self._keyboard_in(going)
        if held:                            # not to whatever control comes first in the window
            self.toggle_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._drop(going)
        self.rows = kept
        for item, present, shows in wanted[len(kept):]:
            status = points_status(item, identity, request_present=present)
            case = CaseRow(self, item, present, status, busy=item.key in self._busy)
            case.shows = shows
            self.case_box.insertWidget(self.case_box.count() - 1, case)
            self.rows.append(case)
            same = case.buttons.get(held[1]) if held and item.key == held[0] else None
            if same is not None and same.isEnabled():
                same.setFocus(Qt.FocusReason.OtherFocusReason)

    @staticmethod
    def _keyboard_in(rows):
        """(redemption, button) that has the keyboard in one of these rows, or None."""
        at = QApplication.focusWidget()
        return next(((row.row.key, name) for row in rows for name, b in row.buttons.items() if b is at), None)

    # ------------------------------------------------------------------ choosing

    def open_twitch(self):
        client = getattr(self.ctx, 'twitch', None)
        open_url(reward_queue_url(getattr(client, 'user_name', '') or ''))

    def _confirm(self, row, decision) -> bool:
        pts = f'{row.cost} points' if row.cost else 'the points'
        who = f'@{row.user_name or "the viewer"}'
        song = f' for “{row.user_input[:80]}”' if row.user_input else ''
        if decision == 'refund':
            return self.ctx.confirm(
                'Return the points?',
                f'Spindle asks Twitch to return {pts} to {who}{song}. Twitch does not let a returned redemption be '
                'completed later.',
                'Return points',
                detail='Only the points change: no song is added or removed anywhere. If Twitch already completed or '
                       'returned it, Twitch keeps what it has and Spindle shows that.')
        return self.ctx.confirm(
            'Complete the redemption?',
            f'Spindle asks Twitch to mark the redemption of {who}{song} complete, so the {pts} stay spent. Twitch does '
            'not let a completed redemption be refunded later.',
            'Complete',
            detail='This is your decision about the points only. It does not tell Spindle the song was placed in '
                   'Apple Music or played.')

    def decide(self, row, decision: str) -> None:
        """A button for one case: confirm Refund and Complete, then save on a worker thread with the
        state and identity the case was shown with."""
        if row.key in self._busy or self._asking or self.feed is None:
            return
        shown_identity = self.feed.identity
        if decision in ('refund', 'fulfil'):
            self._asking = True
            try:
                if not self._confirm(row, decision):
                    return
            finally:
                self._asking = False
        points = self.feed.points
        self._save(row, decision, lambda: points.streamer_decides(
            row.key, decision, shown_points=row.points, shown_version=row.version, identity=shown_identity))

    def dismiss(self, row) -> None:
        """Take a refused redemption of a reward Spindle does not manage off the list. Nothing is
        asked: it says nothing to Twitch and changes no points."""
        if row.key in self._busy or self._asking or self.feed is None:
            return
        points = self.feed.points
        self._save(row, 'dismiss', lambda: points.dismiss(row.key, shown_version=row.version))

    def _save(self, row, decision: str, work) -> None:
        self._busy.add(row.key)
        self.render()
        bridge, key = self._bridge, row.key

        def body():
            try:
                result = work()
            except Exception as exc:        # shown as a sentence; nothing is retried on its own
                result = Decision(False, f'Spindle could not save that choice ({str(exc)[:120]}). Nothing was changed.')
            try:
                bridge.done.emit(key, decision, result)
            except RuntimeError:
                pass                        # the window closed meanwhile; the choice is saved or not, as said
        start_worker(self.ctx, body, 'Channel Points choice')

    def _done(self, key, decision, result):
        self._busy.discard(key)
        self.result.setText(result.sentence)
        self.result.setAccessibleName(f'Last Channel Points choice: {result.sentence}')
        self.result.setProperty('tone', None if result.ok else 'bad')
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        log = getattr(self.ctx, 'log', None)
        if callable(log):
            log(f'Channel Points: {result.sentence}')
        self.decided.emit(result)
        if self.feed is not None:
            self.feed.reload()
        else:
            self.render()
