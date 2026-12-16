"""Provider-aware schema (version 1, now 2): migration from a real Spindle 0.7.0 database, the backup made
before it, failure handling, downgrade, and provider-scoped identity. Disposable databases only."""
from __future__ import annotations

import json
import sqlite3
import subprocess
from collections import namedtuple
from datetime import timedelta
from pathlib import Path

import pytest

from legacy_v070.models import Track as OldTrack
from legacy_v070.queue_store import QueueStore as OldStore
from spindle import queue_store as qs
from spindle.models import Track
from spindle.queue_store import QueueError, QueueStore, SCHEMA_VERSION, StoreMigrationError
DEV = frozenset({'apple_music', 'synthetic'})   # stores here may hold synthetic requests

ROOT = Path(__file__).resolve().parents[1]
OLD_COLUMNS = ('id', 'title', 'artist', 'album', 'duration_ms', 'track_id', 'url', 'viewer_id', 'viewer_name',
               'status', 'created_at', 'explicitness', 'clean_requested', 'delivery_phase', 'attempt_token',
               'before_snapshot', 'delivery_backend', 'last_reason', 'updated_at')


def legacy_db(path: Path, keep_open: bool = False):
    """A database made by Spindle 0.7.0 itself, with requests in each state it can store."""
    old = OldStore(path)
    ids = []
    for n, (title, artist) in enumerate([('AMEN', 'Beyoncé'), ('Older', 'Lizzy McAlpine'), ('Glow', 'A & B'),
                                         ('Ünïcode “quotes”', 'Ørsted'), ('Fifth', 'Five')]):
        rid, _ = old.add(OldTrack(title, artist, 'Album', 200000 + n, str(1000000 + n),
                                  f'https://music.apple.com/us/song/x/{1000000 + n}', explicitness='explicit'),
                         f'v{n}', f'viewer{n}', cooldown_seconds=0, max_per_viewer=9, max_queue=99)
        ids.append(rid)
    token = old.claim(ids[1], 'uia2')
    old.mark_add_in_flight(ids[1], token, {'playing_next': ['x']})
    old.mark_queued(ids[2])
    old.change(ids[3], 'played')
    old.set_aside(ids[4], 'No exact match')
    if keep_open:
        return old
    old.close()
    return None


def rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute('SELECT * FROM song_requests ORDER BY id')]
    finally:
        conn.close()


def version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute('PRAGMA user_version').fetchone()[0]
    finally:
        conn.close()


def backups(folder: Path) -> list[Path]:
    return sorted(folder.glob('requests.db.pre-v*.bak'))


# Migration ------------------------------------------------------------------------------------

def test_a_070_database_upgrades_with_every_field_kept_and_apple_named(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    before = rows(db)
    assert version(db) == 0 and 'provider' not in before[0]
    store = QueueStore(db, providers=DEV)
    store.close()
    after = rows(db)
    assert version(db) == SCHEMA_VERSION == 2
    assert [{k: r[k] for k in OLD_COLUMNS} for r in after] == before            # nothing else changed
    assert {r['provider'] for r in after} == {'apple_music'}
    assert all(r['delivery_outcome'] == '' and r['attempts'] == 0 for r in after)


def test_the_backup_is_a_consistent_copy_including_uncheckpointed_wal(tmp_path):
    db = tmp_path / 'requests.db'
    old = legacy_db(db, keep_open=True)              # 0.7.0 still has it open: data sits in the WAL
    assert (tmp_path / 'requests.db-wal').exists() and (tmp_path / 'requests.db-wal').stat().st_size > 0
    expected = rows(db)
    store = QueueStore(db, providers=DEV)
    assert store.backup is not None and store.backup in backups(tmp_path)
    assert store.backup.name.startswith('requests.db.pre-v0-') and store.backup.suffix == '.bak'
    copy = sqlite3.connect(store.backup)
    try:
        assert copy.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert copy.execute('PRAGMA user_version').fetchone()[0] == 0
        assert copy.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'     # one self-contained file
    finally:
        copy.close()
    assert rows(store.backup) == expected
    assert not Path(str(store.backup) + '-wal').exists()
    store.close()
    old.close()


def test_upgrading_again_changes_nothing_and_makes_no_second_backup(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    QueueStore(db, providers=DEV).close()
    snapshot = rows(db)
    store = QueueStore(db, providers=DEV)
    assert store.backup is None
    store.close()
    assert rows(db) == snapshot and len(backups(tmp_path)) == 1


def test_a_new_profile_needs_no_backup(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    assert store.backup is None and store.schema_version() == SCHEMA_VERSION and not backups(tmp_path)
    store.close()


def test_a_failed_upgrade_rolls_back_and_keeps_the_backup(tmp_path, monkeypatch):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    before = rows(db)
    real = qs._upgrade_statements
    monkeypatch.setattr(qs, '_upgrade_statements', lambda existing: real(existing)[:-2] + ['NOT VALID SQL'])
    with pytest.raises(StoreMigrationError, match='rolled back') as info:
        QueueStore(db, providers=DEV)
    assert version(db) == 0 and rows(db) == before                 # not half-upgraded, not emptied
    assert len(backups(tmp_path)) == 1 and str(backups(tmp_path)[0]) in str(info.value)
    monkeypatch.undo()
    QueueStore(db, providers=DEV).close()                                          # and the next start upgrades it
    assert version(db) == SCHEMA_VERSION


def test_a_database_from_a_newer_spindle_is_refused_untouched(tmp_path):
    db = tmp_path / 'requests.db'
    QueueStore(db, providers=DEV).close()
    conn = sqlite3.connect(db)
    conn.execute('PRAGMA user_version=7')
    conn.commit()
    conn.close()
    before = db.read_bytes()
    with pytest.raises(StoreMigrationError, match='newer Spindle'):
        QueueStore(db, providers=DEV)
    assert db.read_bytes() == before


def test_a_locked_database_is_reported_not_reset(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    holder = sqlite3.connect(db)
    holder.execute('BEGIN IMMEDIATE')                # another process is writing
    try:
        with pytest.raises(StoreMigrationError, match='Another program'):
            QueueStore(db, timeout=0.2, providers=DEV)
    finally:
        holder.rollback()
        holder.close()
    assert version(db) == 0 and len(rows(db)) == 5


def test_too_little_disk_space_stops_before_anything_changes(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    Usage = namedtuple('Usage', 'total used free')
    with pytest.raises(StoreMigrationError, match='disk space'):
        QueueStore(db, disk_usage=lambda folder: Usage(10 ** 9, 10 ** 9, 1024))
    assert version(db) == 0 and not backups(tmp_path)


def test_a_backup_that_does_not_verify_is_deleted_and_nothing_changes(tmp_path, monkeypatch):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    real_connect = sqlite3.connect

    class Truncating:
        """Stands in for the read-only check of the backup and reports one row missing."""
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *a):
            if sql.startswith('SELECT COUNT(*)'):
                return real_connect(':memory:').execute('SELECT 4')
            return self.conn.execute(sql, *a)

        def close(self):
            self.conn.close()

    def connect(target, *a, **kw):
        conn = real_connect(target, *a, **kw)
        return Truncating(conn) if str(target).endswith('.bak?mode=ro') else conn
    monkeypatch.setattr(qs.sqlite3, 'connect', connect)
    with pytest.raises(StoreMigrationError, match='did not verify'):
        QueueStore(db, providers=DEV)
    assert version(db) == 0 and not backups(tmp_path)


def test_restoring_the_backup_brings_back_the_070_database(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    original = rows(db)
    store = QueueStore(db, providers=DEV)
    backup = store.backup
    store.close()
    for f in (db, tmp_path / 'requests.db-wal', tmp_path / 'requests.db-shm'):
        if f.exists():
            f.unlink()
    backup.replace(db)                               # the documented restore, with Spindle closed
    assert version(db) == 0 and rows(db) == original
    old = OldStore(db)                               # 0.7.0 opens it as its own
    assert [r.title for r in old.active()] == [r['title'] for r in original if r['status'] != 'played']
    old.close()


def test_spindle_070_can_still_open_an_upgraded_database(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    QueueStore(db, providers=DEV).close()
    old = OldStore(db)                               # going back to 0.7.0 after trying 0.8 development
    titles = [r.title for r in old.active()]
    rid, _ = old.add(OldTrack('Back Again', 'Old Build', track_id='4242'), 'v9', 'nine', cooldown_seconds=0)
    old.close()
    assert len(titles) == 4
    new = QueueStore(db, providers=DEV)
    assert new.backup is None and [r for r in new.active() if r.id == rid][0].provider == 'apple_music'
    new.close()


def test_finished_requests_lose_their_delivery_evidence_after_thirty_days(tmp_path):
    db = tmp_path / 'requests.db'
    store = QueueStore(db, providers=DEV)
    old_id, _ = store.add(Track('Old', 'A', track_id='1'), 'v1', 'one', cooldown_seconds=0)
    new_id, _ = store.add(Track('New', 'B', track_id='2'), 'v2', 'two', cooldown_seconds=0)
    live_id, _ = store.add(Track('Live', 'C', track_id='3'), 'v3', 'three', cooldown_seconds=0)
    for rid in (old_id, new_id, live_id):
        token = store.claim(rid)
        store.mark_add_in_flight(rid, token, {'queue': ['someone else’s song']})
    store.change(old_id, 'played')
    store.change(new_id, 'removed')
    stale = (qs.utcnow() - timedelta(days=31)).isoformat()
    store.conn.execute('UPDATE song_requests SET updated_at=? WHERE id=?', (stale, old_id))
    store.conn.commit()
    store.close()
    store = QueueStore(db, providers=DEV)
    assert store.delivery_state(old_id)['before_snapshot'] is None
    # 0.9.0: the copy of Playing Next goes as soon as a request is finished, not after 30 days.
    assert store.delivery_state(new_id)['before_snapshot'] is None
    assert store.delivery_state(live_id)['before_snapshot'] is not None       # live requests keep it
    store.close()


def test_the_cooldown_and_active_queries_use_the_new_indexes(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    plan = lambda sql, *a: ' '.join(r[-1] for r in store.conn.execute('EXPLAIN QUERY PLAN ' + sql, a))  # noqa
    assert 'song_requests_viewer' in plan(
        'SELECT created_at FROM song_requests WHERE viewer_id=? ORDER BY id DESC LIMIT 1', 'v')
    assert 'song_requests_status' in plan(
        "SELECT * FROM song_requests WHERE status IN ('pending','verifying','queued') ORDER BY id ASC")
    store.close()


def test_backups_are_ignored_by_git(tmp_path):
    out = subprocess.run(['git', 'check-ignore', '-q', 'requests.db.pre-v0-20261207T120000Z.bak'], cwd=ROOT)
    assert out.returncode == 0


# Provider identity ----------------------------------------------------------------------------

def test_the_same_id_in_two_providers_is_two_different_songs(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    a, _ = store.add(Track('Song', 'Artist', track_id='12345'), 'v1', 'one', cooldown_seconds=0)
    b, _ = store.add(Track('Song', 'Artist', track_id='12345', provider='synthetic'), 'v2', 'two',
                     cooldown_seconds=0)
    assert a != b
    with pytest.raises(QueueError, match='already in the request queue'):
        store.add(Track('Song', 'Artist', track_id='12345', provider='synthetic'), 'v3', 'three',
                  cooldown_seconds=0)
    assert [r.provider for r in store.active()] == ['apple_music', 'synthetic']
    assert [r.id for r in store.deliverable('apple_music')] == [a]
    assert [r.id for r in store.deliverable('synthetic')] == [b]
    store.close()


def test_a_request_must_name_a_valid_provider(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    for bad in ('', 'Apple Music', 'x', None):
        with pytest.raises(QueueError):
            store.add(Track('Song', 'Artist', track_id='1', provider=bad), 'v', 'n', cooldown_seconds=0)
    store.close()


# Delivery outcomes ----------------------------------------------------------------------------

def test_outcome_transitions_are_guarded_by_the_attempt_token(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    rid, _ = store.add(Track('Song', 'Artist', track_id='syn1', provider='synthetic'), 'v', 'n', cooldown_seconds=0)
    token = store.claim(rid, 'synthetic')
    assert store.mark_add_in_flight(rid, token, None)
    assert not store.record_acceptance(rid, 'stale-token')
    assert not store.release_unsubmitted(rid, token)                 # may have been sent: never released
    assert store.record_acceptance(rid, token, {'observation': 'matching_change'})
    state = store.delivery_state(rid)
    assert state['status'] == 'queued' and state['delivery_outcome'] == 'accepted'
    assert state['observation'] == {'observation': 'matching_change'} and state['attempts'] == 1
    with pytest.raises(ValueError):
        store.record_acceptance(rid, token, None, outcome='played')
    store.close()


def test_an_uncertain_write_is_never_released_and_retry_needs_a_decision(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    rid, _ = store.add(Track('Song', 'Artist', track_id='syn1', provider='synthetic'), 'v', 'n', cooldown_seconds=0)
    token = store.claim(rid, 'synthetic')
    store.mark_add_in_flight(rid, token, None)
    assert store.mark_uncertain(rid, token, 'No answer.')
    assert not store.release_refused(rid, token, 'later refusal', 'rejected')
    with pytest.raises(ValueError):
        store.release_refused(rid, token, 'x', 'uncertain')
    with pytest.raises(QueueError, match='explicit decision'):
        store.retry_uncertain(rid)
    assert store.delivery_state(rid)['status'] == 'verifying'
    # While Spindle is still checking it, even an acknowledged retry is refused.
    assert not store.retry_uncertain(rid, acknowledge_duplicate_risk=True)
    assert store.quarantine(rid, 'checks used up')
    assert not store.retry_uncertain(rid, acknowledge_duplicate_risk=True, expect=('verifying', 'add_in_flight'))
    assert store.retry_uncertain(rid, acknowledge_duplicate_risk=True)
    state = store.delivery_state(rid)
    assert state['status'] == 'pending' and state['delivery_outcome'] == '' and 'Sent again' in state['last_reason']
    store.close()


def test_a_proven_refusal_returns_the_request_to_its_place(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    rid, _ = store.add(Track('Song', 'Artist', track_id='syn1', provider='synthetic'), 'v', 'n', cooldown_seconds=0)
    token = store.claim(rid, 'synthetic')
    store.mark_add_in_flight(rid, token, None)
    assert store.release_refused(rid, token, 'No active device.', 'rejected')
    state = store.delivery_state(rid)
    assert state['status'] == 'pending' and state['delivery_outcome'] == 'rejected' and state['attempts'] == 1
    token = store.claim(rid, 'synthetic')
    store.mark_add_in_flight(rid, token, None)
    assert store.release_refused(rid, token, 'Cannot be played.', 'unavailable', set_aside=True)
    assert store.delivery_state(rid)['delivery_phase'] == 'set_aside' and not store.deliverable('synthetic')
    store.close()


def test_observations_are_capped(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    rid, _ = store.add(Track('Song', 'Artist', track_id='1'), 'v', 'n', cooldown_seconds=0)
    store.record_observation(rid, {'blob': 'x' * 10_000})
    raw = store.conn.execute('SELECT observation FROM song_requests WHERE id=?', (rid,)).fetchone()[0]
    assert len(raw) <= qs.MAX_OBSERVATION_CHARS and json.loads(raw) == {'truncated': True}
    store.close()
