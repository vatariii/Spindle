"""B2: a request that can never be delivered no longer blocks every request behind it (RC2).

A permanent failure (Apple Music's search on this PC never shows the exact
recording, or the title and artist are too long to search) used to be retried
forever while every later request waited. After three such failures, at least
a minute apart, the request is set aside as "Needs a look" and the line moves
on in its original order. Transient failures keep the existing retry policy,
and an Add that may have reached Apple Music stays verification-only.
"""
import time

import pytest

from spindle import auto_queue as aq
from spindle.auto_queue import AutoQueueService
from spindle.commands import CommandEngine
from spindle.gui.data import view_requests
from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.queue_store import QueueStore
from spindle.settings import Settings
from spindle.uia2 import backend as b
from spindle.uia2 import matching as m
from tests.test_uia2_backend import SONG, FakeBackend, gate_ok, q

GONE = Track('Region Locked Song', 'Somebody', 'Elsewhere', 200000, 'id-gone', 'https://music.apple.com/us/song/x/1')
NEXT = Track('Next Song', 'Artist Two', 'B', 200000, 'id-next', 'https://music.apple.com/us/song/y/2')
LAST = Track('Last Song', 'Artist Three', 'C', 200000, 'id-last', 'https://music.apple.com/us/song/z/3')
NOT_FOUND = 'Apple Music search did not show an exact match for this song, so nothing was added.'


class Legacy:
    """Game-safe path: one Add per call, scripted per title."""

    def __init__(self, script):
        self.script = script       # title -> list of Delivery (last one repeats)
        self.calls = []

    def enqueue(self, track, first_request=False):
        self.calls.append(track.title)
        outcomes = self.script.get(track.title, [Delivery(True, 'Verified.')])
        return outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]

    def check_present(self, track):
        return Delivery(False, 'Track not yet visible in Apple Music Playing Next.')


def worker(store, native, **kw):
    service = AutoQueueService(store, native, lambda: True, kw.pop('events', []).append,
                               retry_seconds=0.001, max_retry_seconds=0.002, **kw)
    service._wait = lambda seconds: None        # decisions only; no real waiting in these tests
    return service


def run_until(service, predicate, limit=400):
    for _ in range(limit):
        if predicate():
            return True
        service.next_retry.clear()          # as if each retry's wait had passed
        service._deliver_one()
    return predicate()


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(aq, 'PERMANENT_RETRY_SECONDS', 0.0)


def add(store, track, viewer):
    return store.add(track, viewer, viewer, cooldown_seconds=0)[0]


def test_three_permanent_failures_set_a_request_aside_and_the_line_moves_on(tmp_path, fast):
    store = QueueStore(tmp_path / 'q.db')
    native = Legacy({GONE.title: [Delivery(False, NOT_FOUND, permanent=True)]})
    gone, nxt, last = add(store, GONE, 'a'), add(store, NEXT, 'b'), add(store, LAST, 'c')
    service = worker(store, native)
    assert run_until(service, lambda: len(store.queued()) == 2)
    assert native.calls == [GONE.title] * 3 + [NEXT.title, LAST.title]      # original relative order
    state = store.delivery_state(gone)
    assert state['status'] == 'pending' and state['delivery_phase'] == 'set_aside'
    assert 'exact match' in state['last_reason']
    assert [r.id for r in store.queued()] == [nxt, last]
    store.close()


def test_permanent_failures_must_be_spread_out_before_a_request_is_set_aside(tmp_path):
    assert aq.PERMANENT_FAILURE_LIMIT == 3 and aq.PERMANENT_RETRY_SECONDS >= 60
    store = QueueStore(tmp_path / 'q.db')
    gone = add(store, GONE, 'a')
    service = worker(store, Legacy({GONE.title: [Delivery(False, NOT_FOUND, permanent=True)]}))
    service._deliver_one()
    assert service.next_retry[gone] - time.monotonic() > 55        # the next try waits at least a minute
    store.close()


def test_transient_failures_keep_retrying_and_never_set_a_request_aside(tmp_path, fast):
    store = QueueStore(tmp_path / 'q.db')
    reasons = ['You switched windows during the attempt, so it stopped safely.',
               'Apple Music did not show its search box, so nothing was added.',
               'Open the official Apple Music Windows app before enabling native queue sync.',
               'Playing Next could not be read reliably.']
    native = Legacy({GONE.title: [Delivery(False, r) for r in reasons * 5]})
    gone = add(store, GONE, 'a')
    add(store, NEXT, 'b')
    service = worker(store, native)
    run_until(service, lambda: False, limit=40)
    assert store.delivery_state(gone)['delivery_phase'] == ''
    assert NEXT.title not in native.calls                      # FIFO unchanged for transient trouble
    store.close()


def test_only_permanent_failures_count_toward_setting_aside(tmp_path, fast):
    store = QueueStore(tmp_path / 'q.db')
    perm, temp = Delivery(False, NOT_FOUND, permanent=True), Delivery(False, 'Apple Music was busy.')
    native = Legacy({GONE.title: [perm, temp, temp, perm, temp, perm]})
    gone = add(store, GONE, 'a')
    service = worker(store, native)
    assert run_until(service, lambda: store.delivery_state(gone)['delivery_phase'] == 'set_aside')
    assert native.calls == [GONE.title] * 6
    store.close()


def test_an_uncertain_add_is_never_counted_and_stays_verification_only(tmp_path, fast):
    store = QueueStore(tmp_path / 'q.db')
    native = Legacy({GONE.title: [Delivery(False, 'Apple Music may have accepted it.', uncertain=True,
                                           permanent=True)]})
    gone = add(store, GONE, 'a')
    add(store, NEXT, 'b')
    service = worker(store, native)
    run_until(service, lambda: False, limit=30)
    state = store.delivery_state(gone)
    assert state['status'] == 'verifying' and state['delivery_phase'] != 'set_aside'
    assert native.calls == [GONE.title]                         # never added again
    assert NEXT.title not in native.calls                       # nothing goes ahead of an unresolved Add
    store.close()


def test_retry_puts_a_set_aside_request_back_in_its_original_place(tmp_path, fast):
    store = QueueStore(tmp_path / 'q.db')
    outcomes = [Delivery(False, NOT_FOUND, permanent=True)] * 3 + [Delivery(True, 'Verified.')]
    native = Legacy({GONE.title: outcomes})
    gone = add(store, GONE, 'a')
    service = worker(store, native)
    assert run_until(service, lambda: store.delivery_state(gone)['delivery_phase'] == 'set_aside')
    later = add(store, NEXT, 'b')
    service.wake(gone)                                          # the Retry control in Spindle
    assert store.delivery_state(gone)['delivery_phase'] == ''
    assert run_until(service, lambda: len(store.queued()) == 2)
    assert native.calls[3:] == [GONE.title, NEXT.title]         # back ahead of the later request
    assert [r.id for r in store.queued()] == [gone, later]
    store.close()


def test_a_set_aside_request_stays_aside_after_a_restart(tmp_path, fast):
    path = tmp_path / 'q.db'
    store = QueueStore(path)
    gone = add(store, GONE, 'a')
    service = worker(store, Legacy({GONE.title: [Delivery(False, NOT_FOUND, permanent=True)]}))
    assert run_until(service, lambda: store.delivery_state(gone)['delivery_phase'] == 'set_aside')
    store.close()
    store = QueueStore(path)
    add(store, NEXT, 'b')
    native = Legacy({})
    service = worker(store, native)
    assert run_until(service, lambda: len(store.queued()) == 1)
    assert native.calls == [NEXT.title]
    assert store.delivery_state(gone)['delivery_phase'] == 'set_aside'
    assert store.claim(gone, 'uia2') is None                    # a set-aside request cannot be claimed
    store.close()


def test_set_aside_requests_keep_their_viewer_slot_and_duplicate_protection(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    gone = add(store, GONE, 'a')
    store.set_aside(gone, NOT_FOUND)
    with pytest.raises(Exception, match='already in the request queue'):
        store.add(GONE, 'z', 'z', cooldown_seconds=0)
    assert [r.id for r in store.active()] == [gone]
    assert store.deliverable() == []
    store.close()


def test_set_aside_requests_show_as_needs_a_look_with_the_reason_and_recovery_controls(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    gone = add(store, GONE, 'a')
    add(store, NEXT, 'b')
    store.set_aside(gone, NOT_FOUND)
    views = view_requests(store.active(), native_enabled=True, background_line=True, protect_foreground=True)
    look, line = views
    assert look.key == 'look' and 'Nothing was added' in look.label and look.detail == NOT_FOUND
    assert {'wake', 'remove'} <= set(look.actions)
    assert line.key == 'line'
    store.close()


# --------------------------------------------------------------- background path classification

class NotFoundBackend(FakeBackend):
    def navigate(self, a):
        raise b.NoExactMatch('Apple Music search did not show an exact match for this song, so nothing was added.')


def test_background_no_exact_match_is_a_permanent_no_write_failure():
    backend = NotFoundBackend([q()])
    result = backend.deliver(SONG, gate_ok)
    assert result.permanent and not result.uncertain and not result.add_attempted and 'add' not in backend.log


def test_background_query_too_long_is_permanent_and_touches_nothing():
    long = Track('x' * 100, 'y' * 30, 'z', 1, '1')
    backend = FakeBackend([q()])
    result = backend.deliver(long, gate_ok)
    assert result.permanent and not result.uncertain and backend.log == []


def test_interference_during_a_failed_search_is_never_permanent():
    from tests.test_uia2_backend import Witness
    backend = NotFoundBackend([q()], witness=Witness(interference=[{'kind': 'foreground'}]))
    result = backend.deliver(SONG, gate_ok)
    assert result.interference and not result.permanent


def test_legacy_no_exact_match_is_permanent():
    from spindle.native_queue import NativeQueueBridge, SongNotFound

    class Backend:
        def deliver(self, track, first_request=False):
            raise SongNotFound('No exact title-and-artist match appeared in Apple Music full Songs results.')

    bridge = NativeQueueBridge(backend_factory=Backend, timeout=5)
    result = bridge.enqueue(SONG)
    assert result.permanent and not result.uncertain


# ---------------------------------------------------------------------- early rejection at !sr

class OneTrack:
    def __init__(self, track):
        self.track, self.calls = track, []

    def best(self, query, prefer_clean=False):
        self.calls.append(query)
        return self.track


def test_a_recording_too_long_to_search_is_refused_at_request_time_with_background_delivery(tmp_path):
    long = Track('An Extremely Long Classical Movement Title, Op. 125: IV. Presto — Allegro assai vivace '
                 '(Remastered 2024)', 'Berlin Philharmonic & Herbert von Karajan', 'X', 200000, 'id-long')
    assert len(f'{long.title} {long.artist}') > m.MAX_QUERY_CHARS
    store = QueueStore(tmp_path / 'q.db')
    settings = Settings(cooldown_seconds=0, background_delivery_alpha=True, native_queue_enabled=True)
    reply = CommandEngine(store, OneTrack(long), settings).handle('v', 'viewer', '!sr presto karajan')
    assert 'too long' in reply and store.active() == []
    # In game-safe mode Spindle searches differently and has no such limit.
    settings.background_delivery_alpha = False
    reply = CommandEngine(store, OneTrack(long), settings).handle('v', 'viewer', '!sr presto karajan')
    assert len(store.active()) == 1
    store.close()


def test_an_overlong_text_request_is_refused_before_any_catalog_search(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    catalog = OneTrack(NEXT)
    reply = CommandEngine(store, catalog, Settings(cooldown_seconds=0)).handle('v', 'viewer', '!sr ' + 'word ' * 50)
    assert 'too long' in reply and catalog.calls == [] and store.active() == []
    store.close()


def test_a_long_direct_song_link_is_accepted_and_read_in_full():
    from spindle.catalog import Catalog
    seen = []
    item = {'kind': 'song', 'trackName': 'AMEN', 'artistName': 'Beyoncé', 'collectionName': 'C',
            'trackTimeMillis': 1, 'trackId': 987654321, 'trackViewUrl': ''}

    def fetch(url):
        seen.append(url)
        return {'results': [item]}

    link = ('https://music.apple.com/us/album/cowboy-carter/1738363766?' + 'utm_source=' + 'x' * 200
            + '&i=987654321')
    assert Catalog(fetch=fetch).best(link).track_id == '987654321'
    assert 'id=987654321' in seen[0]
