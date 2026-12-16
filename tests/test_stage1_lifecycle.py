"""Stage 1, A3 (F-04 / F-14): bounded caches and worker memory, closed connections, reused widgets.

Everything here is synthetic: invented image bytes, a fake clock, an in-memory store. No network.
"""
from __future__ import annotations


import pytest

from spindle.auto_queue import AutoQueueService
from spindle.models import Track
from spindle.providers.spotify import covers as covers_mod
from spindle.providers.spotify.covers import SpotifyCovers
from spindle.providers.spotify.transport import RequestsTransport, TransportError
from spindle.queue_store import QueueStore


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _drain(covers, n_events, timeout=3.0):
    """Wait until the fetch thread has answered ``n_events`` times (fetched or failed)."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        stats = covers.stats()
        if stats['fetches'] >= n_events and stats['pending'] == 0:
            return
        time.sleep(0.005)
    raise AssertionError(f'fetch thread did not settle: {covers.stats()}')


# --- F-14: a failed cover is tried again later, never poisoned for the run -------------------------------

def test_a_failed_cover_is_tried_again_after_the_retry_time():
    clock = Clock()
    answers = [b'', b'IMG']
    covers = SpotifyCovers(lambda url: answers.pop(0), clock=clock)
    covers.remember('t1', 'https://i.scdn.co/image/a')
    assert covers.get('t1') is None
    _drain(covers, 1)
    assert covers.stats()['failed'] == 1
    assert covers.get('t1') is None and covers.stats()['fetches'] == 1        # not asked again yet
    clock.now += covers_mod.FAILED_RETRY_SECONDS + 1
    assert covers.get('t1') is None                                         # tried again now
    _drain(covers, 2)
    assert covers.get('t1') == b'IMG' and covers.stats()['failed'] == 0
    covers.stop()


def test_a_429_wait_longer_than_the_retry_time_is_respected():
    clock = Clock()
    covers = SpotifyCovers(lambda url: b'', clock=clock, wait_hint=lambda: 900.0)
    covers.remember('t1', 'https://i.scdn.co/image/a')
    covers.get('t1')
    _drain(covers, 1)
    clock.now += covers_mod.FAILED_RETRY_SECONDS + 1
    covers.get('t1')
    assert covers.stats()['fetches'] == 1                                   # Spotify said wait 900 s
    clock.now += 900
    covers.get('t1')
    _drain(covers, 2)
    covers.stop()


def test_the_failure_list_and_cover_bytes_are_bounded(monkeypatch):
    monkeypatch.setattr(covers_mod, 'MAX_FAILED', 5)
    monkeypatch.setattr(covers_mod, 'MAX_COVER_BYTES', 10)
    clock = Clock()
    covers = SpotifyCovers(lambda url: b'' if 'bad' in url else b'1234', clock=clock)
    for n in range(12):
        covers.remember(f'bad{n}', f'https://i.scdn.co/image/bad{n}')
        covers.get(f'bad{n}')
    _drain(covers, 12)
    assert covers.stats()['failed'] == 5
    for n in range(6):
        covers.remember(f'ok{n}', f'https://i.scdn.co/image/ok{n}')
        covers.get(f'ok{n}')
    _drain(covers, 18)
    stats = covers.stats()
    assert stats['bytes'] <= 10 and stats['covers'] == 2                     # oldest went first
    assert covers.get('ok5') == b'1234' and covers.get('ok0') is None
    covers.stop()


def test_clear_still_empties_everything_including_bytes():
    covers = SpotifyCovers(lambda url: b'xyz')
    covers.remember('t1', 'https://i.scdn.co/image/a')
    covers.get('t1')
    _drain(covers, 1)
    covers.clear()
    assert covers.stats() == {'urls': 0, 'covers': 0, 'bytes': 0, 'failed': 0, 'pending': 0, 'fetches': 1,
                              'failures': 0}
    covers.stop()


# --- F-04: the Spotify HTTP session is closed with its account ---------------------------------------

class FakeSession:
    def __init__(self):
        self.closed = 0
        self.trust_env = True

    def close(self):
        self.closed += 1

    def request(self, *a, **kw):            # pragma: no cover - must never be reached after close
        raise AssertionError('a request went out through a closed transport')


def test_a_closed_transport_sends_nothing_and_says_so():
    session = FakeSession()
    transport = RequestsTransport(session=session)
    transport.close()
    assert session.closed == 1
    with pytest.raises(TransportError) as caught:
        transport.request('GET', 'https://api.spotify.com/v1/me', {})
    assert caught.value.sent is False                                      # never taken for a lost write


def test_closing_a_spotify_account_closes_its_connections():
    from tools import spotify_sim
    acct, _api = spotify_sim.account()
    closed = []
    acct.transport.close = lambda: closed.append(True)
    acct.close()
    assert closed == [True]


# --- F-04: the delivery worker forgets requests that are no longer live -------------------------------

def test_the_worker_forgets_finished_requests_and_keeps_live_ones(tmp_path):
    store = QueueStore(tmp_path / 'queue.db')
    clock = Clock()
    worker = AutoQueueService(store, None, lambda: False, clock=clock)
    try:
        live, _ = store.add(Track('Live', 'A', track_id='101'), 'v1', 'v1', cooldown_seconds=0)
        done, _ = store.add(Track('Done', 'B', track_id='102'), 'v2', 'v2', cooldown_seconds=0)
        assert store.owner_mark_played(done)
        for table in worker._per_request_tables():
            table[live] = 'kept'
            table[done] = 'gone'
            table[999] = 'gone'                                           # never existed
        worker._manual_checks[:] = [done, live]
        worker._prune_memory()
        assert all(set(t) == {live} for t in worker._per_request_tables())
        assert worker._manual_checks == [live]
        # Not again until PRUNE_SECONDS later, however often the loop turns.
        worker._observed[done] = 'x'
        worker._prune_memory()
        assert done in worker._observed
        clock.now += 61
        worker._prune_memory()
        assert done not in worker._observed
        assert sum(worker.memory_sizes().values()) == len(worker._per_request_tables())
    finally:
        store.close()


def test_pruning_never_runs_during_an_attempt(tmp_path):
    store = QueueStore(tmp_path / 'queue.db')
    worker = AutoQueueService(store, None, lambda: False, clock=Clock())
    try:
        worker._observed[42] = 'x'
        with worker._attempt_lock:
            worker._prune_memory()
        assert 42 in worker._observed
    finally:
        store.close()


# --- F-04: the activity feed reuses its lines ------------------------------------------------------

def test_the_activity_feed_reuses_its_lines(apple_window, qapp):
    page = apple_window.now_page
    page.set_activity([('20:00', 'one', 'info')])
    first = list(page._activity_lines)
    for n in range(50):
        page.set_activity([(f'20:{n:02d}', f'message {n}', 'info'), ('19:59', 'older', 'confirmed')])
    assert page._activity_lines == first                                    # the same four widgets
    shown = [line for line in page._activity_lines if not line.isHidden()]
    assert [line.message for line in shown] == ['message 49', 'older']
    page.set_activity([])
    assert not page._activity_empty.isHidden() and all(line.isHidden() for line in page._activity_lines)


from test_stage3_ui import apple_window, pump  # noqa: E402,F401  (fixture)
