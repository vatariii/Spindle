"""Read-only presentation adapters: request states, reasons, attribution, history and stats.

Nothing here writes to the request database or changes delivery. History and
statistics use a separate read-only SQLite connection; request states are a
pure mapping of fields the backend already stores.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..native_queue import played_track_match
from ..providers.session import display_name

LOCAL_VIEWER = 'local'


@dataclass(frozen=True)
class RequestView:
    id: int
    title: str
    artist: str
    album: str
    who: str                 # '@handle', 'you' (added in Spindle) or ''
    key: str                 # next | placing | checking | line | look | off | played | removed
    label: str               # full sentence shown beside the request
    short: str               # compact label for tight layouts
    detail: str = ''         # the backend's own latest reason, when known
    created: str = ''        # local HH:MM the request arrived
    url: str = ''
    track_id: str = ''
    actions: tuple = ()      # subset of: open, played, remove, wake, check
    duration_ms: int = 0
    viewer: str = ''         # the requester's name as stored, for search
    status: str = ''         # the store's own status and delivery phase, unchanged
    phase: str = ''
    position: int = 0        # 1-based place in Spindle's order
    provider: str = 'apple_music'
    artwork_id: str = ''     # an Apple Music catalog ID for cover art, or '' (other providers have none here)


def _artwork_id(request) -> str:
    # Cover art is fetched from Apple's catalog by ID, so only an Apple Music ID may be used.
    return request.track_id if getattr(request, 'provider', 'apple_music') == 'apple_music' else ''


def past_view(request) -> RequestView:
    """A played or removed request, for history lists."""
    key = 'played' if request.status == 'played' else 'removed'
    label = 'Played' if key == 'played' else 'Removed from Spindle'
    actions = ('open',) if request.url.startswith(('https://music.apple.com/', 'https://itunes.apple.com/')) else ()
    return RequestView(request.id, request.title, request.artist, request.album, who_of(request), key, label,
                       label, request.last_reason or '', local_time(request.created_at), request.url,
                       request.track_id, actions, request.duration_ms or 0, request.viewer_name,
                       request.status, request.delivery_phase, 0, getattr(request, 'provider', 'apple_music'),
                       _artwork_id(request))


def duration_text(ms: int) -> str:
    if not ms or ms <= 0:
        return ''
    seconds = int(round(ms / 1000))
    return f'{seconds // 60}:{seconds % 60:02d}'


def local_time(iso: str) -> str:
    try:
        moment = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ''
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime('%H:%M')


def who_of(request) -> str:
    if request.viewer_id == LOCAL_VIEWER:
        return 'you'
    return '@' + request.viewer_name if request.viewer_name else ''


def _other_provider_label(r, name: str, active_name: str, held: bool):
    """Labels for a request of a provider other than Apple Music (developer tools only)."""
    if held:
        return 'held', f'Waiting: {name} is not the active provider ({active_name} is)', 'Held'
    if r.status == 'queued' and 'matching_track_playing' in (getattr(r, 'observation', '') or ''):
        return ('next', f'Matching track observed playing in {name}. That is not proof this copy is the one '
                        'playing', 'Matching track seen')
    if r.status == 'queued':
        return ('next', f'Accepted by {name}. That is not proof it is in the queue or will play next',
                'Accepted')
    if r.status == 'pending' and r.delivery_phase == 'set_aside':
        return ('look', f'Needs a look: {name} could not take this request. Nothing was added; remove it',
                'Needs a look')
    if r.delivery_phase == 'quarantined':
        return ('look', f"Needs a look: check {name}'s queue, then mark it played or remove it. Spindle will not "
                        'send it again on its own', 'Needs a look')
    if r.status == 'verifying' and r.delivery_phase == 'add_in_flight':
        return 'checking', f'Sent to {name}. Checking without sending it again', 'Checking'
    if r.status == 'verifying':
        return 'placing', f'Being sent to {name}', 'Sending'
    return 'line', 'Waiting for automatic delivery', 'Waiting'


def view_requests(active, *, native_enabled: bool, background_line: bool, protect_foreground: bool,
                  reasons: dict | None = None, active_provider: str = 'apple_music') -> list[RequestView]:
    """Map the store's active requests to truthful labels, in their real order.

    background_line: background delivery is on and not paused, so requests go
    in one at a time with Play Next and wait for the one ahead to start.
    active_provider: requests of any other provider are shown as held, never as delivered.
    """
    reasons = reasons or {}
    active = list(active)
    placed = [r for r in active if r.status == 'queued' and getattr(r, 'provider', 'apple_music') == 'apple_music']
    ahead = placed[-1].title if placed else ''
    views = []
    first_waiting = True
    for position, r in enumerate(active, 1):
        detail = reasons.get(r.id, '')
        provider = getattr(r, 'provider', 'apple_music')
        if provider != 'apple_music' or active_provider != 'apple_music':
            held = provider != active_provider
            if provider == 'apple_music' and held:
                key, label, short = ('held', f'Waiting: Apple Music is not the active provider '
                                     f'({display_name(active_provider)} is)', 'Held')
            else:
                key, label, short = _other_provider_label(r, display_name(provider), display_name(active_provider),
                                                          held)
            if key in ('look', 'checking'):
                detail = detail or r.last_reason
            actions = ['wake'] if r.status == 'pending' and not held else []
            if r.status == 'verifying':
                actions.append('check')
            actions += ['played', 'remove']
            views.append(RequestView(r.id, r.title, r.artist, r.album, who_of(r), key, label, short, detail,
                                     local_time(r.created_at), r.url, r.track_id, tuple(actions),
                                     r.duration_ms or 0, r.viewer_name, r.status, r.delivery_phase, position,
                                     provider, _artwork_id(r)))
            continue
        if r.status == 'queued':
            key = 'next'
            label = ('Next in Apple Music, confirmed' if background_line
                     else 'In Apple Music Up Next, confirmed')
            short = 'In Apple Music'
            detail = ''
        elif r.status == 'pending' and r.delivery_phase == 'set_aside':
            key = 'look'
            label = 'Needs a look: Apple Music could not take this request. Nothing was added; retry it or remove it'
            short = 'Needs a look'
            detail = detail or r.last_reason
        elif r.delivery_phase == 'quarantined':
            key = 'look'
            label = 'Needs a look: check Playing Next, then mark it played or remove it'
            short = 'Needs a look'
            detail = detail or r.last_reason
        elif r.status == 'verifying' and r.delivery_phase == 'add_in_flight':
            key = 'checking'
            label = 'Sent to Apple Music. Confirming without sending it again'
            short = 'Confirming'
            detail = detail or r.last_reason
        elif r.status == 'verifying':
            key = 'placing'
            label = 'Being placed with Play Next' if background_line else 'Being added to Apple Music'
            short = 'Placing'
        elif not native_enabled:
            key = 'off'
            label = 'Automatic requests are off in Settings'
            short = 'Waiting'
        elif background_line and placed and first_waiting:
            key = 'line'
            label = f'In line, goes in when {ahead} starts playing'
            short = 'In line'
        elif background_line:
            key = 'line'
            label = "In Spindle's line"
            short = 'In line'
        elif protect_foreground:
            key = 'line'
            label = 'Waiting for Apple Music to be in front (game-safe mode)'
            short = 'Waiting'
        else:
            key = 'line'
            label = 'Waiting for automatic delivery'
            short = 'Waiting'
        if r.status == 'pending':
            first_waiting = False
        actions = ['open'] if r.url.startswith(('https://music.apple.com/', 'https://itunes.apple.com/')) else []
        if r.status == 'pending':
            actions.append('wake')
        elif r.status == 'verifying':
            actions.append('check')
        actions += ['played', 'remove']
        views.append(RequestView(r.id, r.title, r.artist, r.album, who_of(r), key, label, short, detail,
                                 local_time(r.created_at), r.url, r.track_id, tuple(actions),
                                 r.duration_ms or 0, r.viewer_name, r.status, r.delivery_phase, position,
                                 provider, _artwork_id(r)))
    return views


_REQUEST_ID = re.compile(r'request #(\d+)', re.IGNORECASE)
_GENERIC = (
    re.compile(r'^Automatic queue request #\d+ pending; will retry without interrupting the active game\.\s*'),
    re.compile(r'^Request #\d+ may already be (?:queued|in Apple Music)\. [^.]*\.\s*'),
    re.compile(r'^Request #\d+ is awaiting verification; no duplicate will be inserted\.\s*'),
    re.compile(r'^Request #\d+ is waiting to play; Playing Next could not be checked yet\.\s*'),
)


class ReasonTracker:
    """Keeps the backend's latest reason per request from its own status messages."""

    def __init__(self):
        self.reasons: dict[int, str] = {}

    def observe(self, message: str) -> int | None:
        match = _REQUEST_ID.search(message or '')
        if not match:
            return None
        request_id = int(match.group(1))
        text = message
        for pattern in _GENERIC:
            text = pattern.sub('', text)
        if text and text != message:
            self.reasons[request_id] = text.strip()
        return request_id

    def forget_missing(self, active_ids):
        for request_id in list(self.reasons):
            if request_id not in active_ids:
                del self.reasons[request_id]


@dataclass(frozen=True)
class Attribution:
    kind: str        # viewer | you | none
    who: str = ''
    detail: str = ''


def attribution(track, active, recent) -> Attribution:
    """Credit the current song to a request only when it matches one exactly."""
    if track is None or not getattr(track, 'title', ''):
        return Attribution('none')
    for request in list(active) + list(recent):
        if request.status in ('queued', 'played') and played_track_match(request.title, request.artist, track):
            if request.viewer_id == LOCAL_VIEWER:
                return Attribution('you', 'you', 'Added in Spindle')
            return Attribution('viewer', '@' + request.viewer_name, f'Requested in Twitch chat at {local_time(request.created_at)}')
    return Attribution('none', '', 'Not a viewer request')


# ------------------------------------------------------------ history and stats

@dataclass
class Stats:
    window: str
    received: int = 0
    confirmed: int = 0
    played: int = 0
    removed: int = 0
    requesters: int = 0
    top_artists: list = field(default_factory=list)
    top_requesters: list = field(default_factory=list)


class History:
    """Read-only view of the request database, used from the interface thread.

    The interface asks for the same history on every queue refresh, log line and song
    change. One read-only connection is kept, and each answer is reused until SQLite
    reports, through PRAGMA data_version, that another connection has written to the
    database. Answers are therefore always current, without re-reading unchanged rows.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._conn = None
        self._version = None
        self._recent = {}
        self._stats = {}
        self._active = None

    def _connect(self):
        conn = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
        return conn

    def _current(self):
        """The kept connection, with the reused answers dropped if the database has changed."""
        if self._conn is None:
            self._conn = self._connect()
        version = self._conn.execute('PRAGMA data_version').fetchone()[0]
        if version != self._version:
            self._version = version
            self._recent.clear()
            self._stats.clear()
            self._active = None
        return self._conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
        self._conn = None
        self._version = None
        self._recent.clear()
        self._stats.clear()
        self._active = None

    def active(self):
        """The requests in line, being checked or in Apple Music, oldest first: the same rows, order
        and conversion as QueueStore.active(). Chat and delivery write the store holding its lock
        while SQLite waits for the disk (synchronous=FULL); reading here, in WAL mode, never waits
        for a writer. None when the database cannot be read this way (the caller uses the store)."""
        if not self.path.exists():
            return []
        try:
            conn = self._current()
            if self._active is None:
                from ..queue_store import QueueStore
                rows = conn.execute("SELECT * FROM song_requests "
                                    "WHERE status IN ('pending','verifying','queued') ORDER BY id ASC").fetchall()
                self._active = [QueueStore._request(row) for row in rows]
        except sqlite3.Error:
            self.close()
            return None
        return list(self._active)

    def recent(self, statuses=('played', 'removed'), limit=50):
        if not self.path.exists():
            return []
        key = (tuple(statuses), limit)
        try:
            conn = self._current()
            if key not in self._recent:
                marks = ','.join('?' * len(statuses))
                rows = conn.execute(f'SELECT * FROM song_requests WHERE status IN ({marks}) '
                                    'ORDER BY id DESC LIMIT ?', (*statuses, limit)).fetchall()
                from ..models import Request
                names = Request.__dataclass_fields__
                self._recent[key] = [Request(**{k: (bool(row[k]) if k == 'clean_requested' else row[k])
                                                for k in names if k in row.keys()}) for row in rows]
        except sqlite3.Error:
            self.close()
            return []
        return list(self._recent[key])

    def stats(self, window: str, since: datetime | None) -> Stats:
        result = Stats(window)
        if not self.path.exists():
            return result
        where, params = ('', ())
        if since is not None:
            where, params = ('WHERE created_at >= ?', (since.astimezone(timezone.utc).isoformat(),))
        try:
            conn = self._current()
            kept = self._stats.get(window)
            if kept is not None and kept[0] == params:
                return replace(kept[1], top_artists=list(kept[1].top_artists),
                               top_requesters=list(kept[1].top_requesters))
            row = conn.execute(
                'SELECT COUNT(*) AS received, '
                "SUM(delivery_phase='verified') AS confirmed, SUM(status='played') AS played, "
                "SUM(status='removed') AS removed, "
                f"COUNT(DISTINCT CASE WHEN viewer_id != '{LOCAL_VIEWER}' THEN viewer_id END) AS requesters "
                f'FROM song_requests {where}', params).fetchone()
            result.received = row['received'] or 0
            result.confirmed = row['confirmed'] or 0
            result.played = row['played'] or 0
            result.removed = row['removed'] or 0
            result.requesters = row['requesters'] or 0
            result.top_artists = [(r['artist'], r['n']) for r in conn.execute(
                f'SELECT artist, COUNT(*) AS n FROM song_requests {where} GROUP BY artist '
                'ORDER BY n DESC, artist LIMIT 5', params)]
            viewer_filter = ('WHERE' if not where else where + ' AND') + f" viewer_id != '{LOCAL_VIEWER}'"
            result.top_requesters = [(r['viewer_name'], r['n']) for r in conn.execute(
                f'SELECT viewer_name, COUNT(*) AS n FROM song_requests {viewer_filter} '
                'GROUP BY viewer_id ORDER BY n DESC, viewer_name LIMIT 5', params)]
            self._stats[window] = (params, replace(result, top_artists=list(result.top_artists),
                                                   top_requesters=list(result.top_requesters)))
        except sqlite3.Error:
            self.close()
        return result


def windows(session_start: datetime):
    now = datetime.now(timezone.utc)
    return [('This session', session_start), ('Last 7 days', now - timedelta(days=7)), ('All time', None)]
