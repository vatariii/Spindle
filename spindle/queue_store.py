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

A Spotify request is stamped, in ``delivery_backend``, with the sign-in id it was taken under
(spindle.providers.spotify.tokens). It is only ever sent through that sign-in: after a change of
account or Client ID it is set aside (``delivery_outcome`` ``account_changed``) until the streamer
sends it to the new sign-in or removes it.

``delivery_outcome`` keeps what the provider answered (confirmed, accepted,
uncertain, not_sent, rejected, unavailable) apart from ``observation``, the
last read-only evidence, which never changes the outcome.

Concurrency guarantee (several windows, workers or processes on one file):

* Admitting a request (duplicate check, every limit, and the insert) is one
  ``BEGIN IMMEDIATE`` transaction, so admissions are serialized across
  connections and processes, not only within this object's lock.
* Every state change is one compare-and-set UPDATE (status, phase and, where it
  matters, the attempt token), so two writers can never both win.
* Pacing (a provider's "wait") lives in each process; two processes delivering
  for the same provider share claims and tokens, not pauses.
"""
import json
import logging
import threading
from contextlib import closing, contextmanager
import shutil
import sqlite3
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import RLock
from .models import Request, Track
from .providers.contracts import ProviderId

_log = logging.getLogger(__name__)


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

# ``PRAGMA user_version`` records the layout; 0 is every database made before it existed.
#
# * 0  Spindle 0.7.0 and earlier (the _ADDED_COLUMNS layout).
# * 1  Spindle 0.8 development. Two shapes carry this number: Stage 2 (provider, delivery_outcome,
#      observation, attempts, attempt_started_at) and Stage 3 (also checks and claim_owner).
# * 2  The Stage 3 layout, under its own number, so the two version-1 shapes are never confused.
#      The columns are the same as Stage 3; only the number is new.
#
# Every upgrade goes straight to the current version from whichever layout it finds. Only change
# the number when the layout changes, never for an ordinary code change.
SCHEMA_VERSION = 2
_V1_COLUMNS = (
    ('provider', "TEXT NOT NULL DEFAULT 'apple_music'"),
    ('delivery_outcome', "TEXT NOT NULL DEFAULT ''"),    # confirmed / accepted / uncertain / not_sent / ...
    ('observation', "TEXT NOT NULL DEFAULT ''"),         # last read-only evidence, short JSON
    ('attempts', 'INTEGER NOT NULL DEFAULT 0'),          # writes actually sent for this request
    ('attempt_started_at', "TEXT NOT NULL DEFAULT ''"),
    ('checks', 'INTEGER NOT NULL DEFAULT 0'),            # automatic read-only checks of an uncertain add
    ('claim_owner', "TEXT NOT NULL DEFAULT ''"),         # the delivery worker that holds the claim
)
# Added by 1.1.0 without a new number: every version since 0.8.0 names the columns it writes, and
# reads only the ones it knows, so they open the file as before.
_LATER_COLUMNS = (
    ('adds_refused', 'INTEGER NOT NULL DEFAULT 0'),      # of ``attempts``: answered that nothing was added
)
# A claim made by another delivery worker is left alone for this long: that worker may be about
# to commit add_in_flight. Its token still guards the write if the lease runs out first.
CLAIM_LEASE_SECONDS = 120.0
CLOSE_WAIT_MS = 250             # the longest close() waits for another program that is reading the database
# Requests of every provider share the viewer cooldown (switching provider never resets it), and
# all live requests together are capped at this many times the per-provider queue limit, so held
# requests of an inactive provider cannot grow without bound.
RETAINED_ACTIVE_FACTOR = 3
APPLE_ONLY = frozenset({'apple_music'})
# The providers a normal profile may hold: Apple Music, and Spotify through the streamer's own app.
RELEASED_PROVIDERS = frozenset({'apple_music', 'spotify'})
# Spotify songs (titles, artists, IDs) are not kept indefinitely: a finished Spotify request is
# deleted this many days after it finished, and every Spotify request is deleted on "Disconnect
# and delete" (purge_provider), from the database and from its upgrade backups.
SPOTIFY_RETENTION_DAYS = 5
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
ACCOUNT_CHANGED = 'account_changed'
# Spindle 0.7.0 knows nothing of providers: it would take a waiting Spotify request for an Apple
# Music one and try to add it there. Its claims always set delivery_backend to 'legacy' or 'uia2'
# and never name a provider, so a claim of that shape on another provider's request is ignored by
# the database itself: 0.7.0 finds the request not claimable and sends nothing. Spindle 0.8.0 and
# later never claim another provider's request that way, so they are unaffected. Kept in every
# database Spindle opens (CREATE ... IF NOT EXISTS), without changing the schema version.
_DOWNGRADE_GUARD = """CREATE TRIGGER IF NOT EXISTS song_requests_keep_provider
BEFORE UPDATE OF status ON song_requests
WHEN OLD.provider <> 'apple_music' AND NEW.status = 'verifying' AND NEW.delivery_backend IN ('legacy', 'uia2')
BEGIN SELECT RAISE(IGNORE); END"""


def _upgrade_statements(existing: set) -> list:
    """Every statement that takes a database from any earlier layout (0.7.0, either version-1 shape,
    or a half-made table) to the current version, in order. Only what is missing is added, so it
    is safe to run again. Run inside one transaction; a module-level function so tests can inject
    a failure."""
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


SENT_AGAIN = 'Sent again by the streamer after an uncertain add.'
_UNCLEAR_COUNTED = 'attempts=MAX(attempts, adds_refused+1)'     # one add more than was refused: see never_added
# What a music service answers when it is certain that nothing was added.
NOT_PLACED_OUTCOMES = ('not_sent', 'rejected', 'unavailable')


def never_added(attempts, outcome: str, refused) -> bool:
    """Whether a request that waits in line (or did, until it was removed) is certain not to be in the
    player's queue: nothing was ever sent (``attempts``), or every send was answered that nothing was
    added (``refused``: ``adds_refused``). An add without an answer is in the first count only, and stays
    there when the streamer sends the request again. Versions before 1.1.0 do not count refusals, so
    what they sent is unclear, except a single add whose own answer is still the outcome."""
    attempts = int(attempts or 0)
    return attempts <= int(refused or 0) or (attempts == 1 and outcome in NOT_PLACED_OUTCOMES)


def _has_redemptions(conn) -> bool:
    """Whether this database has the Channel Points table with the service of each redemption
    (spindle.channel_points makes it)."""
    return any(row[1] == 'provider' for row in conn.execute('PRAGMA table_info(reward_redemptions)'))


def forget_redemption_words(conn, provider: str, *, copy: bool = False) -> int:
    """Before the requests of ``provider`` are deleted: what redemptions taken with it keep about its
    songs goes too (what the viewer typed, and why a request was refused, which can name the song), and
    for a settled one also who the viewer was. One whose points are not settled keeps the name, so the
    streamer can still settle it, and every row keeps its IDs, so a replay is never taken twice. Works on
    a backup as well (``copy``), where nobody settles points: there every name goes. Returns the rows
    changed; the caller commits."""
    if not _has_redemptions(conn):
        return 0
    # A finished request paid with a reward Spindle does not manage: nothing is left to say about it.
    conn.execute(
        "UPDATE reward_redemptions SET points='left_to_streamer', version=version+1 WHERE provider=? "
        "AND points='external' AND intake='admitted' AND request_id IN "
        f"(SELECT id FROM song_requests WHERE provider=? AND status NOT IN {_ACTIVE})", (provider, provider))
    settled = '1' if copy else "points IN ('fulfilled','refunded','left_to_streamer')"
    return conn.execute(
        "UPDATE reward_redemptions SET user_input='', "
        "reason=CASE WHEN intake='refused' THEN 'Spindle did not take the request.' ELSE reason END, "
        f"user_name=CASE WHEN {settled} THEN '' ELSE user_name END, "
        f"user_id=CASE WHEN {settled} THEN '' ELSE user_id END, version=version+1 "
        "WHERE provider=?", (provider,)).rowcount or 0


class QueueStore:
    def __init__(self, path: Path | str, *, disk_usage=shutil.disk_usage, timeout: float = 5.0,
                 providers=RELEASED_PROVIDERS):
        """``providers``: the providers whose requests this store may take: Apple Music and Spotify,
        unless a test or the developer preview (never a packaged build) asks for others. The layout
        is 0.8.0's (schema 2): 0.8.0 holds requests of a provider it does not have instead of
        sending them. 0.7.0 knows no providers and would treat a waiting Spotify request as an
        Apple Music one, so the release notes say to go back to 0.8.0, not 0.7.0."""
        self.path = str(path)
        self.lock = RLock()
        self._closed = False
        self._admission_hooks = threading.local()     # see admission_hook()
        self.backup: Path | None = None     # the copy made before an upgrade, if one was needed
        # A restore that was interrupted is finished or undone from its record before anything opens
        # the file, so an interrupted restore never leaves Spindle starting on an empty database.
        from .restore import recover_interrupted
        self.recovered = recover_interrupted(path)
        self._disk_usage = disk_usage
        self._timeout = timeout
        providers = frozenset(providers)
        if not providers <= RELEASED_PROVIDERS:
            import sys
            if getattr(sys, 'frozen', False):
                raise StoreMigrationError('This build only keeps Apple Music and Spotify requests.')
        self.providers = providers
        try:
            self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=timeout)
        except sqlite3.Error as exc:
            raise StoreMigrationError(f'Spindle could not open its request database ({exc}).') from None
        self.conn.row_factory = sqlite3.Row
        try:
            with self.lock:
                # The version is read before anything is written, so a database from a newer
                # Spindle is refused without even its journal mode being touched.
                self._refuse_future()
                self._migrate()
                self._add_later_columns()
                # Spindle 0.7.0 used the same two settings, so they change nothing for its databases.
                self.conn.execute('PRAGMA journal_mode=WAL')
                # FULL sync: the add_in_flight commit must survive a crash or
                # power loss that happens during the Apple Music Add call.
                self.conn.execute('PRAGMA synchronous=FULL')
                self.conn.execute(_DOWNGRADE_GUARD)
                self._count_unclear_adds()
                self.conn.commit()
                self._prune_metadata()
        except sqlite3.OperationalError as exc:
            self.conn.close()
            raise self._locked_or_failed(exc) from None
        except BaseException:
            self.conn.close()
            raise

    # Schema --------------------------------------------------------------------------------
    def schema_version(self) -> int:
        with self.lock:
            return int(self.conn.execute('PRAGMA user_version').fetchone()[0])

    def _refuse_future(self) -> None:
        version = self.schema_version()
        if version > SCHEMA_VERSION:
            raise StoreMigrationError(
                f'This request database was made by a newer Spindle (schema {version}). Use that version, or '
                'restore the backup it made before upgrading. Nothing was changed.')

    def _layout(self):
        existing = {row[1] for row in self.conn.execute('PRAGMA table_info(song_requests)')}
        wanted = {name for name, _ in _ADDED_COLUMNS + _V1_COLUMNS}
        return existing, self.schema_version() == SCHEMA_VERSION and wanted <= existing

    def _migrate(self) -> None:
        """Upgrade to the current schema, safely against other processes using the same file.

        1. A quick look without any lock: most opens find the schema current and stop here.
        2. ``BEGIN IMMEDIATE`` reserves the database for writing. Other writers (another Spindle,
           a second migrator) now wait; readers still read the last committed data.
        3. Under that reservation the version and layout are read again: another process may
           have upgraded it meanwhile, or written more requests.
        4. The backup is made through a *separate* read connection with SQLite's backup API. It
           sees exactly the committed data the upgrade starts from, and because it never takes
           part in this connection's write transaction it cannot deadlock against it.
        5. The backup is verified, then every upgrade statement runs in the same transaction.
           Any failure rolls all of it back; the database is never reset or replaced.
        """
        try:
            existing, current = self._layout()
            if current:
                return
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                self._refuse_future()
                existing, current = self._layout()
                if not current:
                    rows = self.conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] if existing else 0
                    if rows:
                        self.backup = self._make_backup(self.schema_version(), rows)
                    for statement in _upgrade_statements(existing):
                        self.conn.execute(statement)
                    after = self.conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0]
                    if after != rows:
                        raise sqlite3.DatabaseError(f'{after} of {rows} requests after the upgrade')
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        except StoreMigrationError:
            raise
        except sqlite3.OperationalError as exc:
            raise self._locked_or_failed(exc) from None
        except sqlite3.Error as exc:
            raise self._failed(exc) from None

    def _add_later_columns(self) -> None:
        existing = {row[1] for row in self.conn.execute('PRAGMA table_info(song_requests)')}
        for name, declaration in _LATER_COLUMNS:
            if name not in existing:
                try:
                    self.conn.execute(f'ALTER TABLE song_requests ADD COLUMN {name} {declaration}')
                except sqlite3.OperationalError as exc:
                    if 'duplicate column' not in str(exc):      # another window added it a moment ago
                        raise

    def _count_unclear_adds(self) -> None:
        """0.8.0 and 0.9.0 sent a request again without counting the add before it."""
        which = "WHERE status='pending' AND attempts=0 AND last_reason=?"
        if self.conn.execute(f'SELECT 1 FROM song_requests {which} LIMIT 1', (SENT_AGAIN,)).fetchone():
            self.conn.execute(f'UPDATE song_requests SET {_UNCLEAR_COUNTED} {which}', (SENT_AGAIN,))

    def _locked_or_failed(self, exc) -> StoreMigrationError:
        if 'locked' in str(exc) or 'busy' in str(exc):
            return StoreMigrationError('Another program is using the request database, so Spindle could not open '
                                       'or upgrade it. Close other copies of Spindle and try again. Nothing was '
                                       'changed.')
        return self._failed(exc)

    def _failed(self, exc) -> StoreMigrationError:
        where = f' A backup made before the upgrade is at {self.backup}.' if self.backup else ''
        return StoreMigrationError(f'Spindle could not upgrade its request database ({exc}). The upgrade was rolled '
                                   f'back and nothing was changed.{where}')

    def _make_backup(self, version: int, rows: int) -> Path:
        """A consistent copy of the live database, committed WAL content included, made with
        SQLite's backup API (never a file copy of a database that may have a WAL beside it)."""
        db = Path(self.path).resolve()
        size = sum(f.stat().st_size for f in (db, db.with_name(db.name + '-wal')) if f.exists())
        free = self._disk_usage(db.parent).free
        if free < 2 * size + 10 * 1024 * 1024:
            raise StoreMigrationError('There is not enough free disk space to back up the request database before '
                                      'upgrading it. Free some space and start Spindle again. Nothing was changed.')
        target = backup_path(db, version, utcnow().strftime('%Y%m%dT%H%M%SZ'))
        try:
            # A separate, read-only connection: this one holds the write reservation, and a backup
            # read through it would sit inside its transaction. The reader sees the last committed
            # data, which nobody else can change while the reservation is held.
            source = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=self._timeout)
            try:
                dest = sqlite3.connect(str(target))
                try:
                    source.backup(dest)
                    # The copy inherits WAL mode; make it one self-contained file.
                    dest.execute('PRAGMA journal_mode=DELETE')
                finally:
                    dest.close()
            finally:
                source.close()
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
            # The copy of Playing Next taken before an add lists other songs the streamer had
            # queued. It only matters while the request is being checked, so it goes at once.
            self.conn.execute(
                "UPDATE song_requests SET before_snapshot='' "
                "WHERE status NOT IN ('pending','verifying') AND before_snapshot<>''")
            self.conn.commit()
        self.prune_spotify()

    def prune_spotify(self, now=None) -> int:
        """Delete finished Spotify requests older than SPOTIFY_RETENTION_DAYS. Live ones stay."""
        cutoff = ((now or utcnow()) - timedelta(days=SPOTIFY_RETENTION_DAYS)).isoformat()
        with self.lock:
            # What became of a paid request decides its points: it is kept until they are decided
            # (ChannelPoints.prune does that first), or Spindle could only ask the streamer.
            undecided = (" AND id NOT IN (SELECT request_id FROM reward_redemptions WHERE points='awaiting' "
                         "AND request_id IS NOT NULL)" if _has_redemptions(self.conn) else '')
            cur = self.conn.execute(
                f"DELETE FROM song_requests WHERE provider='spotify' AND status NOT IN {_ACTIVE} "
                "AND COALESCE(NULLIF(updated_at,''), created_at) < ?" + undecided, (cutoff,))
            self.conn.commit()
            return cur.rowcount or 0

    def purge_provider(self, provider: str) -> dict:
        """Delete every request of one provider, live or finished, here and in the upgrade backups
        beside this database, then compact the file so the deleted rows do not linger in it.
        Returns {'deleted': n, 'backups': files changed, 'backup_failures': files that could not be
        changed}. The window does the two halves separately (delete_provider in one step with
        intake and delivery, compact off the interface thread); this does both, in order."""
        deleted = self.delete_provider(provider)
        outcome = self.compact(provider)
        return {'deleted': deleted, 'backups': outcome['backups'], 'backup_failures': outcome['backup_failures']}

    def delete_provider(self, provider: str, before=None) -> int:
        """Delete every request of one provider, live or finished (a quick indexed delete), and what
        Channel Points redemptions keep of its songs. ``before(conn)`` runs first in the same
        transaction. Raises sqlite3.Error with nothing changed if it cannot."""
        with self.lock:
            if self.conn.in_transaction:
                self.conn.rollback()
            try:
                if before is not None:
                    before(self.conn)
                forget_redemption_words(self.conn, provider)
                cur = self.conn.execute('DELETE FROM song_requests WHERE provider=?', (provider,))
                deleted = cur.rowcount or 0
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
            return deleted

    def compact(self, provider: str | None = None, *, checkpoint_attempts: int = 5,
                checkpoint_pause: float = 0.1) -> dict:
        """Rewrite the database file without deleted rows (VACUUM), empty the write-ahead log
        (wal_checkpoint TRUNCATE, result checked), and, with ``provider``, delete that provider's
        requests from the upgrade backups beside it. Slow on a large file: never on the interface
        thread. Every part reports how it went; nothing is claimed that did not happen:
        {'compacted', 'wal_cleared', 'error', 'backups', 'backup_failures'}."""
        outcome = {'compacted': False, 'wal_cleared': False, 'error': '', 'backups': 0, 'backup_failures': 0}
        with self.lock:
            try:
                self.conn.execute('VACUUM')
                outcome['compacted'] = True
            except sqlite3.Error as exc:
                outcome['error'] = f'compacting: {type(exc).__name__}'
            for attempt in range(max(1, checkpoint_attempts)):
                try:
                    busy, _frames, _done = self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                except sqlite3.Error as exc:
                    outcome['error'] = outcome['error'] or f'checkpoint: {type(exc).__name__}'
                    break
                if not busy:
                    outcome['wal_cleared'] = True
                    break
                if attempt + 1 < checkpoint_attempts:
                    time.sleep(checkpoint_pause)         # a reader is in the middle of a read
            else:
                outcome['error'] = outcome['error'] or 'checkpoint: busy (another reader had the file open)'
        if provider is None:
            return outcome
        db = Path(self.path)
        copies = set(db.parent.glob(f'{db.name}.pre-v*.bak')) | set(db.parent.glob(f'{db.name}.before-restore-*.bak'))
        for backup in sorted(copies):
            try:
                with closing(sqlite3.connect(str(backup), timeout=self._timeout)) as other:
                    columns = {row[1] for row in other.execute('PRAGMA table_info(song_requests)')}
                    if 'provider' not in columns:
                        continue
                    words = forget_redemption_words(other, provider, copy=True)
                    if other.execute('DELETE FROM song_requests WHERE provider=?', (provider,)).rowcount or words:
                        other.commit()
                        other.execute('VACUUM')
                        outcome['backups'] += 1
            except sqlite3.Error:
                outcome['backup_failures'] += 1
        return outcome

    @staticmethod
    def _requests(rows) -> list[Request]:
        """Rows of one SELECT * as requests. Every delivery step and queue redraw converts the whole
        line, so the columns a request has are looked up once per result, not once per row."""
        rows = list(rows)
        if not rows:
            return []
        names = [k for k in rows[0].keys() if k in Request.__dataclass_fields__ and k != 'clean_requested']
        clean = 'clean_requested' in rows[0].keys()
        return [Request(clean_requested=clean and bool(row['clean_requested']), **{k: row[k] for k in names})
                for row in rows]

    @staticmethod
    def _request(row) -> Request:
        return QueueStore._requests((row,))[0]

    def _select(self, where: str, params=(), provider: str | None = None) -> list[Request]:
        if provider is not None:
            where += ' AND provider=?'
            params = (*params, provider)
        with self.lock:
            rows = self.conn.execute(f'SELECT * FROM song_requests WHERE {where} ORDER BY id ASC', params).fetchall()
        return self._requests(rows)         # the rows are read: chat and delivery need not wait for this part

    def pending(self, provider: str | None = None) -> list[Request]:
        return self._select("status='pending'", provider=provider)

    def deliverable(self, provider: str | None = None) -> list[Request]:
        """Pending requests the delivery worker may take, oldest first (not set aside)."""
        return self._select("status='pending' AND delivery_phase<>'set_aside'", provider=provider)

    # Waiting requests the streamer may clear: never sent (status pending), and not put back in line
    # after an uncertain add (that one may already be in the player's queue).
    _CLEARABLE = "status='pending' AND delivery_outcome<>'uncertain'"

    def clearable(self, provider: str | None = None) -> list[Request]:
        """Requests Clear Pending would remove, oldest first: none sent, none in flight, accepted,
        confirmed, quarantined or uncertain."""
        return self._select(self._CLEARABLE, provider=provider)

    def clear_pending(self, request_ids, reason: str = 'Cleared by the streamer before it was sent.') -> list[int]:
        """Remove these waiting requests in one transaction. A request the delivery worker claimed
        meanwhile (or that changed in any way that makes it unclearable) is left alone: the update is
        a compare-and-set on the same condition the worker's claim uses. Returns the ids removed."""
        ids = [int(i) for i in request_ids]
        if not ids:
            return []
        removed = []
        with self.lock:
            if self.conn.in_transaction:
                self.conn.rollback()
            try:
                self.conn.execute('BEGIN IMMEDIATE')
            except sqlite3.OperationalError:
                raise QueueError('Spindle is busy saving a request. Try again in a moment.') from None
            try:
                now = utcnow().isoformat()
                for request_id in ids:
                    cur = self.conn.execute(
                        f"UPDATE song_requests SET status='removed', attempt_token='', last_reason=?, updated_at=? "
                        f"WHERE id=? AND {self._CLEARABLE}", (str(reason)[:500], now, request_id))
                    if cur.rowcount:
                        removed.append(request_id)
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        return removed

    def viewer_ids_named(self, name: str) -> list[str]:
        """Twitch user IDs that requested under this display name (case-insensitive), newest first."""
        name = (name or '').strip().lstrip('@')
        if not name:
            return []
        with self.lock:
            rows = self.conn.execute(
                'SELECT viewer_id, MAX(id) AS last FROM song_requests WHERE viewer_name=? COLLATE NOCASE '
                "AND viewer_id<>'' GROUP BY viewer_id ORDER BY last DESC LIMIT 5", (name,)).fetchall()
        return [str(row[0]) for row in rows]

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

    def set_aside_other_sign_ins(self, provider: str, sign_in_id: str, reason: str) -> list[int]:
        """Set aside every waiting request of ``provider`` taken under another sign-in (or under none),
        in one statement. Nothing was ever sent for them. Returns their ids."""
        if not sign_in_id:
            return []
        with self.lock:
            rows = self.conn.execute(
                "SELECT id FROM song_requests WHERE provider=? AND status='pending' "
                "AND delivery_phase<>'set_aside' AND delivery_backend<>? ORDER BY id", (provider, sign_in_id)).fetchall()
            ids = [row['id'] for row in rows]
            if ids:
                self.conn.executemany(
                    "UPDATE song_requests SET delivery_phase='set_aside', delivery_outcome=?, attempt_token='', "
                    "last_reason=?, updated_at=? WHERE id=? AND status='pending' AND delivery_backend<>?",
                    [(ACCOUNT_CHANGED, str(reason)[:500], utcnow().isoformat(), i, sign_in_id) for i in ids])
            self.conn.commit()
            return ids

    def return_to_line(self, request_id: int, rebind: tuple | None = None) -> bool:
        """Retry a set-aside request; it goes back to its original place in line. ``rebind``
        (provider, sign-in id): the streamer chose to send a request of that provider through the
        sign-in in use now, so it is stamped with it."""
        provider, sign_in_id = rebind if rebind and rebind[1] else ('', '')
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='', updated_at=?, "
                "delivery_backend=CASE WHEN provider=? AND ?<>'' THEN ? ELSE delivery_backend END, "
                "delivery_outcome=CASE WHEN provider=? AND ?<>'' AND delivery_outcome=? THEN '' "
                "ELSE delivery_outcome END "
                "WHERE id=? AND status='pending' AND delivery_phase='set_aside'",
                (utcnow().isoformat(), provider, sign_in_id, sign_in_id, provider, sign_in_id, ACCOUNT_CHANGED,
                 request_id),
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

    def claim(self, request_id: int, backend: str = 'legacy', owner: str = '') -> str | None:
        """Claim a pending request for one delivery attempt.

        Returns a fresh attempt token, or None if the request was not pending.
        The token ties a later add_in_flight commit to this exact attempt, so a
        timed-out attempt that is still running cannot commit after the request
        has been released and claimed again. ``owner`` names the worker, so another
        worker leaves a fresh claim alone (see :meth:`release_stale_claim`).
        """
        token = uuid.uuid4().hex
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='verifying', delivery_phase='claimed', "
                "attempt_token=?, delivery_backend=?, before_snapshot='', updated_at=?, claim_owner=? "
                "WHERE id=? AND status='pending' AND delivery_phase<>'set_aside'",
                (token, backend, utcnow().isoformat(), owner, request_id),
            )
            self.conn.commit()
            return token if cur.rowcount > 0 else None

    def release_stale_claim(self, request_id: int, owner: str, lease_seconds: float = CLAIM_LEASE_SECONDS,
                            *, now=None) -> bool:
        """Put back a claim that never reached add_in_flight, when it is safe to.

        A claim of this worker (``owner``) that is not running any more is released at once. A
        claim of another worker is released only after ``lease_seconds``: that worker may be
        alive and about to commit add_in_flight. Even then its token no longer matches, so the
        late commit is refused and it sends nothing."""
        now = now or utcnow()
        cutoff = (now - timedelta(seconds=lease_seconds)).isoformat()
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='pending', delivery_phase='', attempt_token='', claim_owner='', "
                "updated_at=? WHERE id=? AND status='verifying' AND delivery_phase='claimed' "
                "AND (claim_owner=? OR updated_at<?)",
                (now.isoformat(), request_id, owner, cutoff),
            )
            self.conn.commit()
            return cur.rowcount > 0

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

    def settle_uncertain_claim(self, request_id: int, reason: str) -> bool:
        """An Apple Music foreground attempt claims the request but commits no add_in_flight
        before it clicks. When it ends without knowing whether Add to Queue went through, or
        Spindle stopped during it, the request is from then on treated like any add that may
        have reached the player: it is only checked, never sent again on its own, and the
        streamer can check it, mark it played or mark it resolved. It counts as sent, so points
        spent on it are never refunded as if nothing had left Spindle. A background (uia2) claim
        is not touched: it commits add_in_flight itself before Play Next."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_phase='add_in_flight', delivery_outcome='uncertain', "
                "attempt_token='', attempts=attempts+1, last_reason=?, updated_at=? "
                "WHERE id=? AND provider='apple_music' AND status='verifying' "
                "AND delivery_phase IN ('claimed','') AND delivery_backend IN ('legacy','')",
                (str(reason)[:500], utcnow().isoformat(), request_id),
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

    def record_check(self, request_id: int, observation: dict | None, *, automatic: bool = True,
                     token: str | None = None) -> int | None:
        """Store one read-only check of an uncertain add and return how many automatic checks it
        has had, kept in the database so a restart never starts the count again. A check the
        streamer asked for is stored but not counted. None if the request is not being checked.

        ``token``: the attempt the check looked at. If the request was retried and sent again
        while the read was under way, the check belongs to the earlier attempt and is not stored."""
        extra, params = ('', []) if token is None else (' AND attempt_token=?', [token])
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET observation=?, checks=checks+?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase IN ('add_in_flight','quarantined')" + extra,
                [_observation(observation), 1 if automatic else 0, utcnow().isoformat(), request_id, *params],
            )
            self.conn.commit()
            if cur.rowcount == 0:
                return None
            return int(self.conn.execute('SELECT checks FROM song_requests WHERE id=?',
                                         (request_id,)).fetchone()[0])

    # The streamer's own decisions ------------------------------------------------------------
    # Each one is a compare-and-set against the state the streamer saw. If the worker (or another
    # window) changed the request in the meantime, nothing happens and the caller is told.
    def _expect(self, expect) -> tuple[str, list]:
        if not expect:
            return '', []
        status, phase = expect
        return ' AND status=? AND delivery_phase=?', [status, phase]

    # Settled (or seen playing) while its add is still on its way, or never answered: the request may be in the
    # player, so it says "uncertain" from then on. It keeps its attempt token, which only the answer to that
    # add can still use (record_late_answer). Every write that could send it again needs a live request.
    _SETTLED = ("delivery_outcome=CASE {} WHEN delivery_phase IN ('add_in_flight','quarantined') "
                "AND delivery_outcome='' THEN 'uncertain' ELSE delivery_outcome END, "
                "attempt_token=CASE WHEN delivery_phase='add_in_flight' AND delivery_outcome='' "
                "THEN attempt_token ELSE '' END, ")

    def owner_mark_played(self, request_id: int, expect=None) -> bool:
        """The streamer says the song played. Recorded as their decision, not as Spindle's proof."""
        extra, params = self._expect(expect)
        with self.lock:
            # A request Spindle had already confirmed in Playing Next keeps that confirmation
            # (rows from 0.7.0 carry it only in their 'verified' phase).
            cur = self.conn.execute(
                f"UPDATE song_requests SET status='played', delivery_phase='owner_played', "
                + self._SETTLED.format("WHEN delivery_phase='verified' THEN 'confirmed'") +
                f"last_reason='Marked played by the streamer.', updated_at=? "
                f"WHERE id=? AND status IN {_ACTIVE} AND delivery_phase NOT IN ('claimed')" + extra,
                [utcnow().isoformat(), request_id, *params])
            self.conn.commit()
            return cur.rowcount > 0

    def owner_remove(self, request_id: int, expect=None) -> bool:
        """The streamer removes a request that is waiting in line or already in the player's queue
        (where it stays). Never one that is being sent or checked: if the worker claimed it after
        it was shown, nothing happens and the caller is told."""
        extra, params = self._expect(expect)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='removed', attempt_token='', updated_at=? "
                "WHERE id=? AND status IN ('pending','queued')" + extra,
                [utcnow().isoformat(), request_id, *params])
            self.conn.commit()
            return cur.rowcount > 0

    def owner_resolve(self, request_id: int, provider_name: str = 'the player', expect=None) -> bool:
        """Stop tracking an uncertain request. This neither cancels nor confirms anything in the
        player: a song that did go in stays there."""
        extra, params = self._expect(expect)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='removed', delivery_phase='owner_resolved', "
                + self._SETTLED.format('') + "last_reason=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase IN ('add_in_flight','quarantined')" + extra,
                [f'Marked resolved by the streamer. Spindle stopped tracking it; nothing was cancelled in '
                 f'{provider_name}.'[:500], utcnow().isoformat(), request_id, *params])
            self.conn.commit()
            return cur.rowcount > 0

    def record_late_answer(self, request_id: int, token: str, outcome: str) -> bool:
        """The answer to an add that was still on its way when the request left the live list: the streamer
        settled it, or its song was seen playing. Only what became of the add is kept, for the history: the
        request stays as it is, and one that left the live list is never sent again. ``token``: the attempt
        that was answered."""
        if outcome not in ('confirmed', 'accepted', 'not_sent', 'rejected', 'unavailable'):
            raise ValueError(outcome)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET delivery_outcome=?, attempt_token='' "
                "WHERE id=? AND status IN ('played','removed') AND attempt_token=? "
                "AND attempt_token<>''", (outcome, request_id, token))
            self.conn.commit()
            return cur.rowcount > 0

    def retire_observed(self, request_id: int, reason: str, phase: str = 'observed_retired') -> bool:
        """Take an accepted request of an append-only provider off the live list after Spindle saw
        evidence (a matching song playing) or after it was kept long enough. The history keeps
        why, so it never reads as proof that this copy played."""
        if phase not in ('observed_retired', 'expired_unobserved'):
            raise ValueError(phase)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='played', delivery_phase=?, last_reason=?, updated_at=? "
                "WHERE id=? AND status='queued' AND delivery_phase='accepted'",
                (phase, str(reason)[:500], utcnow().isoformat(), request_id))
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
        if outcome not in NOT_PLACED_OUTCOMES:
            raise ValueError(f'{outcome} does not prove that nothing was added')
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='pending', delivery_phase=?, delivery_outcome=?, attempt_token='', "
                "adds_refused=adds_refused+(delivery_phase='add_in_flight'), "
                "last_reason=?, updated_at=? "
                "WHERE id=? AND status='verifying' AND delivery_phase IN ('claimed','add_in_flight') "
                "AND attempt_token=? AND delivery_outcome<>'uncertain'",
                ('set_aside' if set_aside else '', outcome, str(reason)[:500], utcnow().isoformat(),
                 request_id, token),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def retry_uncertain(self, request_id: int, *, acknowledge_duplicate_risk: bool = False, expect=None) -> bool:
        """Put an unresolved uncertain request back in line, on the streamer's explicit decision.

        The earlier add may already be in the player's queue, so sending it again can play the
        song twice. Refused unless the caller passes ``acknowledge_duplicate_risk=True`` after
        warning the streamer, and only once Spindle has stopped checking it on its own
        (quarantined): while an add is in flight or still being checked, nothing is retried.
        The earlier add stays counted in ``attempts`` (0.7.0 to 0.9.0 did not always count it) and never
        in ``adds_refused``, so it is still known to be unclear whatever the next try is answered (see
        ``never_added``)."""
        if not acknowledge_duplicate_risk:
            raise QueueError('The earlier add may already be in the queue. Retrying can add the song twice, so it '
                             'needs an explicit decision.')
        extra, params = self._expect(expect)
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='pending', delivery_phase='', delivery_outcome='', attempt_token='', "
                f"checks=0, claim_owner='', {_UNCLEAR_COUNTED}, last_reason='{SENT_AGAIN}', "
                "updated_at=? WHERE id=? AND status='verifying' AND delivery_phase='quarantined'" + extra,
                [utcnow().isoformat(), request_id, *params],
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
                'delivery_backend, last_reason, provider, delivery_outcome, observation, attempts, '
                'checks, claim_owner, updated_at, adds_refused '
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

    def accepted(self) -> list[Request]:
        """Requests an append-only provider accepted, of every provider (active or held)."""
        return self._select("status='queued' AND delivery_phase='accepted'")

    def active(self, provider: str | None = None) -> list[Request]:
        return self._select(f'status IN {_ACTIVE}', provider=provider)

    def mark_queued(self, request_id: int) -> bool:
        """Verified in the player's queue by Spindle itself (Apple Music's Play Next check)."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE song_requests SET status='queued', delivery_phase='verified', delivery_outcome='confirmed', "
                "before_snapshot='', updated_at=? WHERE id=? AND status IN ('pending','verifying')",
                (utcnow().isoformat(), request_id),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def _admit(self, provider, viewer_id, max_queue, max_per_viewer, cooldown_seconds, is_broadcaster,
               track_id=None):
        """The one set of request limits, used by the check before a catalog search and again when
        the request is saved, so both always agree.

        * Queue size, per-viewer limit and duplicates count only requests of ``provider``: requests
          held for another provider never use up the active provider's room.
        * The viewer cooldown counts every provider, so switching provider never resets it.
        * All live requests together are capped (``RETAINED_ACTIVE_FACTOR`` x the queue limit).
        * The broadcaster is exempt from the numeric limits, never from the duplicate check.

        Returns how many live requests ``provider`` has (before this one).
        """
        # Counted in SQL on the status index: every chat request runs this, and the live list can
        # be long (held requests of another provider), so rows are never loaded just to count them.
        if track_id is not None and self.conn.execute(
                f'SELECT 1 FROM song_requests WHERE status IN {_ACTIVE} AND provider=? AND track_id=? LIMIT 1',
                (provider, track_id)).fetchone():
            # IDs are compared only within one provider, never across providers.
            raise QueueError('That song is already in the request queue.')
        live, mine, viewer = self.conn.execute(
            f'SELECT COUNT(*), COALESCE(SUM(provider=?), 0), COALESCE(SUM(provider=? AND viewer_id=?), 0) '
            f'FROM song_requests WHERE status IN {_ACTIVE}', (provider, provider, viewer_id)).fetchone()
        if is_broadcaster:
            return mine
        if mine >= max_queue:
            raise QueueError('The request queue is full right now.')
        if live >= max_queue * RETAINED_ACTIVE_FACTOR:
            raise QueueError('Spindle is holding too many requests right now. Try again later.')
        if viewer >= max_per_viewer:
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
        return mine

    def check_admission(self, viewer_id: str, max_queue=30, max_per_viewer=2, cooldown_seconds=90,
                        *, is_broadcaster: bool = False, provider: str = 'apple_music') -> None:
        """The limits add() would apply, checked before a catalog search. add() checks them again."""
        if is_broadcaster:
            return
        with self.lock:
            self._admit(provider, viewer_id, max_queue, max_per_viewer, cooldown_seconds, False)

    def held_counts(self, active_provider: str) -> dict:
        """Live requests per provider other than ``active_provider`` (they wait, never move)."""
        with self.lock:
            rows = self.conn.execute(
                f'SELECT provider, COUNT(*) FROM song_requests WHERE status IN {_ACTIVE} AND provider<>? '
                'GROUP BY provider', (active_provider,)).fetchall()
        return {row[0]: int(row[1]) for row in rows}

    @contextmanager
    def admission_hook(self, hook):
        """While this is open, the next request this thread admits through add() calls
        ``hook(conn, request_id)`` inside the same write transaction, before it commits. If the hook
        raises, the request is not saved (the whole transaction is rolled back). Used to record a
        Channel Points redemption together with its request, so neither is ever saved without the
        other (spindle.channel_points). Only this thread, only one admission."""
        hooks = self._admission_hooks
        hooks.hook = hook
        try:
            yield
        finally:
            hooks.hook = None

    def add(self, track: Track, viewer_id: str, viewer_name: str,
            max_queue=30, max_per_viewer=2, cooldown_seconds=90,
            *, is_broadcaster: bool = False, sign_in_id: str = '') -> tuple[int, int]:
        """Admit one request. ``sign_in_id``: for Spotify, the sign-in it is taken under; it is only
        ever sent through that sign-in."""
        try:
            provider = ProviderId(track.provider).name
        except (ValueError, TypeError):
            raise QueueError('That song does not say which music service it belongs to.') from None
        if provider not in self.providers:
            raise QueueError('Spindle only takes Apple Music requests.')
        if not track.track_id or not track.title or not track.artist:
            raise QueueError('Song metadata is incomplete. Please try an Apple Music song link.'
                             if provider == 'apple_music' else 'Song metadata is incomplete.')
        with self.lock:
            if self.conn.in_transaction:
                self.conn.rollback()        # only ever a failed statement's leftover: every write commits
            try:
                # The duplicate check, the limits and the insert are one write transaction, so two
                # connections (two windows, two processes) can never both pass the same check.
                self.conn.execute('BEGIN IMMEDIATE')
            except sqlite3.OperationalError:
                raise QueueError('Spindle is busy saving another request. Try again in a moment.') from None
            try:
                mine = self._admit(provider, viewer_id, max_queue, max_per_viewer, cooldown_seconds, is_broadcaster,
                                   track_id=track.track_id)
                cursor = self.conn.execute('''INSERT INTO song_requests
                    (title,artist,album,duration_ms,track_id,url,viewer_id,viewer_name,status,created_at,
                     explicitness,clean_requested,provider,delivery_backend)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (track.title,track.artist,track.album,track.duration_ms,track.track_id,track.url,
                     viewer_id,viewer_name,'pending',utcnow().isoformat(),
                     track.explicitness, int(bool(track.clean_requested)), provider,
                     sign_in_id if provider != 'apple_music' else ''))
                hooks = getattr(self, '_admission_hooks', None)
                hook = getattr(hooks, 'hook', None)
                if hook is not None:
                    hooks.hook = None                   # one admission per hook
                    hook(self.conn, int(cursor.lastrowid))
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
            return int(cursor.lastrowid), mine + 1

    def change(self, request_id: int, status: str) -> bool:
        if status not in ('played', 'removed'):
            raise ValueError('invalid request status')
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE song_requests SET status=?, " + self._SETTLED.format('') + "updated_at=? WHERE id=? "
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

    def remove_own(self, viewer_id: str, provider: str | None = None) -> bool:
        """Remove this viewer's latest waiting request (of ``provider`` only, when given)."""
        where, params = "status='pending' AND viewer_id=?", [viewer_id]
        if provider is not None:
            where += ' AND provider=?'
            params.append(provider)
        with self.lock:
            row = self.conn.execute(f'SELECT id FROM song_requests WHERE {where} ORDER BY id DESC LIMIT 1',
                                    params).fetchone()
            return self.change(row['id'], 'removed') if row else False

    def close(self) -> bool:
        """Write the log back into the database file (wal_checkpoint TRUNCATE, result checked) and
        close. Returns True when the log was emptied; False is logged, never hidden: the next start
        replays the log, so nothing is lost either way. Closing again does nothing."""
        with self.lock:
            if self._closed:
                return self.last_close_checkpoint
            emptied = False
            try:
                # The interface thread closes the database: another program reading it must not hold the
                # closing window for the whole lock timeout. The log is replayed at the next start instead.
                self.conn.execute(f'PRAGMA busy_timeout={CLOSE_WAIT_MS}')
                busy, _frames, _done = self.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                emptied = not busy
            except sqlite3.Error:
                pass
            self.conn.close()
            self._closed = True
            self.last_close_checkpoint = emptied
            if not emptied:
                _log.warning('The request database log could not be written back at close; it is replayed at '
                             'the next start.')
            return emptied


def restore_backup(db: Path | str, backup: Path | str, **options) -> Path:
    """Put a backup Spindle made before an upgrade back in place of the request database, with
    Spindle closed. See :mod:`spindle.restore` for how it stays safe. Returns where the database it
    replaced is kept. Raises StoreMigrationError (nothing changed, or every change undone)."""
    from .restore import restore_backup as restore
    options.pop('timeout', None)        # older callers passed a lock timeout; the restore no longer waits
    return restore(db, backup, **options).kept


def _observation(observation: dict | None) -> str:
    if not observation:
        return ''
    text = json.dumps(observation, ensure_ascii=False, sort_keys=True, default=str)
    return text if len(text) <= MAX_OBSERVATION_CHARS else json.dumps({'truncated': True})
