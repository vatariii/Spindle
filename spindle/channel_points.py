"""Channel Points song requests: a viewer redeems a reward, types a song, and Spindle takes it like
``!sr``, with the music service requests go to (Apple Music or Spotify). Off unless the streamer turns
it on; viewers may then use it beside chat or instead of it (spindle.request_mode).

What Twitch allows (checked against dev.twitch.tv on 2026-12-16; see docs/CHANNEL_POINTS.md)
-------------------------------------------------------------------------------------------
* EventSub ``channel.channel_points_custom_reward_redemption.add`` version 1, condition
  ``broadcaster_user_id`` (required) and ``reward_id`` (optional), needs ``channel:read:redemptions``
  or ``channel:manage:redemptions`` from the broadcaster.
* Only the app (Client ID) that created a reward may read its redemptions (Get Custom Reward
  Redemption) or change them (Update Redemption Status, FULFILLED or CANCELED, only while
  UNFULFILLED). Both need ``channel:manage:redemptions`` for writing; Create Custom Rewards needs it
  too. Every Channel Points endpoint answers 403 for a channel that is not Affiliate or Partner.
* ``should_redemptions_skip_request_queue``: such a reward's redemptions arrive already FULFILLED,
  so nobody can refund them any more.

So Spindle distinguishes two kinds of reward:

* **managed**: created by Spindle's Twitch app, on the streamer's click. Spindle completes the
  redemption when the song is placed, and returns the points when it provably did not place the song
  (refused, or removed before anything was sent). Placed means: Apple Music confirmed it in Playing
  Next, or Spotify accepted the add (Spotify never says more).
* **external**: any other reward (made in the Twitch dashboard or by another app). Spindle takes
  the request and never touches the redemption: the streamer completes or refunds it in Twitch.

Durable identity and exactly-once
---------------------------------
Every redemption is one row of ``reward_redemptions``, keyed by (broadcaster id, reward id,
redemption id), with the EventSub message id it first came in. The row is written before the song
is searched for, so a repeat of the event (a duplicate delivery, a replay after a reconnect, a
second Spindle window) finds it and does nothing. The request is admitted in the same SQLite
transaction that moves the row from ``received`` to ``admitted`` (QueueStore.admission_hook), so
neither is ever saved without the other; a crash in between leaves a ``received`` row with no
request, which is admitted on the next start.

The row's ``points`` state is what Spindle does with the viewer's points. It is kept apart from the
request's delivery status (song_requests) and only ever derived from it:

    awaiting ──(the song was placed)───────────────────────> fulfil_pending ─> fulfil_sending ─> fulfilled
       │
       ├──(refused, or removed before anything was sent)──> refund_pending ─> refund_sending ─> refunded
       │                                    (automatic refunds off: refund_held, the streamer decides)
       └──(anything Spindle cannot prove either way)──────> manual_review (the streamer decides)
    external: a reward Spindle does not manage; never written to.

``*_pending`` is the outbox. Before each write the row is moved to ``*_sending`` and committed, so
after a timeout, an unclear answer or a crash Spindle never writes again blindly: it reads the
redemption's status from Twitch first (authoritative) and only writes again if Twitch still says
UNFULFILLED, a limited number of times, after which it asks the streamer.

Who may write
-------------
Everything Spindle does with points belongs to one session: a Twitch connection that set Channel
Points up, with its account, Client ID and permissions (``session_started``). It ends when that
connection is lost, stopped or refused (``session_ended``); moving to another EventSub server does
not end it. A session's number is never used again. A choice is saved, and a write is decided on,
under one lock with that check, and the check is repeated right before each call to Twitch goes out;
the lock is never held while waiting for Twitch. So once a session has ended nothing more is sent for
it, what was decided waits in the outbox for the same account and Client ID, and nothing an old
connection still does late can change the new one.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from .commands import Reply, request_words
from .queue_store import SPOTIFY_RETENTION_DAYS, QueueError, QueueStore, forget_redemption_words, never_added
from .request_mode import CHAT_WORKS, about_chat

_log = logging.getLogger(__name__)

REDEMPTION_ADD = 'channel.channel_points_custom_reward_redemption.add'
READ_SCOPE = 'channel:read:redemptions'
MANAGE_SCOPE = 'channel:manage:redemptions'
ELIGIBLE_BROADCASTER_TYPES = frozenset({'affiliate', 'partner'})
_REWARDS = 'channel_points/custom_rewards'
_REDEMPTIONS = 'channel_points/custom_rewards/redemptions'

MAX_WRITES = 3              # writes of one decision before the streamer is asked
MAX_CHECKS = 5              # failed status reads of an unclear write before the streamer is asked
MAX_INTAKE_TRIES = 3        # admissions that crashed (not refused) before the redemption is refused
RETRY_SECONDS = 15          # after a write Twitch refused before acting (5xx aside), times the attempt
RATE_LIMIT_SECONDS = 30     # after a 429 without a usable reset time
RATE_LIMIT_MAX_SECONDS = 900    # a reset time further away than this is a wrong clock, not a limit
FOLLOW_RETRY_SECONDS = 15   # after Twitch could not make a subscription (5xx, no answer), doubling
FOLLOW_RETRY_MAX_SECONDS = 300
RETENTION_DAYS = 30         # finished rows (viewer names, song text) are deleted after this ...
                            # ... those taken with Spotify after SPOTIFY_RETENTION_DAYS, as its requests are

# The music services a redemption can be taken with, and what each says that settles its points: Apple
# Music is asked whether the song is in Playing Next; Spotify only says that it accepted the add.
PLAYERS = {'apple_music': 'Apple Music', 'spotify': 'Spotify'}
_PLACED = {'apple_music': 'Apple Music confirmed the song in Playing Next.',
           'spotify': 'Spotify accepted the song.'}

POINTS_OPEN = ('awaiting', 'fulfil_pending', 'fulfil_sending', 'refund_pending', 'refund_sending')
POINTS_ASK = ('manual_review', 'refund_held')
POINTS_DONE = ('fulfilled', 'refunded', 'external', 'left_to_streamer')

_CREATE = '''CREATE TABLE IF NOT EXISTS reward_redemptions (
    broadcaster_id TEXT NOT NULL,
    reward_id TEXT NOT NULL,
    redemption_id TEXT NOT NULL,
    event_message_id TEXT NOT NULL DEFAULT '',
    client_id TEXT NOT NULL DEFAULT '',
    managed INTEGER NOT NULL DEFAULT 0,
    user_id TEXT NOT NULL DEFAULT '',
    user_name TEXT NOT NULL DEFAULT '',
    user_input TEXT NOT NULL DEFAULT '',
    reward_title TEXT NOT NULL DEFAULT '',
    cost INTEGER NOT NULL DEFAULT 0,
    redeemed_at TEXT NOT NULL DEFAULT '',
    intake TEXT NOT NULL DEFAULT 'received',
    intake_tries INTEGER NOT NULL DEFAULT 0,
    request_id INTEGER,
    points TEXT NOT NULL DEFAULT 'awaiting',
    twitch_status TEXT NOT NULL DEFAULT '',
    writes INTEGER NOT NULL DEFAULT 0,
    checks INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (broadcaster_id, reward_id, redemption_id)
)'''
_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS reward_redemptions_request ON reward_redemptions(request_id) '
    'WHERE request_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS reward_redemptions_points ON reward_redemptions(points)',
)

BATCH = 500                 # request ids per SELECT in for_requests (well under SQLite's limit)
LIST_LENGTHS = (32, 128, BATCH)     # the only lengths its list of ids has in the SQL text
ATTENTION_PAGE = 20         # attention rows per page
MAX_ATTENTION_PAGE = 200
# What the streamer should know about (table r = reward_redemptions, s = song_requests).
_ATTENTION_WHERE = (
    "r.points IN ('manual_review','refund_held','fulfil_sending','refund_sending') "
    "OR (r.points='external' AND r.intake='refused') "
    "OR r.intake='received' "
    "OR (r.request_id IS NOT NULL AND s.id IS NULL "
    "AND r.points NOT IN ('fulfilled','refunded','left_to_streamer'))")
STREAMER_CHOICE = 'The streamer chose to'     # how a decision of the streamer's starts its reason


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


class RewardsError(RuntimeError):
    """A Channel Points setup step failed; the message is a sentence for the streamer."""


class AlreadyHandled(QueueError):
    """The redemption was admitted or refused already (another window, a replay)."""


# ------------------------------------------------------------------------------------- scopes

def scope_for(managed: bool) -> str:
    """The least extra permission: reading redemptions for a reward Spindle only reads, managing
    them for the reward Spindle created (to complete, refund or create it)."""
    return MANAGE_SCOPE if managed else READ_SCOPE


def has_scope(granted, needed: str) -> bool:
    granted = set(granted or ())
    return needed in granted or (needed == READ_SCOPE and MANAGE_SCOPE in granted)


def requested_scopes(base: str, extra: str = '') -> str:
    """The scopes asked for at sign-in: the chat scopes alone unless the streamer chose to allow
    Channel Points (then the one extra scope). The chat scopes never change."""
    words = base.split()
    for word in (extra or '').split():
        if word not in words:
            words.append(word)
    return ' '.join(words)


# ------------------------------------------------------------------------------------- availability

@dataclass(frozen=True)
class Availability:
    state: str          # off / unavailable_provider / not_eligible / no_reward / needs_permission /
                        # disabled / setting_up / ready / ready_external
    sentence: str
    can_admit: bool = False
    can_manage: bool = False


def availability(settings, *, provider: str, granted_scopes=None, broadcaster_type=None,
                 problem: str = '') -> Availability:
    """Whether Channel Points requests work now, and a plain sentence saying why not. Chat requests
    are never affected. ``granted_scopes`` / ``broadcaster_type`` None: not known yet (not signed in)."""
    if not getattr(settings, 'channel_points_enabled', False):
        return Availability('off', 'Channel Points requests are off.')
    if provider not in PLAYERS:
        return Availability('unavailable_provider', about_chat(
            settings, f'Channel Points requests do not work with this music service. {CHAT_WORKS}'))
    if broadcaster_type is not None and broadcaster_type not in ELIGIBLE_BROADCASTER_TYPES:
        return Availability('not_eligible', about_chat(
            settings, 'Channel Points need a Twitch Affiliate or Partner channel, so this is off for your channel. '
                      + CHAT_WORKS))
    reward_id = getattr(settings, 'channel_points_reward_id', '')
    if not reward_id:
        return Availability('no_reward', about_chat(
            settings, f'Choose the reward viewers redeem to request a song, or let Spindle create one. {CHAT_WORKS}'))
    managed = bool(getattr(settings, 'channel_points_reward_managed', False))
    needed = scope_for(managed)
    if granted_scopes is not None and not has_scope(granted_scopes, needed):
        return Availability('needs_permission', about_chat(
            settings, 'Spindle needs one more Twitch permission for Channel Points. Allow it from Settings (you sign '
                      f'in to Twitch again). {CHAT_WORKS}'))
    if problem:
        return Availability('disabled', about_chat(settings, problem))
    title = getattr(settings, 'channel_points_reward_title', '') or 'your reward'
    if managed:
        refunds = ('returns the points when a request is refused or removed before it was sent'
                   if getattr(settings, 'channel_points_auto_refund', True)
                   else 'leaves refunds for you to decide')
        placed = ('Spotify accepts the song' if provider == 'spotify' else
                  'Apple Music confirms the song in Playing Next')
        return Availability('ready', f'Spindle takes song requests from "{title}". It completes a redemption once '
                                     f'{placed}, and {refunds}.',
                            can_admit=True, can_manage=True)
    return Availability('ready_external',
                        f'Spindle takes song requests from "{title}". Spindle did not create this reward, so it '
                        'cannot complete or refund its redemptions: do that in your Twitch reward queue.',
                        can_admit=True)


def subscription_body(broadcaster_id: str, reward_id: str, session_id: str) -> dict:
    """The EventSub subscription for one reward's redemptions, on a WebSocket session."""
    condition = {'broadcaster_user_id': broadcaster_id}
    if reward_id:
        condition['reward_id'] = reward_id
    return {'type': REDEMPTION_ADD, 'version': '1', 'condition': condition,
            'transport': {'method': 'websocket', 'session_id': session_id}}


# ------------------------------------------------------------------------------------- the ledger

@dataclass(frozen=True)
class Redemption:
    broadcaster_id: str
    reward_id: str
    redemption_id: str
    event_message_id: str = ''
    client_id: str = ''
    managed: bool = False
    user_id: str = ''
    user_name: str = ''
    user_input: str = ''
    reward_title: str = ''
    cost: int = 0
    redeemed_at: str = ''
    intake: str = 'received'
    intake_tries: int = 0
    request_id: int | None = None
    points: str = 'awaiting'
    twitch_status: str = ''
    writes: int = 0
    checks: int = 0
    next_attempt_at: str = ''
    reason: str = ''
    created_at: str = ''
    updated_at: str = ''
    version: int = 0            # bumped by every change: what the interface showed is compared with it
    provider: str = ''          # the music service it was taken with, once it was; '' before (and in 1.0.0)

    @property
    def player(self) -> str:
        return PLAYERS.get(self.provider or 'apple_music', 'the music service')

    @property
    def key(self) -> tuple:
        return self.broadcaster_id, self.reward_id, self.redemption_id

    @property
    def refundable_by_spindle(self) -> bool:
        return self.managed

    def describe(self) -> str:
        """One plain sentence for the interface."""
        if not self.managed:
            return 'Spindle cannot complete or refund this one (not a Spindle reward). Use your Twitch reward queue.'
        return {
            'awaiting': f'Waiting for the song to reach {self.player}.',
            'fulfil_pending': 'Completing the redemption in Twitch.',
            'fulfil_sending': 'Completing the redemption in Twitch (checking the answer).',
            'fulfilled': 'Completed in Twitch.',
            'refund_pending': 'Returning the points.',
            'refund_sending': 'Returning the points (checking the answer).',
            'refunded': 'Points returned.',
            'refund_held': 'Not placed. The points can be returned: automatic refunds are off, so it waits for you.',
            'manual_review': 'Needs your decision: ' + (self.reason or 'Spindle could not tell what happened.'),
            'left_to_streamer': 'Left for you to handle in Twitch.',
        }.get(self.points, self.points)


_FIELDS = tuple(Redemption.__dataclass_fields__)


class RedemptionLedger:
    """The ``reward_redemptions`` table, in the request database itself, so a redemption and its
    request are saved in one transaction. Created the first time Channel Points are used; the
    request table and its schema version are not touched (see docs/CHANNEL_POINTS.md)."""

    def __init__(self, store: QueueStore):
        self.store = store
        self._listeners = []
        with store.lock:
            if store.conn.in_transaction:
                store.conn.rollback()
            store.conn.execute(_CREATE)
            columns = {row[1] for row in store.conn.execute('PRAGMA table_info(reward_redemptions)')}
            if 'version' not in columns:
                # A table made by an earlier 1.0 preview: one added column, every row keeps its data.
                store.conn.execute('ALTER TABLE reward_redemptions ADD COLUMN version INTEGER NOT NULL DEFAULT 0')
            if 'provider' not in columns:       # made by 1.0.0, which took them with Apple Music only
                store.conn.execute("ALTER TABLE reward_redemptions ADD COLUMN provider TEXT NOT NULL DEFAULT ''")
            for statement in _INDEXES:
                store.conn.execute(statement)
            store.conn.commit()
        self.prune()

    # Change notices -----------------------------------------------------------------------
    def add_listener(self, listener) -> None:
        """``listener()`` is called (on whatever thread made the change) after the ledger changed.
        It must be quick and must not read the ledger itself: the interface only schedules a reload."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener) -> None:
        try:
            self._listeners.remove(listener)
        except ValueError:
            pass

    def changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:       # a closed window's listener; the change itself is saved
                _log.debug('Channel Points listener failed', exc_info=True)

    # Reading ------------------------------------------------------------------------------
    @staticmethod
    def _row(row) -> Redemption:
        data = {k: row[k] for k in row.keys() if k in _FIELDS}
        data['managed'] = bool(data.get('managed'))
        return Redemption(**data)

    def get(self, key) -> Redemption | None:
        with self.store.lock:
            row = self.store.conn.execute(
                'SELECT * FROM reward_redemptions WHERE broadcaster_id=? AND reward_id=? AND redemption_id=?',
                tuple(key)).fetchone()
        return self._row(row) if row else None

    def select(self, where: str = '1', params=()) -> list[Redemption]:
        with self.store.lock:
            rows = self.store.conn.execute(
                f'SELECT * FROM reward_redemptions WHERE {where} ORDER BY created_at, redemption_id', params).fetchall()
        return [self._row(r) for r in rows]

    def for_request(self, request_id: int) -> Redemption | None:
        rows = self.select('request_id=?', (request_id,))
        return rows[0] if rows else None

    def needing_attention(self) -> list[Redemption]:
        """Redemptions the streamer should look at: their decision is needed, or Spindle cannot
        refund them (external) and the request was refused."""
        return self.select(f"points IN {POINTS_ASK} OR (points='external' AND intake='refused')")

    def for_requests(self, request_ids) -> dict:
        """The redemption tied to each of these requests (request id -> Redemption), for a whole
        list at once: one SELECT for up to ``BATCH`` ids, never one per request. Reads only."""
        ids = sorted({int(i) for i in request_ids if i is not None})
        found = {}
        for start in range(0, len(ids), BATCH):
            chunk = ids[start:start + BATCH]
            # Python keeps the last 128 SQL texts it was given, each with what SQLite made of it. A text for
            # every number of ids took 1 to 6 MB, so the last id is repeated up to one of a few lengths: an
            # id named twice in IN (...) finds its row once.
            chunk += chunk[-1:] * (next(n for n in LIST_LENGTHS if n >= len(chunk)) - len(chunk))
            marks = ','.join('?' * len(chunk))
            with self.store.lock:
                rows = self.store.conn.execute(
                    f'SELECT * FROM reward_redemptions WHERE request_id IN ({marks})', chunk).fetchall()
            for row in rows:
                item = self._row(row)
                found[item.request_id] = item
        return found

    def attention(self, *, limit: int = ATTENTION_PAGE, offset: int = 0) -> tuple:
        """One page of the redemptions the streamer should know about, with or without a request:
        a decision is needed (manual review, a held refund), a write to Twitch is unclear and being
        checked, an external reward's request was refused, the request is gone from Spindle, or the
        redemption was recorded and not yet taken into the queue. Returns ([(Redemption, request
        present: bool | None)], total). One SELECT; reads only."""
        limit = max(1, min(int(limit), MAX_ATTENTION_PAGE))
        offset = max(0, int(offset))
        with self.store.lock:
            rows = self.store.conn.execute(
                f'SELECT r.*, s.id AS request_found, COUNT(*) OVER () AS total '
                f'FROM reward_redemptions r LEFT JOIN song_requests s ON s.id = r.request_id '
                f'WHERE {_ATTENTION_WHERE} ORDER BY r.created_at, r.redemption_id LIMIT ? OFFSET ?',
                (limit, offset)).fetchall()
        total = int(rows[0]['total']) if rows else 0
        items = []
        for row in rows:
            present = None if row['request_id'] is None else row['request_found'] is not None
            items.append((self._row(row), present))
        return items, total

    # Intake -------------------------------------------------------------------------------
    def receive(self, item: Redemption) -> bool:
        """Record a redemption as it arrives, before anything else is done for it. False when it
        is already known (a duplicate or a replay): nothing is changed."""
        now = _iso(_now())
        with self.store.lock:
            cur = self.store.conn.execute(
                'INSERT OR IGNORE INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, event_message_id, '
                'client_id, managed, user_id, user_name, user_input, reward_title, cost, redeemed_at, intake, points, '
                'twitch_status, reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (item.broadcaster_id, item.reward_id, item.redemption_id, item.event_message_id, item.client_id,
                 int(item.managed), item.user_id, item.user_name, item.user_input[:500], item.reward_title[:100],
                 int(item.cost or 0), item.redeemed_at, 'received', item.points, item.twitch_status,
                 item.reason[:500], now, now))
            self.store.conn.commit()
            added = cur.rowcount > 0
        if added:
            self.changed()
        return added

    def admission_hook(self, key):
        """For QueueStore.admission_hook: inside the request's own transaction, tie the request to
        this redemption, with the music service it is for. Raises (and so rolls the request back) if
        the redemption was handled already, or if its points could not be settled for that service."""
        key = tuple(key)

        def hook(conn, request_id):
            provider = conn.execute('SELECT provider FROM song_requests WHERE id=?', (request_id,)).fetchone()
            if provider is None or provider[0] not in PLAYERS:
                raise QueueError('Channel Points requests do not work with this music service.')
            cur = conn.execute(
                "UPDATE reward_redemptions SET intake='admitted', request_id=?, provider=?, updated_at=?, "
                "version=version+1 WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND intake='received'",
                (request_id, provider[0], _iso(_now()), *key))
            if cur.rowcount != 1:
                raise AlreadyHandled('That Channel Points redemption was already handled.')
        return hook

    def refuse(self, key, reason: str, provider: str = '') -> bool:
        """The request was not admitted: nothing was ever sent for it. ``provider``: the service it was
        looked up with, whose songs the reason may name."""
        with self.store.lock:
            cur = self.store.conn.execute(
                "UPDATE reward_redemptions SET intake='refused', reason=?, provider=?, updated_at=?, version=version+1 "
                "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND intake='received'",
                (str(reason)[:500], provider, _iso(_now()), *tuple(key)))
            self.store.conn.commit()
            done = cur.rowcount > 0
        if done:
            self.changed()
        return done

    def begin_intake(self, key) -> int:
        """Count an admission attempt, committed before it starts, so one that crashes Spindle
        itself is counted too. Returns the attempts so far."""
        with self.store.lock:
            self.store.conn.execute(
                "UPDATE reward_redemptions SET intake_tries=intake_tries+1, updated_at=?, version=version+1 "
                "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND intake='received'",
                (_iso(_now()), *tuple(key)))
            self.store.conn.commit()
        row = self.get(key)
        return row.intake_tries if row else 0

    def uncount_intake(self, key) -> None:
        """The attempt counted by ``begin_intake`` could not be made after all."""
        with self.store.lock:
            self.store.conn.execute(
                "UPDATE reward_redemptions SET intake_tries=MAX(intake_tries-1, 0), updated_at=?, version=version+1 "
                "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND intake='received'",
                (_iso(_now()), *tuple(key)))
            self.store.conn.commit()

    def note(self, key, reason: str) -> None:
        with self.store.lock:
            self.store.conn.execute(
                "UPDATE reward_redemptions SET reason=?, updated_at=?, version=version+1 "
                "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=?",
                (str(reason)[:500], _iso(_now()), *tuple(key)))
            self.store.conn.commit()
        self.changed()

    def unfinished_intake(self) -> list[Redemption]:
        return self.select("intake='received'")

    # Deriving the points decision from the request ----------------------------------------
    def reconcile(self, *, auto_refund: bool = True) -> list[tuple]:
        """Move every ``awaiting`` redemption on from what happened to its request. Reads only
        Spindle's own database; nothing is sent. Returns the keys that changed."""
        changed = []
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT r.broadcaster_id, r.reward_id, r.redemption_id, r.intake, r.request_id, "
                "s.id AS sid, s.provider AS sent_to, s.status, s.delivery_phase, s.delivery_outcome, s.attempts, s.adds_refused "
                "FROM reward_redemptions r LEFT JOIN song_requests s ON s.id = r.request_id "
                "WHERE r.points='awaiting' AND r.intake IN ('admitted','refused')").fetchall()
            for row in rows:
                target, reason = self._decide(row, auto_refund)
                if target is None:
                    continue
                cur = self.store.conn.execute(
                    "UPDATE reward_redemptions SET points=?, reason=?, updated_at=?, version=version+1 "
                    "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND points='awaiting'",
                    (target, reason[:500], _iso(_now()), row['broadcaster_id'], row['reward_id'],
                     row['redemption_id']))
                if cur.rowcount:
                    changed.append((row['broadcaster_id'], row['reward_id'], row['redemption_id']))
            self.store.conn.commit()
        if changed:
            self.changed()
        return changed

    @staticmethod
    def _decide(row, auto_refund: bool):
        refund = 'refund_pending' if auto_refund else 'refund_held'
        if row['intake'] == 'refused':
            return refund, 'Spindle did not take the request.'
        if row['sid'] is None:
            return 'manual_review', 'The request is no longer in Spindle, so Spindle cannot tell whether it played.'
        status, phase, outcome, attempts = row['status'], row['delivery_phase'], row['delivery_outcome'], row['attempts']
        player = PLAYERS.get(row['sent_to'], 'the music service')
        if outcome == 'confirmed' or (outcome == 'accepted' and row['sent_to'] == 'spotify'):
            # Spindle itself saw the song in Apple Music's Playing Next, or Spotify answered that it took
            # it (the most Spotify ever says). Removing it from Spindle's list afterwards only stops
            # tracking it: the placement stands, so no refund.
            return 'fulfil_pending', _PLACED.get(row['sent_to'], 'The song was placed.')
        if status in ('pending', 'verifying', 'queued'):
            return None, ''
        if (status == 'removed' and phase in ('', 'set_aside')
                and never_added(attempts, outcome, row['adds_refused'])):
            # Removed (or cleared) while it was still waiting, and nothing was ever sent, or every
            # send was answered that nothing was added.
            return refund, f'Removed before Spindle sent it to {player}.'
        if status == 'played':
            never = ('Spotify never confirmed that it took the song' if row['sent_to'] == 'spotify' else
                     'Spindle never confirmed it in Playing Next')
            return 'manual_review', f'It was marked played, but {never}. Complete or refund it yourself.'
        return 'manual_review', (f'Spindle cannot tell whether the song reached {player} (its add was uncertain). '
                                 'Complete or refund it yourself.')

    @staticmethod
    def _awaiting_of(conn, provider: str) -> list:
        """The paid requests of ``provider`` whose points are undecided, as they stand once deleted. One
        claimed for Spotify was not sent: 'add_in_flight' is always saved before the write."""
        return conn.execute(
            "SELECT r.broadcaster_id, r.reward_id, r.redemption_id, r.intake, s.id AS sid, s.provider AS sent_to, "
            "CASE WHEN s.status IN ('pending','verifying','queued') THEN 'removed' ELSE s.status END AS status, "
            "CASE WHEN s.delivery_phase='claimed' AND s.provider='spotify' THEN '' ELSE s.delivery_phase END "
            "AS delivery_phase, s.delivery_outcome, s.attempts, s.adds_refused "
            "FROM reward_redemptions r JOIN song_requests s ON s.id = r.request_id "
            "WHERE r.points='awaiting' AND r.intake='admitted' AND s.provider=?", (provider,)).fetchall()

    def preview_delete(self, provider: str, auto_refund: bool) -> dict:
        """What ``settle_before_delete`` would decide, counted: 'refund',
        'yours' and 'external' (still open, for a reward Spindle did not create). Changes nothing."""
        with self.store.lock:
            rows = self._awaiting_of(self.store.conn, provider)
            external = self.store.conn.execute(
                "SELECT COUNT(*) FROM reward_redemptions r JOIN song_requests s ON s.id = r.request_id "
                "WHERE r.points='external' AND r.intake='admitted' AND s.provider=? "
                "AND s.status IN ('pending','verifying','queued')", (provider,)).fetchone()[0]
        targets = [self._decide(row, auto_refund)[0] for row in rows]
        return {'refund': targets.count('refund_pending'), 'external': external,
                'yours': targets.count('refund_held') + targets.count('manual_review')}

    @classmethod
    def settle_before_delete(cls, conn, provider: str, auto_refund: bool) -> None:
        """For QueueStore.delete_provider, inside its transaction: every request of ``provider`` is about
        to be deleted, and what became of it with it, so the points still waiting on one are decided
        now. A request that was never sent counts as removed; one that may have been is the streamer's.
        One paid with a reward Spindle does not manage is the streamer's anyway, and stays listed for
        as long as if it had ended now (``prune``). Nothing is sent to Twitch here (the outbox does that)."""
        conn.execute(
            "UPDATE reward_redemptions SET updated_at=?, version=version+1 WHERE points='external' "
            "AND intake='admitted' AND request_id IN (SELECT id FROM song_requests WHERE provider=? "
            "AND status IN ('pending','verifying','queued'))", (_iso(_now()), provider))
        for row in cls._awaiting_of(conn, provider):
            target, reason = cls._decide(row, auto_refund)
            conn.execute(
                "UPDATE reward_redemptions SET points=?, reason=?, updated_at=?, version=version+1 "
                "WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND points='awaiting'",
                (target, reason[:500], _iso(_now()), row['broadcaster_id'], row['reward_id'], row['redemption_id']))

    # The outbox ---------------------------------------------------------------------------
    def due(self, now: datetime) -> list[Redemption]:
        return self.select(
            "managed=1 AND points IN ('fulfil_pending','refund_pending','fulfil_sending','refund_sending') "
            "AND (next_attempt_at='' OR next_attempt_at<=?)", (_iso(now),))

    def _cas(self, key, expect: tuple, sets: str, params=(), version: int | None = None) -> bool:
        marks = ','.join('?' * len(expect))
        same = '' if version is None else ' AND version=?'
        with self.store.lock:
            cur = self.store.conn.execute(
                f'UPDATE reward_redemptions SET {sets}, updated_at=?, version=version+1 '
                f'WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? AND points IN ({marks}){same}',
                (*params, _iso(_now()), *tuple(key), *expect, *(() if version is None else (int(version),))))
            self.store.conn.commit()
            done = cur.rowcount > 0
        if done:
            self.changed()
        return done

    def begin_write(self, key, intent: str, expect_version: int | None = None) -> bool:
        """Committed before the write is sent: from here on, Spindle reads before it writes again.
        With ``expect_version``, only if the row has not changed since it was read."""
        return self._cas(key, (f'{intent}_pending',), "points=?, writes=writes+1, checks=0",
                         (f'{intent}_sending',), version=expect_version)

    def not_sent(self, key, intent: str) -> bool:
        """The write begun by ``begin_write`` never left (or was refused before Twitch acted) because
        the connection ended: back in the outbox as it was, without counting it."""
        return self._cas(key, (f'{intent}_sending',), "points=?, writes=MAX(writes-1, 0)", (f'{intent}_pending',))

    def settle(self, key, twitch_status: str, reason: str = '') -> bool:
        """Twitch says the redemption is FULFILLED or CANCELED: that is final, whoever did it."""
        points = {'FULFILLED': 'fulfilled', 'CANCELED': 'refunded'}[twitch_status]
        return self._cas(key, POINTS_OPEN + POINTS_ASK, "points=?, twitch_status=?, reason=?, next_attempt_at=''",
                         (points, twitch_status, reason[:500]))

    def back_to_pending(self, key, intent: str, reason: str, wait_until: datetime) -> bool:
        """Twitch refused before acting, or confirmed the redemption is still UNFULFILLED."""
        return self._cas(key, (f'{intent}_sending', f'{intent}_pending'),
                         "points=?, reason=?, next_attempt_at=?",
                         (f'{intent}_pending', reason[:500], _iso(wait_until)))

    def unclear(self, key, intent: str, reason: str, wait_until: datetime, *, count_check: bool) -> int:
        """The write's result is unknown (or a status read failed): stay in ``*_sending`` and read
        before writing again. Returns the failed reads so far."""
        extra = ', checks=checks+1' if count_check else ''
        self._cas(key, (f'{intent}_sending',), f"reason=?, next_attempt_at=?{extra}",
                  (reason[:500], _iso(wait_until)))
        row = self.get(key)
        return row.checks if row else 0

    def ask_streamer(self, key, reason: str) -> bool:
        return self._cas(key, POINTS_OPEN + ('refund_held',), "points='manual_review', reason=?, next_attempt_at=''",
                         (reason[:500],))

    def decide(self, key, decision: str, *, expect_points: str, expect_version: int, broadcaster_id: str = '',
               client_id: str = '', check_first: bool = False) -> bool:
        """The streamer's own choice for a redemption waiting for them: 'refund', 'fulfil' or
        'leave' (Spindle stops tracking it; they handle it in Twitch). A compare-and-set in SQLite:
        it applies only if the row is still exactly what the interface showed (points state and
        version) and waiting for the streamer. 'refund' and 'fulfil' also need Spindle's own reward,
        taken under this broadcaster and Client ID; they go into the outbox (``*_pending``, or
        ``*_sending`` with ``check_first`` so Twitch is read before anything is written again after
        an earlier write). Nothing here is evidence that a song was delivered."""
        if decision not in ('refund', 'fulfil', 'leave'):
            raise ValueError(decision)
        if expect_points not in POINTS_ASK:
            return False
        where = ('broadcaster_id=? AND reward_id=? AND redemption_id=? AND points=? AND version=? '
                 'AND managed=1')
        params = [*tuple(key), expect_points, int(expect_version)]
        if decision == 'leave':
            sets, values = "points='left_to_streamer', reason=?, next_attempt_at=''", [f'{STREAMER_CHOICE} leave it.']
        else:
            if not broadcaster_id or not client_id:
                return False
            where += " AND broadcaster_id=? AND (client_id='' OR client_id=?)"
            params += [broadcaster_id, client_id]
            stage = 'sending' if check_first else 'pending'
            sets = "points=?, reason=?, writes=0, checks=0, next_attempt_at=''"
            values = [f'{decision}_{stage}',
                      f'{STREAMER_CHOICE} {"complete" if decision == "fulfil" else "refund"} it.']
        with self.store.lock:
            cur = self.store.conn.execute(
                f'UPDATE reward_redemptions SET {sets}, updated_at=?, version=version+1 WHERE {where}',
                (*values, _iso(_now()), *params))
            self.store.conn.commit()
            done = cur.rowcount == 1
        if done:
            self.changed()
        return done

    def dismiss(self, key, *, expect_version: int) -> bool:
        """The streamer took a refused redemption of a reward Spindle does not manage off the list.
        Only a note here: such a row is never in the outbox, and its request (there is none) and
        Twitch are not touched. The row stays, with why it was refused, so a replay of the event
        still finds it. Applies only to the row as it was shown (``expect_version``)."""
        with self.store.lock:
            cur = self.store.conn.execute(
                "UPDATE reward_redemptions SET points='left_to_streamer', reason=substr(? || reason, 1, 500), "
                "updated_at=?, version=version+1 WHERE broadcaster_id=? AND reward_id=? AND redemption_id=? "
                "AND managed=0 AND points='external' AND intake='refused' AND version=?",
                (f'{STREAMER_CHOICE} dismiss it here: ', _iso(_now()), *tuple(key), int(expect_version)))
            self.store.conn.commit()
            done = cur.rowcount == 1
        if done:
            self.changed()
        return done

    def prune(self, now: datetime | None = None) -> int:
        """Finished rows past their time: what they say about the viewer goes (name, ID, the words typed;
        a refusal can name the song). While the request itself is kept, the rest stays, so it is still known
        to have been paid with points; without it, the row is deleted. Returns how many rows changed or went."""
        now = now or _now()
        cutoff = _iso(now - timedelta(days=RETENTION_DAYS))
        spotify_cutoff = _iso(now - timedelta(days=SPOTIFY_RETENTION_DAYS))
        done = ','.join(f"'{p}'" for p in POINTS_DONE)
        # An external row is final as soon as it is admitted; its days count from when its request ended.
        limit = "CASE WHEN provider='spotify' THEN ? ELSE ? END"
        request = 'EXISTS (SELECT 1 FROM song_requests s WHERE s.id = reward_redemptions.request_id{})'
        live = request.format(" AND (s.status IN ('pending','verifying','queued') OR COALESCE(NULLIF(s.updated_at,''), "
                              f"s.created_at) >= {limit.replace('provider', 's.provider')})")
        due = (f"points IN ({done}) AND intake<>'received' AND updated_at < {limit} "
               f"AND NOT (points='external' AND {live})")
        times = (spotify_cutoff, cutoff, spotify_cutoff, cutoff)
        with self.store.lock:
            conn = self.store.conn
            gone = conn.execute(f"DELETE FROM reward_redemptions WHERE {due} AND NOT {request.format('')}", times).rowcount
            gone += conn.execute(
                f"UPDATE reward_redemptions SET user_name='', user_id='', user_input='', "
                "reason=CASE WHEN intake='refused' THEN '' ELSE reason END, version=version+1 "
                f"WHERE {due} AND (user_name<>'' OR user_id<>'' OR user_input<>'')", times).rowcount
            conn.commit()
        if gone:
            self.changed()
        return gone


# ------------------------------------------------------------------------------------- what the interface shows

# Twitch's own reward queue for the channel (popout). Opened only when the streamer clicks; never
# fetched by Spindle. Without the login, Twitch's creator dashboard.
_REWARD_QUEUE_URL = 'https://www.twitch.tv/popout/{login}/reward-queue'
_DASHBOARD_URL = 'https://dashboard.twitch.tv/'


def external_note(k: int) -> str:
    """For a confirmation that removes ``k`` requests paid with a reward Spindle did not create."""
    return (f' {k} came from a reward Spindle did not create: refund {"it" if k == 1 else "them"} in your Twitch '
            'reward queue if you want to.') if k else ''


def reward_queue_url(login: str = '') -> str:
    login = ''.join(ch for ch in str(login or '') if ch.isalnum() or ch == '_').lower()
    return _REWARD_QUEUE_URL.format(login=login) if login else _DASHBOARD_URL


@dataclass(frozen=True)
class Identity:
    """Who Spindle acts as for Channel Points right now. The interface keeps the identity it showed
    a redemption with; a decision is refused when it differs from the current one (another account,
    another Client ID, another chosen reward, a new Twitch connection or a refused permission)."""
    broadcaster_id: str = ''    # '' while Twitch is not connected with Channel Points on
    client_id: str = ''
    reward_id: str = ''
    reward_managed: bool = False
    can_manage: bool = False    # the manage permission is known to be granted, and Twitch has not refused it
    session: int = 0            # changes when a Twitch connection sets Channel Points up, and when it ends


@dataclass(frozen=True)
class PointsStatus:
    label: str                  # awaiting / completing / refunding / refunded / completed / held for you /
                                # needs a look / external, read only / permission unavailable / left to you /
                                # dismissed here
    sentence: str               # what is known, whose reward it is, what can happen to the points, why
    actions: tuple = ()         # what the streamer may choose now: 'refund', 'fulfil', 'leave'
    twitch_link: bool = False   # offer "Open Twitch reward queue" (opened only on a click)
    tone: str = 'muted'         # ok / wait / bad / muted; the label always says it in words too
    dismissable: bool = False   # it can be taken off the list here (says nothing about the points)


@dataclass(frozen=True)
class Decision:
    """The answer to a streamer's choice: ``ok`` and a sentence to show. ``changed`` is False when
    nothing was written (refused, or the same choice was made already)."""
    ok: bool
    sentence: str
    changed: bool = False

    def __bool__(self) -> bool:
        return self.ok


def _first_sentence(reason: str) -> str:
    reason = (reason or '').strip()
    for stop in ('. ', '.\n'):
        if stop in reason:
            reason = reason.split(stop, 1)[0]
    return reason.rstrip('.').strip()


_NAMES = ('Spindle', 'Apple', 'Twitch', 'Spotify')


def _lower_first(value: str) -> str:
    """Lower-case the first letter of a sentence put in brackets, never a name."""
    if not value or value.split(' ', 1)[0].rstrip(",.:;'s") in _NAMES or value[:2].isupper():
        return value
    return value[:1].lower() + value[1:]


def _write_blocker(row: Redemption, ident: Identity):
    """Why Spindle cannot refund or complete this one now: (label or None, clause), or None."""
    if not ident.broadcaster_id:
        return None, ('Twitch is not connected with Channel Points on, so it waits for that (or do it in your '
                      'Twitch reward queue)')
    if row.broadcaster_id != ident.broadcaster_id:
        return 'permission unavailable', ('it came in on another Twitch account, so Spindle cannot change it while '
                                          'you are signed in to this one')
    if row.client_id and row.client_id != ident.client_id:
        return 'permission unavailable', 'it came in under another Twitch Client ID, and only that app may change it'
    if not ident.can_manage:
        return 'permission unavailable', ('Spindle does not have the Twitch permission to manage Channel Points '
                                          '(allow it in Settings)')
    return None


def points_status(row: Redemption, ident: Identity, *, request_present: bool | None = True) -> PointsStatus:
    """The interface's reading of one authoritative ledger row: a short label, one sentence, and
    the choices that are valid for it now. Pure: reads nothing, changes nothing."""
    pts = f'{row.cost} points' if row.cost else 'the points'
    reason = _first_sentence(row.reason)
    chosen = row.reason.startswith(STREAMER_CHOICE)
    if row.intake == 'received':
        return PointsStatus('awaiting', 'Recorded from Twitch but not taken into the queue yet; Spindle takes it at '
                                        "the next Twitch connection (with 'Only while live' on, once Twitch says "
                                        f'whether the stream is live), and nothing has happened to the {pts}.',
                            tone='wait')
    if not row.managed and row.points == 'left_to_streamer':
        return PointsStatus('dismissed here', f'You took it off the list here and nothing changed in Twitch; handle the '
                                              f'{pts.removeprefix("the ")} in your Twitch reward queue.',
                            twitch_link=True, tone='muted')
    if not row.managed or row.points == 'external':
        if row.twitch_status in ('FULFILLED', 'CANCELED') and row.reason.startswith('Twitch completed'):
            sentence = (f'Twitch completed it at once (the reward skips the request queue), so the {pts} are spent '
                        'and Spindle cannot return them.')
        elif row.intake == 'refused':
            sentence = (f'Spindle did not take the request ({_lower_first(reason) or "refused"}); the reward was not '
                        f'created by Spindle, so only you can return the {pts}, in your Twitch reward queue.')
        elif request_present is False:
            sentence = ('The request is no longer in Spindle; the reward was not created by Spindle, so complete it or '
                        f'return the {pts} in your Twitch reward queue.')
        else:
            sentence = ('The reward was not created by Spindle, so Spindle cannot complete or refund it; complete it '
                        f'or return the {pts} in your Twitch reward queue.')
        return PointsStatus('external, read only', sentence, twitch_link=True, tone='muted',
                            dismissable=row.points == 'external' and row.intake == 'refused')
    state = row.points
    if state == 'awaiting':
        if request_present is False:
            return PointsStatus('needs a look', 'The request is no longer in Spindle, so Spindle cannot tell whether it '
                                                f'played; it asks you whether to complete it or return the {pts}.',
                                tone='bad')
        waits = ('Waiting for Spotify to accept the song' if row.provider == 'spotify' else
                 'Waiting for Apple Music to confirm the song in Playing Next')
        return PointsStatus('awaiting', f"{waits}; it is Spindle's own reward, so Spindle completes it then, or the "
                                        f'{pts} can be returned if the song is never sent.', tone='wait')
    if state in ('fulfil_pending', 'refund_pending') and _write_blocker(row, ident) is not None:
        what = 'complete it' if state == 'fulfil_pending' else f'return the {pts.removeprefix("the ")}'
        return PointsStatus('completing' if state == 'fulfil_pending' else 'refunding',
                            f'Spindle has yet to {what} in Twitch; it does so once Twitch is connected with the account '
                            'it came in on and the permission to manage Channel Points.', tone='wait')
    if state == 'fulfil_pending':
        if chosen:
            sentence = (f'You chose to complete it, so Spindle is completing it in Twitch and the {pts} stay spent; '
                        'this does not mean the song played.')
        elif reason and not reason.startswith(('Apple Music confirmed', 'Spotify accepted')):
            sentence = f'Spindle is completing it in Twitch, so the {pts} stay spent ({_lower_first(reason)}).'
        else:
            placed = _PLACED.get(row.provider or 'apple_music', 'The song was placed.').rstrip('.')
            sentence = f'{placed}, so Spindle is completing it in Twitch and the {pts} stay spent.'
        return PointsStatus('completing', sentence, tone='wait')
    if state in ('fulfil_sending', 'refund_sending'):
        what = 'completion' if state == 'fulfil_sending' else 'refund'
        why = f' ({_lower_first(reason)})' if reason and row.checks else ''
        return PointsStatus('completing' if state == 'fulfil_sending' else 'refunding',
                            f'Spindle sent the {what} to Twitch and reads its answer before doing anything else, so '
                            f'nothing can be chosen until Twitch confirms it{why}.', tone='wait')
    if state == 'refund_pending':
        if chosen:
            sentence = f'You chose to return the {pts}, so Spindle is returning them in Twitch.'
        else:
            sentence = f'Spindle is returning the {pts} in Twitch' + (f' ({_lower_first(reason)}).' if reason else '.')
        return PointsStatus('refunding', sentence, tone='wait')
    if state == 'refunded':
        note = f' ({_lower_first(reason)})' if reason and 'Twitch' in reason else ''
        return PointsStatus('refunded', f'The {pts} were returned in Twitch{note}.', tone='ok')
    if state == 'fulfilled':
        note = f' ({_lower_first(reason)})' if reason and 'Twitch' in reason else ''
        return PointsStatus('completed', f'Completed in Twitch, so the {pts} stay spent{note}.', tone='ok')
    if state == 'left_to_streamer':
        return PointsStatus('left to you', 'You chose to handle it yourself, so Spindle no longer changes it; complete '
                                           f'it or return the {pts} in your Twitch reward queue.',
                            twitch_link=True, tone='muted')
    if state in POINTS_ASK:
        held = state == 'refund_held'
        label = 'held for you' if held else 'needs a look'
        known = (f'Not placed ({_lower_first(reason) or "Spindle did not send it"})' if held
                 else (reason or 'Spindle could not tell what happened'))
        blocked = _write_blocker(row, ident)
        if blocked is not None:
            other_label, clause = blocked
            return PointsStatus(other_label or label, f"{known}; it is Spindle's own reward, but {clause}.",
                                actions=('leave',), twitch_link=True, tone='bad')
        if held:
            return PointsStatus(label, f"{known}; it is Spindle's own reward and automatic refunds are off, so the "
                                       f'{pts} wait for you to return them.', actions=('refund', 'leave'), tone='bad')
        return PointsStatus(label, f"{known}; it is Spindle's own reward, so complete it (the {pts} stay spent) or "
                                   f'return the {pts}.', actions=('refund', 'fulfil', 'leave'), tone='bad')
    return PointsStatus(state.replace('_', ' '), row.describe(), tone='muted')


# ------------------------------------------------------------------------------------- Helix

@dataclass(frozen=True)
class HelixAnswer:
    kind: str           # ok / unauthorized / forbidden / not_found / rate_limited / bad_request / unclear /
                        # not_sent (the login could not be renewed) / ended (the session ended first)
    status_code: int = 0
    data: tuple = ()
    message: str = ''
    retry_at: float = 0.0
    wait: float | None = None   # the seconds Twitch asked to wait, if it named any


class RewardsHelix:
    """The Channel Points calls, through the Twitch client's own session and login. Every answer
    is classified rather than raised, so the caller can tell "Twitch refused before acting" from
    "nobody knows what happened". A 401 renews the token once (single flight, shared with chat)
    and repeats the call: Twitch refused it before acting, so the repeat cannot double anything.
    ``may_send`` is asked right before each request goes out (renewing the token can take a while):
    when it says no, nothing is sent, not even the repeat."""

    def __init__(self, client, may_send=None):
        self.client = client
        self.may_send = may_send or (lambda: True)

    def call(self, method: str, endpoint: str, params=None, body=None) -> HelixAnswer:
        from .twitch import _HELIX_URL, asked_wait
        url = _HELIX_URL + endpoint
        for attempt in (1, 2):
            try:
                headers = self.client._headers()
            except Exception as exc:        # the token could not be renewed: nothing was sent
                return HelixAnswer('not_sent', message=str(exc)[:200])
            if not self.may_send():
                return HelixAnswer('ended')
            try:
                response = self.client._http().request(method, url, timeout=15, headers=headers,
                                                       params=params, json=body)
            except Exception as exc:        # timeout, connection reset: it may or may not have acted
                return HelixAnswer('unclear', message=f'{type(exc).__name__}: {str(exc)[:160]}')
            code = int(getattr(response, 'status_code', 0) or 0)
            try:
                payload = response.json() if code != 204 else {}
            except ValueError:
                payload = {}
            payload = payload if isinstance(payload, dict) else {}
            message = str(payload.get('message') or '')[:200]
            if code == 401 and attempt == 1:
                self.client._refresh_after_401(headers)      # raises TwitchLoginRevoked if refused
                continue
            if 200 <= code < 300:
                return HelixAnswer('ok', code, tuple(payload.get('data') or ()), message)
            if code == 401:
                return HelixAnswer('unauthorized', code, message=message)
            if code == 403:
                return HelixAnswer('forbidden', code, message=message)
            if code == 404:
                return HelixAnswer('not_found', code, message=message)
            if code == 429:
                headers_in = getattr(response, 'headers', None) or {}
                try:
                    reset = float(headers_in.get('Ratelimit-Reset') or 0)
                except (TypeError, ValueError):
                    reset = 0.0
                return HelixAnswer('rate_limited', code, message=message, retry_at=reset,
                                   wait=asked_wait(headers_in, code))
            if 400 <= code < 500:
                return HelixAnswer('bad_request', code, message=message)
            return HelixAnswer('unclear', code, message=message or f'HTTP {code}')
        return HelixAnswer('unauthorized', 401)

    def update_status(self, item: Redemption, status: str) -> HelixAnswer:
        return self.call('PATCH', _REDEMPTIONS,
                         params={'id': item.redemption_id, 'broadcaster_id': item.broadcaster_id,
                                 'reward_id': item.reward_id},
                         body={'status': status})

    def redemption_status(self, item: Redemption) -> HelixAnswer:
        return self.call('GET', _REDEMPTIONS, params={'id': item.redemption_id, 'broadcaster_id': item.broadcaster_id,
                                                      'reward_id': item.reward_id})


def _status_of(answer: HelixAnswer) -> str:
    for entry in answer.data:
        if isinstance(entry, dict) and entry.get('status'):
            return str(entry['status']).upper()
    return ''


# ------------------------------------------------------------------------------------- setup (owner actions)

def closed_in_twitch(reward: dict) -> str:
    """Why viewers cannot redeem this reward (as the Twitch API describes it): 'turned off' (hidden from
    them) or 'paused' (shown, not redeemable), else ''."""
    if reward.get('is_enabled') is False:
        return 'turned off'
    return 'paused' if reward.get('is_paused') is True else ''


def list_rewards(client, broadcaster_id: str) -> list[dict]:
    """The channel's custom rewards, each marked ``managed`` when Spindle's Twitch app created it
    (only those can be completed or refunded by Spindle). Reads only."""
    helix = RewardsHelix(client)
    every = helix.call('GET', _REWARDS, params={'broadcaster_id': broadcaster_id})
    _raise_for(every)
    own = helix.call('GET', _REWARDS, params={'broadcaster_id': broadcaster_id, 'only_manageable_rewards': 'true'})
    managed = {r.get('id') for r in own.data} if own.kind == 'ok' else set()
    rewards = []
    for reward in every.data:
        rewards.append({
            'id': reward.get('id', ''), 'title': reward.get('title', ''), 'cost': reward.get('cost', 0),
            'managed': reward.get('id') in managed,
            'enabled': bool(reward.get('is_enabled', True)), 'paused': bool(reward.get('is_paused', False)),
            'input_required': bool(reward.get('is_user_input_required', False)),
            'skips_queue': bool(reward.get('should_redemptions_skip_request_queue', False)),
        })
    return rewards


def create_reward(client, broadcaster_id: str, *, title: str = 'Request a song', cost: int = 500,
                  prompt: str = 'Type a song title and artist, or paste a song link.') -> dict:
    """Create Spindle's own song request reward. Only on the streamer's click: it changes their
    channel. Viewers must type a song; redemptions wait in Twitch's queue (never skip it), so
    Spindle can complete them or return the points. Nothing else in the channel is touched."""
    answer = RewardsHelix(client).call('POST', _REWARDS, params={'broadcaster_id': broadcaster_id}, body={
        'title': title[:45], 'cost': int(cost), 'prompt': prompt[:200], 'is_enabled': True,
        'is_user_input_required': True, 'should_redemptions_skip_request_queue': False,
    })
    _raise_for(answer)
    if not answer.data:
        raise RewardsError('Twitch did not confirm the new reward. Check your rewards in Twitch before trying again.')
    reward = answer.data[0]
    return {'id': reward.get('id', ''), 'title': reward.get('title', title), 'cost': reward.get('cost', cost),
            'managed': True, 'enabled': True, 'paused': False, 'input_required': True, 'skips_queue': False}


def _raise_for(answer: HelixAnswer) -> None:
    if answer.kind == 'ok':
        return
    if answer.kind == 'forbidden':
        raise RewardsError('Twitch refused: Channel Points need an Affiliate or Partner channel. Nothing was changed.')
    if answer.kind == 'unauthorized':
        raise RewardsError('Spindle does not have the Twitch permission for Channel Points. Allow it from Settings '
                           'and try again. Nothing was changed.')
    if answer.kind == 'bad_request':
        raise RewardsError(f'Twitch refused the reward: {answer.message or "invalid request"}. Nothing was changed.')
    if answer.kind == 'unclear':
        raise RewardsError('Twitch did not answer clearly. Check your rewards in Twitch before trying again.')
    raise RewardsError(f'Twitch could not do that right now ({answer.message or answer.kind}). Nothing was changed.')


# ------------------------------------------------------------------------------------- the coordinator

_ANY_CLIENT = object()      # the owner of a session started without naming its client


class ChannelPoints:
    """Takes redemptions into the request queue and keeps their points in step with what happened
    to the song. One per window; the Twitch client calls ``process`` from its one command worker
    (so chat and Channel Points requests are handled in the order they came) and ``sync_once``
    from a slow timer. Thread-safe."""

    def __init__(self, store: QueueStore, engine, settings, on_status=None, ledger: RedemptionLedger | None = None):
        self.store = store
        self.engine = engine
        self.settings = settings
        self.on_status = on_status or (lambda message: None)
        self.ledger = ledger or RedemptionLedger(store)
        self._sync_lock = threading.Lock()
        # Held while the session changes, while a choice is checked and saved, and while a write is
        # decided on; never during a call to Twitch. Taken before the store's lock, never after it.
        self._session_lock = threading.RLock()
        self._owner = None          # the Twitch client whose session this is; None: no session
        self.problem = ''           # set when Twitch refused the subscription or a permission
        self.granted_scopes = None
        self.broadcaster_type = None
        self.client_id = ''
        self.broadcaster_id = ''    # the connected account Channel Points are set up for ('' without a session)
        self.session = 0            # one more for each session that starts or ends
        self.followed = ''          # the reward whose redemptions Twitch confirmed it sends to this session
        self._follow_at = None      # Twitch could not do that yet: not asked again before this (monotonic)
        self._follow_asked = False  # ... because Twitch asked to wait, so a new connection waits too
        self._follow_tries = 0
        self._held = {}             # recorded redemptions waiting to hear whether the stream is live, in order
        self._held_lock = threading.Lock()
        self.closed_reward = ('', '')  # the chosen reward and how it was closed in Twitch when last seen
        self._write_refused = False  # Twitch refused the manage permission since the last connection
        self._hold_until = None     # Twitch asked Spindle to slow down: no call about redemptions before this

    # Change notices and identity ----------------------------------------------------------
    def add_listener(self, listener) -> None:
        self.ledger.add_listener(listener)

    def remove_listener(self, listener) -> None:
        self.ledger.remove_listener(listener)

    def session_started(self, broadcaster_id: str, client=None, *, client_id: str | None = None,
                        granted_scopes=None, broadcaster_type=None) -> bool:
        """The Twitch client set Channel Points up on a new connection (called before subscribing).
        A decision shown before this is refused: the streamer looks again first. ``client`` owns the
        session: only it can end it or report a refusal. What Twitch refused on an earlier connection
        is forgotten, so this one finds out for itself. False, and nothing changes, for a client
        that was stopped meanwhile: a newer one may be connected already."""
        with self._session_lock:
            if client is not None and not getattr(client, 'running', False):
                return False
            if client is not None:
                self.client_id, self.granted_scopes = client_id or '', granted_scopes
                self.broadcaster_type = broadcaster_type
            self._owner = client if client is not None else _ANY_CLIENT
            self.broadcaster_id = str(broadcaster_id or '')
            self.session += 1
            self._write_refused = False
            self.problem = self.followed = ''
            if not self._follow_asked:
                self._follow_at, self._follow_tries = None, 0
        self.ledger.changed()
        return True

    def session_ended(self, client=None) -> bool:
        """``client``'s connection was lost or stopped: from here on nothing is written for it, and a
        choice shown under it is refused. What was decided stays in the outbox. Safe from any thread
        and any number of times; False when the session is not (or no longer) this client's."""
        with self._session_lock:
            if self._owner is None or self._owner is not (client if client is not None else _ANY_CLIENT):
                return False
            self._owner = None
            self.broadcaster_id = self.client_id = self.followed = ''
            self.granted_scopes = None      # what kind of channel it is stays known: it allows nothing
            self.session += 1
        self.ledger.changed()
        return True

    def _owned_by(self, client) -> bool:
        return self._owner is _ANY_CLIENT or (client is not None and self._owner is client)

    def _live(self, session: int) -> bool:
        """Whether this session is still the one that may write (asked before every call that is
        about a redemption)."""
        with self._session_lock:
            return (self._owner is not None and self.session == session and not self._write_refused
                    and (self.granted_scopes is None or has_scope(self.granted_scopes, MANAGE_SCOPE)))

    @property
    def permission_refused(self) -> bool:
        """Twitch took the permission back since this connection was made."""
        return self._write_refused

    def identity(self) -> Identity:
        with self._session_lock:
            granted = self.granted_scopes
            return Identity(
                broadcaster_id=self.broadcaster_id, client_id=self.client_id or '',
                reward_id=getattr(self.settings, 'channel_points_reward_id', '') or '',
                reward_managed=bool(getattr(self.settings, 'channel_points_reward_managed', False)),
                can_manage=bool(granted is not None and has_scope(granted, MANAGE_SCOPE) and not self._write_refused),
                session=self.session)

    def choose_reward(self, reward: dict) -> None:
        """The streamer chose (or created) the reward to take requests from; the caller saves the
        settings. Redemptions of an earlier reward keep their own reward and are still settled. While
        connected, Twitch is asked for the new reward's redemptions at once."""
        with self._session_lock:
            self.settings.channel_points_reward_id = str(reward.get('id') or '')
            self.settings.channel_points_reward_title = str(reward.get('title') or '')
            self.settings.channel_points_reward_managed = bool(reward.get('managed'))
            if self.closed_reward[0] != self.settings.channel_points_reward_id:     # else it may be older news
                self.rewards_listed([reward])
            if not self._write_refused:     # a permission that was taken back is not about the reward
                self.problem = ''           # an earlier refusal was about the other reward
        self.ledger.changed()
        self.follow_reward()

    # The subscription ---------------------------------------------------------------------
    def follow_reward(self) -> None:
        """The chosen reward, the music service or the switch changed: the connected client makes its
        redemption subscription fit. Without a connection nothing is needed: the next one does it."""
        follow = getattr(self._owner, 'follow_reward', None)
        if callable(follow):
            follow()

    def reward_to_follow(self, client) -> tuple | None:
        """(session number, chosen reward id) for the client that owns the session, else None."""
        with self._session_lock:
            if not self._owned_by(client) or not getattr(client, 'running', False):
                return None
            return self.session, self.settings.channel_points_reward_id

    def reward_followed(self, client, session: int, reward_id: str, *, announce: bool = False) -> None:
        """Twitch confirmed the subscription for ``reward_id`` on this session."""
        with self._session_lock:
            if not self._owned_by(client) or self.session != session or self.followed == reward_id:
                return
            self.followed = reward_id
        self.ledger.changed()
        if announce and self.settings.channel_points_reward_id == reward_id and self.availability().can_admit:
            title = self.settings.channel_points_reward_title or 'your reward'
            self.on_status(f'Channel Points: Spindle now takes song requests from "{title}".')

    def reward_dropped(self, client, reward_id: str) -> None:
        with self._session_lock:
            if self._owned_by(client) and self.followed == reward_id:
                self.followed = ''

    def follow_begins(self) -> bool:
        """Whether Twitch may be asked about subscriptions now (else ``_keep_up`` does it in time)."""
        with self._session_lock:
            if self._follow_at is not None and time.monotonic() < self._follow_at:
                return False
            self._follow_at, self._follow_asked = None, False
            return True

    def follow_done(self) -> None:
        self._follow_tries = 0

    def follow_due(self) -> bool:
        at = self._follow_at
        return at is not None and self._owner is not None and time.monotonic() >= at

    def follow_later(self, client, session: int | None, wait: float | None, *, asked: bool = False,
                     reward_id: str = '') -> None:
        """Twitch was busy or did not answer: it is asked again by itself after ``wait`` seconds, or a
        growing time. With ``asked`` Twitch named the wait or a rate limit, and a new connection keeps
        to it. Channel Points are not turned off. ``reward_id``: whose requests cannot be taken till then."""
        with self._session_lock:
            if not self._owned_by(client) or session not in (None, self.session):
                return
            self._follow_tries += 1
            if wait is None:
                wait = RATE_LIMIT_SECONDS if asked else min(
                    FOLLOW_RETRY_SECONDS * 2 ** min(self._follow_tries - 1, 10), FOLLOW_RETRY_MAX_SECONDS)
            self._follow_at, self._follow_asked = time.monotonic() + wait, asked
            tell = bool(reward_id) and reward_id == self.settings.channel_points_reward_id
        if tell:
            self.on_status(f'Channel Points: {self.availability().sentence}')
        self.ledger.changed()

    def status_of(self, row: Redemption, request_present: bool | None = True) -> PointsStatus:
        return points_status(row, self.identity(), request_present=request_present)

    # Availability -------------------------------------------------------------------------
    def provider(self) -> str:
        session = getattr(self.engine, 'session', None)
        return getattr(session, 'name', 'apple_music') if session is not None else 'apple_music'

    def eligibility(self) -> Availability:
        """Whether the settings, the service, the channel and the permission allow it: what a
        subscription needs. ``availability`` is what may be said to the streamer."""
        return availability(self.settings, provider=self.provider(), granted_scopes=self.granted_scopes,
                            broadcaster_type=self.broadcaster_type, problem=self.problem)

    def availability(self) -> Availability:
        """As ``eligibility``, but connected it is only ready once Twitch confirmed that it sends the
        chosen reward's redemptions to this connection."""
        with self._session_lock:
            state = self.eligibility()
            if not state.can_admit or self._owner is _ANY_CLIENT:
                return state
            title = getattr(self.settings, 'channel_points_reward_title', '') or 'your reward'
            if self._owner is None:
                return replace(state, sentence='Twitch is not connected with Channel Points now. Spindle takes requests '
                                               f'from "{title}" after it connects.')
            if self.followed == self.settings.channel_points_reward_id:
                return state
            if self._follow_at is None:
                return Availability('setting_up', about_chat(
                    self.settings, f'Spindle is setting up song requests from "{title}" with Twitch. {CHAT_WORKS}'))
            left = self._follow_at - time.monotonic()
            when = f'at {datetime.now() + timedelta(seconds=left):%H:%M}' if left >= 60 else 'in a moment'
            return Availability('setting_up', about_chat(
                self.settings, f'Twitch is busy, so Spindle cannot take requests from "{title}" yet; it tries again by '
                               f'itself {when}. {CHAT_WORKS}'))

    def _reward_seen(self, reward: dict, closed: str = '') -> None:
        """What Twitch says about the chosen reward now: viewers are told its name in chat, so a new name
        is kept, and whether it was paused or turned off when last seen (``closed_in_twitch``; Spindle does
        not hear when that changes)."""
        title = str(reward.get('title') or '')
        with self._session_lock:
            if reward.get('id') != self.settings.channel_points_reward_id:
                return
            self.closed_reward = (str(reward['id']), closed)
            if not title or title == self.settings.channel_points_reward_title:
                return
            self.settings.channel_points_reward_title = title
            try:
                self.settings.save()
            except OSError as exc:
                _log.warning('The new name of the reward was not saved: %s', exc)

    def rewards_listed(self, rewards) -> None:
        """Twitch just listed these rewards (``list_rewards``): whether the chosen one is closed is known anew."""
        with self._session_lock:
            for reward in rewards:
                if reward.get('id') and reward['id'] == self.settings.channel_points_reward_id:
                    self.closed_reward = (str(reward['id']), closed_in_twitch(
                        {'is_enabled': reward.get('enabled'), 'is_paused': reward.get('paused')}))

    def reward_closed(self) -> str:
        """'paused' or 'turned off' when viewers could not redeem the chosen reward in Twitch the last time
        Spindle saw it, else ''. It may be open again by now."""
        with self._session_lock:
            reward_id, closed = self.closed_reward
            return closed if reward_id and reward_id == self.settings.channel_points_reward_id else ''

    def open_to_viewers(self) -> bool:
        """Whether a viewer who redeems the reward now has it taken: connected, and Twitch sends it."""
        with self._session_lock:
            return self._owner is not None and self.availability().can_admit

    def disable(self, sentence: str, client=None, *, session: int | None = None, reward_id: str | None = None) -> None:
        """Twitch refused (a revoked permission, a deleted reward): Channel Points stop until the next
        connection or, unless it was the permission, another choice; chat goes on. With ``client``,
        only if the session is still its own; with ``session`` and ``reward_id``, only if it is still
        that session and that reward is still the chosen one."""
        with self._session_lock:
            if client is not None and not self._owned_by(client):
                return
            if session not in (None, self.session) or reward_id not in (
                    None, self.settings.channel_points_reward_id):
                return
            self.problem = sentence
        self.on_status(about_chat(self.settings, sentence))
        self.ledger.changed()

    def permission_lost(self, sentence: str, client) -> None:
        """Twitch ended the redemption subscription: nothing more is taken or written until the next
        connection. The chat connection is not touched."""
        self._permission_lost(sentence, client)

    # Intake -------------------------------------------------------------------------------
    def process(self, event: dict, message_id: str = '', *, broadcaster_user_id: str = '',
                client=None) -> str | None:
        """Handle one redemption event. Returns the chat reply, or None when there is nothing to say
        (a duplicate, or not Spindle's reward). Never raises for a viewer's input. ``client``: the
        connection it came in on; it is recorded under that one's Client ID, even when handled after
        another connected."""
        reward = event.get('reward') or {}
        key = (str(event.get('broadcaster_user_id') or ''), str(reward.get('id') or ''), str(event.get('id') or ''))
        if not all(key):
            self.on_status('A Channel Points redemption came without its IDs; ignored.')
            return None
        if broadcaster_user_id and key[0] != broadcaster_user_id:
            return None
        if key[1] != self.settings.channel_points_reward_id:
            return None                     # another reward of the channel: not Spindle's business
        self._reward_seen(reward)           # it was redeemed just now, so it is open
        existing = self.ledger.get(key)
        if existing is None:
            source = client if client is not None else self
            client_id, granted = source.client_id, source.granted_scopes
            # A reward only Spindle's own app created can have its points changed, and only with the
            # manage permission (when the granted scopes are not known yet, the setting decides).
            managed = bool(self.settings.channel_points_reward_managed
                           and (granted is None or has_scope(granted, MANAGE_SCOPE)))
            status = str(event.get('status') or '').lower()
            reason = ''
            if managed and status in ('fulfilled', 'canceled'):
                # The reward skips Twitch's request queue: the redemption is final already.
                managed, reason = False, 'Twitch completed this redemption at once (the reward skips the request queue).'
            item = Redemption(
                *key, event_message_id=message_id, client_id=client_id, managed=managed,
                user_id=str(event.get('user_id') or ''),
                user_name=str(event.get('user_name') or event.get('user_login') or 'viewer'),
                user_input=str(event.get('user_input') or '').strip(), reward_title=str(reward.get('title') or ''),
                cost=int(reward.get('cost') or 0), redeemed_at=str(event.get('redeemed_at') or ''),
                points='awaiting' if managed else 'external', twitch_status=status.upper(), reason=reason)
            if not self.ledger.receive(item):
                return None                 # another window took it a moment ago
        elif existing.intake != 'received':
            return None                     # a duplicate or a replay: already admitted or refused
        item = self.ledger.get(key)
        return self._admit(item)

    def resume(self, broadcaster_id: str = '') -> list[Redemption]:
        """Redemptions recorded but not yet admitted or refused (Spindle stopped in between). With
        ``broadcaster_id``, only that account's: the others wait until it connects again."""
        return [item for item in self.ledger.unfinished_intake()
                if not broadcaster_id or item.broadcaster_id == broadcaster_id]

    def admit_recorded(self, key, *, broadcaster_id: str = '') -> str | None:
        """Admit (or refuse) a redemption recorded earlier and left ``received`` by a stop or a
        crash. The ledger row is the only record of it; the admission is exactly-once as always."""
        item = self.ledger.get(key)
        if item is None or item.intake != 'received' or (broadcaster_id and item.broadcaster_id != broadcaster_id):
            return None
        return self._admit(item)

    def verify_reward(self, client, broadcaster_id: str) -> bool:
        """Check the chosen reward still exists (and, for Spindle's own reward, that Spindle may still
        manage it) before subscribing. A missing or changed reward turns Channel Points off with a
        sentence; an unclear answer from Twitch does not block (the subscription decides), and a rate
        limit puts it off."""
        with self._session_lock:
            reward_id = self.settings.channel_points_reward_id
            managed = bool(self.settings.channel_points_reward_managed)
            session = self.session

        def refuse(sentence):
            self.disable(sentence, client, session=session, reward_id=reward_id)
        params = {'broadcaster_id': broadcaster_id, 'id': reward_id}
        if managed:
            params['only_manageable_rewards'] = 'true'
        answer = RewardsHelix(client).call('GET', _REWARDS, params=params)
        title = self.settings.channel_points_reward_title or 'the chosen reward'
        if answer.kind == 'not_found' or (answer.kind == 'ok' and not any(
                isinstance(r, dict) and r.get('id') == reward_id for r in answer.data)):
            if managed:
                refuse(f'Channel Points requests are off: "{title}" no longer exists, or Spindle\'s Twitch app '
                       f'cannot manage it any more. Create the reward again in Settings. {CHAT_WORKS}')
            else:
                refuse(f'Channel Points requests are off: "{title}" no longer exists in your channel. Choose a '
                       f'reward again in Settings. {CHAT_WORKS}')
            return False
        if answer.kind == 'forbidden':
            refuse('Channel Points requests are off: Twitch says your channel cannot use Channel Points '
                   f'(Affiliate or Partner only). {CHAT_WORKS}')
            return False
        if answer.kind == 'unauthorized':
            refuse('Channel Points requests are off: Spindle does not have the Twitch permission for them. '
                   f'Allow it from Settings. {CHAT_WORKS}')
            return False
        if answer.kind == 'rate_limited':
            self.follow_later(client, session, answer.wait, asked=True, reward_id=reward_id)
            return False
        if answer.kind == 'ok':
            reward = next(r for r in answer.data if isinstance(r, dict) and r.get('id') == reward_id)
            closed = closed_in_twitch(reward)
            self._reward_seen(reward, closed)
            title = str(reward.get('title') or title)
            if managed and reward.get('should_redemptions_skip_request_queue'):
                self.on_status(f'"{title}" skips the Twitch request queue: Twitch completes its redemptions at once, '
                               'so Spindle cannot refund them.')
            if closed:
                self.on_status(f'"{title}" is {closed} in Twitch, so viewers cannot redeem it right now.')
        return True

    def _admit(self, item: Redemption) -> str | None:
        if self._closing():
            return None                     # recorded, and neither admitted nor refused: resumed at the next start
        name = item.user_name or 'viewer'
        session = getattr(self.engine, 'session', None)
        provider = self.provider()
        refusal = ''
        if not self.settings.channel_points_enabled:
            refusal = 'Channel Points requests are off right now.'
        elif provider not in PLAYERS:
            refusal = 'Channel Points requests do not work with this music service.'
        words = request_words(item.user_input)      # a pasted "!sr ..." asks for the words after it
        if not refusal and not words:
            link = 'a Spotify' if provider == 'spotify' else 'an Apple Music'
            refusal = f'Type a song title and artist (or {link} song link) when you redeem.'
        is_broadcaster = bool(item.user_id and item.user_id == item.broadcaster_id)
        if not refusal and not is_broadcaster and self._live_unknown():
            return self._hold_for_live(item)
        with self._held_lock:
            self._held.pop(item.key, None)
        if not refusal and self.ledger.begin_intake(item.key) > MAX_INTAKE_TRIES:
            refusal = 'Spindle could not process this request.'
        if refusal:
            self.ledger.refuse(item.key, refusal, provider)
            self.reconcile()
            return self._reply(item, refusal, admitted=False)
        try:
            with self.store.admission_hook(self.ledger.admission_hook(item.key)):
                reply = self.engine.handle(item.user_id, name, '!sr ' + words, False, is_broadcaster,
                                           redeemed=True)
        except Exception as exc:
            self.ledger.note(item.key, type(exc).__name__ + ('' if provider == 'spotify' else f': {str(exc)[:160]}'))
            _log.warning('Channel Points admission failed: %s', exc)
            self.on_status(f'Could not process a Channel Points request from @{name}; Spindle tries again at the '
                           'next connection.')
            return None
        request_id = getattr(reply, 'request_id', None)
        after = self.ledger.get(item.key)
        if request_id is not None and after is not None and after.request_id == request_id:
            self.ledger.changed()           # admitted (in the request's own transaction)
            self.reconcile()
            return self._reply(item, reply, admitted=True)
        if after is not None and after.intake != 'received':
            return None                     # another window admitted or refused it meanwhile
        if self._closing():
            return None                     # Spindle closed during the search: that is no reason to refuse it
        if getattr(reply, 'live_unknown', False) and not getattr(self.engine, 'live_given_up', False):
            self.ledger.uncount_intake(item.key)    # the connection dropped just now: nothing was tried
            return self._hold_for_live(item)
        text = reply or 'Spindle could not take this request.'
        # The service can change during the search: a reason that may name a Spotify song counts as Spotify's.
        named = 'spotify' if getattr(reply, 'spotify_since', None) is not None else self.provider()
        self.ledger.refuse(item.key, str(text), named)
        self.reconcile()
        return self._reply(item, text, admitted=False)

    def _live_unknown(self) -> bool:
        """'Only while live' is on and Spindle does not know yet whether the stream is live, but may still
        hear it (not connected yet, or Twitch was busy). A paid request waits for that; once Twitch
        cannot say (``live_given_up``), it is answered as a chat request is and its points go back."""
        return bool(getattr(self.settings, 'live_only', False) and getattr(self.engine, 'stream_live', None) is None
                    and not getattr(self.engine, 'live_given_up', False))

    def _hold_for_live(self, item: Redemption) -> None:
        """Left as it is recorded, no attempt counted; taken by ``released`` or the next connection."""
        with self._held_lock:
            known = item.key in self._held
            self._held[item.key] = True
        if not known:
            self.on_status(f'A Channel Points request from @{item.user_name or "viewer"} waits until Twitch says whether '
                           'the stream is live.')

    def released(self) -> list:
        """The keys held for the live state, once, now that nothing is to be waited for any more."""
        with self._held_lock:
            if not self._held or self._live_unknown():
                return []
            keys, self._held = list(self._held), {}
        return keys

    def _closing(self) -> bool:
        return getattr(self.engine, 'closed', False) is True

    def _reply(self, item: Redemption, text: str, *, admitted: bool) -> Reply:
        """The answer in chat. Like ``text``, it says whether it may name a song of Spotify's."""
        name = item.user_name or 'viewer'
        song, after = getattr(text, 'song', ''), getattr(text, 'after', '')
        if admitted and song:
            reply = f'♫ @{name} requested {song} with Channel Points. {after}'.strip()
        elif admitted:
            reply = f'@{name} {text}'
        elif item.managed and self.settings.channel_points_auto_refund:
            reply = f'@{name} {text} Your points will be returned.'
        elif item.managed:
            reply = f'@{name} {text} The streamer can return your points.'
        else:
            reply = f'@{name} {text} Spindle cannot return points for this reward; the streamer can.'
        answer = Reply(reply, getattr(text, 'request_id', None), song, after)
        answer.spotify_since = getattr(text, 'spotify_since', None)
        return answer

    # Keeping points in step ---------------------------------------------------------------
    def reconcile(self) -> list[tuple]:
        return self.ledger.reconcile(auto_refund=bool(self.settings.channel_points_auto_refund))

    def prune(self) -> None:
        """What finished is decided first, then finished rows past their time are deleted."""
        self.reconcile()
        self.ledger.prune()

    def delete_provider(self, provider: str) -> int:
        """QueueStore.delete_provider, with the points of its paid requests decided in the same transaction."""
        refund = bool(self.settings.channel_points_auto_refund)
        deleted = self.store.delete_provider(
            provider, before=lambda conn: self.ledger.settle_before_delete(conn, provider, refund))
        self.ledger.changed()
        return deleted

    def delete_note(self, provider: str) -> str:
        """For the confirmation before ``delete_provider``: what happens to points still undecided, or ''."""
        counts = self.ledger.preview_delete(provider, bool(self.settings.channel_points_auto_refund))
        refund, yours, external = counts['refund'], counts['yours'], counts['external']
        return ((f' {refund} paid with Channel Points get{"s" if refund == 1 else ""} the points back.' if refund else '')
                + (f' {yours} paid with Channel Points {"is" if yours == 1 else "are"} left to you to complete or refund.'
                   if yours else '')
                + external_note(external))

    def requests_changed(self, request_ids=None) -> dict:
        """Call after requests were removed or cleared (Clear Pending, Remove, Mark played): decides,
        from Spindle's own database, which redemptions are completed, refunded or need the streamer.
        The writes to Twitch follow on the sync timer. Returns counts for a message."""
        self.reconcile()
        rows = self.ledger.select('request_id IS NOT NULL')
        if request_ids is not None:
            wanted = set(request_ids)
            rows = [r for r in rows if r.request_id in wanted]
        counts = {'refund': 0, 'fulfil': 0, 'ask': 0, 'external': 0}
        for row in rows:
            if row.points.startswith('refund_') and row.points != 'refund_held':
                counts['refund'] += 1
            elif row.points.startswith('fulfil_'):
                counts['fulfil'] += 1
            elif row.points in POINTS_ASK:
                counts['ask'] += 1
            elif row.points == 'external':
                counts['external'] += 1
        return counts

    def preview_removal(self, request_ids) -> dict:
        """Before Clear Pending or Remove: how the points of these requests would be handled, so
        the confirmation can say it. Changes nothing."""
        out = {'refund': 0, 'external': 0, 'held': 0, 'review': 0}
        for request_id, row in self.ledger.for_requests(request_ids).items():
            if not row.managed:
                # Recorded as 'external' when admitted: Spindle never refunds a reward it did not
                # create, so the streamer is told it stays theirs to handle in Twitch.
                if row.points in ('awaiting', 'external'):
                    out['external'] += 1
                continue
            if row.points != 'awaiting':
                continue
            request = self.ledger.store.delivery_state(request_id) or {}
            if request and not never_added(request['attempts'], request['delivery_outcome'], request['adds_refused']):
                out['review'] += 1      # sent again after an uncertain add: the first one may have been taken
            elif self.settings.channel_points_auto_refund:
                out['refund'] += 1
            else:
                out['held'] += 1
        return out

    def sync_once(self, client, *, now: datetime | None = None) -> None:
        """Send what the outbox holds, once each, and read back anything unclear. Never runs twice
        at the same time. Stops at the first sign the login or permission is gone."""
        if not self._sync_lock.acquire(blocking=False):
            return
        try:
            self.reconcile()
            if client is None or not getattr(client, 'running', False):
                return
            now = now or _now()
            with self._session_lock:
                if not self._owned_by(client):
                    return                  # not set up on this connection (yet, or any more)
                session = self.session
            if self._hold_until is not None and now < self._hold_until:
                return
            helix = RewardsHelix(client, may_send=lambda: self._live(session))
            for item in self.ledger.due(now):
                with self._session_lock:
                    if not self._live(session):
                        return
                    account, client_id = self.broadcaster_id, self.client_id
                if item.broadcaster_id != account:
                    # Taken on another Twitch account: it waits, untouched, for a connection as that
                    # account (another account's token can never change it).
                    continue
                if item.client_id and client_id and item.client_id != client_id:
                    self.ledger.ask_streamer(item.key, 'It came in under another Twitch Client ID, which Spindle no '
                                                       'longer uses, so Spindle cannot change it.')
                    continue
                if not self._sync_item(helix, item, session, now):
                    return
        finally:
            self._sync_lock.release()

    def _sync_item(self, helix: RewardsHelix, item: Redemption, session: int, now: datetime) -> bool:
        """One redemption. Returns False when syncing should stop for now (login, permission, a rate
        limit, or the session ended)."""
        from .twitch import TwitchLoginRevoked
        intent = 'fulfil' if item.points.startswith('fulfil') else 'refund'
        twitch_status = 'FULFILLED' if intent == 'fulfil' else 'CANCELED'
        try:
            if item.points.endswith('_sending'):
                return self._check(helix, item, intent, now)
            if item.writes >= MAX_WRITES:
                self.ledger.ask_streamer(item.key, f'Twitch did not take the change after {MAX_WRITES} tries.')
                return True
            with self._session_lock:        # the session cannot end between this check and the saved decision
                if not self._live(session):
                    return False
                if not self.ledger.begin_write(item.key, intent, item.version):
                    return True             # changed meanwhile (another window)
            answer = helix.update_status(item, twitch_status)
        except TwitchLoginRevoked:
            self._permission_lost('Twitch refused the login. Channel Points wait until you sign in again.', helix.client)
            return False
        return self._after_write(helix, item, intent, answer, now)

    def _slow_down(self, answer: HelixAnswer, now: datetime) -> datetime:
        """When Twitch may be asked again after a 429: its reset time, if this PC's clock can use it."""
        until = now + timedelta(seconds=RATE_LIMIT_SECONDS)
        if now.timestamp() < answer.retry_at <= now.timestamp() + RATE_LIMIT_MAX_SECONDS:
            until = datetime.fromtimestamp(answer.retry_at, timezone.utc)
        self._hold_until = until            # for every redemption, and across a reconnect
        return until

    def _after_write(self, helix, item, intent, answer: HelixAnswer, now) -> bool:
        key = item.key
        if answer.kind == 'ok':
            status = _status_of(answer)
            if status in ('FULFILLED', 'CANCELED'):
                self.ledger.settle(key, status)
                return True
            self.ledger.unclear(key, intent, 'Twitch answered without the new status.', now, count_check=False)
            return True
        if answer.kind == 'ended':
            self.ledger.not_sent(key, intent)
            return False
        if answer.kind == 'not_sent':
            self.ledger.back_to_pending(key, intent, f'Not sent: {answer.message}', now + timedelta(seconds=RETRY_SECONDS))
            return True
        if answer.kind == 'unauthorized':
            # Refused before acting, even after a fresh token: the permission was removed.
            self.ledger.back_to_pending(key, intent, 'Twitch refused the permission.', now)
            self._permission_lost('Twitch no longer allows Spindle to manage Channel Points (the permission was '
                                  'removed). Allow it again from Settings; nothing was changed in Twitch.',
                                  helix.client)
            return False
        if answer.kind == 'rate_limited':
            self.ledger.back_to_pending(key, intent, 'Twitch asked Spindle to slow down.', self._slow_down(answer, now))
            return False                    # the rest waits too
        if answer.kind == 'forbidden':
            self.ledger.ask_streamer(key, 'Twitch refused: only the app that created the reward may change its '
                                          'redemptions, and only on an Affiliate or Partner channel.')
            return True
        if answer.kind == 'not_found':
            # The reward is gone, or the redemption is no longer UNFULFILLED (handled in Twitch, or
            # an earlier write of ours did go through): Twitch's own status decides.
            return self._check(helix, self.ledger.get(key) or item, intent, now)
        if answer.kind == 'bad_request':
            self.ledger.ask_streamer(key, f'Twitch refused the change ({answer.message or "bad request"}).')
            return True
        # unclear: a timeout, a reset connection or a server error. It may have gone through.
        self.ledger.unclear(key, intent, f'Twitch did not answer clearly ({answer.message}); Spindle checks '
                                         'before trying again.', now + timedelta(seconds=RETRY_SECONDS),
                            count_check=False)
        return True

    def _check(self, helix: RewardsHelix, item: Redemption, intent: str, now: datetime) -> bool:
        """Read the redemption's status instead of writing again."""
        from .twitch import TwitchLoginRevoked
        key = item.key
        try:
            answer = helix.redemption_status(item)
        except TwitchLoginRevoked:
            self._permission_lost('Twitch refused the login. Channel Points wait until you sign in again.', helix.client)
            return False
        if answer.kind == 'ended':
            return False                    # still unclear: read again under the next session of this account
        if answer.kind == 'ok':
            status = _status_of(answer)
            if status in ('FULFILLED', 'CANCELED'):
                mine = 'FULFILLED' if intent == 'fulfil' else 'CANCELED'
                note = '' if status == mine else ('Twitch shows it ' + ('completed' if status == 'FULFILLED' else
                                                                         'refunded') + ' (done in Twitch).')
                self.ledger.settle(key, status, note)
                return True
            if status == 'UNFULFILLED':
                current = self.ledger.get(key)
                if current is not None and current.writes >= MAX_WRITES:
                    self.ledger.ask_streamer(key, f'Twitch did not take the change after {MAX_WRITES} tries.')
                else:
                    self.ledger.back_to_pending(key, intent, 'Twitch still shows it open; Spindle sends it again.', now)
                return True
            return self._failed_check(key, intent, 'Twitch did not say the redemption status.', now)
        if answer.kind == 'not_found':
            self.ledger.ask_streamer(key, 'Twitch no longer has this reward or redemption (deleted?).')
            return True
        if answer.kind == 'forbidden':
            self.ledger.ask_streamer(key, 'Twitch does not let Spindle read this redemption.')
            return True
        if answer.kind == 'unauthorized':
            self._permission_lost('Twitch no longer allows Spindle to read Channel Points. Allow it again from '
                                  'Settings.', helix.client)
            return False
        if answer.kind == 'rate_limited':
            self._failed_check(key, intent, 'Twitch asked Spindle to slow down.', now, count=False,
                               until=self._slow_down(answer, now))
            return False
        return self._failed_check(key, intent, f'Could not read the status ({answer.message or answer.kind}).', now)

    def _failed_check(self, key, intent, reason, now, *, count: bool = True, until: datetime | None = None) -> bool:
        checks = self.ledger.unclear(key, intent, reason, until or now + timedelta(seconds=RETRY_SECONDS),
                                     count_check=count)
        if count and checks >= MAX_CHECKS:
            self.ledger.ask_streamer(key, 'Spindle could not find out from Twitch whether the change went through. '
                                          'Check it in your Twitch reward queue.')
        return True

    def _permission_lost(self, sentence: str, client=None) -> None:
        with self._session_lock:
            if client is not None and not self._owned_by(client):
                return                      # a late refusal of a connection that is gone
            self._write_refused = True
            self.followed = ''
        self.disable(sentence, client)

    # The streamer's decisions -------------------------------------------------------------
    def streamer_decides(self, key, decision: str, *, shown_points: str, shown_version: int,
                         identity: Identity) -> Decision:
        """The streamer's choice ('refund', 'fulfil' or 'leave') for a redemption, as the interface
        showed it: its points state and version, and the identity it was shown under. Refused, with
        nothing changed, when the row or the identity changed since (a stale dialog, a reconnect,
        another account, Client ID or reward), or when the choice is not valid for the row now
        (external rewards, a write in flight). Applied as a compare-and-set in SQLite and sent by
        the outbox like any other change; never evidence that the song was delivered."""
        if decision not in ('refund', 'fulfil', 'leave'):
            raise ValueError(decision)
        with self._session_lock:            # the session cannot end between the checks and the saved choice
            return self._decide(key, decision, shown_points, shown_version, identity)

    def _decide(self, key, decision: str, shown_points: str, shown_version: int, identity: Identity) -> Decision:
        row = self.ledger.get(key)
        if row is None:
            return Decision(False, 'Spindle no longer has this redemption, so nothing was changed.')
        current = self.identity()
        if identity != current:
            if _already(row, decision):
                return Decision(True, 'That was already done; nothing more was changed.')
            return Decision(False, 'Your Twitch connection, account, permission or reward changed since this was '
                                   'shown, so nothing was changed. Look at it again.')
        if row.points != shown_points or row.version != int(shown_version):
            if _already(row, decision):
                return Decision(True, 'That was already done; nothing more was changed.')
            return Decision(False, 'This redemption changed since it was shown, so nothing was changed. Look at it '
                                   'again.')
        status = points_status(row, current)
        if decision not in status.actions:
            return Decision(False, f'Spindle cannot do that for this redemption now: {status.sentence}')
        done = self.ledger.decide(key, decision, expect_points=shown_points, expect_version=row.version,
                                  broadcaster_id=current.broadcaster_id, client_id=current.client_id,
                                  check_first=row.writes > 0)
        if not done:
            return Decision(False, 'This redemption changed since it was shown, so nothing was changed. Look at it '
                                   'again.')
        pts = f'{row.cost} points' if row.cost else 'the points'
        return Decision(True, {
            'refund': f'Returning the {pts} to @{row.user_name or "the viewer"} in Twitch.',
            'fulfil': f'Completing the redemption of @{row.user_name or "the viewer"} in Twitch.',
            'leave': 'Left to you: Spindle no longer changes this redemption.',
        }[decision], changed=True)

    def dismiss(self, key, *, shown_version: int) -> Decision:
        """Take a refused redemption of a reward Spindle does not manage off the list, as it was
        shown. Only that: it is kept apart from the choices about points, needs no Twitch connection
        and can never write to Twitch, change a request or bring the redemption back."""
        if self.ledger.dismiss(key, expect_version=shown_version):
            return Decision(True, 'Dismissed here. Handle the points in Twitch.', changed=True)
        row = self.ledger.get(key)
        if row is None:
            return Decision(False, 'Spindle no longer has this redemption, so nothing was changed.')
        if not row.managed and row.points == 'left_to_streamer':
            return Decision(True, 'That was already done; nothing more was changed.')
        if row.version != int(shown_version):
            return Decision(False, 'This redemption changed since it was shown, so nothing was changed. Look at it '
                                   'again.')
        return Decision(False, 'Only a refused redemption of a reward Spindle does not manage can be dismissed here.')


def _already(row: Redemption, decision: str) -> bool:
    """The row already shows the effect of this choice (a repeated click, a replay)."""
    if decision == 'leave':
        return row.points == 'left_to_streamer'
    word = 'fulfil' if decision == 'fulfil' else 'refund'
    done = 'fulfilled' if decision == 'fulfil' else 'refunded'
    return row.points == done or (row.points.startswith(word + '_') and row.reason.startswith(STREAMER_CHOICE))
