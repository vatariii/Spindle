"""Durable local request queue. A pending request is NOT an Apple Music Up Next item.

Delivery phases (stored alongside ``status``) make the background alpha path
safe to recover after crashes and timeouts:

* ``claimed``       -- the delivery worker owns the request; no queue write yet.
* ``add_in_flight`` -- committed immediately BEFORE Add to Queue is invoked.
                       From here on the request is never released for another
                       automatic Add; it can only be verified or resolved by
                       the streamer.
* ``verified``      -- the song was observed in Apple Music Playing Next.
* ``quarantined``   -- repeated read-only checks could not resolve an
                       uncertain Add; the streamer is asked to check.
* ``set_aside``     -- (on a *pending* row) nothing was ever added, and
                       Apple Music could not take it after repeated tries
                       (no exact match in its search, or too long to search).
                       It keeps its place, viewer slot and duplicate
                       protection but no longer blocks the line; the
                       streamer can retry it or remove it.
"""
import json
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import RLock
from .models import Request, Track


def utcnow():
    return datetime.now(timezone.utc)


class QueueError(ValueError):
    pass


# Columns added after the original schema. Each is additive with a default so
# existing databases migrate in place and older builds can still read them.
_ADDED_COLUMNS = (
    ('explicitness', "TEXT NOT NULL DEFAULT ''"),
    ('clean_requested', 'INTEGER NOT NULL DEFAULT 0'),
    ('delivery_phase', "TEXT NOT NULL DEFAULT ''"),
    ('attempt_token', "TEXT NOT NULL DEFAULT ''"),
    ('before_snapshot', "TEXT NOT NULL DEFAULT ''"),
    ('delivery_backend', "TEXT NOT NULL DEFAULT ''"),
    ('last_reason', "TEXT NOT NULL DEFAULT ''"),
    ('updated_at', "TEXT NOT NULL DEFAULT ''"),
)


class QueueStore:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self.lock = RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute('PRAGMA journal_mode=WAL')
            # FULL sync: the add_in_flight commit must survive a crash or
            # power loss that happens during the Apple Music Add call.
            self.conn.execute('PRAGMA synchronous=FULL')
            self.conn.execute('''CREATE TABLE IF NOT EXISTS song_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
                duration_ms INTEGER NOT NULL, track_id TEXT NOT NULL, url TEXT NOT NULL,
                viewer_id TEXT NOT NULL, viewer_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL
            )''')
            existing = {row[1] for row in self.conn.execute('PRAGMA table_info(song_requests)')}
            for name, declaration in _ADDED_COLUMNS:
                if name not in existing:
                    self.conn.execute(
                        f'ALTER TABLE song_requests ADD COLUMN {name} {declaration}'
                    )
            self.conn.commit()

    @staticmethod
    def _request(row) -> Request:
        data = dict(row)
        data['clean_requested'] = bool(data.get('clean_requested', 0))
        fields = Request.__dataclass_fields__
        return Request(**{k: v for k, v in data.items() if k in fields})

    def pending(self) -> list[Request]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM song_requests WHERE status='pending' ORDER BY id ASC").fetchall()
            return [self._request(row) for row in rows]

    def deliverable(self) -> list[Request]:
        """Pending requests the delivery worker may take, oldest first (not set aside)."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM song_requests WHERE status='pending' AND delivery_phase<>'set_aside' "
                "ORDER BY id ASC"
            ).fetchall()
            return [self._request(row) for row in rows]

    def set_aside(self, request_id: int, reason: str) -> bool:
        """Stop automatic attempts for a pending request that was never sent."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='set_aside', attempt_token='', last_reason=?, "
                "updated_at=? WHERE id=? AND status='pending'",
                (str(reason)[:500], utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def return_to_line(self, request_id: int) -> bool:
        """Retry a set-aside request; it goes back to its original place in line."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='', updated_at=? "
                "WHERE id=? AND status='pending' AND delivery_phase='set_aside'",
                (utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def verifying(self) -> list[Request]:
        """Requests whose insert outcome may already have affected Apple Music.

        These are NEVER silently resubmitted. On restart, Spindle first checks
        Apple Music's real queue before deciding whether they were delivered.
        """
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM song_requests WHERE status='verifying' ORDER BY id ASC"
            ).fetchall()
            return [self._request(row) for row in rows]

    def begin_delivery(self, request_id: int, backend: str = 'legacy') -> bool:
        """Persist the in-flight state BEFORE invoking an external queue action."""
        return self.claim(request_id, backend) is not None

    def claim(self, request_id: int, backend: str = 'legacy') -> str | None:
        """Claim a pending request for one delivery attempt.

        Returns a fresh attempt token, or None if the request was not pending.
        The token ties a later add_in_flight commit to this exact attempt, so a
        timed-out attempt that is still running cannot commit after the request
        has been released and claimed again.
        """
        token = uuid.uuid4().hex
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='verifying', delivery_phase='claimed', "
                "attempt_token=?, delivery_backend=?, before_snapshot='', updated_at=? "
                "WHERE id=? AND status='pending' AND delivery_phase<>'set_aside'",
                (token, backend, utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return token if cur.rowcount > 0 else None

    def mark_add_in_flight(self, request_id: int, token: str, before_snapshot) -> bool:
        """Durably record that Add to Queue is about to be invoked.

        Call this immediately before the Add call, and only invoke Add when it
        returns True. It succeeds only for the attempt that owns the claim.
        """
        snapshot = json.dumps(before_snapshot, ensure_ascii=False, sort_keys=True)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='add_in_flight', "
                "before_snapshot=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase='claimed' "
                "AND attempt_token=?",
                (snapshot, utcnow().isoformat(), request_id, token),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def release_unsubmitted(self, request_id: int, token: str | None = None) -> bool:
        """Return a request to pending after a proven no-write failure.

        Refuses once add_in_flight has been committed, because an Add may have
        reached Apple Music. With a token, only that attempt's claim is released.
        """
        query = ("UPDATE song_requests SET status='pending', delivery_phase='', "
                 "attempt_token='', updated_at=? "
                 "WHERE id=? AND status='verifying' "
                 "AND delivery_phase NOT IN ('add_in_flight','quarantined')")
        params = [utcnow().isoformat(), request_id]
        if token is not None:
            query += ' AND attempt_token=?'
            params.append(token)
        with self.lock:
            cur = self.conn.execute(query, params)
            self.conn.commit()
            return cur.rowcount > 0

    def quarantine(self, request_id: int, reason: str) -> bool:
        """Stop automatic checks for an unresolved uncertain Add; ask the streamer."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='quarantined', last_reason=?, "
                "updated_at=? WHERE id=? AND status='verifying'",
                (str(reason)[:500], utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def note_reason(self, request_id: int, reason: str) -> None:
        with self.lock:
            self.conn.execute(
                'UPDATE song_requests SET last_reason=?, updated_at=? WHERE id=?',
                (str(reason)[:500], utcnow().isoformat(), request_id),
            )
            self.conn.commit()

    def delivery_state(self, request_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                'SELECT status, delivery_phase, attempt_token, before_snapshot, '
                'delivery_backend, last_reason FROM song_requests WHERE id=?',
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        state = dict(row)
        try:
            raw = state['before_snapshot']
            state['before_snapshot'] = json.loads(raw) if raw else None
        except ValueError:
            state['before_snapshot'] = None
        return state

    def queued(self) -> list[Request]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM song_requests WHERE status='queued' ORDER BY id ASC").fetchall()
            return [self._request(row) for row in rows]

    def active(self) -> list[Request]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM song_requests "
                "WHERE status IN ('pending','verifying','queued') ORDER BY id ASC"
            ).fetchall()
            return [self._request(row) for row in rows]

    def mark_queued(self, request_id: int) -> bool:
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='queued', delivery_phase='verified', "
                "updated_at=? WHERE id=? AND status IN ('pending','verifying')",
                (utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def _check_limits(self, pending, viewer_id, max_queue, max_per_viewer, cooldown_seconds):
        """Numeric request limits for viewers and moderators (never the broadcaster)."""
        if len(pending) >= max_queue:
            raise QueueError('The request queue is full right now.')
        if sum(p.viewer_id == viewer_id for p in pending) >= max_per_viewer:
            raise QueueError(f'You already have {max_per_viewer} pending requests.')
        if cooldown_seconds:
            last = self.conn.execute(
                'SELECT created_at FROM song_requests WHERE viewer_id=? ORDER BY id DESC LIMIT 1',
                (viewer_id,)
            ).fetchone()
            if last:
                elapsed = (utcnow() - datetime.fromisoformat(last['created_at'])).total_seconds()
                if elapsed < cooldown_seconds:
                    raise QueueError(f'Please wait {int(cooldown_seconds - elapsed) + 1}s before requesting again.')

    def check_admission(self, viewer_id: str, max_queue=30, max_per_viewer=2, cooldown_seconds=90,
                        *, is_broadcaster: bool = False) -> None:
        """The limits add() would apply, checked before a catalog search. add() checks them again."""
        if is_broadcaster:
            return
        with self.lock:
            self._check_limits(self.active(), viewer_id, max_queue, max_per_viewer, cooldown_seconds)

    def add(self, track: Track, viewer_id: str, viewer_name: str,
            max_queue=30, max_per_viewer=2, cooldown_seconds=90,
            *, is_broadcaster: bool = False) -> tuple[int, int]:
        if not track.track_id or not track.title or not track.artist:
            raise QueueError('Song metadata is incomplete. Please try an Apple Music song link.')
        with self.lock:
            pending = self.active()
            # Stream owners are exempt from all *numeric* request limits.
            # Regular viewers and moderators retain the configured safeguards.
            # Keep duplicate-track protection so uncertain Apple Music retries
            # never accidentally queue the same track twice.
            if not is_broadcaster and len(pending) >= max_queue:
                raise QueueError('The request queue is full right now.')
            if any(p.track_id == track.track_id for p in pending):
                raise QueueError('That song is already in the request queue.')
            if not is_broadcaster:
                self._check_limits(pending, viewer_id, max_queue, max_per_viewer, cooldown_seconds)
            cursor = self.conn.execute('''INSERT INTO song_requests
                (title,artist,album,duration_ms,track_id,url,viewer_id,viewer_name,status,created_at,
                 explicitness,clean_requested)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                (track.title,track.artist,track.album,track.duration_ms,track.track_id,track.url,
                 viewer_id,viewer_name,'pending',utcnow().isoformat(),
                 track.explicitness, int(bool(track.clean_requested))))
            self.conn.commit()
            return int(cursor.lastrowid), len(pending) + 1

    def change(self, request_id: int, status: str) -> bool:
        if status not in ('played', 'removed'):
            raise ValueError('invalid request status')
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE song_requests SET status=? WHERE id=? "
                "AND status IN ('pending','verifying','queued')",
                (status, request_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0

    def remove_pending(self, request_id: int) -> bool:
        """Remove a request only while nothing has been sent to Apple Music for it."""
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE song_requests SET status='removed' WHERE id=? AND status='pending'", (request_id,))
            self.conn.commit()
            return cursor.rowcount > 0

    def remove_own(self, viewer_id: str) -> bool:
        with self.lock:
            row = self.conn.execute("SELECT id FROM song_requests WHERE status='pending' AND viewer_id=? ORDER BY id DESC LIMIT 1",
                                    (viewer_id,)).fetchone()
            return self.change(row['id'], 'removed') if row else False

    def close(self):
        with self.lock:
            self.conn.close()
