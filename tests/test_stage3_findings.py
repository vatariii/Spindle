"""Stage 3: regression tests for the Stage 2 review findings A-F, and switching the whole app between
providers. Offline only: disposable SQLite databases, the synthetic provider and fake clocks."""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from spindle.auto_queue import APPEND_CHECKS_BEFORE_QUARANTINE, AutoQueueService
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.providers.apple import AppleMusicProvider
from spindle.providers.contracts import (APPLE_MUSIC, Capability, NotSubmitted, Outcome, PlaybackSnapshot,
                                         TrackRef, Unsupported)
from spindle.providers.fake import ALL_CAPABILITIES, FakeProvider
from spindle.providers.runtime import ProviderRuntime
from spindle.providers.session import ProviderCatalog, ProviderSession, ProviderSwitchBlocked
from spindle.queue_store import QueueError, QueueStore, SCHEMA_VERSION, StoreMigrationError
from spindle.settings import Settings
from test_store_migration import legacy_db

DEV = frozenset({'apple_music', 'synthetic'})
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('synthetic_provider_demo', ROOT / 'tools' / 'synthetic_provider_demo.py')
demo = sys.modules.get(_spec.name)
if demo is None:
    demo = importlib.util.module_from_spec(_spec)
    sys.modules[_spec.name] = demo
    _spec.loader.exec_module(demo)


@pytest.fixture
def env(tmp_path):
    e = demo.build(tmp_path)
    yield e
    e.worker.stop()
    e.store.close()


def state(env, rid):
    return env.store.delivery_state(rid)


def request(env, user, text):
    reply = env.chat(user, text)
    assert 'accepted' in reply, reply
    return int(reply.split('#')[1].split()[0])


def counting(provider, name):
    calls = []
    real = getattr(provider, name)

    def wrapper(*a, **kw):
        calls.append(1)
        return real(*a, **kw)
    setattr(provider, name, wrapper)
    return calls


def quarantine(env, rid):
    for _ in range(APPEND_CHECKS_BEFORE_QUARANTINE + 1):
        env.clock.advance(31)
        env.step()
    assert state(env, rid)['delivery_phase'] == 'quarantined'


# A: an exception after the write is uncertain; refusals happen before the write intent ---------

def test_a_provider_that_adds_then_raises_valueerror_is_uncertain_and_never_resent(env):
    real = env.provider.submit

    def adds_then_raises(ref, capability):
        real(ref, capability)                       # the song really went into the queue
        raise ValueError('response could not be parsed')
    env.provider.submit = adds_then_raises
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    s = state(env, rid)
    assert (s['status'], s['delivery_phase'], s['delivery_outcome']) == ('verifying', 'add_in_flight', 'uncertain')
    assert 'ValueError' in s['last_reason']
    for _ in range(12):
        env.clock.advance(40)
        env.worker.wake(rid)
        env.step()
    assert env.provider.submissions == 1            # never sent again, never set aside as if nothing happened
    assert state(env, rid)['delivery_phase'] == 'quarantined'


def test_a_refusal_by_the_contract_happens_before_anything_is_saved_as_sent(tmp_path):
    provider = FakeProvider(capabilities=ALL_CAPABILITIES - {Capability.ADD_TO_QUEUE})
    e = demo.build(tmp_path, provider=provider)
    try:
        calls = counting(provider, 'submit')
        rid = request(e, 'ada', '!sr slow orbit')
        e.step()
        s = state(e, rid)
        assert s['status'] == 'pending' and s['delivery_phase'] == 'set_aside' and s['attempts'] == 0
        assert 'Not sent' in s['last_reason'] and not calls
    finally:
        e.worker.stop()
        e.store.close()


def test_a_typed_not_submitted_goes_back_in_line_and_is_sent_once_later(env):
    real = env.provider.submit
    tries = []

    def refuse_once(ref, capability):
        tries.append(1)
        if len(tries) == 1:
            raise NotSubmitted('connection refused before sending')
        return real(ref, capability)
    env.provider.submit = refuse_once
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    assert state(env, rid)['status'] == 'pending' and state(env, rid)['delivery_outcome'] == 'not_sent'
    env.clock.advance(61)
    env.step()
    assert state(env, rid)['status'] == 'queued' and env.provider.submissions == 1


def test_a_provider_answer_that_is_not_a_result_is_uncertain(env):
    env.provider.submit = lambda ref, capability: None
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    assert state(env, rid)['delivery_outcome'] == 'uncertain'


def test_a_streamer_change_during_the_send_is_kept_and_reported(env):
    real = env.provider.submit

    def removed_meanwhile(ref, capability):
        result = real(ref, capability)
        env.store.change(rid, 'removed')            # the streamer pressed remove while it was being sent
        return result
    env.provider.submit = removed_meanwhile
    rid = request(env, 'ada', '!sr slow orbit')
    env.step(3)
    assert state(env, rid)['status'] == 'removed' and env.provider.submissions == 1
    assert any('changed in Spindle while it was being sent' in m for m in env.statuses)


def test_a_claim_of_this_worker_that_is_not_running_is_released_at_once(env):
    rid = request(env, 'ada', '!sr slow orbit')
    assert env.store.claim(rid, 'synthetic', owner=env.worker.worker_id)
    env.step(2)
    assert state(env, rid)['status'] == 'queued' and env.provider.submissions == 1


# B: the migration decision, backup and upgrade are one serialized step -----------------------

def test_b_a_writer_holding_the_database_is_waited_for_and_its_row_is_in_the_backup(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    writer = sqlite3.connect(db, timeout=5)
    writer.execute('BEGIN IMMEDIATE')
    writer.execute("INSERT INTO song_requests (title,artist,album,duration_ms,track_id,url,viewer_id,viewer_name,"
                   "status,created_at) VALUES ('Late','Writer','',1,'777','','w','w','pending','2026-01-01T00:00:00')")
    opened = {}

    def migrate():
        opened['store'] = QueueStore(db, timeout=5)
    t = threading.Thread(target=migrate)
    t.start()
    time.sleep(0.3)
    assert 'store' not in opened                    # waiting for the writer, not racing it
    writer.commit()
    writer.close()
    t.join(10)
    store = opened['store']
    try:
        assert store.schema_version() == SCHEMA_VERSION and store.backup is not None
        backup = sqlite3.connect(store.backup)
        assert backup.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] == 6   # 5 + the late row
        assert backup.execute('PRAGMA user_version').fetchone()[0] == 0
        backup.close()
        assert store.conn.execute("SELECT provider FROM song_requests WHERE track_id='777'").fetchone()[0] == \
            'apple_music'
    finally:
        store.close()


def test_b_other_writers_wait_while_the_upgrade_runs_and_none_is_lost(tmp_path, monkeypatch):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    refused = []
    real = __import__('spindle.queue_store', fromlist=['_upgrade_statements'])._upgrade_statements

    def statements(existing):
        # Between the verified backup and the commit, another program tries to write.
        other = sqlite3.connect(db, timeout=0.1)
        try:
            other.execute("INSERT INTO song_requests (title,artist,album,duration_ms,track_id,url,viewer_id,"
                          "viewer_name,status,created_at) VALUES ('X','Y','',1,'888','','w','w','pending','x')")
            other.commit()
        except sqlite3.OperationalError as exc:
            refused.append(str(exc))
        finally:
            other.close()
        return real(existing)
    monkeypatch.setattr('spindle.queue_store._upgrade_statements', statements)
    store = QueueStore(db)
    try:
        assert refused and 'locked' in refused[0]
        backup = sqlite3.connect(store.backup)
        live = store.conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0]
        assert backup.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] == live == 5
        backup.close()
    finally:
        store.close()


def test_b_two_upgrades_at_once_make_one_backup_and_both_open(tmp_path):
    db = tmp_path / 'requests.db'
    legacy_db(db)
    stores, errors = [], []

    def open_it():
        try:
            stores.append(QueueStore(db, timeout=10))
        except Exception as exc:          # pragma: no cover - reported below
            errors.append(exc)
    threads = [threading.Thread(target=open_it) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    try:
        assert not errors and len(stores) == 2
        assert len(list(tmp_path.glob('requests.db.pre-v0-*.bak'))) == 1
        assert sum(s.backup is not None for s in stores) == 1
    finally:
        for s in stores:
            s.close()


def test_b_a_newer_database_is_refused_before_anything_is_written(tmp_path):
    db = tmp_path / 'requests.db'
    conn = sqlite3.connect(db)
    conn.execute('PRAGMA journal_mode=DELETE')
    conn.execute('CREATE TABLE song_requests (id INTEGER PRIMARY KEY)')
    conn.execute('PRAGMA user_version=7')
    conn.commit()
    conn.close()
    with pytest.raises(StoreMigrationError, match='newer Spindle'):
        QueueStore(db)
    conn = sqlite3.connect(db)
    assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'    # not even the journal mode
    conn.close()
    assert not list(tmp_path.glob('*.bak'))


def test_b_a_normal_profile_can_never_hold_another_providers_requests(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    with pytest.raises(QueueError, match='only takes Apple Music'):
        store.add(Track('Song', 'Artist', track_id='syn0001', provider='synthetic'), 'v', 'n', cooldown_seconds=0)
    store.close()


# C: no automatic reads once the bound is reached; owner checks are separate ------------------

def test_c_a_quarantined_request_is_never_read_automatically(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    quarantine(env, rid)
    reads = counting(env.provider, 'queue')
    for _ in range(20):
        env.clock.advance(120)
        env.worker.wake()
        env.worker.wake(rid)
        env.step()
    assert not reads and env.provider.submissions == 1
    assert state(env, rid)['checks'] == APPEND_CHECKS_BEFORE_QUARANTINE


def test_c_the_check_count_survives_a_restart(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    for _ in range(2):
        env.clock.advance(31)
        env.step()
    assert state(env, rid)['checks'] == 2
    again = env.restart()
    try:
        again.clock.advance(31)
        again.step()
        assert state(again, rid)['delivery_phase'] == 'quarantined'     # one more, not three more
        reads = counting(again.provider, 'queue')
        again.clock.advance(300)
        again.step(5)
        assert not reads
    finally:
        again.worker.stop()
        again.store.close()


def test_c_repeated_wakes_read_at_most_once_per_gap(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    env.clock.advance(31)
    reads = counting(env.provider, 'queue')
    for _ in range(10):
        env.worker.wake(rid)
        env.step()
    assert len(reads) == 1


def test_c_an_owner_check_reads_once_reports_and_changes_nothing(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    quarantine(env, rid)
    reads = counting(env.provider, 'queue')
    env.worker.request_check(rid)
    env.step()
    s = state(env, rid)
    assert len(reads) == 1 and s['delivery_phase'] == 'quarantined'
    assert s['checks'] == APPEND_CHECKS_BEFORE_QUARANTINE and s['observation']['when'] == 'owner_check'
    assert 'Nothing was sent' in env.statuses[-1] and env.provider.submissions == 1


def test_c_a_pause_stops_every_read_and_an_owner_check_says_so(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'ada', '!sr static bloom')
    env.step()
    env.session.pause(600, 'Too many requests.', env.clock)
    reads = counting(env.provider, 'queue')
    plays = counting(env.provider, 'playback')
    env.clock.advance(60)
    env.step(5)
    env.worker.request_check(rid)
    env.step()
    assert not reads and not plays and 'asked Spindle to wait' in env.statuses[-1]


# D: limits per active provider, cooldown across providers ------------------------------------

def _two_providers(env):
    apple = Track('Apple Song', 'Artist', track_id='1001', provider='apple_music')
    return apple


def test_d_held_requests_do_not_use_the_active_providers_room(env):
    env.settings.max_queue = 2
    for n in range(2):
        env.store.add(Track(f'Apple {n}', 'A', track_id=f'10{n}', provider='apple_music'), f'x{n}', 'x',
                      cooldown_seconds=0)
    assert 'accepted' in env.chat('ada', '!sr slow orbit')       # synthetic room is separate
    assert env.store.held_counts('synthetic') == {'apple_music': 2}


def test_d_the_per_viewer_limit_is_per_provider_but_the_cooldown_is_shared(env):
    env.settings.max_per_viewer = 1
    env.store.add(Track('Apple', 'A', track_id='101', provider='apple_music'), 'ada', 'ada', cooldown_seconds=0)
    assert 'accepted' in env.chat('ada', '!sr slow orbit')
    env.settings.cooldown_seconds = 90
    reply = env.chat('ada', '!sr glass harbour')
    assert 'wait' in reply.lower() or 'already have' in reply


def test_d_switching_provider_never_resets_the_cooldown(env):
    env.store.add(Track('Apple', 'A', track_id='101', provider='apple_music'), 'bo', 'bo', cooldown_seconds=0)
    env.settings.cooldown_seconds = 90
    assert 'wait' in env.chat('bo', '!sr slow orbit').lower()


def test_d_all_live_requests_together_are_capped(env):
    env.settings.max_queue = 1
    for n in range(3):
        env.store.add(Track(f'A{n}', 'A', track_id=f'10{n}', provider='apple_music'), f'x{n}', 'x',
                      is_broadcaster=True)
    assert 'holding too many' in env.chat('ada', '!sr slow orbit')
    assert 'accepted' in env.chat('ada', '!sr slow orbit', is_broadcaster=True, is_moderator=True)


def test_d_the_check_before_search_and_the_save_use_the_same_rules(env):
    env.settings.max_queue = 1
    request(env, 'ada', '!sr slow orbit')
    with pytest.raises(QueueError) as before:
        env.store.check_admission('bo', max_queue=1, provider='synthetic', cooldown_seconds=0)
    with pytest.raises(QueueError) as at_save:
        env.store.add(Track('Glass Harbour', 'Mira Vale', track_id='syn0002', provider='synthetic'), 'bo', 'bo',
                      max_queue=1, cooldown_seconds=0)
    assert str(before.value) == str(at_save.value)
    env.store.check_admission('bo', max_queue=1, provider='apple_music', cooldown_seconds=0)   # other room free


def test_d_a_duplicate_is_refused_even_for_the_broadcaster(env):
    request(env, 'ada', '!sr slow orbit')
    assert 'already in the request queue' in env.chat('me', '!sr slow orbit', is_broadcaster=True, is_moderator=True)


# E: a matching song playing is evidence, never proof -------------------------------------------

def test_e_a_song_already_playing_when_accepted_is_not_counted(env):
    env.provider.current = env.provider.track('syn0004')      # Slow Orbit is already playing
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    for _ in range(3):
        env.clock.advance(16)
        env.step()
    assert state(env, rid)['observation']['observation'] != 'matching_track_playing'


def test_e_a_pause_and_resume_of_the_same_song_is_not_a_song_change(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    env.clock.advance(16)
    env.step()                                                # sees Paper Comets
    env.provider.set_device_active(False)                     # paused / no device
    env.clock.advance(16)
    env.step()
    env.provider.set_device_active(True)
    env.clock.advance(16)
    env.step()
    assert state(env, rid)['status'] == 'queued' and 'matching_track_playing' not in str(state(env, rid)['observation'])


def test_e_an_independently_queued_copy_is_only_ever_matching_evidence(env):
    env.provider.external_add('syn0004')                      # someone else queued Slow Orbit first
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    env.clock.advance(16)
    env.step()
    env.provider.advance()                                    # the *other* copy starts
    env.clock.advance(16)
    env.step()
    s = state(env, rid)
    assert s['status'] == 'queued' and s['observation']['observation'] == 'matching_track_playing'
    view = env.labels()[0]
    assert 'Matching track' in view.label and 'not proof' in view.label


def test_e_an_observed_request_is_retired_after_a_restart_when_playback_moves_on(env):
    rid = request(env, 'ada', '!sr slow orbit')
    request(env, 'bo', '!sr glass harbour')
    env.step(2)
    env.clock.advance(16)
    env.step()
    env.provider.advance()
    env.clock.advance(16)
    env.step()
    assert state(env, rid)['observation']['observation'] == 'matching_track_playing'
    again = env.restart()
    try:
        again.step()                                          # first look after restart: Slow Orbit
        again.provider.advance()
        again.clock.advance(16)
        again.step()
        s = state(again, rid)
        assert (s['status'], s['delivery_phase']) == ('played', 'observed_retired')
        assert 'cannot tell' in s['last_reason']
    finally:
        again.worker.stop()
        again.store.close()


def test_e_an_accepted_request_never_seen_playing_expires_into_history_not_played(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
    env.store.conn.execute('UPDATE song_requests SET updated_at=? WHERE id=?', (old, rid))
    env.store.conn.commit()
    env.clock.advance(61)
    env.step()
    s = state(env, rid)
    assert (s['status'], s['delivery_phase']) == ('played', 'expired_unobserved')


def test_e_a_late_playback_answer_from_a_switched_provider_is_ignored(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    env.clock.advance(16)
    env.step()
    real = env.provider.playback

    def slow_answer():
        snap = real()
        env.worker._generation += 1                           # a switch happened during the call
        return snap
    env.provider.advance()
    env.provider.playback = slow_answer
    env.clock.advance(16)
    env.step()
    assert 'matching_track_playing' not in str(state(env, rid)['observation'])


def test_e_the_engine_never_marks_another_providers_request_played_from_now_playing(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    for title in ('Paper Comets', 'Slow Orbit'):
        t = env.provider.search(title)[0]
        env.engine.set_current(Track(t.title, t.artist_line, track_id=t.ref.native_id, playing=True,
                                     provider='synthetic'))
    assert state(env, rid)['status'] == 'queued'


# F: the Apple Music adapter -----------------------------------------------------------------

class FakeBridge:
    def __init__(self):
        self.calls = []

    def enqueue(self, track, first_request=False):
        self.calls.append(('enqueue', track.title))
        return Delivery(True, 'Seen in Playing Next.')

    def check_present(self, track):
        self.calls.append(('check', track.title))
        return Delivery(True, 'Seen in Playing Next.')


class FakeCatalog:
    def search(self, query):
        return [Track('AMEN', 'Beyoncé', 'Album', 1000, '1700000001', 'https://music.apple.com/us/song/amen/1700000001')]

    def best(self, query, prefer_clean=False):
        return self.search(query)[0]


def test_f_the_apple_adapter_reports_only_what_apple_music_can_do():
    adapter = AppleMusicProvider(FakeCatalog(), FakeBridge(), lambda: Track('Now', 'Artist', playing=True))
    caps = adapter.capabilities
    assert Capability.PLAY_NEXT in caps and Capability.VERIFY_PLACEMENT in caps
    assert Capability.READ_QUEUE not in caps and Capability.ADD_TO_QUEUE not in caps
    assert Capability.GATED_SUBMIT not in caps                 # this bridge has no background path
    with pytest.raises(Unsupported):
        adapter.queue()
    with pytest.raises(Unsupported):
        adapter.devices()
    snap = adapter.playback()
    assert isinstance(snap, PlaybackSnapshot) and snap.item is None and snap.title == 'Now' and snap.is_playing


def test_f_submitting_through_the_adapter_is_verified_and_needs_known_metadata():
    bridge = FakeBridge()
    adapter = AppleMusicProvider(FakeCatalog(), bridge)
    ref = TrackRef(APPLE_MUSIC, '1700000001')
    with pytest.raises(NotSubmitted):
        adapter.submit(ref, Capability.PLAY_NEXT)              # never searched: nothing to find it by
    assert not bridge.calls
    found = adapter.search('amen')
    assert found[0].ref == ref
    result = adapter.submit(ref, Capability.PLAY_NEXT)
    assert result.outcome is Outcome.CONFIRMED and bridge.calls == [('enqueue', 'AMEN')]


def test_f_the_app_session_engine_and_worker_share_one_apple_adapter(tmp_path):
    bridge = FakeBridge()
    store = QueueStore(tmp_path / 'requests.db')
    session = ProviderSession.apple(FakeCatalog(), bridge)
    engine = CommandEngine(store, session.catalog, Settings(cooldown_seconds=0), native_queue=bridge,
                           provider_session=session)
    worker = AutoQueueService(store, bridge, lambda: True, provider_session=session)
    try:
        assert isinstance(session.provider, AppleMusicProvider)
        assert worker.apple is session.provider and engine.catalog is session.provider.catalog
        engine.deferred_native_delivery = True
        engine.handle('ada', 'ada', '!sr amen')
        worker.run_once()
        assert store.active()[0].status == 'queued' and bridge.calls[0] == ('enqueue', 'AMEN')
    finally:
        store.close()


# Switching the whole app ------------------------------------------------------------------

@pytest.fixture
def runtime(env):
    apple = ProviderSession.apple(FakeCatalog(), FakeBridge())
    rt = ProviderRuntime(env.store, env.engine, env.worker, env.session)
    return env, rt, apple


def test_switching_is_blocked_while_a_request_is_unresolved_and_says_why(runtime):
    env, rt, apple = runtime
    env.provider.fail_next('lost_after_write')
    request(env, 'ada', '!sr static bloom')
    env.step()
    summary = rt.summary(apple)
    assert summary.blocked and 'unresolved' in summary.sentence()
    with pytest.raises(ProviderSwitchBlocked):
        rt.switch(apple)
    assert rt.session is env.session and env.engine.session is env.session


def test_switching_moves_intake_delivery_and_labels_together_and_back(runtime):
    env, rt, apple = runtime
    seen = []
    rt.listeners.append(seen.append)
    request(env, 'ada', '!sr slow orbit')
    env.step()
    pending_id = request(env, 'bo', '!sr glass harbour')       # still waiting when we switch
    summary = rt.summary(apple)
    assert not summary.blocked and 'held' in summary.sentence()
    rt.switch(apple)
    assert env.engine.session is apple and env.worker.session is None and seen == [apple]
    held = [v for v in demo_labels(env, 'apple_music') if v.id == pending_id][0]
    assert held.key == 'held'
    env.step(3)
    assert env.provider.submissions == 1                       # nothing sent to the inactive provider
    rt.switch(env.session)
    env.step(2)
    assert env.store.delivery_state(pending_id)['status'] == 'queued'
    assert env.provider.submissions == 2


def demo_labels(env, active):
    from spindle.gui.data import view_requests
    return view_requests(env.store.active(), native_enabled=True, background_line=False, protect_foreground=False,
                         active_provider=active)


def test_a_request_looked_up_before_a_switch_is_not_saved_for_the_new_provider(runtime):
    env, rt, apple = runtime
    real = env.engine.catalog.best

    def switch_during_lookup(query, prefer_clean=False):
        track = real(query, prefer_clean)
        rt.switch(apple)
        return track
    env.engine.catalog.best = switch_during_lookup
    reply = env.chat('ada', '!sr slow orbit')
    assert 'just switched' in reply and not env.store.active()
