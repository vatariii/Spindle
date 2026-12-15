"""The real request engine and delivery worker against a synthetic append-only provider.

Invented songs and chat, a throwaway database, a fake clock, no network. Apple Music stays the
default everywhere; these tests install the synthetic provider explicitly.
"""
from __future__ import annotations

import importlib.util
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from spindle.auto_queue import APPEND_CHECKS_BEFORE_QUARANTINE, AutoQueueService
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.providers.contracts import APPLE_MUSIC, ProviderId, Rating
from spindle.providers.fake import ALL_CAPABILITIES, FakeProvider
from spindle.providers.session import (APPLE_PROFILE, ProviderActivationRefused, ProviderCatalog, ProviderProfile,
                                       ProviderSession, ProviderSwitchBlocked, RATING_TO_EXPLICITNESS)
from spindle.queue_store import QueueStore, StoreMigrationError
from spindle.settings import Settings
DEV = frozenset({'apple_music', 'synthetic'})   # stores here may hold synthetic requests

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('synthetic_provider_demo', ROOT / 'tools' / 'synthetic_provider_demo.py')
demo = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = demo          # dataclasses look their module up while it loads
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


# Happy path and honest states -----------------------------------------------------------------

def test_an_acknowledged_add_is_accepted_never_confirmed(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.step()
    s = state(env, rid)
    assert s['status'] == 'queued' and s['delivery_outcome'] == 'accepted' and s['delivery_phase'] == 'accepted'
    assert s['observation']['observation'] == 'matching_change' and s['attempts'] == 1
    assert env.provider.submissions == 1 and [t.title for t in env.provider.upcoming] == ['Slow Orbit']
    view = env.labels()[0]
    assert view.short == 'Accepted' and 'not proof' in view.label and view.artwork_id == ''
    assert 'sent to Synthetic test provider' in env.chat('bo', '!queue')
    assert 'accepted request' in env.statuses[-1] and 'does not prove' in env.statuses[-1]


def test_requests_go_out_in_order_once_each(env):
    ids = [request(env, n, f'!sr {q}') for n, q in (('a', 'slow orbit'), ('b', 'glass harbour'),
                                                   ('c', 'copper rain'))]
    for _ in range(10):
        env.worker.wake()
        env.step()
    assert [t.title for t in env.provider.upcoming] == ['Slow Orbit', 'Glass Harbour', 'Copper Rain']
    assert env.provider.submissions == 3 and all(state(env, i)['attempts'] == 1 for i in ids)


def test_a_song_someone_else_queued_is_never_taken_as_proof(env):
    env.provider.external_add('syn0005')
    rid = request(env, 'dee', '!sr copper rain')
    env.step()
    # One copy before, two after: consistent with the add, but still only "accepted".
    assert state(env, rid)['observation']['observation'] == 'matching_change'
    assert state(env, rid)['delivery_outcome'] == 'accepted' and state(env, rid)['delivery_phase'] == 'accepted'


def test_a_copy_already_in_view_with_ours_out_of_view_cannot_be_attributed(tmp_path):
    e = demo.build(tmp_path, queue_view_limit=1)
    try:
        e.provider.external_add('syn0005')
        rid = request(e, 'dee', '!sr copper rain')
        e.step()
        assert state(e, rid)['observation']['observation'] == 'already_present'
    finally:
        e.store.close()


def test_a_partial_queue_view_says_nothing_about_absence(tmp_path):
    e = demo.build(tmp_path, queue_view_limit=1)
    try:
        e.provider.external_add('syn0002')
        rid = request(e, 'ada', '!sr slow orbit')
        e.step()
        assert state(e, rid)['observation']['observation'] == 'no_visible_change'
    finally:
        e.store.close()


def test_an_unreadable_queue_is_unknown_not_absent(env):
    rid = request(env, 'ada', '!sr slow orbit')
    env.provider.fail_next('queue_unreadable')
    env.step()
    assert state(env, rid)['observation']['observation'] == 'unknown'
    assert state(env, rid)['delivery_outcome'] == 'accepted'


# Links and identity ---------------------------------------------------------------------------

def test_links_from_another_service_are_refused_not_converted(env):
    assert 'not from Synthetic test provider' in env.chat('cy', '!sr https://music.apple.com/us/song/x/1234567890')
    assert 'not from Synthetic test provider' in env.chat('cy', '!sr https://open.example.com/track/abc')
    rid = request(env, 'cy', '!sr synthetic:syn0004')                   # its own link resolves
    env.step()
    assert env.provider.upcoming[-1].title == 'Slow Orbit' and state(env, rid)['status'] == 'queued'
    assert env.provider.submissions == 1


def test_apple_mode_refuses_a_foreign_link_without_searching_for_it(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    searched = []

    class Catalog:
        def best(self, query, prefer_clean=False):
            searched.append(query)
            raise AssertionError('must not be searched')
    engine = CommandEngine(store, Catalog(), Settings(cooldown_seconds=0))
    assert engine.session.is_apple
    reply = engine.handle('v', 'viewer', '!sr https://open.example.com/track/abc')
    assert reply == ('That link is not from Apple Music. Paste an Apple Music song link, or type the title and '
                     'artist.')
    assert not searched and not store.active()
    store.close()


def test_unknown_ratings_never_become_clean():
    assert RATING_TO_EXPLICITNESS == {Rating.EXPLICIT: 'explicit', Rating.CLEAN: 'notExplicit',
                                      Rating.UNKNOWN: ''}
    p = FakeProvider()
    track = ProviderCatalog(p, 'Synthetic').best('glass harbour')      # rating unknown in the catalog
    assert track.explicitness == '' and track.provider == 'synthetic' and track.track_id == 'syn0002'


def test_unplayable_songs_are_refused_before_anything_is_saved(env):
    assert 'cannot be played' in env.chat('hal', '!sr unreleased demo')
    assert not env.store.active() and env.provider.submissions == 0


# Refusals and pauses --------------------------------------------------------------------------

def test_no_active_device_waits_and_never_counts_as_sent(env):
    env.provider.set_device_active(False)
    rid = request(env, 'eli', '!sr paper comets')
    env.step()
    s = state(env, rid)
    assert s['status'] == 'pending' and s['delivery_outcome'] == 'rejected' and not env.provider.upcoming
    env.provider.set_device_active(True)
    env.step(3)
    assert env.provider.submissions == 1                    # waits at least a minute before trying again
    env.clock.advance(61)
    env.step()
    assert state(env, rid)['status'] == 'queued' and env.provider.submissions == 2


def test_a_rate_limit_pauses_every_write_until_retry_after(env):
    env.provider.fail_next('rate_limited')
    first = request(env, 'a', '!sr slow orbit')
    request(env, 'b', '!sr glass harbour')
    env.step()
    assert env.session.paused_for(env.clock) > 29.9 and state(env, first)['status'] == 'pending'
    env.step(5)
    assert env.provider.submissions == 1                    # nothing sent while paused
    env.clock.advance(31)
    env.step(3)
    assert [t.title for t in env.provider.upcoming] == ['Slow Orbit', 'Glass Harbour']


def test_an_unavailable_answer_sets_the_request_aside_and_the_line_moves(env):
    env.provider.fail_next('unavailable')
    stuck = request(env, 'a', '!sr slow orbit')
    nxt = request(env, 'b', '!sr glass harbour')
    env.step(2)
    assert state(env, stuck)['delivery_phase'] == 'set_aside' and state(env, stuck)['delivery_outcome'] == \
        'unavailable'
    assert state(env, nxt)['status'] == 'queued'
    assert env.labels()[0].short == 'Needs a look'


# Uncertain writes: observed, never resent -----------------------------------------------------

@pytest.mark.parametrize('fault', ['lost_after_write', 'lost_before_write', 'server_error', 'raise_after_write'])
def test_an_uncertain_add_is_only_ever_checked(env, fault):
    env.provider.fail_next(fault)
    rid = request(env, 'fay', '!sr static bloom')
    behind = request(env, 'gus', '!sr lighthouse radio')
    env.step()
    assert state(env, rid)['delivery_outcome'] == 'uncertain' and state(env, rid)['delivery_phase'] == \
        'add_in_flight'
    for _ in range(APPEND_CHECKS_BEFORE_QUARANTINE + 3):
        env.clock.advance(400)
        env.step()
    assert env.provider.submissions == 1                    # never sent again
    assert state(env, rid)['delivery_phase'] == 'quarantined' and state(env, rid)['observation']
    assert state(env, behind)['status'] == 'pending'        # the line waits for a person
    assert 'Needs a look' == env.labels()[0].short and any('may or may not be in' in s for s in env.statuses)


def test_after_a_restart_an_uncertain_add_is_still_not_resent(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'fay', '!sr static bloom')
    env.step()
    again = env.restart()
    try:
        for _ in range(5):
            again.clock.advance(400)
            again.step()
        assert again.provider.submissions == 1 and state(again, rid)['status'] == 'verifying'
    finally:
        again.store.close()


def test_retrying_an_uncertain_add_needs_acknowledgement_then_sends_once(env):
    env.provider.fail_next('lost_before_write')
    rid = request(env, 'fay', '!sr static bloom')
    env.step()
    with pytest.raises(Exception, match='explicit decision'):
        env.store.retry_uncertain(rid)
    assert not env.store.retry_uncertain(rid, acknowledge_duplicate_risk=True)   # still being checked
    for _ in range(4):
        env.clock.advance(31)
        env.step()
    assert state(env, rid)['delivery_phase'] == 'quarantined'
    assert env.store.retry_uncertain(rid, acknowledge_duplicate_risk=True)
    env.worker.wake(rid)
    env.step()
    assert env.provider.submissions == 2 and state(env, rid)['status'] == 'queued'


def test_marking_it_resolved_sends_nothing_and_frees_the_line(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'fay', '!sr static bloom')
    behind = request(env, 'gus', '!sr lighthouse radio')
    env.step()
    assert env.store.change(rid, 'played')
    env.step(2)
    assert env.provider.submissions == 2 and state(env, behind)['status'] == 'queued'


# Restarts at each write boundary ---------------------------------------------------------------

def test_stopped_after_the_claim_goes_back_in_line_and_is_sent_once(env):
    rid = request(env, 'a', '!sr slow orbit')
    assert env.store.claim(rid, 'synthetic', owner='old-run')  # the process stopped right here
    again = env.restart()
    try:
        again.step(2)
        # Another worker's fresh claim is left alone: it may still be about to send.
        assert state(again, rid)['delivery_phase'] == 'claimed' and again.provider.submissions == 0
        old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        again.store.conn.execute('UPDATE song_requests SET updated_at=? WHERE id=?', (old, rid))
        again.store.conn.commit()
        again.step(2)
        assert state(again, rid)['status'] == 'queued' and again.provider.submissions == 1
    finally:
        again.store.close()


def test_stopped_after_add_in_flight_is_never_sent_automatically(env):
    rid = request(env, 'a', '!sr slow orbit')
    token = env.store.claim(rid, 'synthetic')
    env.store.mark_add_in_flight(rid, token, None)           # committed; the write may or may not follow
    again = env.restart()
    try:
        for _ in range(6):
            again.clock.advance(400)
            again.step()
        assert again.provider.submissions == 0 and state(again, rid)['status'] == 'verifying'
    finally:
        again.store.close()


def test_an_accepted_request_stays_accepted_across_a_restart(env):
    rid = request(env, 'a', '!sr slow orbit')
    env.step()
    again = env.restart()
    try:
        again.step(3)
        assert state(again, rid)['delivery_outcome'] == 'accepted' and again.provider.submissions == 1
    finally:
        again.store.close()


# Concurrency, playback, switching, shutdown ---------------------------------------------------

def test_two_workers_on_one_database_never_send_a_request_twice(env):
    ids = [request(env, f'v{n}', f'!sr {q}') for n, q in enumerate(
        ('slow orbit', 'glass harbour', 'copper rain', 'paper comets', 'lighthouse radio', 'midnight ferris'))]
    other = AutoQueueService(env.store, None, lambda: True, provider_session=env.session, clock=env.clock)
    barrier = threading.Barrier(2)

    def run(worker):
        barrier.wait()
        for _ in range(40):
            worker.run_once()
    threads = [threading.Thread(target=run, args=(w,)) for w in (env.worker, other)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert env.provider.submissions == len(ids)
    assert sorted(t.ref.native_id for t in env.provider.upcoming) == sorted(
        r.track_id for r in env.store.active())


def test_played_songs_are_noticed_and_playback_is_polled_sparingly(env):
    calls = []
    real = env.provider.playback
    env.provider.playback = lambda: (calls.append(1), real())[1]
    env.step(3)
    assert not calls                                        # nothing accepted: no polling at all
    a = request(env, 'a', '!sr slow orbit')
    b = request(env, 'b', '!sr glass harbour')
    env.step(3)
    polled = len(calls)
    env.step(5)
    assert len(calls) == polled                             # at most every 15 s
    env.provider.advance()                                  # Slow Orbit starts
    env.clock.advance(16)
    env.step()
    # A matching song playing is evidence, not proof that this copy is the one playing.
    assert state(env, a)['status'] == 'queued'
    assert state(env, a)['observation']['observation'] == 'matching_track_playing'
    env.provider.advance()                                  # playback moves on to Glass Harbour
    env.clock.advance(16)
    env.step()
    assert (state(env, a)['status'], state(env, a)['delivery_phase']) == ('played', 'observed_retired')
    assert state(env, b)['status'] == 'queued'


def test_apple_mode_never_delivers_another_providers_request(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    store.add(Track('Slow Orbit', 'Juniper & Ash', track_id='syn0004', provider='synthetic'), 'v', 'n',
              cooldown_seconds=0)

    class Native:
        calls = 0

        def enqueue(self, track, first_request=False):
            Native.calls += 1
            return Delivery(True, 'ok')
    worker = AutoQueueService(store, Native(), lambda: True)
    assert worker.provider_name == 'apple_music'
    for _ in range(3):
        worker.run_once()
    assert Native.calls == 0 and store.active()[0].status == 'pending'
    from spindle.gui.data import view_requests
    view = view_requests(store.active(), native_enabled=True, background_line=False, protect_foreground=False)[0]
    assert view.key == 'held' and view.artwork_id == ''
    engine = CommandEngine(store, object(), Settings())
    engine.set_current(Track('Something Else', 'X', playing=True))
    engine.set_current(Track('Slow Orbit', 'Juniper & Ash', playing=True))   # same words, Apple Music
    assert store.active()[0].status == 'pending'
    store.close()


def test_switching_providers_waits_for_unresolved_requests(env):
    env.provider.fail_next('lost_after_write')
    rid = request(env, 'fay', '!sr static bloom')
    env.step()
    with pytest.raises(ProviderSwitchBlocked):
        env.worker.switch_provider(None)
    env.store.change(rid, 'removed')
    held = request(env, 'gus', '!sr lighthouse radio')
    env.worker.switch_provider(None)                        # back to Apple Music
    assert env.worker.provider_name == 'apple_music'
    env.step(3)
    assert state(env, held)['status'] == 'pending' and env.provider.submissions == 1
    env.worker.switch_provider(env.session)
    env.step()
    assert state(env, held)['status'] == 'queued'


def test_the_worker_thread_stops_promptly(env):
    env.worker.start()
    request(env, 'a', '!sr slow orbit')
    env.worker.stop()
    assert not env.worker.thread.is_alive()


# Activation guards ----------------------------------------------------------------------------

def _synthetic(provider):
    return demo.synthetic_profile(), ProviderCatalog(provider, 'Synthetic'), provider


def test_apple_music_is_the_default_everywhere(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    assert CommandEngine(store, object(), Settings()).session.profile is APPLE_PROFILE
    assert AutoQueueService(store, None, lambda: True).session is None
    store.close()
    ui = (ROOT / 'spindle' / 'ui.py').read_text(encoding='utf-8')
    # The window builds an Apple Music session and nothing else; it never names another provider.
    assert 'ProviderSession.apple(' in ui and 'ProviderSession.synthetic' not in ui
    assert 'fake' not in ui.lower() and 'synthetic' not in ui.lower()


def test_a_synthetic_session_needs_an_explicit_request():
    p = FakeProvider()
    with pytest.raises(ProviderActivationRefused):
        ProviderSession.synthetic(*_synthetic(p))
    assert ProviderSession.synthetic(*_synthetic(p), allow_synthetic=True).allowed


def test_a_packaged_build_refuses_the_synthetic_provider(monkeypatch, tmp_path):
    p = FakeProvider()
    session = ProviderSession.synthetic(*_synthetic(p), allow_synthetic=True)
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    with pytest.raises(ProviderActivationRefused):
        ProviderSession.synthetic(*_synthetic(p), allow_synthetic=True)
    with pytest.raises(StoreMigrationError):        # nor can it keep synthetic requests
        QueueStore(tmp_path / 'other.db', providers=DEV)
    with pytest.raises(ProviderActivationRefused):
        CommandEngine(store, None, Settings(), provider_session=session)
    with pytest.raises(ProviderActivationRefused):
        AutoQueueService(store, None, lambda: True, provider_session=session)
    store.close()


def test_a_hand_made_session_or_another_provider_is_refused(tmp_path):
    p = FakeProvider()
    store = QueueStore(tmp_path / 'requests.db', providers=DEV)
    hand_made = ProviderSession(demo.synthetic_profile(), ProviderCatalog(p, 'Synthetic'), p)
    with pytest.raises(ProviderActivationRefused):
        CommandEngine(store, None, Settings(), provider_session=hand_made)
    other = ProviderProfile(ProviderId('other_music'), 'Other', ALL_CAPABILITIES, synthetic=True)
    with pytest.raises(ProviderActivationRefused):
        ProviderSession.synthetic(other, ProviderCatalog(p, 'Other'), FakeProvider(ProviderId('other_music')),
                                  allow_synthetic=True)
    store.close()


def test_the_synthetic_provider_is_excluded_from_packaged_builds():
    build = (ROOT / 'tools' / 'build_candidate.py').read_text(encoding='utf-8')
    assert "EXCLUDE = ['spindle.providers.fake']" in build
    for path in [ROOT / 'app.py', *sorted((ROOT / 'spindle').rglob('*.py'))]:
        if path.name == 'fake.py':
            continue
        source = path.read_text(encoding='utf-8')
        assert 'providers.fake' not in source and 'from .fake' not in source, path


def test_the_demo_runs_from_start_to_finish(tmp_path, capsys):
    opened = []
    try:
        demo.demo(tmp_path, opened)
    finally:
        for e in opened:
            e.worker.stop()
            e.store.close()
    out = capsys.readouterr().out
    assert 'never resent (submissions 5 -> 6)' in out and 'needs an explicit decision' in out
    assert 'not from Synthetic test provider' in out and 'The line moves again' in out
