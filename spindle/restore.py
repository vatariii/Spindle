"""Put a request-database backup back in place, offline, without ever losing the current one.

A backup is the copy Spindle makes before it upgrades the request database
(``requests.db.pre-v<N>-<time>.bak``). Restoring one is a rare maintenance step, for example to go
back to Spindle 0.7.0. It is deliberately not a button in the app: it runs only with every copy of
Spindle closed, from ``Spindle.exe --restore-backup <file>`` or ``python -m spindle.restore <file>``.

How it stays safe:

1. **Check the backup** without changing anything: it must be a Spindle request database that
   SQLite reads as intact, with a schema this version knows (0.7.0's, either 0.8 development
   shape, or version 2), every row's key fields present and every status one Spindle uses. It may
   not be the live database, one of its side files or one of this tool's own files.
2. **Make sure Spindle is closed.** It takes ``spindle.lock``, the lock every Spindle since 0.7.0
   holds while it runs, so no Spindle can start during the restore. If the lock is taken, it stops.
3. **Stage the restored copy first**, beside the database, and check it matches the backup row for
   row. Nothing live has changed yet. Disk space for this copy and for the current database's
   copy is checked before anything is written.
4. **Move the live database aside** (with its ``-wal``, ``-shm`` and ``-journal`` side files) under
   a temporary name. Windows refuses to rename a file that any program has open, so this step
   itself proves no program (an older Spindle, a database viewer, anything) is using it. If the
   rename is refused, everything is put back and nothing has changed.
5. **Keep the current database**: from the moved-aside files (committed WAL content included), a
   consistent copy is made with SQLite's backup API as ``requests.db.before-restore-<time>.bak``
   and checked.
6. **Put the staged copy in place** with a rename that fails if anything created a new
   ``requests.db`` meanwhile, then check it again against the backup.
7. Only then are the temporary files removed.

Every step that changes a file is recorded first in ``requests.db.restore-in-progress``, which the
restore keeps open. If the restore is interrupted (a crash, a power cut), the next Spindle 0.8 to
open the database finishes or undoes it from that record before opening anything, and never starts
with an empty database instead. Spindle 0.7.0 does not know that record: if it is started after an
interrupted restore it may create an empty database; the next Spindle 0.8 start then moves that
aside and puts the original back.

What it cannot do: stop a program that ignores both ``spindle.lock`` and Windows file sharing, or
make a damaged backup whole. Backups hold viewer names and requested songs; keep them private.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from .queue_store import SCHEMA_VERSION, StoreMigrationError, utcnow

SIDE_FILES = ('-wal', '-shm', '-journal')
MARKER_SUFFIX = '.restore-in-progress'
MARGIN_BYTES = 10 * 1024 * 1024
# The columns every Spindle request database has had since 0.7.0, and the statuses it stores.
BASE_COLUMNS = frozenset({'id', 'title', 'artist', 'album', 'duration_ms', 'track_id', 'url', 'viewer_id',
                          'viewer_name', 'status', 'created_at'})
V070_COLUMNS = frozenset({'explicitness', 'clean_requested', 'delivery_phase', 'attempt_token', 'before_snapshot',
                          'delivery_backend', 'last_reason', 'updated_at'})
V2_COLUMNS = frozenset({'provider', 'delivery_outcome', 'observation', 'attempts', 'attempt_started_at', 'checks',
                        'claim_owner'})
STATUSES = frozenset({'pending', 'verifying', 'queued', 'played', 'removed'})


@dataclass(frozen=True)
class Facts:
    """What identifies a request database's content: its schema version, how many requests it
    holds, and a digest of every request's key fields (id, status, song, viewer, time)."""
    version: int
    rows: int
    digest: str


@dataclass(frozen=True)
class RestoreResult:
    kept: Path              # the current database as it was before the restore (verified copy)
    restored: Facts         # what is in place now (the backup's content)
    original_unverified: tuple = ()     # set when the current database could not be copied: its files, kept as they were


class RestoreRefused(StoreMigrationError):
    """The restore did not start, or was undone: the request database is as it was."""


# Reading a database without changing it ----------------------------------------------------------

def facts(path: Path) -> Facts:
    """Check ``path`` is an intact Spindle request database this version can use, and describe it.
    Raises RestoreRefused (never changes the file)."""
    try:
        conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    except sqlite3.Error as exc:
        raise RestoreRefused(f'{Path(path).name} cannot be opened ({exc}).') from None
    try:
        try:
            ok = conn.execute('PRAGMA integrity_check').fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise RestoreRefused(f'{Path(path).name} is not a readable database ({exc}).') from None
        if ok != 'ok':
            raise RestoreRefused(f'{Path(path).name} is damaged ({ok}).')
        version = int(conn.execute('PRAGMA user_version').fetchone()[0])
        columns = {row[1] for row in conn.execute('PRAGMA table_info(song_requests)')}
        if not columns:
            raise RestoreRefused(f'{Path(path).name} is not a Spindle request database (no requests table).')
        if version > SCHEMA_VERSION:
            raise RestoreRefused(f'{Path(path).name} was made by a newer Spindle (schema {version}).')
        missing = BASE_COLUMNS - columns
        if version == SCHEMA_VERSION:
            missing |= (V070_COLUMNS | V2_COLUMNS) - columns
        if missing or version < 0:
            raise RestoreRefused(f'{Path(path).name} does not have the layout its version says '
                                 f'(missing {", ".join(sorted(missing)) or "nothing"}).')
        bad = conn.execute(
            'SELECT COUNT(*) FROM song_requests WHERE id IS NULL OR track_id IS NULL OR viewer_id IS NULL '
            'OR created_at IS NULL OR status IS NULL OR status NOT IN (%s)' % ','.join('?' * len(STATUSES)),
            tuple(sorted(STATUSES))).fetchone()[0]
        if bad:
            raise RestoreRefused(f'{Path(path).name} has {bad} request{"s" if bad != 1 else ""} with missing or '
                                 'unknown key values.')
        digest = hashlib.sha256()
        rows = 0
        for row in conn.execute('SELECT id, status, track_id, viewer_id, created_at FROM song_requests ORDER BY id'):
            digest.update(json.dumps(list(row), ensure_ascii=False).encode('utf-8'))
            rows += 1
        return Facts(version, rows, digest.hexdigest())
    except sqlite3.Error as exc:
        raise RestoreRefused(f'{Path(path).name} cannot be read ({exc}).') from None
    finally:
        conn.close()


def _copy(source: Path, target: Path) -> None:
    """A consistent, self-contained copy through SQLite's backup API. The source is read through
    its own connection (committed WAL content included) and nothing writes the target meanwhile."""
    src = sqlite3.connect(str(source))
    try:
        dest = sqlite3.connect(str(target))
        try:
            src.backup(dest)
            dest.execute('PRAGMA journal_mode=DELETE')
        finally:
            dest.close()
    finally:
        src.close()


# Names ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Plan:
    db: Path
    stamp: str

    def named(self, middle: str) -> Path:
        return self.db.with_name(f'{self.db.name}.{middle}-{self.stamp}')

    @property
    def staging(self) -> Path:
        return self.named('restore-staging')

    @property
    def hold(self) -> Path:
        return self.named('restore-hold')

    @property
    def kept(self) -> Path:
        return self.db.with_name(f'{self.db.name}.before-restore-{self.stamp}.bak')

    @property
    def failed(self) -> Path:
        return self.named('failed-restore')

    @property
    def original(self) -> Path:
        return self.named('before-restore-original')


def marker_path(db: Path) -> Path:
    return db.with_name(db.name + MARKER_SUFFIX)


def _files(base: Path) -> list[tuple[str, Path]]:
    return [('', base)] + [(s, base.with_name(base.name + s)) for s in SIDE_FILES]


def _move_set(source: Path, target: Path) -> None:
    """Rename a database and whichever side files it has, database first. All or nothing: if any
    rename is refused, the ones already done are undone and the error is raised."""
    done = []
    try:
        for suffix, path in _files(source):
            if suffix and not path.exists():
                continue
            destination = target.with_name(target.name + suffix)
            os.rename(path, destination)
            done.append((path, destination))
    except OSError:
        for path, destination in reversed(done):
            try:
                os.rename(destination, path)
            except OSError:
                pass
        raise


def _remove_set(base: Path) -> None:
    for _suffix, path in _files(base):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _stamp(db: Path) -> str:
    stamp = utcnow().strftime('%Y%m%dT%H%M%SZ')
    plan, n = _Plan(db, stamp), 1
    while any(p.exists() for p in (plan.staging, plan.hold, plan.kept, plan.failed, plan.original)):
        n += 1
        plan = _Plan(db, f'{stamp}-{n}')
    return plan.stamp


# Spindle must be closed ----------------------------------------------------------------------------

@contextmanager
def spindle_closed(folder: Path):
    """Hold ``spindle.lock``, the lock every Spindle since 0.7.0 holds while it runs (QLockFile,
    stale-lock detection by process). Raises RestoreRefused if a Spindle holds it."""
    try:
        from PySide6.QtCore import QLockFile
    except ImportError:         # never in a real install; fail closed rather than guess
        raise RestoreRefused('Spindle could not check that it is closed, so it did not restore anything.') from None
    lock = QLockFile(str(Path(folder) / 'spindle.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise RestoreRefused('Spindle is running. Quit it from the tray icon (and any other copy), then try again. '
                             'Nothing was changed.')
    try:
        yield
    finally:
        lock.unlock()


# The restore -----------------------------------------------------------------------------------------

def restore_backup(db, backup, *, instance_lock=spindle_closed, disk_usage=shutil.disk_usage,
                   _step=lambda name: None) -> RestoreResult:
    """Restore ``backup`` as the request database ``db``. See the module text for every step.

    Raises RestoreRefused when nothing was changed (or every change was undone), and
    StoreMigrationError, naming where each file is, in the rare case it could not be undone.
    ``_step`` is a test hook called before each step that changes a file."""
    db, backup = Path(db).resolve(), Path(backup).resolve()
    if not backup.is_file():
        raise RestoreRefused(f'There is no backup at {backup}. Nothing was changed.')
    own = {p.resolve() for _s, p in _files(db)} | {marker_path(db).resolve()}
    if backup in own or backup.name.startswith(db.name + '.restore-') or \
            backup.name.startswith(db.name + '.failed-restore-'):
        raise RestoreRefused('That file is the request database itself, one of its side files or a file this tool '
                             'is using, not a backup. Nothing was changed.')
    with instance_lock(db.parent):
        recover_interrupted(db)             # an earlier restore that stopped half-way comes first
        wanted = _checked(backup)
        current = db.exists()
        need = backup.stat().st_size + sum(p.stat().st_size for _s, p in _files(db) if p.exists()) + MARGIN_BYTES
        if disk_usage(db.parent).free < need:
            raise RestoreRefused(f'There is not enough free disk space to restore safely (about {need // 2**20 + 1} MB '
                                 'needed). Free some space and try again. Nothing was changed.')
        plan = _Plan(db, _stamp(db))
        _step('stage')
        try:
            _copy(backup, plan.staging)
            staged = facts(plan.staging)
        except (sqlite3.Error, OSError, RestoreRefused) as exc:
            _remove_set(plan.staging)
            raise RestoreRefused(f'The backup could not be copied for restoring ({exc}). Nothing was changed.') from None
        if staged != wanted:
            _remove_set(plan.staging)
            raise RestoreRefused('The copy of the backup did not match it. Nothing was changed.')
        marker = marker_path(db)
        record = {'stamp': plan.stamp, 'backup': str(backup), 'facts': asdict(wanted), 'had_database': current}
        # The record is kept open for the whole restore: Windows will not let a later Spindle rename it
        # (and so act on it) while this process is still working.
        handle = open(marker, 'x', encoding='utf-8')
        try:
            handle.write(json.dumps(record))
            handle.flush()
            os.fsync(handle.fileno())
            result = _replace(plan, wanted, current, _step)
        except RestoreRefused:
            handle.close()
            marker.unlink()         # finished or fully undone: nothing depends on the record
            raise
        except BaseException:
            handle.close()          # kept: the next Spindle 0.8 start finishes or undoes it from the record
            raise
        handle.close()
        marker.unlink()
        return result


def _checked(backup: Path) -> Facts:
    try:
        return facts(backup)
    except RestoreRefused as exc:
        raise RestoreRefused(f'That backup cannot be restored: {exc} Nothing was changed.') from None


def _verified_copy(source: Path, target: Path) -> bool:
    """A checked copy of ``source`` at ``target`` (an existing good one is kept). False, leaving no
    partial copy, when the source cannot be read."""
    if target.exists():
        try:
            facts(target)
            return True
        except RestoreRefused:
            _remove_set(target)
    try:
        _copy(source, target)
        facts(target)
        return True
    except (sqlite3.Error, OSError, RestoreRefused):
        _remove_set(target)
        return False


def _replace(plan: _Plan, wanted: Facts, current: bool, step) -> RestoreResult:
    db = plan.db
    if current:
        step('move')
        try:
            _move_set(db, plan.hold)
        except OSError:
            _remove_set(plan.staging)
            raise RestoreRefused('Another program has the request database open (an older Spindle, a database '
                                 'viewer or a backup tool). Close it and try again. Nothing was changed.') from None
    unverified = ()
    try:
        if current:
            step('keep')
            if not _verified_copy(plan.hold, plan.kept):
                # The current database is unreadable (often the reason for restoring). Its files are kept
                # exactly as they were, under their own name, instead of a verified copy.
                step('keep_original')
                _move_set(plan.hold, plan.original)
                unverified = tuple(p for _s, p in _files(plan.original) if p.exists())
        step('place')
        os.rename(plan.staging, db)         # refuses if anything created a new requests.db meanwhile
        step('verify')
        placed = facts(db)
        if placed != wanted:
            raise RestoreRefused('The restored database did not match the backup.')
    except BaseException as exc:
        _undo(plan, current, unverified)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        if isinstance(exc, FileExistsError):
            reason = 'a new request database appeared while restoring (was Spindle started?)'
        else:
            reason = str(exc).rstrip('.') or type(exc).__name__
        raise RestoreRefused(f'The restore was undone: {reason}. The request database is as it was.') from None
    step('cleanup')
    _remove_set(plan.hold)
    return RestoreResult(plan.kept if current and not unverified else (unverified[0] if unverified else plan.kept),
                         placed, unverified)


def _undo(plan: _Plan, current: bool, unverified: tuple) -> None:
    """Put the original back after a failed step. Raises StoreMigrationError, naming every file,
    only if that is impossible (the original is never deleted)."""
    db = plan.db
    original = plan.original if unverified else plan.hold
    if not current:
        if db.exists() and not plan.staging.exists():
            try:
                _move_set(db, plan.failed)
            except OSError:
                pass
        _remove_set(plan.staging)
        return
    if not original.exists():
        return              # failed before anything moved
    if db.exists():
        try:
            _move_set(db, plan.failed)
        except OSError:
            raise StoreMigrationError(
                f'The restore failed and the original could not be put back because {db.name} is in use. The '
                f'original is at {original}; close every program using {db.name} and start this version of Spindle '
                'to put it back.') from None
    try:
        _move_set(original, db)
    except OSError:
        raise StoreMigrationError(f'The restore failed and the original could not be put back. It is at {original}; '
                                  'start this version of Spindle to put it back.') from None
    _remove_set(plan.staging)


# Finishing or undoing an interrupted restore ---------------------------------------------------------

def recover_interrupted(db) -> str:
    """Called before the request database is opened. If a restore was interrupted, finish it (when
    the restored copy is fully in place and verified) or undo it (otherwise), from its record.

    Returns '' when there was nothing to do, 'completed' or 'undone'. Raises StoreMigrationError if
    a restore is running right now, or if the record cannot be read (nothing is guessed)."""
    db = Path(db).resolve()
    marker = marker_path(db)
    if not marker.exists():
        return ''
    taken = marker.with_name(marker.name + '.recovering')
    try:
        os.rename(marker, taken)            # refused while the restoring process still has it open
    except PermissionError:
        raise StoreMigrationError('A backup is being restored right now. Wait for it to finish, then start Spindle '
                                  'again.') from None
    except FileNotFoundError:
        return ''
    try:
        record = json.loads(taken.read_text(encoding='utf-8'))
        plan = _Plan(db, str(record['stamp']))
        wanted = Facts(**record['facts'])
    except (OSError, ValueError, KeyError, TypeError):
        os.rename(taken, marker)
        raise StoreMigrationError(f'An earlier restore was interrupted and its record ({marker.name}) cannot be read. '
                                  'Nothing was changed. Check the requests.db.* files in the Spindle folder before '
                                  'starting Spindle.') from None
    original = plan.hold if plan.hold.exists() else plan.original if plan.original.exists() else None
    try:
        if original is None:
            # Nothing was moved aside, or the restore had finished but for removing its record.
            _remove_set(plan.staging)
            outcome = 'completed' if db.exists() and _matches(db, wanted) else ''
        elif db.exists() and _matches(db, wanted):
            if original == plan.hold:
                if _verified_copy(plan.hold, plan.kept):
                    _remove_set(plan.hold)
                else:
                    _move_set(plan.hold, plan.original)     # unreadable: kept exactly as it was
            outcome = 'completed'
        else:
            if db.exists():
                _move_set(db, plan.failed)      # whatever is there is kept, not overwritten
            _move_set(original, db)
            _remove_set(plan.staging)
            outcome = 'undone'
    except (OSError, sqlite3.Error, RestoreRefused) as exc:
        os.rename(taken, marker)
        raise StoreMigrationError(f'An earlier restore was interrupted and could not be finished or undone ({exc}). '
                                  'Nothing was changed. Close every program using the request database and start '
                                  'Spindle again.') from None
    taken.unlink()
    return outcome


def _matches(db: Path, wanted: Facts) -> bool:
    try:
        return facts(db) == wanted
    except RestoreRefused:
        return False


# Running it ------------------------------------------------------------------------------------------

RESTORE_FLAG = '--restore-backup'

def describe(result: RestoreResult) -> str:
    rows = result.restored.rows
    text = (f'The backup is back in place: {rows} request{"s" if rows != 1 else ""}, schema version '
            f'{result.restored.version}. ')
    if result.original_unverified:
        text += (f'The database it replaced could not be read, so its files were kept exactly as they were: '
                 f'{result.original_unverified[0]}.')
    else:
        text += f'The database it replaced is kept at {result.kept}.'
    if result.restored.version < SCHEMA_VERSION:
        text += ' This version of Spindle will upgrade it again (with a new backup) the next time it starts.'
    return text


def main(argv=None) -> int:
    """``python -m spindle.restore BACKUP [--db PATH]``: restore with every Spindle closed."""
    from .settings import data_dir
    ap = argparse.ArgumentParser(prog='python -m spindle.restore', description='Restore a request-database backup. '
                                 'Quit Spindle first.')
    ap.add_argument('backup')
    ap.add_argument('--db', default='')
    args = ap.parse_args(argv)
    db = Path(args.db) if args.db else data_dir() / 'requests.db'
    try:
        print(describe(restore_backup(db, args.backup)))
        return 0
    except StoreMigrationError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def run_with_dialogs(argv, db=None) -> int:
    """``Spindle.exe --restore-backup <file>`` (the packaged app has no console): the same restore,
    with a confirmation that defaults to No and a message saying where everything is. It does not
    start Spindle, and it takes ``spindle.lock`` itself, so it refuses while any Spindle runs."""
    from PySide6.QtWidgets import QApplication, QMessageBox
    from .settings import data_dir
    app = QApplication.instance() or QApplication(list(argv))
    try:
        from .gui import brand
        app.setWindowIcon(brand.app_icon())
    except Exception:           # the icon is a nicety; the restore does not depend on it
        pass
    argv = list(argv)
    index = argv.index(RESTORE_FLAG)
    backup = argv[index + 1] if index + 1 < len(argv) else ''
    if not backup:
        QMessageBox.warning(None, 'Restore a backup',
                            f'Name the backup to restore, for example:\nSpindle.exe {RESTORE_FLAG} "<backup file>"')
        return 1
    db = Path(db) if db else data_dir() / 'requests.db'
    ask = QMessageBox(QMessageBox.Icon.Warning, 'Restore a backup', 'Replace the request database with this backup?',
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    ask.setInformativeText(f'Backup: {backup}\nDatabase: {db}\n\nQuit every copy of Spindle first. The current '
                           'database is kept as a checked copy beside it, and nothing changes if any step fails.')
    ask.setDefaultButton(QMessageBox.StandardButton.No)
    ask.setEscapeButton(QMessageBox.StandardButton.No)
    if ask.exec() != QMessageBox.StandardButton.Yes:
        return 0
    try:
        result = restore_backup(db, backup)
    except StoreMigrationError as exc:
        QMessageBox.critical(None, 'Restore a backup', str(exc))
        return 1
    QMessageBox.information(None, 'Restore a backup', describe(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
