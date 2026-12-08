# Spindle 0.8 development request store, copied from commit ed0c016 (spindle/queue_store.py) with only its
# two relative imports made absolute, so schema-v2 migration tests run against the real historical code.
"""Durable local request queue. A pending request is NOT an item in the player's own queue.

Every request belongs to exactly one provider (``provider``; ``apple_music`` for every request
made before providers existed). Track IDs are compared only within a provider.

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
* ``accepted``      -- (on a *queued* row) an append-only provider acknowledged
                       the add. Not proof of placement or playback.

``delivery_outcome`` keeps what the provider answered (confirmed, accepted,
uncertain, not_sent, rejected, unavailable) apart from ``observation``, the
last read-only evidence, which never changes the outcome.
"""
import json
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import RLock
from spindle.models import Request, Track
from spindle.providers.contracts import ProviderId


def utcnow():
    return datetime.now(timezone.utc)


class QueueError(ValueError):
    pass


class StoreMigrationError(RuntimeError):
    """The request database could not be opened or upgraded. Nothing was reset or replaced."""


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

# Schema version 1 (Spindle 0.8 development): every request names the provider it belongs to,
# and delivery keeps what the provider answered apart from what Spindle later observed.
# ``PRAGMA user_version`` records the version; 0 is every database made before it existed.
SCHEMA_VERSION = 1
_V1_COLUMNS = (
    ('provider', "TEXT NOT NULL DEFAULT 'apple_music'"),
    ('delivery_outcome', "TEXT NOT NULL DEFAULT ''"),    # confirmed / accepted / uncertain / not_sent / ...
    ('observation', "TEXT NOT NULL DEFAULT ''"),         # last read-only evidence, short JSON
    ('attempts', 'INTEGER NOT NULL DEFAULT 0'),          # writes actually sent for this request
    ('attempt_started_at', "TEXT NOT NULL DEFAULT ''"),
)
_CREATE_TABLE = '''CREATE TABLE IF NOT EXISTS song_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
    duration_ms INTEGER NOT NULL, track_id TEXT NOT NULL, url TEXT NOT NULL,
    viewer_id TEXT NOT NULL, viewer_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL
)'''
# Indexes for the queries that run on every chat request (cooldown) and every queue refresh
# (active rows). The Stage 2 development notes record the measurements.
_V1_INDEXES = (
    'CREATE INDEX IF NOT EXISTS song_requests_viewer ON song_requests(viewer_id, id)',
    'CREATE INDEX IF NOT EXISTS song_requests_status ON song_requests(status, id)',
)
MAX_OBSERVATION_CHARS = 2000
METADATA_RETENTION_DAYS = 30
_ACTIVE = "('pending','verifying','queued')"


def _v1_statements(existing: set) -> list:
    """Every statement that takes a database from any earlier layout to version 1, in order.
    Run inside one transaction; a module-level function so tests can inject a failure."""
    statements = [_CREATE_TABLE]
    for name, declaration in _ADDED_COLUMNS + _V1_COLUMNS:
        if name not in existing:
            statements.append(f'ALTER TABLE song_requests ADD COLUMN {name} {declaration}')
    if 'provider' not in existing:
        # Every request made before providers existed was an Apple Music request. Write it into
        # each row rather than rely on the column default.
        statements.append("UPDATE song_requests SET provider='apple_music'")
    statements.extend(_V1_INDEXES)
    statements.append(f'PRAGMA user_version={SCHEMA_VERSION}')
    return statements


def backup_path(db: Path, version: int, stamp: str) -> Path:
    base = db.with_name(f'{db.name}.pre-v{version}-{stamp}.bak')
    candidate, n = base, 1
    while candidate.exists():
        n += 1
        candidate = db.with_name(f'{db.name}.pre-v{version}-{stamp}-{n}.bak')
    return candidate


class QueueStore:
    def __init__(self, path: Path | str, *, disk_usage=shutil.disk_usage, timeout: float = 5.0):
        self.path = str(path)
        self.lock = RLock()
        self.backup: Path | None = None     # the copy made before an upgrade, if one was needed
        self._disk_usage = disk_usage
        try:
            self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=timeout)
        except sqlite3.Error as exc:
            raise StoreMigrationError(f'Spindle could not open its request database ({exc}).') from None
        self.conn.row_factory = sqlite3.Row
        try:
            with self.lock:
                self.conn.execute('PRAGMA journal_mode=WAL')
                # FULL sync: the add_in_flight commit must survive a crash or
                # power loss that happens during the Apple Music Add call.
                self.conn.execute('PRAGMA synchronous=FULL')
                self._migrate()
                self._prune_metadata()
        except BaseException:
            self.conn.close()
            raise

    # Schema --------------------------------------------------------------------------------
    def schema_version(self) -> int:
        with self.lock:
            return int(self.conn.execute('PRAGMA user_version').fetchone()[0])

    def _migrate(self) -> None:
        try:
            version = self.schema_version()
            if version > SCHEMA_VERSION:
                raise StoreMigrationError(
                    f'This request database was made by a newer Spindle (schema {version}). Use that version, or '
                    'restore the backup it made before upgrading. Nothing was changed.')
            existing = {row[1] for row in self.conn.execute('PRAGMA table_info(song_requests)')}
            wanted = {name for name, _ in _ADDED_COLUMNS + _V1_COLUMNS}
            if version == SCHEMA_VERSION and wanted <= existing:
                return
            rows = self.conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] if existing else 0
            if rows:
                self.backup = self._make_backup(version, rows)
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                for statement in _v1_statements(existing):
                    self.conn.execute(statement)
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        except StoreMigrationError:
            raise
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc) or 'busy' in str(exc):
                raise StoreMigrationError('Another program is using the request database, so Spindle could not '
                                          'upgrade it. Close other copies of Spindle and try again. Nothing was '
                                          'changed.') from None
            raise self._failed(exc) from None
        except sqlite3.Error as exc:
            raise self._failed(exc) from None

    def _failed(self, exc) -> StoreMigrationError:
        where = f' A backup made before the upgrade is at {self.backup}.' if self.backup else ''
        return StoreMigrationError(f'Spindle could not upgrade its request database ({exc}). The upgrade was rolled '
                                   f'back and nothing was changed.{where}')

    def _make_backup(self, version: int, rows: int) -> Path:
        """A consistent copy of the live database, committed WAL content included, made with
        SQLite's backup API (never a file copy of a database that may have a WAL beside it)."""
        db = Path(self.path)
        size = sum(f.stat().st_size for f in (db, db.with_name(db.name + '-wal')) if f.exists())
        free = self._disk_usage(db.parent).free
        if free < 2 * size + 10 * 1024 * 1024:
            raise StoreMigrationError('There is not enough free disk space to back up the request database before '
                                      'upgrading it. Free some space and start Spindle again. Nothing was changed.')
        target = backup_path(db, version, utcnow().strftime('%Y%m%dT%H%M%SZ'))
        try:
            dest = sqlite3.connect(str(target))
            try:
                self.conn.backup(dest)
                # The copy inherits WAL mode; make it one self-contained file.
                dest.execute('PRAGMA journal_mode=DELETE')
            finally:
                dest.close()
            check = sqlite3.connect(target.as_uri() + '?mode=ro', uri=True)
            try:
                ok = check.execute('PRAGMA integrity_check').fetchone()[0]
                copied = check.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0]
            finally:
                check.close()
            if ok != 'ok' or copied != rows:
                raise sqlite3.DatabaseError(f'the backup did not verify ({ok}, {copied} of {rows} requests)')
        except (sqlite3.Error, OSError) as exc:
            try:
                target.unlink()
            except OSError:
                pass
            raise StoreMigrationError(f'Spindle could not back up its request database before upgrading it ({exc}). '
                                      'Nothing was changed.') from None
        return target

    def _prune_metadata(self) -> None:
        """Delivery evidence (queue snapshots, observations) is only useful while a request is
        live. Clear it from finished requests after a while; the request itself is kept."""
        cutoff = (utcnow() - timedelta(days=METADATA_RETENTION_DAYS)).isoformat()
        with self.lock:
            self.conn.execute(
                "UPDATE song_requests SET before_snapshot='', observation='', attempt_token='' "
                "WHERE status IN ('played','removed') "
                "AND (before_snapshot<>'' OR observation<>'' OR attempt_token<>'') "
                "AND COALESCE(NULLIF(updated_at,''), created_at) < ?", (cutoff,))
            self.conn.commit()

    @staticmethod
    def _request(row) -> Request:
        data = dict(row)
        data['clean_requested'] = bool(data.get('clean_requested', 0))
        fields = Request.__dataclass_fields__
        return Request(**{k: v for k, v in data.items() if k in fields})

    def _select(self, where: str, params=(), provider: str | None = None) -> list[Request]:
        if provider is not None:
            where += ' AND provider=?'
            params = (*params, provider)
        with self.lock:
            rows = self.conn.execute(f'SELECT * FROM song_requests WHERE {where} ORDER BY id ASC', params).fetchall()
            return [self._request(row) for row in rows]

    def pending(self, provider: str | None = None) -> list[Request]:
        return self._select("status='pending'", provider=provider)

    def deliverable(self, provider: str | None = None) -> list[Request]:
        """Pending requests the delivery worker may take, oldest first (not set aside)."""
        return self._select("status='pending' AND delivery_phase<>'set_aside'", provider=provider)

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

    def verifying(self, provider: str | None = None) -> list[Request]:
        """Requests whose insert outcome may already have affected the player.

        These are NEVER silently resubmitted. On restart, Spindle first checks
        the player's real queue before deciding whether they were delivered.
        """
        return self._select("status='verifying'", provider=provider)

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
        now = utcnow().isoformat()
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='add_in_flight', delivery_outcome='', "
                "before_snapshot=?, updated_at=?, attempts=attempts+1, attempt_started_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase='claimed' "
                "AND attempt_token=?",
                (snapshot, now, now, request_id, token),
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

    # Outcomes of a write to an append-only provider ------------------------------------------
    def record_acceptance(self, request_id: int, token: str, observation: dict | None = None,
                          outcome: str = 'accepted') -> bool:
        """The provider acknowledged the add. That is not proof of placement or playback, so
        the row says "accepted". Only a provider that itself attributes a queue entry to this
        submission may pass ``outcome='confirmed'``."""
        if outcome not in ('accepted', 'confirmed'):
            raise ValueError(outcome)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='queued', delivery_phase='accepted', delivery_outcome=?, "
                "attempt_token='', observation=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase='add_in_flight' AND attempt_token=?",
                (outcome, _observation(observation), utcnow().isoformat(), request_id, token),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def record_observation(self, request_id: int, observation: dict | None) -> bool:
        """Store what a read-only check saw. Never changes the request's status or outcome."""
        with self.lock:
            cur = self.conn.execute(
                f"UPDATE song_requests SET observation=?, updated_at=? WHERE id=? AND status IN {_ACTIVE}",
                (_observation(observation), utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def mark_uncertain(self, request_id: int, token: str, reason: str) -> bool:
        """The add may have reached the provider. The row stays in add_in_flight: it is only
        ever observed, never sent again automatically."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_outcome='uncertain', last_reason=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase='add_in_flight' AND attempt_token=?",
                (str(reason)[:500], utcnow().isoformat(), request_id, token),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def release_refused(self, request_id: int, token: str, reason: str, outcome: str,
                        set_aside: bool = False) -> bool:
        """The provider proved nothing was added (never sent, refused, or cannot play it).

        Only for those provider answers: an uncertain write is never released here. The
        request goes back to its place in line, or is set aside when retrying cannot help."""
        if outcome not in ('not_sent', 'rejected', 'unavailable'):
            raise ValueError(f'{outcome} does not prove that nothing was added')
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='pending', delivery_phase=?, delivery_outcome=?, attempt_token='', "
                "last_reason=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase IN ('claimed','add_in_flight') "
                "AND attempt_token=? AND delivery_outcome<>'uncertain'",
                ('set_aside' if set_aside else '', outcome, str(reason)[:500], utcnow().isoformat(),
                 request_id, token),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def retry_uncertain(self, request_id: int, *, acknowledge_duplicate_risk: bool = False) -> bool:
        """Put an unresolved uncertain request back in line, on the streamer's explicit decision.

        The earlier add may already be in the player's queue, so sending it again can play the
        song twice. Refused unless the caller passes ``acknowledge_duplicate_risk=True`` after
        warning the streamer."""
        if not acknowledge_duplicate_risk:
            raise QueueError('The earlier add may already be in the queue. Retrying can add the song twice, so it '
                             'needs an explicit decision.')
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='pending', delivery_phase='', delivery_outcome='', attempt_token='', "
                "last_reason='Sent again by the streamer after an uncertain add.', updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase IN ('add_in_flight','quarantined')",
                (utcnow().isoformat(), request_id),
            )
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
                'delivery_backend, last_reason, provider, delivery_outcome, observation, attempts '
                'FROM song_requests WHERE id=?',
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
        try:
            state['observation'] = json.loads(state['observation']) if state['observation'] else None
        except ValueError:
            state['observation'] = None
        return state

    def queued(self, provider: str | None = None) -> list[Request]:
        return self._select("status='queued'", provider=provider)

    def active(self, provider: str | None = None) -> list[Request]:
        return self._select(f'status IN {_ACTIVE}', provider=provider)

    def mark_queued(self, request_id: int) -> bool:
        """Verified in the player's queue by Spindle itself (Apple Music's Play Next check)."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='queued', delivery_phase='verified', delivery_outcome='confirmed', "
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
        try:
            provider = ProviderId(track.provider).name
        except (ValueError, TypeError):
            raise QueueError('That song does not say which music service it belongs to.') from None
        if not track.track_id or not track.title or not track.artist:
            raise QueueError('Song metadata is incomplete. Please try an Apple Music song link.'
                             if provider == 'apple_music' else 'Song metadata is incomplete.')
        with self.lock:
            pending = self.active()
            # Stream owners are exempt from all *numeric* request limits.
            # Regular viewers and moderators retain the configured safeguards.
            # Keep duplicate-track protection so uncertain retries never
            # accidentally queue the same track twice. A track is the same only
            # within one provider: IDs from different providers are never compared.
            if not is_broadcaster and len(pending) >= max_queue:
                raise QueueError('The request queue is full right now.')
            if any(p.provider == provider and p.track_id == track.track_id for p in pending):
                raise QueueError('That song is already in the request queue.')
            if not is_broadcaster:
                self._check_limits(pending, viewer_id, max_queue, max_per_viewer, cooldown_seconds)
            cursor = self.conn.execute('''INSERT INTO song_requests
                (title,artist,album,duration_ms,track_id,url,viewer_id,viewer_name,status,created_at,
                 explicitness,clean_requested,provider)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (track.title,track.artist,track.album,track.duration_ms,track.track_id,track.url,
                 viewer_id,viewer_name,'pending',utcnow().isoformat(),
                 track.explicitness, int(bool(track.clean_requested)), provider))
            self.conn.commit()
            return int(cursor.lastrowid), len(pending) + 1

    def change(self, request_id: int, status: str) -> bool:
        if status not in ('played', 'removed'):
            raise ValueError('invalid request status')
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE song_requests SET status=?, updated_at=? WHERE id=? "
                "AND status IN ('pending','verifying','queued')",
                (status, utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0

    def remove_pending(self, request_id: int) -> bool:
        """Remove a request only while nothing has been sent to Apple Music for it."""
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE song_requests SET status='removed', updated_at=? WHERE id=? AND status='pending'",
                (utcnow().isoformat(), request_id))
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


def _observation(observation: dict | None) -> str:
    if not observation:
        return ''
    text = json.dumps(observation, ensure_ascii=False, sort_keys=True, default=str)
    return text if len(text) <= MAX_OBSERVATION_CHARS else json.dumps({'truncated': True})
