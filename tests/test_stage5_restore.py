"""Stage 5: restoring a request-database backup safely, offline (spindle/restore.py).

Every case uses disposable databases made by Spindle 0.7.0's own store (tests/legacy_v070) and this
version's store, in pytest's temporary folders. Nothing here opens the installed app's profile.
Crashes are real: a child process restoring is killed with os._exit at each step, then the store is
opened again, as the next start of Spindle would."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from legacy_v070.queue_store import QueueStore as OldStore
from spindle import restore as rs
from spindle.models import Track
from spindle.queue_store import QueueStore, SCHEMA_VERSION, StoreMigrationError
from test_store_migration import legacy_db, rows, version

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def upgraded(tmp_path, extra=1):
    """A 0.7.0 database upgraded by this version (so a pre-v0 backup exists), with ``extra``
    requests added after the upgrade. Returns (db, backup, rows before upgrade)."""
    db = tmp_path / 'requests.db'
    legacy_db(db)
    original = rows(db)
    store = QueueStore(db)
    backup = store.backup
    for n in range(extra):
        store.add(Track(f'After Upgrade {n}', 'X', track_id=f'9{n:03d}'), f'w{n}', f'w{n}', cooldown_seconds=0)
    store.close()
    return db, backup, original


def snapshot(db: Path):
    return version(db), rows(db)


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()
                  if '.restore-' in p.name or p.name.endswith(rs.MARKER_SUFFIX) or '.failed-restore-' in p.name)


def child(code: str, *args) -> subprocess.Popen:
    script = f'import sys; sys.path.insert(0, {str(ROOT)!r})\n' + textwrap.dedent(code)
    return subprocess.Popen([PY, '-c', script, *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)


# A successful restore ------------------------------------------------------------------------------

def test_restoring_the_pre_upgrade_backup_gives_spindle_070_its_database_back(tmp_path):
    db, backup, original = upgraded(tmp_path, extra=2)
    result = rs.restore_backup(db, backup)
    assert snapshot(db) == (0, original)
    assert result.restored.version == 0 and result.restored.rows == len(original)
    assert leftovers(tmp_path) == []                                  # no record, staging or moved files left
    kept = sqlite3.connect(result.kept)                               # the replaced database, verified and kept
    assert kept.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION
    assert kept.execute("SELECT COUNT(*) FROM song_requests WHERE title LIKE 'After Upgrade%'").fetchone()[0] == 2
    kept.close()
    old = OldStore(db)                                               # Spindle 0.7.0's own store reads it
    try:
        assert len(old.active()) == len([r for r in original if r['status'] in ('pending', 'verifying', 'queued')])
    finally:
        old.close()
    again = QueueStore(db)                                           # and this version upgrades it again
    try:
        assert again.schema_version() == SCHEMA_VERSION and again.backup is not None and again.recovered == ''
    finally:
        again.close()


def test_the_command_line_restores_and_says_where_the_old_database_is(tmp_path, capsys):
    db, backup, original = upgraded(tmp_path)
    assert rs.main([str(backup), '--db', str(db)]) == 0
    out = capsys.readouterr().out
    assert 'back in place' in out and 'before-restore' in out and 'upgrade it again' in out
    assert snapshot(db) == (0, original)


def test_committed_wal_content_of_the_current_database_is_kept(tmp_path):
    """Spindle crashed with requests only in the WAL: the copy kept before restoring has them."""
    db, backup, _ = upgraded(tmp_path, extra=0)
    p = child('''
        import os
        from spindle.queue_store import QueueStore
        from spindle.models import Track
        s = QueueStore(sys.argv[1])
        s.conn.execute('PRAGMA wal_autocheckpoint=0')
        s.add(Track('Only In WAL', 'W', track_id='7777'), 'wal', 'wal', cooldown_seconds=0)
        os._exit(0)                  # no close, no checkpoint
        ''', db)
    assert p.wait(30) == 0, p.stderr.read()
    wal = db.with_name(db.name + '-wal')
    assert wal.exists() and wal.stat().st_size > 0
    result = rs.restore_backup(db, backup)
    kept = sqlite3.connect(result.kept)
    assert kept.execute("SELECT COUNT(*) FROM song_requests WHERE title='Only In WAL'").fetchone()[0] == 1
    kept.close()
    assert not wal.exists() and version(db) == 0


def test_an_unreadable_current_database_is_kept_byte_for_byte(tmp_path):
    db, backup, original = upgraded(tmp_path)
    damaged = b'SQLite format 3\x00' + b'\xff' * 8000
    db.write_bytes(damaged)
    result = rs.restore_backup(db, backup)
    assert snapshot(db) == (0, original)
    assert result.original_unverified and Path(result.original_unverified[0]).read_bytes() == damaged
    assert 'could not be read' in rs.describe(result)


# Refusals: nothing changes ----------------------------------------------------------------------------

def test_a_running_spindle_blocks_the_restore(tmp_path):
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)
    p = child('''
        import time
        from PySide6.QtCore import QLockFile
        lock = QLockFile(sys.argv[1]); lock.setStaleLockTime(0)
        print('locked' if lock.tryLock(0) else 'failed', flush=True)
        time.sleep(20)
        ''', tmp_path / 'spindle.lock')
    try:
        assert p.stdout.readline().strip() == 'locked'
        with pytest.raises(rs.RestoreRefused, match='Spindle is running'):
            rs.restore_backup(db, backup)
    finally:
        p.kill()
        p.wait()
    assert snapshot(db) == before and leftovers(tmp_path) == []


def test_another_program_opening_the_database_after_the_checks_stops_it_before_any_change(tmp_path):
    """The race the Stage 4 restore had: a writer arriving after the pre-check. Here a separate
    process opens the database exactly between staging and the replacement."""
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)
    holder = []

    def step(name):
        if name == 'move':
            holder.append(child('''
                import sqlite3, time
                c = sqlite3.connect(sys.argv[1]); c.execute('SELECT COUNT(*) FROM song_requests').fetchone()
                print('open', flush=True); time.sleep(20)
                ''', db))
            assert holder[0].stdout.readline().strip() == 'open'
    try:
        with pytest.raises(rs.RestoreRefused, match='Another program has the request database open'):
            rs.restore_backup(db, backup, _step=step)
    finally:
        for p in holder:
            p.kill()
            p.wait()
    assert snapshot(db) == before and leftovers(tmp_path) == []


def test_an_open_connection_in_this_process_also_stops_it(tmp_path):
    db, backup, _ = upgraded(tmp_path)
    store = QueueStore(db)
    try:
        with pytest.raises(StoreMigrationError, match='Another program'):
            rs.restore_backup(db, backup)
    finally:
        store.close()
    assert version(db) == SCHEMA_VERSION and leftovers(tmp_path) == []


def _truncated(src: Path, dst: Path):
    data = src.read_bytes()
    dst.write_bytes(data[:len(data) // 2])


def _no_table(_src: Path, dst: Path):
    c = sqlite3.connect(dst)
    c.execute('CREATE TABLE other (x)')
    c.commit()
    c.close()


def _future(src: Path, dst: Path):
    dst.write_bytes(src.read_bytes())
    c = sqlite3.connect(dst)
    c.execute('PRAGMA user_version=3')
    c.commit()
    c.close()


def _v2_missing_columns(src: Path, dst: Path):
    dst.write_bytes(src.read_bytes())          # a 0.7.0 layout claiming to be version 2
    c = sqlite3.connect(dst)
    c.execute('PRAGMA user_version=2')
    c.commit()
    c.close()


def _unknown_status(src: Path, dst: Path):
    dst.write_bytes(src.read_bytes())
    c = sqlite3.connect(dst)
    c.execute("UPDATE song_requests SET status='exploded' WHERE id=1")
    c.commit()
    c.close()


def _not_a_database(_src: Path, dst: Path):
    dst.write_bytes(b'definitely not sqlite ' * 200)


@pytest.mark.parametrize('make, reason', [
    (_truncated, 'cannot be restored'), (_no_table, 'not a Spindle request database'),
    (_future, 'newer Spindle'), (_v2_missing_columns, 'layout its version says'),
    (_unknown_status, 'unknown key values'), (_not_a_database, 'cannot be restored')])
def test_a_bad_backup_is_refused_and_nothing_changes(tmp_path, make, reason):
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)
    bad = tmp_path / 'requests.db.pre-v0-bad.bak'
    make(backup, bad)
    with pytest.raises(rs.RestoreRefused, match=reason):
        rs.restore_backup(db, bad)
    assert snapshot(db) == before and leftovers(tmp_path) == []


def test_the_database_itself_or_its_side_files_are_not_backups(tmp_path):
    db, _backup, _ = upgraded(tmp_path)
    wal = db.with_name(db.name + '-wal')
    wal.write_bytes(b'')
    for path in (db, wal, db.with_name(db.name + '.restore-staging-x')):
        if not path.exists():
            path.write_bytes(db.read_bytes())
        with pytest.raises(rs.RestoreRefused, match='not a backup'):
            rs.restore_backup(db, path)


def test_too_little_disk_space_is_refused_before_anything_is_written(tmp_path):
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)

    class Small:
        free = 1024
    with pytest.raises(rs.RestoreRefused, match='disk space'):
        rs.restore_backup(db, backup, disk_usage=lambda _p: Small)
    assert snapshot(db) == before and leftovers(tmp_path) == []


# A failure part-way is undone -----------------------------------------------------------------------

@pytest.mark.parametrize('failing', ['keep', 'place', 'verify'])
def test_a_failure_at_any_step_puts_the_original_back(tmp_path, failing):
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)

    def step(name):
        if name == failing:
            raise OSError(f'simulated failure at {name}')
    with pytest.raises(rs.RestoreRefused, match='undone'):
        rs.restore_backup(db, backup, _step=step)
    assert snapshot(db) == before
    assert all('.failed-restore-' in name for name in leftovers(tmp_path))     # anything placed is kept aside
    assert not list(tmp_path.glob('*.restore-hold-*')) and not list(tmp_path.glob('*' + rs.MARKER_SUFFIX))


# A crash part-way is finished or undone at the next start -------------------------------------------

CRASH = '''
    import os
    from spindle.restore import restore_backup
    def step(name):
        if name == sys.argv[3]:
            os._exit(3)
    restore_backup(sys.argv[1], sys.argv[2], _step=step)
    os._exit(0)
    '''


@pytest.mark.parametrize('crash_at, outcome', [
    ('move', ''), ('keep', 'undone'), ('place', 'undone'), ('verify', 'completed'), ('cleanup', 'completed')])
def test_a_crash_at_any_step_is_finished_or_undone_when_spindle_next_opens_the_database(tmp_path, crash_at, outcome):
    db, backup, original = upgraded(tmp_path)
    before = snapshot(db)
    p = child(CRASH, db, backup, crash_at)
    assert p.wait(60) == 3, p.stderr.read()
    assert (tmp_path / ('requests.db' + rs.MARKER_SUFFIX)).exists()        # the record survived the crash
    store = QueueStore(db)
    try:
        assert store.recovered == outcome
        if outcome == 'completed':
            assert store.backup is not None      # the restored 0.7.0 database was upgraded again
            restored = {(r['id'], r['title']) for r in rows(db)}
            assert {(r['id'], r['title']) for r in original} <= restored
            assert not any(t.startswith('After Upgrade') for _i, t in restored)
        else:
            assert store.schema_version() == before[0]
    finally:
        store.close()
    if outcome != 'completed':
        assert snapshot(db) == before
    assert not list(tmp_path.glob('*.restore-hold-*')) and not list(tmp_path.glob('*.restore-staging-*'))
    assert not list(tmp_path.glob('*' + rs.MARKER_SUFFIX))


def test_spindle_070_started_after_an_interrupted_restore_cannot_cause_data_loss(tmp_path):
    """0.7.0 does not know the record: it creates an empty database where the original was moved
    from. The next 0.8 start keeps that empty one aside and puts the original back."""
    db, backup, _ = upgraded(tmp_path)
    before = snapshot(db)
    p = child(CRASH, db, backup, 'keep')
    assert p.wait(60) == 3
    assert not db.exists()
    OldStore(db).close()                          # 0.7.0 starts: an empty database appears
    assert rows(db) == []
    store = QueueStore(db)
    try:
        assert store.recovered == 'undone'
    finally:
        store.close()
    assert snapshot(db) == before
    assert len(list(tmp_path.glob('*.failed-restore-*'))) >= 1


def test_spindle_will_not_open_the_database_while_a_restore_is_running(tmp_path):
    db, backup, _ = upgraded(tmp_path)
    marker = db.with_name(db.name + rs.MARKER_SUFFIX)
    handle = open(marker, 'x', encoding='utf-8')       # as the restoring process holds it
    handle.write('{"stamp": "x", "facts": {"version": 0, "rows": 0, "digest": ""}}')
    handle.flush()
    try:
        with pytest.raises(StoreMigrationError, match='being restored right now'):
            QueueStore(db)
    finally:
        handle.close()
    store = QueueStore(db)                              # once it is gone, the stale record is cleared
    try:
        assert store.recovered == '' and not marker.exists()
    finally:
        store.close()


def test_an_unreadable_restore_record_stops_spindle_instead_of_guessing(tmp_path):
    db, _backup, _ = upgraded(tmp_path)
    marker = db.with_name(db.name + rs.MARKER_SUFFIX)
    marker.write_text('{not json', encoding='utf-8')
    with pytest.raises(StoreMigrationError, match='cannot be read'):
        QueueStore(db)
    assert marker.exists()


def test_v2_reopens_without_a_new_backup_and_a_future_version_is_refused(tmp_path):
    db, _backup, _ = upgraded(tmp_path)
    store = QueueStore(db)
    assert store.backup is None and store.schema_version() == SCHEMA_VERSION
    store.close()
    c = sqlite3.connect(db)
    c.execute(f'PRAGMA user_version={SCHEMA_VERSION + 1}')
    c.commit()
    c.close()
    with pytest.raises(StoreMigrationError, match='newer Spindle'):
        QueueStore(db)


# Spindle.exe --restore-backup <file> ---------------------------------------------------------------

class Boxes:
    """Stands in for the confirmation and result messages: records them, answers as told."""

    def __init__(self, monkeypatch, answer):
        from PySide6.QtWidgets import QMessageBox
        self.shown = []
        monkeypatch.setattr(QMessageBox, 'exec', lambda box: (self.shown.append(('ask', box.text(),
                                                                                    box.standardButton(box.defaultButton()))), answer)[1])
        for kind in ('information', 'critical', 'warning'):
            monkeypatch.setattr(QMessageBox, kind, staticmethod(
                lambda _parent, _title, text, *a, _kind=kind: self.shown.append((_kind, text))))


def test_the_command_line_restore_asks_first_and_no_is_the_default(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db, backup, original = upgraded(tmp_path)
    before = snapshot(db)
    boxes = Boxes(monkeypatch, QMessageBox.StandardButton.No)
    assert rs.run_with_dialogs(['Spindle.exe', rs.RESTORE_FLAG, str(backup)], db=db) == 0
    assert boxes.shown[0][0] == 'ask' and boxes.shown[0][2] == QMessageBox.StandardButton.No
    assert snapshot(db) == before and len(boxes.shown) == 1
    boxes = Boxes(monkeypatch, QMessageBox.StandardButton.Yes)
    assert rs.run_with_dialogs(['Spindle.exe', rs.RESTORE_FLAG, str(backup)], db=db) == 0
    assert snapshot(db) == (0, original)
    assert boxes.shown[-1][0] == 'information' and 'back in place' in boxes.shown[-1][1]


def test_the_command_line_restore_reports_a_refusal(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db, _backup, _ = upgraded(tmp_path)
    boxes = Boxes(monkeypatch, QMessageBox.StandardButton.Yes)
    assert rs.run_with_dialogs(['Spindle.exe', rs.RESTORE_FLAG, str(tmp_path / 'missing.bak')], db=db) == 1
    assert boxes.shown[-1][0] == 'critical' and 'Nothing was changed' in boxes.shown[-1][1]
    assert rs.run_with_dialogs(['Spindle.exe', rs.RESTORE_FLAG], db=db) == 1
    assert boxes.shown[-1][0] == 'warning'
