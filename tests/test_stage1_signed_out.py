"""Stage 1, A6 (F-11): while Spotify is signed out the worker sends nothing, claims nothing, counts
no failures and says so once; a real sign-in lets waiting requests go at once. Simulated Spotify only."""
from __future__ import annotations

import threading

from test_v090_spotify import spotify_window  # noqa: F401  (fixture)


def _spotify_with_a_waiting_request(w, made):
    music = w.music
    music.set_client_id('0123456789ABCDEF0123456789ABCDEF')
    made['account']._sign_in(threading.Event())
    assert music.switch_to('spotify')[0]
    assert 'received' in w.engine.handle('ada', 'ada', '!sr slow orbit')
    return made['account']


def _state(w):
    return [(r.status, r.delivery_phase or '') for r in w.store.active('spotify')]


def test_signed_out_nothing_is_claimed_sent_or_counted_and_it_is_said_once(spotify_window):
    w, made, pump = spotify_window
    account = _spotify_with_a_waiting_request(w, made)
    account.auth.unlink()                                   # the sign-in is gone; Spotify stays chosen
    assert account.connection() == 'signed_out'
    statuses, changes = [], []
    w.auto_queue.on_status = statuses.append
    real_claim = w.store.claim
    w.store.claim = lambda *a, **k: changes.append('claim') or real_claim(*a, **k)
    for _ in range(25):
        w.auto_queue.next_retry.clear()
        w.auto_queue.run_once()
    assert changes == [] and made['api'].adds == 0
    assert _state(w) == [('pending', '')]
    assert w.auto_queue.failure_count == {}
    said = [s for s in statuses if 'not signed in to Spotify' in s]
    assert len(said) == 1 and '1 request waits' in said[0]


def test_a_manual_check_while_signed_out_reads_nothing_and_says_so(spotify_window):
    w, made, pump = spotify_window
    account = _spotify_with_a_waiting_request(w, made)
    account.auth.unlink()
    statuses = []
    w.auto_queue.on_status = statuses.append
    w.auto_queue._manual_checks.append(1)
    reads_before = made['api'].calls if hasattr(made['api'], 'calls') else None
    w.auto_queue.run_once()
    assert any('was not checked' in s and 'Nothing was read' in s for s in statuses)
    if reads_before is not None:
        assert made['api'].calls == reads_before


def test_the_same_sign_in_coming_back_sends_the_waiting_request_at_once(spotify_window, monkeypatch):
    w, made, pump = spotify_window
    account = _spotify_with_a_waiting_request(w, made)
    state = {'connection': 'signed_out'}          # e.g. the saved sign-in not usable yet after a restart
    monkeypatch.setattr(account, 'connection', lambda: state['connection'])
    w.auto_queue.run_once()
    rid = w.store.active('spotify')[0].id
    w.auto_queue.next_retry[rid] = w.auto_queue.clock() + 3600            # a wait left over from before
    state['connection'] = 'connected'
    w.auto_queue.run_once()
    assert made['api'].adds == 1                                          # at once: the leftover wait dropped
    assert _state(w)[0][0] in ('verifying', 'queued')


def test_a_different_sign_in_still_never_sends_a_request_taken_under_the_old_one(spotify_window):
    w, made, pump = spotify_window
    account = _spotify_with_a_waiting_request(w, made)
    account.auth.unlink()
    w.auto_queue.run_once()
    account._sign_in(threading.Event())           # a new sign-in has a new id
    w.auto_queue.run_once()
    assert made['api'].adds == 0 and _state(w) == [('pending', 'set_aside')]


def test_after_a_restart_while_signed_out_the_request_still_just_waits(spotify_window):
    from spindle.auto_queue import AutoQueueService
    w, made, pump = spotify_window
    account = _spotify_with_a_waiting_request(w, made)
    account.auth.unlink()
    fresh = AutoQueueService(w.store, None, lambda: True, provider_session=w.auto_queue.session)
    statuses = []
    fresh.on_status = statuses.append
    for _ in range(5):
        fresh.run_once()
    assert _state(w) == [('pending', '')] and made['api'].adds == 0 and fresh.failure_count == {}
    assert sum('not signed in to Spotify' in s for s in statuses) == 1
