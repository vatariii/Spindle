"""Stage 4: schema version 2, safe restore, admission across connections, persisted playback evidence,
repeated plays of the same track, coherent provider switching, attempt-tied checks and pause handling.

Offline only: disposable SQLite files, the historical stores copied into tests/, the synthetic provider
and fake clocks. Nothing here opens the installed app's profile or any real account."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from legacy_dev08.stage2_store import QueueStore as Stage2Store
from legacy_dev08.stage3_store import QueueStore as Stage3Store
from legacy_v070.queue_store import QueueStore as OldStore
from spindle import queue_store as qs
from spindle.auto_queue import ACCEPTED_RETENTION_SECONDS, APPEND_CHECKS_BEFORE_QUARANTINE
from spindle.models import Track
from spindle.providers.contracts import SYNTHETIC, ProviderTrack, TrackRef
from spindle.providers.occurrence import Sample, Transition, classify
from spindle.providers.runtime import ProviderRuntime
from spindle.providers.session import ProviderCatalog, ProviderSession
from spindle.queue_store import QueueError, QueueStore, SCHEMA_VERSION, StoreMigrationError, restore_backup
from test_stage3_findings import FakeBridge, FakeCatalog, demo, quarantine, request, state
from test_store_migration import backups, legacy_db, rows, version

DEV = frozenset({'apple_music', 'synthetic'})


@pytest.fixture
def env(tmp_path):
    e = demo.build(tmp_path)
    yield e
    e.worker.stop()
    e.store.close()


def evidence(env, rid):
    return state(env, rid)['observation'] or {}


# 1. Schema version 2 ------------------------------------------------------------------------------

def _stage2_db(db: Path):
    """A database made by the Stage 2 development store (version 1 without checks/claim_owner)."""
    legacy_db(db)
    store = Stage2Store(db)
    rid, _ = store.add(Track('Held', 'Synth', track_id='syn0002', provider='synthetic'), 'v7', 'seven',
                       cooldown_seconds=0, max_per_viewer=9, max_queue=99)
    token = store.claim(rid, 'synthetic')
    store.mark_add_in_flight(rid, token, {'count': 0})
    store.record_acceptance(rid, token, {'observation': 'matching_change', 'when': 'after_add'})
    store.close()
    return rid


def _stage3_db(db: Path):
    """A database made by the Stage 3 development store (version 1 with checks and claim_owner)."""
    legacy_db(db)
    store = Stage3Store(db, providers=DEV)
    rid, _ = store.add(Track('Unsure', 'Synth', track_id='syn0003', provider='synthetic'), 'v8', 'eight',
                       cooldown_seconds=0, max_per_viewer=9, max_queue=99)
    token = store.claim(rid, 'synthetic', owner='worker-a')
    store.mark_add_in_flight(rid, token, {'count': 0})
    store.mark_uncertain(rid, token, 'No answer.')
    store.record_check(rid, {'observation': 'unknown'})
    store.record_check(rid, {'observation': 'unknown'})
    owned, _ = store.add(Track('Owned', 'Synth', track_id='syn0004', provider='synthetic'), 'v9', 'nine',
                         cooldown_seconds=0, max_per_viewer=9, max_queue=99)
    store.claim(owned, 'synthetic', owner='worker-b')
    store.close()
    return rid, owned


@pytest.mark.parametrize('shape', ['0.7.0', 'stage2-v1', 'stage3-v1'])
def test_every_historical_layout_upgrades_to_v2_with_every_value_kept(tmp_path, shape):
    db = tmp_path / 'requests.db'
    {'0.7.0': legacy_db, 'stage2-v1': _stage2_db, 'stage3-v1': _stage3_db}[shape](db)
    before = rows(db)
    store = QueueStore(db, providers=DEV)
    try:
        assert store.schema_version() == SCHEMA_VERSION == 2
        assert store.backup is not None and store.backup.exists()
        after = rows(db)
        assert len(after) == len(before)
        for old, new in zip(before, after):
            for column, value in old.items():          # every value of every column that existed is unchanged
                if column == 'before_snapshot' and old['status'] not in ('pending', 'verifying'):
                    # 0.9.0: a finished request's copy of the queue is cleared on open (the backup keeps it)
                    assert new[column] == '', shape
                    continue
                assert new[column] == value, (shape, column)
            assert new['checks'] == old.get('checks', 0) and new['claim_owner'] == old.get('claim_owner', '')
        backup = sqlite3.connect(store.backup)
        assert backup.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] == len(before)
        assert backup.execute('PRAGMA user_version').fetchone()[0] == (0 if shape == '0.7.0' else 1)
        backup.close()
    finally:
        store.close()


def test_the_stage3_claim_and_check_state_still_works_after_the_upgrade(tmp_path):
    db = tmp_path / 'requests.db'
    unsure, owned = _stage3_db(db)
    store = QueueStore(db, providers=DEV)
    try:
        assert store.delivery_state(unsure)['checks'] == 2
        assert store.record_check(unsure, {'observation': 'unknown'}) == 3     # the count carries on
        # Another worker's fresh claim is still protected by its lease after the upgrade.
        assert not store.release_stale_claim(owned, 'worker-a')
        assert store.release_stale_claim(owned, 'worker-b')
    finally:
        store.close()


def test_upgrading_twice_is_a_no_op_with_one_backup(tmp_path):
    db = tmp_path / 'requests.db'
    _stage3_db(db)
    QueueStore(db, providers=DEV).close()
    first = rows(db)
    again = QueueStore(db, providers=DEV)
    assert again.backup is None
    again.close()
    assert rows(db) == first and len(list(tmp_path.glob('requests.db.pre-v1-*.bak'))) == 1


def test_a_failed_v2_upgrade_from_stage3_rolls_back_to_v1_untouched(tmp_path, monkeypatch):
    db = tmp_path / 'requests.db'
    _stage3_db(db)
    before = rows(db)
    real = qs._upgrade_statements
    monkeypatch.setattr(qs, '_upgrade_statements', lambda existing: real(existing)[:-1] + ['NOT VALID SQL'])
    with pytest.raises(StoreMigrationError, match='rolled back'):
        QueueStore(db, providers=DEV)
    assert version(db) == 1 and rows(db) == before and len(list(tmp_path.glob('requests.db.pre-v1-*.bak'))) == 1


def test_an_upgrade_that_would_lose_a_row_is_rolled_back(tmp_path, monkeypatch):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    real = qs._upgrade_statements
    monkeypatch.setattr(qs, '_upgrade_statements',
                        lambda existing: real(existing) + ['DELETE FROM song_requests WHERE id=1'])
    with pytest.raises(StoreMigrationError, match='rolled back'):
        QueueStore(db, providers=DEV)
    assert version(db) == 0 and len(rows(db)) == 5


def test_a_future_v3_database_is_refused(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    QueueStore(db, providers=DEV).close()
    conn = sqlite3.connect(db)
    conn.execute('PRAGMA user_version=3')
    conn.commit()
    conn.close()
    with pytest.raises(StoreMigrationError, match='newer Spindle'):
        QueueStore(db, providers=DEV)


def test_a_stage3_build_refuses_a_v2_database_and_its_backup_opens(tmp_path):
    """Downgrading to a 0.8 development build is not supported in place; the backup is the way back."""
    db = tmp_path / 'requests.db'
    _stage3_db(db)
    store = QueueStore(db, providers=DEV)
    backup = store.backup
    store.close()
    with pytest.raises(Exception, match='newer Spindle'):
        Stage3Store(db, providers=DEV)
    restore_backup(db, backup)
    old = Stage3Store(db, providers=DEV)
    assert old.schema_version() == 1
    old.close()


def test_spindle_070_reads_a_v2_database_with_apple_requests_and_owner_decisions(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    store = QueueStore(db)
    played, _ = store.add(Track('Owner Played', 'A', track_id='5001'), 'w1', 'one', cooldown_seconds=0)
    resolved, _ = store.add(Track('Owner Resolved', 'B', track_id='5002'), 'w2', 'two', cooldown_seconds=0)
    token = store.claim(resolved, 'uia2')
    store.mark_add_in_flight(resolved, token, {})
    store.quarantine(resolved, 'Could not confirm.')
    assert store.owner_mark_played(played) and store.owner_resolve(resolved, 'Apple Music')
    store.close()
    assert version(db) == 2
    old = OldStore(db)
    try:
        active = {r.title for r in old.active()}
        assert 'Owner Played' not in active and 'Owner Resolved' not in active
        assert len(active) == 4                      # 0.7.0's own live requests are all still there
        rid, _ = old.add(Track('After Downgrade', 'C', track_id='5003'), 'w3', 'three', cooldown_seconds=0)
    finally:
        old.close()
    again = QueueStore(db)
    assert again.backup is None and again.delivery_state(rid)['provider'] == 'apple_music'
    again.close()


def test_restore_keeps_the_replaced_database_and_brings_the_backup_back(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    original = rows(db)
    store = QueueStore(db, providers=DEV)
    backup = store.backup
    store.add(Track('After Upgrade', 'X', track_id='syn0005', provider='synthetic'), 'v1', 'one', cooldown_seconds=0)
    store.close()
    kept = restore_backup(db, backup)
    assert version(db) == 0 and rows(db) == original
    copy = sqlite3.connect(kept)
    assert copy.execute("SELECT COUNT(*) FROM song_requests WHERE title='After Upgrade'").fetchone()[0] == 1
    assert copy.execute('PRAGMA user_version').fetchone()[0] == 2
    copy.close()


def test_restore_refuses_while_spindle_is_writing_and_changes_nothing(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    store = QueueStore(db, providers=DEV)
    backup = store.backup
    store.conn.execute('BEGIN IMMEDIATE')
    try:
        with pytest.raises(StoreMigrationError, match='Another program'):
            restore_backup(db, backup, timeout=0.2)
    finally:
        store.conn.rollback()
        store.close()
    assert version(db) == 2 and not list(tmp_path.glob('*.before-restore-*'))


def test_restore_refuses_a_damaged_backup(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    QueueStore(db, providers=DEV).close()
    bad = tmp_path / 'requests.db.pre-v0-x.bak'
    bad.write_bytes(b'not a database' * 100)
    with pytest.raises(StoreMigrationError):
        restore_backup(db, bad)
    assert version(db) == 2


# Admission across connections -------------------------------------------------------------------

def test_two_connections_cannot_both_admit_the_same_song(tmp_path):
    """Store A is between its checks and its insert when store B (another window or process) tries
    the same song. B waits for A's transaction instead of passing the same duplicate check."""
    db = tmp_path / 'requests.db'
    a = QueueStore(db, providers=DEV)
    b = QueueStore(db, providers=DEV, timeout=0.2)
    real = a._admit
    seen = {}

    def admit_then_b_tries(*args, **kw):
        result = real(*args, **kw)
        try:
            b.add(Track('Same', 'Song', track_id='777'), 'other', 'other', cooldown_seconds=0)
            seen['b'] = 'admitted'
        except QueueError as exc:
            seen['b'] = str(exc)
        return result
    a._admit = admit_then_b_tries
    try:
        a.add(Track('Same', 'Song', track_id='777'), 'first', 'first', cooldown_seconds=0)
        assert 'busy' in seen['b']
        assert [r.track_id for r in a.active()] == ['777']
        with pytest.raises(QueueError, match='already in the request queue'):
            b.add(Track('Same', 'Song', track_id='777'), 'other', 'other', cooldown_seconds=0)
    finally:
        a.close()
        b.close()


def test_parallel_admissions_from_many_threads_respect_the_queue_limit(tmp_path):
    db = tmp_path / 'requests.db'
    stores = [QueueStore(db, providers=DEV, timeout=10) for _ in range(4)]
    results = []
    barrier = threading.Barrier(8)

    def add(n):
        barrier.wait()
        try:
            stores[n % 4].add(Track(f'S{n}', 'A', track_id=str(9000 + n)), f'v{n}', f'v{n}', max_queue=5,
                              cooldown_seconds=0)
            results.append('ok')
        except QueueError as exc:
            results.append(str(exc))
    threads = [threading.Thread(target=add, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    try:
        assert results.count('ok') == 5 and len(stores[0].active()) == 5
    finally:
        for s in stores:
            s.close()


# 2. Observation and expiration ---------------------------------------------------------------------

def _age(env, rid, hours=7):
    old = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    env.store.conn.execute('UPDATE song_requests SET updated_at=? WHERE id=?', (old, rid))
    env.store.conn.commit()


def _observed_then_restarted(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    env.clock.advance(16)
    env.step()
    env.provider.advance()                       # Slow Orbit starts after the add
    env.clock.advance(16)
    env.step()
    assert evidence(env, rid)['observation'] == 'matching_track_playing'
    return rid, env.restart()


@pytest.mark.parametrize('trouble', ['paused', 'unreachable', 'signed_out', 'never_read'])
def test_persisted_matching_evidence_survives_a_restart_whatever_the_provider_is_doing(env, trouble):
    rid, again = _observed_then_restarted(env)
    try:
        if trouble == 'paused':
            again.session.pause(3600, 'Too many requests.', again.clock)
        elif trouble == 'unreachable':
            for _ in range(5):
                again.provider.fail_next('read_failed')
        elif trouble == 'signed_out':
            again.provider.set_connection('signed_out')
        _age(again, rid)
        if trouble == 'never_read':
            again.worker._next_watch = float('inf')        # no playback read since the restart
        again.clock.advance(61)
        again.step()
        s = state(again, rid)
        assert (s['status'], s['delivery_phase']) == ('played', 'observed_retired'), trouble
        assert 'matching track was seen playing' in s['last_reason'] and 'cannot tell' in s['last_reason']
    finally:
        again.worker.stop()
        again.store.close()


def test_an_accepted_request_of_a_held_provider_still_expires_with_its_evidence(env):
    rid, again = _observed_then_restarted(env)
    try:
        apple = ProviderSession.apple(FakeCatalog(), FakeBridge())
        ProviderRuntime(again.store, again.engine, again.worker, again.session).switch(apple)
        _age(again, rid)
        again.clock.advance(61)
        again.step()
        assert state(again, rid)['delivery_phase'] == 'observed_retired'
    finally:
        again.worker.stop()
        again.store.close()


def test_unseen_requests_still_expire_as_unobserved(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    _age(env, rid)
    env.clock.advance(61)
    env.step()
    s = state(env, rid)
    assert (s['status'], s['delivery_phase']) == ('played', 'expired_unobserved')
    assert 'never seen playing' in s['last_reason']


def test_the_six_hour_default_is_kept():
    assert ACCEPTED_RETENTION_SECONDS == 6 * 3600


def test_a_track_that_started_after_acceptance_counts_on_the_first_read_after_a_restart(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()                                    # accepted while Paper Comets plays
    assert evidence(env, rid)['playing_same'] is False
    again = env.restart()
    try:
        again.provider.advance()                  # Slow Orbit started while Spindle was closed
        again.step()
        assert evidence(again, rid)['observation'] == 'matching_track_playing'
    finally:
        again.worker.stop()
        again.store.close()


def test_a_track_already_playing_at_acceptance_does_not_count_on_the_first_read(env):
    env.provider.current = env.provider.track('syn0004')
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    assert evidence(env, rid)['playing_same'] is True
    again = env.restart()
    try:
        again.step()
        assert evidence(again, rid)['observation'] != 'matching_track_playing'
    finally:
        again.worker.stop()
        again.store.close()


# 3. Repeated plays of the same track ----------------------------------------------------------------

def _s(progress, at, playing=True, duration=200_000, track='t1', repeat=''):
    return Sample(track, playing, progress, duration, at, repeat)


@pytest.mark.parametrize('previous,current,expected', [
    (None, _s(1000, 0), Transition.FIRST),
    (_s(10_000, 0, track='a'), _s(1000, 15, track='b'), Transition.CHANGED),
    (_s(10_000, 0), _s(25_000, 15), Transition.CONTINUING),
    (_s(10_000, 0), _s(12_000, 15), Transition.CONTINUING),                 # paused for part of the gap
    (_s(10_000, 0, playing=False), _s(10_000, 600, playing=False), Transition.CONTINUING),   # long pause
    (_s(190_000, 0), _s(4_000, 15), Transition.RESTARTED),                   # ended, began again
    (_s(190_000, 0, repeat='track'), _s(4_000, 15, repeat='track'), Transition.AMBIGUOUS),
    (_s(100_000, 0), _s(20_000, 15), Transition.SEEK),                       # dragged back, did not end
    (_s(10_000, 0), _s(120_000, 15), Transition.SEEK),                       # jumped forward
    (_s(190_000, 0), _s(60_000, 15), Transition.SEEK),                       # back, but too far in to be new
    (_s(50_000, 0), _s(60_000, 400), Transition.AMBIGUOUS),                  # a gap longer than the song
    (_s(None, 0), _s(4_000, 15), Transition.UNKNOWN),
    (_s(190_000, 0, duration=0), _s(4_000, 15, duration=0), Transition.UNKNOWN),
])
def test_occurrence_classification(previous, current, expected):
    assert classify(previous, current) is expected


def _same_track_playing(env):
    env.provider.current = env.provider.track('syn0004')       # Slow Orbit plays
    env.provider.progress_ms = 150_000
    rid = request(env, 'ada', '!sr slow orbit')                  # requested while it plays
    env.step()
    env.step()                                                   # first read: the play under way
    return rid


def test_a_new_play_of_a_track_already_playing_is_matching_evidence(env):
    rid = _same_track_playing(env)
    duration = env.provider.track('syn0004').duration_ms         # 228 s
    env.provider.progress_ms = duration - 5_000
    env.clock.advance(16)
    env.step()
    env.provider.progress_ms = 6_000                             # it ended and began again (or was sought back)
    env.clock.advance(16)
    env.step()
    seen = evidence(env, rid)
    assert seen['observation'] == 'matching_track_playing' and seen['occurrence'] == 'restart_or_seek'


def test_a_seek_back_in_the_same_play_is_not_an_occurrence(env):
    rid = _same_track_playing(env)
    env.provider.progress_ms = 30_000                            # dragged back, far from the end
    env.clock.advance(16)
    env.step()
    assert evidence(env, rid)['observation'] not in ('matching_track_playing', 'same_track_ambiguous')


def test_a_replay_under_repeat_one_is_recorded_as_ambiguous_and_expires_as_unobserved(env):
    env.provider.repeat = 'track'
    rid = _same_track_playing(env)
    env.provider.progress_ms = env.provider.track('syn0004').duration_ms - 4_000
    env.clock.advance(16)
    env.step()
    env.provider.progress_ms = 5_000
    env.clock.advance(16)
    env.step()
    assert evidence(env, rid)['observation'] == 'same_track_ambiguous'
    _age(env, rid)
    env.clock.advance(61)
    env.step()
    s = state(env, rid)
    assert (s['status'], s['delivery_phase']) == ('played', 'expired_unobserved')
    assert 'could not tell a new play' in s['last_reason']


def test_the_same_track_without_progress_is_never_attributed(env):
    env.provider.progress_ms = None
    rid = _same_track_playing(env)
    env.provider.progress_ms = None
    for _ in range(3):
        env.clock.advance(16)
        env.step()
    assert evidence(env, rid)['observation'] not in ('matching_track_playing', 'same_track_ambiguous')


def test_watching_playback_makes_no_extra_calls(env):
    from test_stage3_findings import counting
    _same_track_playing(env)
    calls = counting(env.provider, 'playback')
    for _ in range(4):
        env.clock.advance(5)
        env.step()                                               # 20 s: at most two reads (every 15 s)
    assert len(calls) <= 2


# 4. Provider switching ------------------------------------------------------------------------------

@pytest.fixture
def runtime(env):
    apple = ProviderSession.apple(FakeCatalog(), FakeBridge())
    return env, ProviderRuntime(env.store, env.engine, env.worker, env.session), apple


def test_a_listener_that_fails_after_the_commit_is_isolated_and_reported(runtime, caplog):
    env, rt, apple = runtime
    told = []

    def broken(session):
        raise RuntimeError('secret track name and token')
    rt.listeners[:] = [broken, told.append]
    summary = rt.switch(apple)
    assert rt.session is apple and env.engine.session is apple and env.worker.session is None
    assert told == [apple]                                       # the next listener still heard
    assert [f.error for f in summary.listener_failures] == ['RuntimeError']
    assert 'secret' not in caplog.text and 'RuntimeError' in caplog.text
    rt.listeners[:] = [told.append]
    assert rt.rebind() == () and told == [apple, apple] and rt.listener_failures == ()


def test_a_failure_before_the_commit_changes_nothing(runtime):
    env, rt, apple = runtime
    real = env.engine.use_session

    def refuses(session):
        raise RuntimeError('cannot')
    env.engine.use_session = refuses
    with pytest.raises(RuntimeError):
        rt.switch(apple)
    assert rt.session is env.session and env.worker.session is env.session and rt.generation == 0
    env.engine.use_session = real


def test_a_worker_that_cannot_take_the_session_puts_the_engine_back(runtime):
    env, rt, apple = runtime
    real = env.worker._install

    def refuses(session):
        raise RuntimeError('cannot')
    env.worker._install = refuses
    with pytest.raises(RuntimeError):
        rt.switch(apple)
    assert env.engine.session is env.session and rt.session is env.session
    env.worker._install = real


def test_a_stale_notification_stops_when_a_newer_switch_commits(runtime):
    env, rt, apple = runtime
    told = []

    def switches_back(session):
        told.append(('first', session.name))
        if session is apple:
            rt.switch(env.session)                               # a newer switch while the first notifies
    rt.listeners[:] = [switches_back, lambda s: told.append(('second', s.name))]
    rt.switch(apple)
    assert rt.session is env.session
    assert ('second', 'apple_music') not in told                 # the stale notification stopped


def test_reconnecting_the_same_provider_is_not_blocked_and_keeps_its_pause(runtime):
    env, rt, _ = runtime
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    assert state(env, rid)['delivery_outcome'] == 'uncertain'
    env.session.pause(120, 'Too many requests.', env.clock)
    renewed = ProviderSession.synthetic(env.session.profile, ProviderCatalog(env.provider, 'Synthetic'),
                                        env.provider, allow_synthetic=True)
    summary = rt.switch(renewed)
    assert summary.reconnect and not summary.blocked and 'Reconnect' in summary.sentence()
    assert env.worker.session is renewed and renewed.paused_for(env.clock) > 100
    assert state(env, rid)['status'] == 'verifying'               # nothing moved or released


def test_two_switches_from_two_threads_never_interleave(runtime):
    env, rt, apple = runtime
    errors = []

    def flip(target):
        try:
            for _ in range(20):
                rt.switch(target)
        except Exception as exc:          # pragma: no cover - reported below
            errors.append(exc)
    threads = [threading.Thread(target=flip, args=(t,)) for t in (apple, env.session)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors
    assert env.engine.session is rt.session
    assert (env.worker.session is None) == rt.session.is_apple


# Attempt-tied evidence and pauses -------------------------------------------------------------------

def test_a_check_of_an_earlier_attempt_is_not_recorded_against_a_retry(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    quarantine(env, rid)
    real = env.provider.queue

    def slow_read():
        snapshot = real()
        # While the streamer's check is reading, they retry and the request is sent again.
        assert env.store.retry_uncertain(rid, acknowledge_duplicate_risk=True)
        token = env.store.claim(rid, 'synthetic', owner='other-worker')
        env.store.mark_add_in_flight(rid, token, {'count': 0})
        return snapshot
    env.provider.queue = slow_read
    env.worker.request_check(rid)
    env.step()
    env.provider.queue = real
    s = state(env, rid)
    assert s['delivery_phase'] == 'add_in_flight' and s['checks'] == 0
    assert (s['observation'] or {}).get('when') != 'owner_check'


def test_a_rate_limit_on_a_check_read_pauses_and_is_not_counted(env):
    from test_stage3_findings import counting
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    env.provider.fail_next('read_rate_limited')
    env.clock.advance(31)
    env.step()                                                   # the automatic check hits the limit
    assert env.session.paused_for(env.clock) > 25
    assert state(env, rid)['checks'] == 0
    reads = counting(env.provider, 'queue')
    env.worker.request_check(rid)
    env.step()                                                   # the streamer's check is told to wait
    for _ in range(5):
        env.clock.advance(4)
        env.step()
    assert not reads and any('asked Spindle to wait' in s for s in env.statuses)
    env.clock.advance(31)
    env.step()
    assert reads and state(env, rid)['checks'] == 1


def test_a_rate_limit_on_a_playback_read_pauses_deliveries(env):
    request(env, 'ada', '!sr slow orbit')
    env.step()
    env.provider.fail_next('read_rate_limited')
    env.clock.advance(16)
    env.step()
    assert env.session.paused_for(env.clock) > 25
    request(env, 'bo', '!sr glass harbour')
    before = env.provider.submissions
    for _ in range(5):
        env.clock.advance(4)
        env.step()
    assert env.provider.submissions == before                   # nothing sent while paused
    env.clock.advance(31)
    env.step(3)
    assert env.provider.submissions == before + 1


def test_a_rate_limit_on_the_read_before_a_send_sends_nothing(env):
    request(env, 'ada', '!sr slow orbit')
    env.provider.fail_next('read_rate_limited')         # the queue read just before the write
    env.step()
    assert env.provider.submissions == 0                # the provider asked to wait: nothing sent
    assert env.session.paused_for(env.clock) > 25
    state = env.store.delivery_state(env.store.active(env.session.name)[0].id)
    assert state['status'] == 'pending'                      # back to waiting, never marked in flight
    env.clock.advance(31)
    env.step(3)
    assert env.provider.submissions == 1                # sent once, after the wait


def test_health_reports_plain_words_only(env):
    request(env, 'ada', '!sr slow orbit')
    env.step()
    health = env.worker.health()
    assert set(health['last_success']) >= {'submit', 'queue_read'} and health['device'] == 'active'
    env.provider.set_device_active(False)
    request(env, 'bo', '!sr glass harbour')
    env.step()
    health = env.worker.health()
    assert health['last_problem'] == 'no_active_device' and health['device'] == 'none'
    text = json.dumps(health)
    for private in ('Desk speakers', 'Glass Harbour', 'Slow Orbit', 'dev-desk', 'syn000'):
        assert private not in text


def test_a_signed_out_provider_refuses_locally_and_the_request_waits(env):
    env.provider.set_connection('signed_out')
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    s = state(env, rid)
    assert s['status'] == 'pending' and s['delivery_outcome'] == 'not_sent'
    assert env.worker.health()['last_problem'] == 'signed_out'
    env.provider.set_connection('connected')
    env.clock.advance(61)
    env.step()
    assert state(env, rid)['status'] == 'queued'


def test_a_restricted_device_is_refused_without_adding(env):
    env.provider.set_device_restricted(True)
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    assert state(env, rid)['status'] == 'pending' and not env.provider.upcoming
    assert env.worker.health()['device'] == 'restricted'
