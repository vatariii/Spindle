"""Diagnostics for a provider other than Apple Music, in plain words.

Only the developer preview and tests ever activate another provider; with Apple Music active (every
normal run) nothing here is built or shown, and Apple Music keeps its own "Inspect Apple Music"
report. Everything shown comes from calls Spindle already made (``AutoQueueService.health()``) and
from the provider's own local connection state: this module never calls the provider, and it never
shows account data, device names, tokens or anything the provider sent back.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QWidget

from .widgets import Dot, button, hbox, plain_tip, text, vbox

CONNECTION_WORDS = {
    'connected': 'Connected',
    'pending': 'Waiting for your approval',
    'signed_out': 'Signed out',
    'denied': 'Access denied',
    'expired': 'Access expired',
    'unknown': 'Not reported',
}
DEVICE_WORDS = {
    'active': 'Available',
    'none': 'No active device',
    'restricted': 'Restricted: it does not take remote requests',
    'unknown': 'Not known yet',
}
PROBLEM_WORDS = {
    'no_active_device': 'No active playback device',
    'restricted_device': 'The device does not take remote requests',
    'access_expired': 'Access expired',
    'signed_out': 'Not signed in',
    'rate_limited': 'Asked Spindle to wait (too many requests)',
    'quota_exceeded': 'Usage limit reached for now',
    'read_failed': 'Could not read playback or the queue',
    'connect_failed': 'Could not connect',
    'timeout': 'No answer in time',
    'server_error': 'The service had a problem',
    'refused': 'Refused the request',
    'unavailable': 'The song is not available there',
    'no_answer': 'Gave no usable answer',
    'exception': 'Something went wrong while sending',
    'not_submitted': 'Refused before anything was sent',
    'provider_mismatch': 'A song from another provider was offered',
    'uncertain': 'No answer after sending: the song may have been added',
    'other': 'Another problem',
}
OPERATIONS = (('submit', 'Add'), ('queue_read', 'Queue read'), ('playback_read', 'Playback read'))
PLACEMENT_WORDS = {
    'append': 'Add to queue. "Accepted" means it took the add; that is not proof the song is in the queue or '
              'will play.',
    'play_next': 'Play Next, confirmed in the player before Spindle says it is in.',
    'none': 'Cannot place requests.',
}


def connection_state(provider) -> str:
    """The provider's own sign-in state, when it reports one ('unknown' otherwise). Reading it is
    local: a provider that has no such method is simply 'unknown'."""
    read = getattr(provider, 'connection', None)
    if not callable(read):
        return 'unknown'
    try:
        state = read()
    except Exception:
        return 'unknown'
    return state if state in CONNECTION_WORDS else 'unknown'


def relative(iso: str, now: datetime | None = None) -> str:
    """'just now', '12 s ago', '3 min ago', '2 h ago', or 'not yet' (no time recorded)."""
    if not iso:
        return 'not yet'
    try:
        moment = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return 'not yet'
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    seconds = max(0, int(((now or datetime.now(timezone.utc)) - moment).total_seconds()))
    if seconds < 10:
        return 'just now'
    if seconds < 60:
        return f'{seconds} s ago'
    if seconds < 3600:
        return f'{seconds // 60} min ago'
    return f'{seconds // 3600} h ago'


# A connected provider that has answered nothing for this long is shown as stale, with what to do.
STALE_SECONDS = 600
# Problems that ask something of the streamer, while they are recent (one sentence each).
PROBLEM_REMEDIES = {
    'uncertain': 'The last add got no answer and may have gone in. Spindle will not send it again on its own: '
                 'check it in Studio, Needs a look.',
    'refused': 'The last request was refused. It is in Studio, Needs a look; other requests still go in.',
    'unavailable': 'The last song is not available there. It is in Studio, Needs a look; other requests still go in.',
    'not_submitted': 'The last request was refused before anything was sent. It is in Studio, Needs a look.',
    'provider_mismatch': 'A request for another provider was held back. Nothing was sent.',
    'exception': 'Something went wrong while sending. Spindle stopped that request instead of risking a '
                 'duplicate: check it in Studio, Needs a look.',
}
RECENT_SECONDS = 600


def _age(iso: str, now: datetime | None = None):
    """Seconds since an ISO time, or None when there is none or it does not parse."""
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, ((now or datetime.now(timezone.utc)) - moment).total_seconds())


def _plain(reason: str) -> str:
    """A pause reason as one short line, or nothing if it does not look like plain words."""
    reason = ' '.join(str(reason or '').split())
    if not reason or len(reason) > 80 or any(c in reason for c in '{}<>[]=') or '://' in reason:
        return ''
    return reason


def relative_age(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f'{seconds} s'
    if seconds < 3600:
        return f'{seconds // 60} min'
    return f'{seconds // 3600} h'


@dataclass(frozen=True)
class ProviderHealth:
    name: str
    connection: str             # a key of CONNECTION_WORDS
    can_deliver: bool           # connected, a device to play on, no wait and automatic requests on
    blocker: str                # why it cannot deliver now ('' when it can)
    remedy: str                 # one actionable sentence
    headline: str
    rows: tuple                 # (label, value) pairs, plain words only
    tone: str                   # 'ok', 'wait' or 'bad'


def describe(session, health: dict | None, *, connection: str, native_enabled: bool = True,
             now: datetime | None = None) -> ProviderHealth:
    """Everything the provider diagnostics panel says, from plain values only."""
    health = health or {}
    name = session.profile.display_name
    device = health.get('device') or 'unknown'
    wait = float(health.get('paused_for') or 0)
    problem = health.get('last_problem') or ''
    waiting = int(wait) + (1 if wait % 1 else 0)
    # Why requests cannot go in right now, most fundamental first.
    if connection in ('signed_out', 'denied', 'expired', 'pending'):
        blocker = CONNECTION_WORDS[connection].lower()
    elif connection == 'unknown' and problem in ('access_expired', 'signed_out'):
        blocker = PROBLEM_WORDS[problem].lower()
    elif wait > 0:
        blocker = f'waiting {waiting} s'
    elif device == 'none':
        blocker = 'no active device'
    elif device == 'restricted':
        blocker = 'the device does not take remote requests'
    elif not native_enabled:
        blocker = 'automatic requests are off'
    else:
        blocker = ''
    if connection == 'pending':
        remedy = 'Approve access in the sign-in window, then Spindle continues. Requests wait in line.'
    elif connection == 'signed_out':
        remedy = f'Connect {name}. Nothing is sent until then; requests wait in line.'
    elif connection in ('denied', 'expired') or blocker in ('access expired', 'not signed in'):
        remedy = f'Reconnect {name}. Nothing is sent until then; requests wait in line.'
    elif wait > 0:
        remedy = f'Spindle waits {waiting} s; nothing is sent meanwhile.'
    elif device == 'none':
        remedy = 'Start playback on a device, then Spindle tries again.'
    elif device == 'restricted':
        remedy = 'Play on a device that takes remote requests, then Spindle tries again.'
    elif not native_enabled:
        remedy = 'Automatic requests are off in Settings. Turn them on to send requests.'
    elif problem in PROBLEM_REMEDIES and (_age(health.get('last_problem_at', ''), now) or 0) < RECENT_SECONDS \
            and health.get('last_problem_at'):
        remedy = PROBLEM_REMEDIES[problem]
    elif problem in ('read_failed', 'connect_failed', 'timeout', 'server_error'):
        remedy = 'Nothing to do for now. Spindle tries again on its own and never sends a request twice.'
    else:
        remedy = 'Nothing to do. Requests go in one at a time.'
    can_deliver = not blocker
    connected_words = CONNECTION_WORDS.get(connection, 'Not reported')
    # Stale: connected and nothing in the way, but no answer for a long time.
    answers = [a for a in (_age(v, now) for v in (health.get('last_success') or {}).values()) if a is not None]
    stale = can_deliver and connection == 'connected' and bool(answers) and min(answers) >= STALE_SECONDS
    if stale:
        remedy = (f'No answer from {name} for {relative_age(min(answers))}. Spindle keeps trying on its own and '
                  f'never sends a request twice; if this stays, reconnect {name} in Settings.')
    if stale:
        headline, tone = f'{connected_words} · last answer {relative_age(min(answers))} ago', 'wait'
    elif can_deliver:
        headline, tone = f'{connected_words} · can deliver now', 'ok'
    elif connection == 'connected':
        headline, tone = f'Connected, but cannot deliver now: {blocker}', 'wait'
    else:
        headline, tone = f'{connected_words} · cannot deliver now', 'bad' if connection != 'pending' else 'wait'
    last = health.get('last_success') or {}
    worked = '\n'.join(f'{label}: {relative(last.get(key, ""), now)}' for key, label in OPERATIONS)
    reason = _plain(health.get('pause_reason', ''))
    if wait > 0:
        pause = f'{waiting} s more' + (f': {reason}' if reason else '')
    else:
        pause = 'Nothing'
    if problem:
        seen = relative(health.get('last_problem_at', ''), now)
        last_problem = PROBLEM_WORDS.get(problem, PROBLEM_WORDS['other']) + ('' if seen == 'not yet' else f', {seen}')
    else:
        last_problem = 'None'
    rows = (
        ('Connection', connected_words),
        ('Deliver now', 'Yes' if can_deliver else f'No: {blocker}'),
        ('Placement', PLACEMENT_WORDS.get(session.profile.placement, PLACEMENT_WORDS['none'])),
        ('Last worked', worked),
        ('Device', DEVICE_WORDS.get(device, DEVICE_WORDS['unknown'])),
        ('Waiting', pause),
        ('Last problem', last_problem),
    )
    return ProviderHealth(name, connection, can_deliver, blocker, remedy, headline, rows, tone)


class ProviderHealthPanel(QWidget):
    """The provider diagnostics, shown in place of the Apple Music inspection while another
    provider is active. ``compact`` is one line for tight places (the Studio)."""

    refresh_requested = Signal()
    LABEL_WIDTH = 100

    def __init__(self, tokens, compact: bool = False, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.compact = compact
        self.report = None
        self._refresh_needed = False
        col = vbox(self, spacing=8 if not compact else 4)
        head = hbox(spacing=8)
        self.dot = Dot(tokens, 'ok', 8)
        head.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        self.headline = text('', 'small' if compact else 'body_strong', None, wrap=True)
        head.addWidget(self.headline, 1)
        col.addLayout(head)
        self.values = {}
        if not compact:
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(1, 1)
            for i, label in enumerate(('Connection', 'Deliver now', 'Placement', 'Last worked', 'Device', 'Waiting',
                                       'Last problem')):
                key = text(label, 'small', 'muted')
                # Names never squeezed by long values: at least LABEL_WIDTH, or their own width.
                key.setMinimumWidth(max(self.LABEL_WIDTH, key.sizeHint().width()))
                value = text('', 'small', None, wrap=True)
                grid.addWidget(key, i, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(value, i, 1)
                self.values[label] = value
            col.addLayout(grid)
        self.remedy = text('', 'small', 'wait', wrap=True)
        col.addWidget(self.remedy)
        self.refresh_row = QWidget()
        rrow = hbox(self.refresh_row, spacing=8)
        self.refresh_note = text('Part of the window did not update after the switch.', 'small', 'muted', wrap=True)
        self.refresh_button = button('Refresh', tip='Update the window for the active provider again. Nothing is '
                                                    'sent or switched.')
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        rrow.addWidget(self.refresh_note, 1)
        rrow.addWidget(self.refresh_button)
        col.addWidget(self.refresh_row)
        self.refresh_row.hide()
        self.setAccessibleName('Provider diagnostics')

    def show_report(self, report: ProviderHealth, refresh_needed: bool = False):
        if report == self.report and refresh_needed == self._refresh_needed:
            return                         # the same again, as at almost every redraw of the queue
        self.report, self._refresh_needed = report, refresh_needed
        self.dot.set(report.tone)          # a still light: it never breathes here
        title = report.headline if self.compact else f'{report.name}: {report.headline[:1].lower()}{report.headline[1:]}'
        self.headline.setText(title)
        for label, value in report.rows:
            if label in self.values:
                self.values[label].setText(value)
        self.remedy.setText(report.remedy)
        self.remedy.setProperty('tone', 'muted' if report.can_deliver else 'wait')
        self.remedy.style().unpolish(self.remedy)
        self.remedy.style().polish(self.remedy)
        self.refresh_row.setVisible(refresh_needed)
        spoken = '; '.join(f'{label}: {value}' for label, value in report.rows)
        self.setAccessibleDescription(f'{report.headline}. {spoken}. {report.remedy}')
        self.setToolTip('' if not self.compact else plain_tip('\n'.join(f'{l}: {v}' for l, v in report.rows)))
