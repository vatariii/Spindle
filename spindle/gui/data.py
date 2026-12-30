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
from ..queue_store import ACCOUNT_CHANGED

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
    actions: tuple = ()      # subset of ACTION_ORDER: open, wake, check, played, retry, resolve, remove
    duration_ms: int = 0
    viewer: str = ''         # the requester's name as stored, for search
    status: str = ''         # the store's own status and delivery phase, unchanged
    phase: str = ''
    position: int = 0        # 1-based place in Spindle's order
    provider: str = 'apple_music'
    artwork_id: str = ''     # an Apple Music catalog ID for cover art, or '' (other providers have none here)
    expect: tuple = ()       # (status, delivery_phase) as shown: the owner's actions compare and set against it
    art_key: str = ''        # cover key: the Apple catalog ID, or 'provider:id' (never looked up at Apple)
    settled: str = ''        # local HH:MM it left the live list (past requests only), as Spindle recorded it
    arrived: str = ''        # when the request arrived, as stored (see way_forgotten)


APPLE = 'apple_music'
AMBIGUOUS = 'same_track_ambiguous'      # evidence: the same song seen again, a new play not told from a replay
MATCHING = 'matching_track_playing'     # evidence: a matching song seen playing, not proof it was this copy


def _evidence(request) -> str:
    return getattr(request, 'observation', '') or ''


def _seen_again(request) -> bool:
    """Matching evidence from the same song starting again: a new play, or a seek back timed like
    one. Spindle cannot tell which (stored as 'restart_or_seek'; 'restart' in Stage 4 profiles)."""
    evidence = _evidence(request)
    return MATCHING in evidence and '"occurrence": "restart' in evidence
ACTION_ORDER = ('open', 'wake', 'check', 'played', 'retry', 'resolve', 'remove')
_APPLE_URLS = ('https://music.apple.com/', 'https://itunes.apple.com/')
SPOTIFY_TRACK_ID = re.compile(r'[0-9A-Za-z]{22}')
SPOTIFY_TRACK_LINK = re.compile(r'https://open\.spotify\.com/track/[0-9A-Za-z]{22}')


def spotify_track_link(track_id) -> str:
    """The canonical Spotify page of one track, built from its stored ID and nothing else, or ''.
    A stored URL is never opened as given: only a 22-character base-62 track ID makes a link."""
    track_id = str(track_id or '')
    return f'https://open.spotify.com/track/{track_id}' if SPOTIFY_TRACK_ID.fullmatch(track_id) else ''


def safe_link(provider, track_id, url) -> str:
    """The one link a request may open: its Apple Music page, or the Spotify track page built from
    its ID. Anything else (another site, a malformed ID) gives ''."""
    provider = provider or APPLE
    if provider == APPLE:
        return url if isinstance(url, str) and url.startswith(_APPLE_URLS) else ''
    if provider == 'spotify':
        return spotify_track_link(track_id)
    return ''


def is_safe_link(url) -> bool:
    return isinstance(url, str) and (url.startswith(_APPLE_URLS) or bool(SPOTIFY_TRACK_LINK.fullmatch(url)))


def _artwork_id(request) -> str:
    # Cover art is fetched from Apple's catalog by ID, so only an Apple Music ID may be used.
    return request.track_id if getattr(request, 'provider', APPLE) == APPLE else ''


def art_key(provider: str, track_id: str) -> str:
    """The key a request's cover is kept under. Apple Music covers use the bare catalog ID (digits);
    any other provider's are scoped by provider name, so they can never meet Apple's cache or be
    looked up there."""
    track_id = str(track_id or '')
    if not track_id:
        return ''
    return track_id if (provider or APPLE) == APPLE else f'{provider}:{track_id}'


def player_of(v) -> str:
    """The display name of a request view's provider ('Apple Music' unless it says otherwise)."""
    return display_name(getattr(v, 'provider', APPLE) or APPLE)


def action_text(v, name: str) -> tuple[str, str, str]:
    """(icon, label, tooltip) for one request action, worded for the request's own provider."""
    provider = getattr(v, 'provider', APPLE) or APPLE
    apple = provider == APPLE
    player = display_name(provider)
    if name == 'open':
        return 'open', f'Open in {player}', f'Open this song in {player}'
    if name == 'wake':
        if not apple and getattr(v, 'phase', '') == 'set_aside':
            return 'retry', 'Wake delivery', (f'Put it back in line, to be sent with the {player} sign-in in use '
                                              'now. Never sends it twice.')
        return 'retry', 'Wake delivery', 'Wake delivery (never sends it twice)'
    if name == 'check':
        if apple:
            return 'search', 'Check Playing Next', 'Check Playing Next (read only, never sends it again)'
        return 'search', 'Check queue', f"Look at {player}'s queue once (read only, never sends it again)"
    if name == 'played':
        return 'check', 'Mark played', 'Mark played'
    if name == 'retry':
        return ('retry', 'Retry anyway', f'Send it to {player} again. The earlier add may already be there, so the '
                'song could play twice. Spindle asks before sending.')
    if name == 'resolve':
        return ('resolve', 'Mark resolved (stop tracking)', f'Stop tracking this request in Spindle. Nothing is '
                f'cancelled or removed in {player}: if the song went in, it stays there.')
    if name == 'remove':
        status = getattr(v, 'status', '')
        if status == 'queued' and apple:
            return ('close', 'Remove from Spindle', "Remove from Spindle. This doesn't remove the song from Apple "
                    "Music's Playing Next.")
        if status == 'queued':
            return 'close', 'Remove from Spindle', f"Remove from Spindle. This doesn't remove the song from {player}."
        if status == 'pending':
            return 'close', 'Remove from Spindle', f"Remove from Spindle. Nothing has been sent to {player} for it."
        return 'close', 'Remove from Spindle', 'Remove from Spindle'
    return 'info', name, name


def _actions(r, *, held: bool, open_link: bool) -> tuple:
    """The owner's actions for a live request, from its stored status and phase only.

    * claimed: an attempt is starting; nothing but opening it, until it settles.
    * pending (in line, set aside or held): wake (not while held), mark played, remove from Spindle.
    * verifying: a read-only check and mark played; once the add may have reached the player
      (add_in_flight, quarantined), "mark resolved" replaces remove, because removing cannot
      cancel anything there. "Retry anyway" only once Spindle has stopped checking (quarantined).
    * queued: mark played, remove from Spindle (the player keeps the song).
    """
    out = ['open'] if open_link else []
    phase = r.delivery_phase or ''
    if r.status == 'verifying' and phase == 'claimed':
        return tuple(out)
    if r.status == 'pending':
        if not held:
            out.append('wake')
        out += ['played', 'remove']
    elif r.status == 'verifying':
        out += ['check', 'played']
        if phase == 'quarantined':
            out.append('retry')
        if phase in ('add_in_flight', 'quarantined'):
            out.append('resolve')
    elif r.status == 'queued':
        out += ['played', 'remove']
    return tuple(out)


# History: why a request left the live list, from the phase the store recorded.
def _past_label(request) -> tuple[str, str]:
    phase = request.delivery_phase or ''
    player = display_name(getattr(request, 'provider', APPLE) or APPLE)
    if phase == 'owner_played':
        return 'played', 'Marked played by you'
    if phase == 'owner_resolved':
        return 'removed', f'Marked resolved. Not cancelled in {player}'
    if phase == 'observed_retired':
        if _seen_again(request):
            return 'played', 'Matching track seen starting again (a replay or a seek; not proof)'
        return 'played', 'Matching track seen playing (not proof)'
    if phase == 'expired_unobserved':
        if AMBIGUOUS in _evidence(request):
            return 'removed', 'No longer tracked (same song seen again, could not tell; not proof)'
        return 'removed', 'No longer tracked (never seen playing)'
    if request.status == 'played':
        return 'played', 'Played'
    return 'removed', 'Removed from Spindle'


# History filters: how a request left the live list, told apart by what Spindle actually knows.
# "Played" is Spindle's own outcome; "Marked by you" is the streamer's decision, not something
# Spindle confirmed; "seen" and "expired" are evidence Spindle kept, never proof that a request played.
HISTORY_FILTERS = (
    ('all', 'All', 'Every request that left the live list.'),
    ('played', 'Played',
     'Spindle placed the request with Play Next and then saw it playing in Apple Music.'),
    ('yours', 'Marked by you',
     'You marked it played or resolved. Your decision, not something Spindle confirmed.'),
    ('seen', 'Seen, not proof',
     'A matching track was seen playing, but Spindle cannot tell it was this request. Not proof it played.'),
    ('expired', 'Expired',
     'Accepted, then no longer tracked: never seen playing, or seen too ambiguously to tell. Not proof either way.'),
)


def history_group(v) -> str:
    """'played', 'yours', 'seen', 'expired' or '' (removed from Spindle; only in All) for a history
    row, from its stored status and phase only: the same rules the stats use."""
    phase = getattr(v, 'phase', '') or ''
    if phase == 'observed_retired':
        return 'seen'
    if phase == 'expired_unobserved':
        return 'expired'
    if phase in ('owner_played', 'owner_resolved'):
        return 'yours'
    if getattr(v, 'status', '') == 'played':
        return 'played'             # Spindle saw it play after placing it (Apple Music)
    return ''


def history_counts(past) -> dict:
    """Counts for the Played and Removed tabs over the history Studio shows, whatever filter is
    chosen, by the rules the Stats page uses: ``played`` (Spindle's outcome plus requests you marked
    played) and ``removed`` (removed from Spindle plus marked resolved). ``seen`` and ``expired`` are
    shown beside them, never added to them, as Stats never counts them as played."""
    counts = {'played': 0, 'seen': 0, 'removed': 0, 'expired': 0}
    for v in past:
        group = history_group(v)
        if group == 'seen':
            counts['seen'] += 1
        elif group == 'expired':
            counts['expired'] += 1
        elif getattr(v, 'key', '') == 'played':
            counts['played'] += 1
        else:
            counts['removed'] += 1
    return counts


def filter_history(past, group: str) -> list:
    """The history rows already loaded, narrowed to one group ('all' keeps them all)."""
    if not group or group == 'all':
        return list(past)
    return [v for v in past if history_group(v) == group]


# Live requests the owner may need to settle: sent (or possibly sent) and not yet known to be in the
# player, or refused and set aside. Held requests wait for their own provider and are not included.
UNRESOLVED_KEYS = ('look', 'checking')


def past_view(request) -> RequestView:
    """A played or removed request, for history lists."""
    key, label = _past_label(request)
    provider = getattr(request, 'provider', APPLE)
    actions = ('open',) if safe_link(provider, request.track_id, request.url) else ()
    return RequestView(request.id, request.title, request.artist, request.album, who_of(request), key, label,
                       label, request.last_reason or '', local_time(request.created_at), request.url,
                       request.track_id, actions, request.duration_ms or 0, request.viewer_name,
                       request.status, request.delivery_phase, 0, provider,
                       _artwork_id(request), (request.status, request.delivery_phase or ''),
                       art_key(provider, request.track_id), local_time(getattr(request, 'updated_at', '')),
                       arrived=request.created_at)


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
    if r.status == 'queued' and AMBIGUOUS in (getattr(r, 'observation', '') or ''):
        return ('next', f'Accepted by {name}. The same song was seen playing again, but Spindle cannot tell a new '
                        'play from a replay. That is not proof', 'Accepted')
    if r.status == 'queued' and _seen_again(r):
        return ('next', f'The same song was seen starting again in {name}: a new play, or a seek back to the '
                        'start. That is not proof this copy is the one playing', 'Matching track seen')
    if r.status == 'queued' and MATCHING in _evidence(r):
        return ('next', f'Matching track observed playing in {name}. That is not proof this copy is the one '
                        'playing', 'Matching track seen')
    if r.status == 'queued':
        return ('next', f'Accepted by {name}. That is not proof it is in the queue or will play next',
                'Accepted')
    if r.status == 'pending' and r.delivery_phase == 'set_aside':
        if getattr(r, 'delivery_outcome', '') == ACCOUNT_CHANGED:
            return ('look', f'Needs a look: taken with a different {name} sign-in or app. Nothing was sent. Wake it to '
                            'send it with the sign-in in use now, or remove it', 'Needs a look')
        return ('look', f'Needs a look: {name} could not take this request. Nothing was added; remove it',
                'Needs a look')
    if r.delivery_phase == 'quarantined':
        return ('look', f"Needs a look: check {name}'s queue, then mark it played or resolved. Spindle will not "
                        'send it again on its own', 'Needs a look')
    if r.status == 'verifying' and r.delivery_phase == 'add_in_flight':
        return 'checking', f'Sent to {name}. Checking without sending it again', 'Checking'
    if r.status == 'verifying':
        return 'placing', f'Being sent to {name}', 'Sending'
    return 'line', 'Waiting for automatic delivery', 'Waiting'


def view_requests(active, *, native_enabled: bool, background_line: bool, protect_foreground: bool,
                  reasons: dict | None = None, active_provider: str = 'apple_music') -> list[RequestView]:
    """Map the store's active requests to truthful labels, in their real order.

    background_line: background delivery is on, so requests go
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
            actions = _actions(r, held=held, open_link=bool(safe_link(provider, r.track_id, r.url)))
            views.append(RequestView(r.id, r.title, r.artist, r.album, who_of(r), key, label, short, detail,
                                     local_time(r.created_at), r.url, r.track_id, actions,
                                     r.duration_ms or 0, r.viewer_name, r.status, r.delivery_phase, position,
                                     provider, _artwork_id(r), (r.status, r.delivery_phase or ''),
                                     art_key(provider, r.track_id), arrived=r.created_at))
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
            label = 'Needs a look: check Playing Next, then mark it played or resolved'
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
        actions = _actions(r, held=False, open_link=r.url.startswith(_APPLE_URLS))
        views.append(RequestView(r.id, r.title, r.artist, r.album, who_of(r), key, label, short, detail,
                                 local_time(r.created_at), r.url, r.track_id, actions,
                                 r.duration_ms or 0, r.viewer_name, r.status, r.delivery_phase, position,
                                 provider, _artwork_id(r), (r.status, r.delivery_phase or ''),
                                 art_key(provider, r.track_id), arrived=r.created_at))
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


# Which request a playing song belongs to. One rule (is_request_for), used wherever a song is tied to
# a request: the credit, the cover that flies into place, the song's link and, through the credit,
# local export.

def _provider_of(item) -> str:
    """The provider a request or a playing song names. A history row from before providers existed has
    no such field and is Apple Music's; one that is there but empty names nobody ('')."""
    return getattr(item, 'provider', APPLE) or ''


def is_request_for(request, track) -> bool:
    """True when the playing ``track`` may be credited to ``request``: sent to the player, for the same
    provider and (Spotify) taken under the sign-in the song was read under, and the same song. When
    both name a track ID the IDs decide; otherwise (Windows reports none for Apple Music) the title
    and the artist do."""
    if track is None or not getattr(track, 'title', '') or request.status not in ('queued', 'played'):
        return False
    provider = _provider_of(request)
    if not provider or provider != _provider_of(track):
        return False
    if provider == 'spotify':
        taken_under = getattr(request, 'delivery_backend', '') or ''
        if not taken_under or taken_under != getattr(track, 'sign_in', ''):
            return False
    wanted, playing = str(request.track_id or ''), str(getattr(track, 'track_id', '') or '')
    if wanted and playing:
        return wanted == playing
    return played_track_match(request.title, request.artist, track)


@dataclass(frozen=True)
class Attribution:
    kind: str        # viewer | you | none
    who: str = ''
    detail: str = ''
    request_id: int = 0         # the request credited, for this window only (never exported)
    provider: str = ''          # its provider; local export takes an Apple Music credit only


def way_forgotten(created_at: str) -> bool:
    """Whether a request that names no redemption may have had one: redemptions are deleted
    ``RETENTION_DAYS`` after they are settled, and an Apple Music request is kept longer than that."""
    from ..channel_points import RETENTION_DAYS
    try:
        arrived = datetime.fromisoformat(str(created_at or ''))
    except ValueError:
        return False
    if arrived.tzinfo is None:
        arrived = arrived.replace(tzinfo=timezone.utc)
    return arrived < datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)


def attribution(track, active, recent, points_ids=()) -> Attribution:
    """Credit the current song to a request only when it is that request's song (is_request_for).
    ``points_ids``: the requests that came from a Channel Points redemption."""
    if track is None or not getattr(track, 'title', ''):
        return Attribution('none')
    for request in list(active) + list(recent):
        if is_request_for(request, track):
            if request.viewer_id == LOCAL_VIEWER:
                return Attribution('you', 'you', 'Added in Spindle', request.id, _provider_of(request))
            where = ('with Channel Points' if request.id in points_ids else
                     'on Twitch' if way_forgotten(request.created_at) else 'in Twitch chat')
            return Attribution('viewer', '@' + request.viewer_name,
                               f'Requested {where} at {local_time(request.created_at)}', request.id,
                               _provider_of(request))
    return Attribution('none', '', 'Not a viewer request')


# ------------------------------------------------------------ history and stats

@dataclass
class Stats:
    window: str
    received: int = 0
    confirmed: int = 0
    accepted: int = 0           # adds an append-only service (Spotify) acknowledged; never proof it played
    played: int = 0
    removed: int = 0
    requesters: int = 0
    top_artists: list = field(default_factory=list)
    top_requesters: list = field(default_factory=list)
    # Told apart rather than added together (Stage 2): Spindle's own playback outcome, a matching
    # track seen (not proof), accepted and never seen, and the streamer's own decisions.
    seen_played: int = 0        # Spindle saw it play after placing it (its own outcome)
    observed: int = 0           # a matching track was seen playing; not proof this copy played
    expired: int = 0            # accepted, never seen playing, no longer tracked
    owner_played: int = 0       # marked played by the streamer: a decision, not evidence
    resolved: int = 0           # marked resolved by the streamer (counted in removed too)
    provider: str = ''          # the provider these counts are for ('' = every provider, older callers)
    available: bool = True      # False when the history could not be read: unknown, not zero


_UNREADABLE = object()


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
        self._points = None
        self._made = {}             # active requests: id -> (the row as read, its Request)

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
            self._points = None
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
        self._points = None
        self._made.clear()

    def _converted(self, rows) -> list:
        """The active rows as requests, reusing the Request of every row that reads exactly as it did
        last time: one change in a long line no longer converts the whole line again. Only the rows
        just read are kept, so a deleted request is not remembered here."""
        from ..queue_store import QueueStore
        made = {}
        for row in rows:
            read, known = tuple(row), self._made.get(row['id'])
            made[row['id']] = known if known is not None and known[0] == read else (read, QueueStore._request(row))
        self._made = made
        return [request for _read, request in made.values()]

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
                rows = conn.execute("SELECT * FROM song_requests "
                                    "WHERE status IN ('pending','verifying','queued') ORDER BY id ASC").fetchall()
                self._active = self._converted(rows)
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
                from ..queue_store import QueueStore
                self._recent[key] = QueueStore._requests(rows)
        except sqlite3.Error:
            self.close()
            return []
        return list(self._recent[key])

    def stats(self, window: str, since: datetime | None, provider: str | None = None) -> Stats:
        """Counts for one time window, from the stored rows only. With ``provider`` the counts are
        that provider's alone, so Apple Music and Spotify numbers are never added together. When
        the database cannot be read, ``available`` is False: the numbers are unknown, not zero."""
        result = Stats(window, provider=provider or '')
        if not self.path.exists():
            return result
        clauses, params = [], []
        if since is not None:
            clauses.append('created_at >= ?')
            params.append(since.astimezone(timezone.utc).isoformat())
        if provider:
            clauses.append('provider = ?')
            params.append(provider)
        params = tuple(params)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        cache_key = (window, provider or '')
        try:
            conn = self._current()
            kept = self._stats.get(cache_key)
            if kept is not None and kept[0] == params:
                return replace(kept[1], top_artists=list(kept[1].top_artists),
                               top_requesters=list(kept[1].top_requesters))
            row = conn.execute(
                'SELECT COUNT(*) AS received, '
                "SUM(delivery_phase='verified' OR (provider='apple_music' AND delivery_outcome='confirmed' "
                "AND delivery_phase NOT IN ('observed_retired','expired_unobserved'))) AS confirmed, "
                "SUM(provider!='apple_music' AND delivery_outcome='accepted') AS accepted, "
                "SUM(status='played' AND delivery_phase NOT IN ('observed_retired','expired_unobserved')) AS played, "
                "SUM(status='played' AND delivery_phase NOT IN "
                "('observed_retired','expired_unobserved','owner_played')) AS seen_played, "
                "SUM(delivery_phase='observed_retired') AS observed, "
                "SUM(delivery_phase='expired_unobserved') AS expired, "
                "SUM(delivery_phase='owner_played') AS owner_played, "
                "SUM(delivery_phase='owner_resolved') AS resolved, "
                "SUM(status='removed') AS removed, "
                f"COUNT(DISTINCT CASE WHEN viewer_id != '{LOCAL_VIEWER}' THEN viewer_id END) AS requesters "
                f'FROM song_requests {where}', params).fetchone()
            for name in ('received', 'confirmed', 'accepted', 'played', 'seen_played', 'observed', 'expired',
                         'owner_played', 'resolved', 'removed', 'requesters'):
                setattr(result, name, row[name] or 0)
            result.top_artists = [(r['artist'], r['n']) for r in conn.execute(
                f'SELECT artist, COUNT(*) AS n FROM song_requests {where} GROUP BY artist '
                'ORDER BY n DESC, artist LIMIT 5', params)]
            viewer_filter = ('WHERE' if not where else where + ' AND') + f" viewer_id != '{LOCAL_VIEWER}'"
            result.top_requesters = [(r['viewer_name'], r['n']) for r in conn.execute(
                f'SELECT viewer_name, COUNT(*) AS n FROM song_requests {viewer_filter} '
                'GROUP BY viewer_id ORDER BY n DESC, viewer_name LIMIT 5', params)]
            self._stats[cache_key] = (params, replace(result, top_artists=list(result.top_artists),
                                                      top_requesters=list(result.top_requesters)))
        except sqlite3.Error:
            self.close()
            return Stats(window, provider=provider or '', available=False)
        return result

    def providers_with_history(self, since: datetime | None = None) -> list[str]:
        """The providers that have requests in this window, Apple Music first. [] if unreadable."""
        if not self.path.exists():
            return []
        where, params = ('', ())
        if since is not None:
            where, params = ('WHERE created_at >= ?', (since.astimezone(timezone.utc).isoformat(),))
        key = ('providers', params)
        try:
            conn = self._current()
            if key not in self._recent:
                rows = conn.execute(f'SELECT DISTINCT provider FROM song_requests {where}', params).fetchall()
                self._recent[key] = sorted((r[0] or APPLE for r in rows), key=lambda p: (p != APPLE, p))
        except sqlite3.Error:
            self.close()
            return []
        return list(self._recent[key])

    def points_request_ids(self, request_ids=None):
        """The ids of requests that came from a Channel Points redemption, read from the ledger
        (read only), or None when the ledger cannot be read (no such table yet, or an error): then
        Channel Points is not offered as a source at all, rather than shown as empty."""
        if not self.path.exists():
            return None
        try:
            conn = self._current()
            if self._points is None:
                try:
                    rows = conn.execute('SELECT request_id FROM reward_redemptions '
                                        'WHERE request_id IS NOT NULL').fetchall()
                    self._points = frozenset(int(r[0]) for r in rows)
                except sqlite3.OperationalError:
                    self._points = _UNREADABLE     # no ledger table: asked again once the database changes
        except sqlite3.Error:
            self.close()
            return None
        if self._points is _UNREADABLE:
            return None
        if request_ids is None:
            return self._points
        return self._points.intersection(request_ids)


def windows(session_start: datetime):
    now = datetime.now(timezone.utc)
    return [('This session', session_start), ('Last 7 days', now - timedelta(days=7)), ('All time', None)]


# ------------------------------------------------------------ Studio filters and list updates

def diff_rows(old_keys, new_keys):
    """How to turn the rows keyed ``old_keys`` into ``new_keys`` with removals and insertions only.

    Returns (removed, inserted): ``removed`` are row numbers in the old list, highest first (so
    each removal leaves the next one's number valid); ``inserted`` are row numbers in the new list,
    lowest first. Returns None when the rows that stay changed their order (or a key repeats): the
    caller then resets, which only a reorder needs."""
    old_keys, new_keys = list(old_keys), list(new_keys)
    old_set, new_set = set(old_keys), set(new_keys)
    if len(old_set) != len(old_keys) or len(new_set) != len(new_keys):
        return None
    if [k for k in old_keys if k in new_set] != [k for k in new_keys if k in old_set]:
        return None
    removed = [row for row in range(len(old_keys) - 1, -1, -1) if old_keys[row] not in new_set]
    inserted = [row for row, k in enumerate(new_keys) if k not in old_set]
    return removed, inserted


def runs(rows):
    """Row numbers grouped into consecutive (first, last) blocks, lowest first, so a model can
    announce each block once."""
    out = []
    for row in sorted(rows):
        if out and row == out[-1][1] + 1:
            out[-1] = (out[-1][0], row)
        else:
            out.append((row, row))
    return out


# Where a live request came from. Chat and the request box are told apart by the stored viewer
# (the request box stores the local viewer); Channel Points by the ledger's own link to the request.
SOURCES = (('all', 'All sources'), ('chat', 'Twitch chat'), ('local', 'Added by you'),
           ('points', 'Channel Points'))
# What a live request is doing, from its view key (the store's status and phase).
STATUS_GROUPS = (('all', 'Any status'), ('waiting', 'Waiting'), ('sending', 'Being sent'),
                 ('in_player', 'In the player'))
_STATUS_OF = {'line': 'waiting', 'off': 'waiting', 'placing': 'sending', 'checking': 'sending', 'next': 'in_player'}


def source_of(v, points_ids=None) -> str:
    """'points', 'local' or 'chat' for one request view."""
    if points_ids and v.id in points_ids:
        return 'points'
    return 'local' if getattr(v, 'who', '') == 'you' else 'chat'


def status_group(v) -> str:
    return _STATUS_OF.get(getattr(v, 'key', ''), '')


def status_group_label(key: str, player: str) -> str:
    if key == 'in_player':
        return f'In {player}'
    return dict(STATUS_GROUPS).get(key, key)


def filter_requests(views_, source: str = 'all', status: str = 'all', points_ids=None) -> list:
    """The views that match a source and a status group ('all' keeps everything). A Channel Points
    filter with no readable ledger matches nothing rather than guessing."""
    out = []
    for v in views_:
        if source and source != 'all':
            if source == 'points' and points_ids is None:
                continue
            if source_of(v, points_ids) != source:
                continue
        if status and status != 'all' and status_group(v) != status:
            continue
        out.append(v)
    return out


_SOURCE_WORDS = {'chat': 'from Twitch chat', 'local': 'added by you', 'points': 'from Channel Points'}
_TAB_WORDS = {'next': 'in Up next', 'look': 'that need a look', 'held': 'held', 'played': 'played',
              'removed': 'removed'}


def studio_empty_text(tab: str, *, source: str = 'all', status: str = 'all', query: str = '',
                      tab_has_rows: bool = False, filtered_has_rows: bool | None = None,
                      player: str = 'Apple Music', intake_open: bool = True, sending_on: bool = True,
                      how: str = 'Viewers can type !sr followed by a song and artist in chat.') -> str:
    """What an empty request list says: why it is empty and what would fill it. ``tab_has_rows``:
    the tab has requests before any filter; ``filtered_has_rows``: some are left after the source and
    status filters (before the search); ``how``: how viewers request songs, a whole sentence."""
    if filtered_has_rows is None:
        filtered_has_rows = tab_has_rows
    if query and filtered_has_rows:
        return f'No requests match “{query}”.'
    if tab_has_rows and (source != 'all' or status != 'all'):
        parts = []
        if status != 'all':
            parts.append(status_group_label(status, player).lower())
        if source != 'all':
            parts.append(_SOURCE_WORDS.get(source, ''))
        return f'No requests {" and ".join(p for p in parts if p)} {_TAB_WORDS.get(tab, "")}. ' \
               'Choose Filter, then Show everything, to see the rest.'
    if tab == 'next':
        if not intake_open:
            return 'Nothing waiting, and requests are paused: viewers are told requests are closed. ' \
                   'Choose Open requests to take them again.'
        if not sending_on:
            return 'Nothing waiting. Sending is paused, so new requests will wait here until you resume sending.'
        return f'No requests waiting. {how} You can request a song from Now.'
    return {'look': 'Nothing needs a look. Requests Spindle could not place, or could not confirm, appear here.',
            'held': 'No requests are held for another provider.',
            'played': 'Played requests appear here.',
            'removed': 'Requests removed from Spindle appear here.'}.get(tab, '')


# ------------------------------------------------------------ Activity

# What kind of event an activity line is, told apart the way the request states are: a request
# arriving, Spindle's confirmed placement, an add a service only accepted, a matching song seen,
# the streamer's own decision, and problems.
ACTIVITY_KINDS = {
    'request': 'Request', 'confirmed': 'Confirmed', 'accepted': 'Accepted', 'playing': 'Seen playing',
    'owner': 'Your decision', 'attention': 'Needs you', 'twitch': 'Twitch', 'settings': 'Settings',
    'info': 'Note',
}
ACTIVITY_FILTERS = (('all', 'Everything'), ('requests', 'Requests'), ('delivery', 'Delivery'),
                    ('owner', 'Your decisions'), ('attention', 'Needs attention'))
# The lines the window logs for the streamer's own actions (ui.py), as whole sentences from the
# start of the line. Song titles, viewers' words, a service's wait and an error can hold the same
# words further in ("Cleared Skies", "sending paused for 30 s"): those are not a decision.
_OWNER_LINES = re.compile(
    r'Request #\d+ (?:marked (?:played|removed|resolved)|was not sent again|goes back in line at your request)\.'
    r'|Cleared \d+ waiting requests?\.'
    r'|Requests are open again\.|Requests are paused: new requests are refused\.|Requests are paused: new requests in chat are refused\.'
    r'|Sending requests is on\.|Sending paused: requests are taken and wait until you resume\.')


def activity_kind(message: str, kind: str) -> str:
    """The kind shown for an activity line: the stored kind, except that the streamer's own
    decisions (marked played, removed, resolved, cleared, requests or sending paused and resumed)
    are told apart from what Spindle saw happen."""
    if kind in ('info', 'settings', 'confirmed') and _OWNER_LINES.match(message or ''):
        return 'owner'
    return kind if kind in ACTIVITY_KINDS else 'info'


def activity_matches(mode: str, kind: str) -> bool:
    if mode == 'requests':
        return kind == 'request'
    if mode == 'delivery':
        return kind in ('confirmed', 'accepted', 'playing')
    if mode == 'owner':
        return kind == 'owner'
    if mode == 'attention':
        return kind == 'attention'
    return True


# ------------------------------------------------------------ Stats

def stats_groups(stats: Stats, player: str, provider: str) -> list:
    """The Stats page's numbers, grouped by what they mean, for one provider: a list of
    (group title, [(key, value or None, caption)]). None means the number is not available (the
    history could not be read, or the provider cannot report it), never zero."""
    ok = stats.available

    def val(n):
        return n if ok else None
    apple = (provider or APPLE) == APPLE
    requests = ('Requests', [('received', val(stats.received), "taken into Spindle's line"),
                             ('requesters', val(stats.requesters), 'viewers requested songs')])
    if apple:
        delivery = ('Delivery', [('confirmed', val(stats.confirmed), 'confirmed in Apple Music')])
        playback = ('Playback', [('seen_played', val(stats.seen_played), 'seen playing by Spindle')])
    else:
        delivery = ('Delivery', [('accepted', val(stats.accepted), f'accepted by {player} (not proof)'),
                                 ('confirmed', None, f'confirmed: not available with {player}')])
        playback = ('Playback', [('observed', val(stats.observed), 'matching song seen (not proof)'),
                                 ('expired', val(stats.expired), 'never seen, no longer tracked')])
    decisions = ('Your decisions', [('owner_played', val(stats.owner_played), 'marked played by you'),
                                    ('removed', val(stats.removed), 'removed in Spindle')])
    return [requests, delivery, playback, decisions]


def number_text(value) -> str:
    """A count, or an em dash for a number that is not available (never shown as 0)."""
    return '—' if value is None else str(value)
