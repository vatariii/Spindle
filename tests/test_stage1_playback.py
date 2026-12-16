"""Stage 1 (A5, findings F-08 and F-10): one reader of Spotify playback, an adaptive pace, one
shared Retry-After pause, and one long-lived Spotify loop per monitor.

Everything runs against the offline simulator (tools/spotify_sim.py) with invented songs and a fake
clock: nothing reaches the network or Spotify, and the sign-in lives in memory only. The monitor is
driven one pass at a time (``PlaybackMonitor(threaded=False).step()``) so call counts are exact; only
the loop-thread test uses a real thread, and it waits on events, never on fixed sleeps.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

import spotify_sim  # noqa: E402

from spindle.auto_queue import AutoQueueService  # noqa: E402
from spindle.catalog import CatalogUnavailable  # noqa: E402
from spindle.commands import CommandEngine  # noqa: E402
from spindle.media_monitor import (SPOTIFY_IDLE_SECONDS, SPOTIFY_POLL_SECONDS,  # noqa: E402
                                   PlaybackMonitor)
from spindle.providers.contracts import SPOTIFY, PlaybackSnapshot, Provenance  # noqa: E402
from spindle.providers.playback_feed import MAX_PENDING  # noqa: E402
from spindle.providers.session import ProviderSession  # noqa: E402
from spindle.providers.spotify import parse  # noqa: E402
from spindle.queue_store import QueueStore  # noqa: E402
from spindle.settings import Settings  # noqa: E402

PLAYER = '/v1/me/player'
QUEUE = '/v1/me/player/queue'
SEARCH = '/v1/search'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class _SilentApple:
    async def run(self):
        pass

    def stop(self):
        pass


class World:
    """A signed-in simulated Spotify, the real engine, worker and store, and a step-driven monitor."""

    def __init__(self, tmp_path, *, monitor=True):
        self.clock = Clock()
        self.api = spotify_sim.FakeSpotifyAPI(clock=self.clock)
        self.account, _ = spotify_sim.account(self.api)
        self.account._sign_in(threading.Event())         # the sign-in thread's work, inline
        assert self.account.connection() == 'connected', self.account.last_message
        pause = self.account.client.pause                 # one Pause: client, token endpoint and covers
        pause.clock, pause.rng = self.clock, (lambda a, b: 0.0)
        self.session = ProviderSession.spotify(self.account)
        self.store = QueueStore(tmp_path / 'requests.db')
        self.statuses = []
        self.engine = CommandEngine(self.store, None, Settings(cooldown_seconds=0, max_per_viewer=5),
                                    provider_session=self.session, on_status=self.statuses.append)
        self.worker = AutoQueueService(self.store, None, lambda: True, on_status=self.statuses.append,
                                       provider_session=self.session, clock=self.clock)
        self.engine.deferred_native_delivery = True
        self.engine.on_request_accepted = self.worker.wake
        self.tracks, self.details = [], []
        self.monitor = None
        if monitor:
            self.monitor = PlaybackMonitor(lambda t, session=None: self.tracks.append(t), lambda s: None,
                                           lambda d, session=None: self.details.append(d),
                                           apple=_SilentApple(), clock=self.clock, threaded=False)
            self.monitor.follow(self.session)
        self.next_read = self.clock.now

    def chat(self, user, text):
        return self.engine.handle(user.lower(), user, text)

    def request(self, user, text):
        reply = self.chat(user, text)
        assert 'received' in reply, reply
        return int(reply.split('#')[1].split()[0])

    def reads(self) -> int:
        return self.api.count('GET', PLAYER)

    def run(self, seconds: float, tick: float = 1.0, playback_moves: bool = True) -> None:
        """Simulated time: the monitor reads when its wait is over or something woke it, the worker
        steps every ``tick`` seconds (as its own loop would), and the simulated player moves on."""
        end = self.clock.now + seconds
        while self.clock.now < end - 1e-9:
            if self.monitor is not None and (self.monitor._wake.is_set() or self.clock.now >= self.next_read - 1e-9):
                self.monitor._wake.clear()
                wait = self.monitor.step()
                self.next_read = self.clock.now + (wait if wait is not None else float('inf'))
            self.worker.run_once()
            if self.monitor is not None and self.monitor._wake.is_set():
                continue                # woken by the worker (a request now waiting): read at once
            step = max(0.001, min(tick, self.next_read - self.clock.now, end - self.clock.now))
            self.clock.advance(step)
            if playback_moves:
                self.api.advance(int(step * 1000))

    def close(self):
        self.worker.stop()
        if self.monitor is not None:
            self.monitor.stop()
        self.account.close()
        self.store.close()


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.close()


def _long_queue(api):
    """Keep the simulated player busy: every invented song queued, twice."""
    api.queue = [spotify_sim.track_id(n) for n in range(2, 13)] * 2


def _snapshot(api, tid, progress_ms, playing=True, at=0.0):
    item = parse.track(api.tracks[tid], Provenance.PLAYBACK)
    return PlaybackSnapshot(SPOTIFY, at, item, playing, progress_ms)


# One read, two readers ----------------------------------------------------------------------

def test_one_playback_read_per_cycle_serves_the_window_and_the_worker(world):
    world.api.queue = [spotify_sim.track_id(2)]          # Paper Comets playing, Glass Harbour next
    rid = world.request('ada', '!sr tin moon')          # added after them: starts at about 388 s
    world.run(2)
    assert world.store.delivery_state(rid)['status'] == 'queued'
    world.api.queue.extend(spotify_sim.track_id(n) for n in (3, 4, 5))     # the listener queues more
    reads_before = world.reads()
    world.run(600)                                       # ten simulated minutes, music playing
    reads = world.reads() - reads_before
    # The monitor's 4 s pace alone: about 150 reads, not 150 + 40 (the worker's own 15 s reads).
    assert 148 <= reads <= 152, reads
    assert world.worker.fallback_reads == 0
    assert world.session.feed.published == world.reads()     # every read was published, once
    assert world.tracks and world.details                    # the window got them too
    # The worker used the monitor's reads as evidence: Tin Moon was seen playing, then playback
    # moved on, so it left the live list as "seen playing", never as proof that it played.
    world.run(30)                                        # Tin Moon ends at about 609 s
    state = world.store.delivery_state(rid)
    assert state['observation']['observation'] == 'matching_track_playing', state
    assert state['status'] != 'queued' and 'cannot tell' in state['last_reason'], state
    assert any('Matching track observed playing' in s for s in world.statuses)
    print(f'\nactive 600 s: {reads} GET /v1/me/player, worker own reads {world.worker.fallback_reads}')


def test_without_a_monitor_the_worker_still_reads_for_itself(tmp_path):
    w = World(tmp_path, monitor=False)
    try:
        _long_queue(w.api)
        w.request('ada', '!sr tin moon')
        w.run(600)
        # The separate fallback: only the worker reads, at its own 15 s pace while a request is accepted.
        assert 38 <= w.worker.fallback_reads <= 42 and w.reads() == w.worker.fallback_reads
        print(f"\nno monitor, 600 s: {w.reads()} GET /v1/me/player, all by the worker")
    finally:
        w.close()


# Pace -------------------------------------------------------------------------------------------

def test_idle_reads_every_15_seconds_and_active_every_4(world):
    world.api.playing = False                            # a song loaded but paused; nothing waiting
    world.run(600)
    idle = world.reads()
    assert 40 <= idle <= 41, idle                        # 600 / 15, plus the first read
    world.api.playing = True
    _long_queue(world.api)
    before = world.reads()
    world.run(600)
    active = world.reads() - before
    assert 148 <= active <= 152, active                  # 600 / 4 once the music plays
    print(f'\nidle 600 s: {idle} reads; playing 600 s: {active} reads')
    assert SPOTIFY_IDLE_SECONDS == 15.0 and SPOTIFY_POLL_SECONDS == 4.0


def test_a_new_request_wakes_the_monitor_and_keeps_the_fast_pace(world):
    world.api.playing = False
    world.api.device = False                             # no device: the add will be refused, the request waits
    world.run(31)
    assert world.next_read - world.clock.now > 10        # idle pace
    assert not world.monitor._wake.is_set()
    world.request('ada', '!sr tin moon')
    world.worker.run_once()
    assert world.session.feed.demand and world.monitor._wake.is_set()    # woken at once
    before = world.reads()
    world.run(120)
    assert 29 <= world.reads() - before <= 32           # a request waiting: about every 4 s


def test_no_reads_while_signed_out_and_a_sign_in_wakes_the_reader(world):
    world.run(10)
    world.account.disconnect()
    assert world.monitor._wake.is_set()                  # the sign-in change woke the reader
    before = dict(world.api.requests)
    world.run(600)
    assert world.api.requests == before                  # ten minutes signed out: not one call
    world.account._sign_in(threading.Event())
    assert world.monitor._wake.is_set()
    reads = world.reads()
    world.run(1)
    assert world.reads() == reads + 1                    # read at once after signing in


def test_no_reads_while_another_provider_is_active(world):
    world.run(10)
    apple = ProviderSession.apple(None)
    world.worker.switch_provider(None)                   # the app switched to Apple Music
    world.monitor.follow(apple)
    assert not world.session.feed.has_publisher
    before = dict(world.api.requests)
    world.run(600)
    assert world.api.requests == before
    world.worker.switch_provider(world.session)
    world.monitor.follow(world.session)
    reads = world.reads()
    world.run(1)
    assert world.reads() == reads + 1


# One shared pause -------------------------------------------------------------------------------

def test_a_429_from_search_pauses_the_session_and_blocks_adds_and_reads_until_it_ends(world):
    world.run(5)
    rid = world.request('ada', '!sr glass harbour')      # taken; not sent yet
    world.api.fail_next('rate_limited')                  # Spotify answers the next search 429, Retry-After 3
    reply = world.chat('bo', '!sr copper rain')
    assert 'slow down' in reply.lower()
    assert world.api.count('GET', SEARCH) == 2           # the refused search was not tried again early
    assert world.session.paused_for(world.clock) == pytest.approx(3.0)
    assert 'slow down' in world.worker.health()['pause_reason']
    calls = dict(world.api.requests)
    world.monitor._wake.set()                            # even a wake does not read during the pause
    for _ in range(5):
        wait = world.monitor.step()
        world.worker.run_once()
    assert wait == pytest.approx(3.0)                    # the reader sleeps until the pause ends
    # The same pause holds every other path: another search, a cover, and the token endpoint.
    with pytest.raises(CatalogUnavailable):
        world.session.catalog.best('tin moon')           # refused here, before anything is sent
    assert world.account.client.image('https://i.scdn.co/image/sim0003') == b''
    assert world.account.auth.pause is world.session.limiter is world.account.client.pause
    assert world.api.requests == calls                   # no add, no queue read, no playback read, no search
    assert world.store.delivery_state(rid)['status'] == 'pending'
    world.clock.advance(3.01)
    world.run(2)
    assert world.store.delivery_state(rid)['status'] == 'queued'
    assert world.api.count('POST', QUEUE) == 1 and world.api.early_calls == 0


def test_a_call_already_in_flight_when_a_429_arrives_finishes_and_is_never_sent_again(world):
    world.run(5)
    rid = world.request('ada', '!sr glass harbour')
    real = world.account.transport.handler
    hit = []

    def handler(method, url, headers, data=None, params=None):
        if method == 'POST' and not hit:
            # While the add is on its way, a search elsewhere is told to wait.
            hit.append(True)
            world.api.fail_next('rate_limited')
            assert 'slow down' in world.chat('bo', '!sr copper rain').lower()
        return real(method, url, headers, data, params)
    world.account.transport.handler = handler
    world.worker.run_once()
    assert hit and world.session.paused_for(world.clock) > 0
    state = world.store.delivery_state(rid)
    assert state['status'] == 'queued' and state['attempts'] == 1      # it finished: accepted
    tid = spotify_sim.track_id(2)
    assert world.api.landed == {tid: 1} and world.api.count('POST', QUEUE) == 1
    calls = dict(world.api.requests)
    for _ in range(5):
        world.worker.run_once()
        world.monitor.step()
    assert world.api.requests == calls                   # nothing new while the pause lasts
    world.clock.advance(3.01)
    world.run(30)
    assert world.api.landed == {tid: 1} and world.api.count('POST', QUEUE) == 1     # never resent


def test_an_uncertain_add_during_a_pause_is_only_ever_checked(world):
    world.run(5)
    rid = world.request('ada', '!sr glass harbour')
    world.api.fail_next('lost_after_write')
    world.worker.run_once()
    assert world.store.delivery_state(rid)['status'] == 'verifying'
    world.api.fail_next('rate_limited')
    world.chat('bo', '!sr copper rain')                  # a 429 from search during the check window
    world.run(120)
    assert world.api.count('POST', QUEUE) == 1 and world.api.landed == {spotify_sim.track_id(2): 1}


# F-10: one long-lived loop -------------------------------------------------------------------------

def test_rapid_switches_leave_exactly_one_loop_that_resumes_and_stop_ends_it(tmp_path):
    w = World(tmp_path, monitor=False)
    w.account.client.pause.clock = __import__('time').monotonic        # a real clock for the real thread
    read = threading.Event()
    monitor = PlaybackMonitor(lambda *a, **k: None, lambda s: None, lambda d, session=None: read.set(),
                              apple=_SilentApple())
    apple = ProviderSession.apple(None)
    try:
        before = sum(t.name == 'SpotifyPlayback' for t in threading.enumerate())
        for _ in range(50):
            monitor.follow(w.session)
            monitor.follow(apple)
        assert monitor.loops_started == 1 and monitor._thread.is_alive()
        assert sum(t.name == 'SpotifyPlayback' for t in threading.enumerate()) == before + 1
        read.clear()
        monitor.follow(w.session)
        assert read.wait(5), 'the loop did not resume after the last switch'
        assert monitor.loops_started == 1
        thread = monitor._thread
        monitor.follow(apple)
        monitor.stop()
        thread.join(5)
        assert not thread.is_alive()
        assert sum(t.name == 'SpotifyPlayback' for t in threading.enumerate()) == before
        assert not w.session.feed.has_publisher
    finally:
        monitor.stop()
        w.close()


def test_a_read_that_spans_a_switch_away_and_back_is_dropped(world):
    world.run(5)
    published = world.session.feed.published
    tracks = len(world.tracks)
    provider = world.session.provider
    real = provider.playback
    apple = ProviderSession.apple(None)

    def switching_read():
        world.monitor.follow(apple)                      # Spotify -> Apple Music -> Spotify mid-read
        world.monitor.follow(world.session)
        return real()
    provider.playback = switching_read
    try:
        world.monitor.step()
    finally:
        provider.playback = real
    assert world.session.feed.published == published     # the stale read reached neither reader
    assert all(t is None for t in world.tracks[tracks:])     # only follow()'s own "nothing yet" reports
    world.monitor.step()
    assert world.session.feed.published == published + 1


def test_a_monitor_step_reads_nothing_while_apple_music_is_followed(world):
    world.monitor.follow(ProviderSession.apple(None))
    before = dict(world.api.requests)
    for _ in range(10):
        assert world.monitor.step() is None
    assert world.api.requests == before


# Evidence only from fresh observations ----------------------------------------------------------------

def _accepted_not_playing(world, query='!sr tin moon'):
    """A request accepted while its song was not playing (so its start would count)."""
    world.api.playing = False
    rid = world.request('ada', query)
    world.worker.run_once()
    state = world.store.delivery_state(rid)
    assert state['status'] == 'queued' and state['observation']['playing_same'] is False
    return rid


def test_stale_out_of_order_and_duplicate_observations_are_never_evidence(world):
    rid = _accepted_not_playing(world)
    tin = spotify_sim.track_id(12)
    feed = world.session.feed
    other = ProviderSession.spotify(world.account)       # another session for the same account
    sign_in = world.session.sign_in_id()
    t = world.clock.now
    gen = world.monitor._generation
    # A valid read of another song first, so the comparisons below have something to be later than.
    feed.publish(world.session, sign_in, gen, t, _snapshot(world.api, spotify_sim.track_id(1), 1000))
    stale = [
        (other, sign_in, gen, t + 1),                    # another session
        (world.session, 'someone-else', gen, t + 2),     # another sign-in
        (world.session, sign_in, gen - 1, t + 3),        # an older follow generation
        (world.session, sign_in, gen, t - 5),            # older than the last applied: out of order
        (world.session, sign_in, gen, t),                # the same moment again: a duplicate
    ]
    for session, sign, generation, at in stale:
        feed.publish(session, sign, generation, at, _snapshot(world.api, tin, 2000))
    world.worker.run_once()
    assert world.worker.stale_observations == 5
    state = world.store.delivery_state(rid)
    assert state['observation']['observation'] != 'matching_track_playing' and state['status'] == 'queued'
    # A fresh one counts, as evidence only: still not played.
    feed.publish(world.session, sign_in, gen, t + 10, _snapshot(world.api, tin, 2000))
    world.worker.run_once()
    state = world.store.delivery_state(rid)
    assert state['observation']['observation'] == 'matching_track_playing' and state['status'] == 'queued'


def _restart_world(tmp_path, gap: bool):
    w = World(tmp_path)
    tin = spotify_sim.track_id(12)
    w.api.play(tin)                                      # Tin Moon is already playing when it is requested
    w.api.position = 150000
    rid = w.request('ada', '!sr tin moon')
    w.worker.run_once()
    assert w.store.delivery_state(rid)['observation']['playing_same'] is True
    feed, sign_in, gen = w.session.feed, w.session.sign_in_id(), w.monitor._generation
    t = w.clock.now + 1
    feed.publish(w.session, sign_in, gen, t, _snapshot(w.api, tin, 215000))      # 6 s from its end
    w.worker.run_once()
    if gap:
        # More observations than the feed keeps arrive before the worker looks: some are missing.
        for k in range(MAX_PENDING + 8):
            feed.publish(w.session, sign_in, gen, t + 10 + k, _snapshot(w.api, tin, 2000 + 1000 * k))
    else:
        feed.publish(w.session, sign_in, gen, t + 10, _snapshot(w.api, tin, 2000))
    w.worker.run_once()
    return w, rid


@pytest.mark.parametrize('gap', [False, True])
def test_missing_observations_never_make_a_restart(tmp_path, gap):
    w, rid = _restart_world(tmp_path, gap)
    try:
        seen = w.store.delivery_state(rid)['observation']
        if gap:
            # Across missing reads the same song starting over is not compared: no evidence.
            assert seen['observation'] != 'matching_track_playing'
        else:
            # Two consecutive reads: a possible new play, kept as matching evidence, never as played.
            assert seen['observation'] == 'matching_track_playing' and seen['occurrence'] == 'restart_or_seek'
        assert w.store.delivery_state(rid)['status'] == 'queued'
    finally:
        w.close()
