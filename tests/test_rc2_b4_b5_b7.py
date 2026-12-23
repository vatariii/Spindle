"""B4 played detection across pauses, B5 !remove numbering, B7 limits before catalog lookups (RC2)."""
import threading
import time

import pytest

from spindle import commands as cmd
from spindle.catalog import CatalogError, CatalogUnavailable
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.providers.session import ProviderSession
from spindle.queue_store import QueueStore
from spindle.settings import Settings

A = Track('Espresso', 'Sabrina Carpenter', 'Short n Sweet', 175000, 'id-a', 'https://music.apple.com/us/song/x/1')
B = Track('Good Luck, Babe!', 'Chappell Roan', 'Single', 218000, 'id-b', 'https://music.apple.com/us/song/x/2')
C = Track('Birds of a Feather', 'Billie Eilish', 'HIT ME HARD AND SOFT', 210000, 'id-c',
          'https://music.apple.com/us/song/x/3')
D = Track('Not Like Us', 'Kendrick Lamar', 'Single', 274000, 'id-d', 'https://music.apple.com/us/song/x/4')


def playing(track, on=True):
    return Track(track.title, track.artist, track.album, playing=on)


def queued(store, track, viewer='fan'):
    rid = store.add(track, viewer, viewer, cooldown_seconds=0)[0]
    store.mark_queued(rid)
    return rid


@pytest.fixture
def store(tmp_path):
    s = QueueStore(tmp_path / 'q.db')
    yield s
    s.close()


def status(store, rid):
    return store.delivery_state(rid)['status']


# ------------------------------------------------------------------------------- B4

@pytest.mark.parametrize('gap', ['paused', 'unavailable'])
def test_a_requested_song_after_a_pause_or_a_gap_is_marked_played(store, gap):
    engine = CommandEngine(store, object(), Settings())
    rid = queued(store, B)
    engine.set_current(playing(A))
    engine.set_current(playing(A, on=False) if gap == 'paused' else None)
    engine.set_current(playing(B))
    assert status(store, rid) == 'played'


def test_pause_and_resume_of_the_same_song_marks_nothing(store):
    engine = CommandEngine(store, object(), Settings())
    engine.set_current(playing(A))
    rid = queued(store, A)                  # requested while that song was already playing
    for state in (playing(A, on=False), None, playing(A), playing(A, on=False), playing(A)):
        engine.set_current(state)
    assert status(store, rid) == 'queued'


def test_an_unrelated_song_never_marks_a_request_played(store):
    engine = CommandEngine(store, object(), Settings())
    rid = queued(store, B)
    for state in (playing(A), playing(A, on=False), playing(C), None, playing(D)):
        engine.set_current(state)
    assert status(store, rid) == 'queued'


def test_delayed_media_updates_mark_the_request_only_when_its_song_is_reported(store):
    engine = CommandEngine(store, object(), Settings())
    rid = queued(store, B)
    engine.set_current(playing(A))
    engine.set_current(Track(B.title, A.artist, playing=True))      # title arrived before the artist
    assert status(store, rid) == 'queued'
    engine.set_current(playing(B))
    assert status(store, rid) == 'played'


def test_a_repeated_song_marks_its_second_request_only_when_it_plays_again(store):
    engine = CommandEngine(store, object(), Settings())
    first = queued(store, B, 'one')
    engine.set_current(playing(A))
    engine.set_current(playing(B))
    assert status(store, first) == 'played'
    second = queued(store, B, 'two')
    for state in (playing(B, on=False), playing(B)):                 # pause and resume of the same play
        engine.set_current(state)
    assert status(store, second) == 'queued'
    engine.set_current(playing(C))
    engine.set_current(None)
    engine.set_current(playing(B))
    assert status(store, second) == 'played'


def test_a_played_request_frees_the_viewers_slot(store):
    engine = CommandEngine(store, object(), Settings())
    queued(store, B, 'fan')
    queued(store, C, 'fan')
    with pytest.raises(Exception):
        store.add(D, 'fan', 'fan', max_per_viewer=2, cooldown_seconds=0)
    engine.set_current(playing(A))
    engine.set_current(playing(A, on=False))
    engine.set_current(playing(B))
    assert store.add(D, 'fan', 'fan', max_per_viewer=2, cooldown_seconds=0)


def test_the_song_already_playing_at_startup_is_not_counted_as_a_transition(store):
    engine = CommandEngine(store, object(), Settings())
    rid = queued(store, B)
    engine.set_current(playing(B))
    assert status(store, rid) == 'queued'


# ------------------------------------------------------------------------------- B5

def mixed_queue(store):
    """!queue numbering: 1 queued, 2 sent and confirming, 3 waiting, 4 set aside, 5 waiting, 6 checking."""
    ids = {}
    ids['queued'] = queued(store, A, 'v1')
    ids['verifying'] = store.add(B, 'v2', 'v2', cooldown_seconds=0)[0]
    token = store.claim(ids['verifying'], 'uia2')
    store.mark_add_in_flight(ids['verifying'], token, {})
    ids['pending'] = store.add(C, 'v3', 'v3', cooldown_seconds=0)[0]
    ids['aside'] = store.add(D, 'v4', 'v4', cooldown_seconds=0)[0]
    store.set_aside(ids['aside'], 'No exact match.')
    ids['last'] = store.add(Track('Last', 'Artist', '', 1, 'id-e'), 'v5', 'v5', cooldown_seconds=0)[0]
    return ids


def test_remove_uses_the_numbers_that_queue_shows(store):
    engine = CommandEngine(store, object(), Settings())
    ids = mixed_queue(store)
    listing = engine.handle('m', 'mod', '!queue', is_moderator=True)
    assert f'3. {C.title}' in listing
    reply = engine.handle('m', 'mod', '!remove 3', is_moderator=True)
    assert C.title in reply and status(store, ids['pending']) == 'removed'
    assert [r.id for r in store.active()] == [ids['queued'], ids['verifying'], ids['aside'], ids['last']]


def test_remove_refuses_requests_already_sent_to_apple_music(store):
    engine = CommandEngine(store, object(), Settings())
    ids = mixed_queue(store)
    for position, key in ((1, 'queued'), (2, 'verifying')):
        reply = engine.handle('m', 'mod', f'!remove {position}', is_moderator=True)
        assert 'Spindle' in reply and status(store, ids[key]) != 'removed'


def test_remove_can_drop_a_set_aside_request(store):
    engine = CommandEngine(store, object(), Settings())
    ids = mixed_queue(store)
    engine.handle('m', 'mod', '!remove 4', is_moderator=True)
    assert status(store, ids['aside']) == 'removed'


def test_remove_rejects_bad_numbers_and_non_moderators(store):
    engine = CommandEngine(store, object(), Settings())
    ids = mixed_queue(store)
    assert 'does not exist' in engine.handle('m', 'mod', '!remove 9', is_moderator=True)
    assert 'does not exist' in engine.handle('m', 'mod', '!remove 0', is_moderator=True)
    assert 'Usage' in engine.handle('m', 'mod', '!remove two', is_moderator=True)
    assert engine.handle('v', 'viewer', '!remove 3') is None
    assert all(status(store, rid) != 'removed' for rid in ids.values())


def test_a_stale_number_never_removes_a_different_request(store):
    engine = CommandEngine(store, object(), Settings())
    ids = mixed_queue(store)
    engine.handle('m', 'mod', '!queue', is_moderator=True)
    store.change(ids['queued'], 'played')         # the list shifts after the moderator read it
    reply = engine.handle('m', 'mod', '!remove 3', is_moderator=True)
    assert C.title in reply and status(store, ids['pending']) == 'removed'     # what they saw as 3
    assert all(status(store, ids[k]) != 'removed' for k in ('aside', 'last'))


# ------------------------------------------------------------------------------- B7

class CountingCatalog:
    def __init__(self, track=A, error=None, delay=0.0):
        self.track, self.error, self.delay = track, error, delay
        self.calls = []
        self.lock = threading.Lock()

    def best(self, query, prefer_clean=False):
        with self.lock:
            self.calls.append(query)
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.track if not callable(self.track) else self.track(query)


def engine_with(store, catalog, **settings):
    return CommandEngine(store, catalog, Settings(**settings))


def test_requests_that_limits_would_refuse_make_no_catalog_search(store):
    catalog = CountingCatalog(track=lambda q: {'b': B, 'c': C}.get(q, D))
    engine = engine_with(store, catalog, max_per_viewer=1, cooldown_seconds=0)
    engine.handle('v', 'viewer', '!sr b')
    before = len(catalog.calls)
    assert 'already have 1 pending' in engine.handle('v', 'viewer', '!sr c')
    assert len(catalog.calls) == before

    full = engine_with(store, catalog, max_queue=1, cooldown_seconds=0)
    assert 'queue is full' in full.handle('w', 'other', '!sr c')
    assert len(catalog.calls) == before

    cooling = engine_with(store, catalog, cooldown_seconds=90, max_per_viewer=5)
    assert 'Please wait' in cooling.handle('v', 'viewer', '!sr c')
    assert len(catalog.calls) == before


def test_the_broadcaster_is_never_held_back_by_viewer_limits_or_the_search_cooldown(store):
    catalog = CountingCatalog(track=lambda q: {'b': B, 'c': C, 'd': D}[q])
    engine = engine_with(store, catalog, max_queue=1, max_per_viewer=1, cooldown_seconds=90)
    for query in ('b', 'c', 'd'):
        assert 'Request saved' in engine.handle('me', 'me', f'!sr {query}', is_moderator=True, is_broadcaster=True)
    catalog.error = CatalogError('I could not find that song.')
    engine.handle('me', 'me', '!sr nothing', is_moderator=True, is_broadcaster=True)
    engine.handle('me', 'me', '!sr nothing again', is_moderator=True, is_broadcaster=True)
    assert len(catalog.calls) == 5


def test_a_failed_search_starts_a_short_search_cooldown_without_using_an_allowance(store, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cmd.time, 'monotonic', lambda: now[0])
    catalog = CountingCatalog(error=CatalogError('I could not find that song.'))
    engine = engine_with(store, catalog, max_per_viewer=2, cooldown_seconds=0)
    assert 'could not find' in engine.handle('v', 'viewer', '!sr nonsense words')
    reply = engine.handle('v', 'viewer', '!sr more nonsense')
    assert 'wait' in reply.lower() and len(catalog.calls) == 1
    assert 'could not find' in engine.handle('w', 'someone else', '!sr x')       # per viewer only
    now[0] += cmd.SEARCH_RETRY_SECONDS + 0.1
    catalog.error = None
    catalog.track = lambda q: {'b': B, 'c': C}[q]
    assert 'Request saved' in engine.handle('v', 'viewer', '!sr b')
    assert 'Request saved' in engine.handle('v', 'viewer', '!sr c')              # both allowances intact
    assert cmd.SEARCH_RETRY_SECONDS <= 15


def test_successful_requests_are_not_slowed_by_the_search_cooldown(store):
    catalog = CountingCatalog(track=lambda q: {'b': B, 'c': C}[q])
    engine = engine_with(store, catalog, max_per_viewer=2, cooldown_seconds=0)
    assert 'Request saved' in engine.handle('v', 'viewer', '!sr b')
    assert 'Request saved' in engine.handle('v', 'viewer', '!sr c')


def test_when_apples_catalog_is_down_searches_pause_briefly_for_everyone(store, monkeypatch):
    now = [50.0]
    monkeypatch.setattr(cmd.time, 'monotonic', lambda: now[0])
    catalog = CountingCatalog(error=CatalogUnavailable('Apple catalog search is unavailable. Try again shortly.'))
    engine = engine_with(store, catalog, cooldown_seconds=0)
    assert 'unavailable' in engine.handle('v', 'viewer', '!sr b')
    for viewer in ('w', 'x', 'y'):
        assert 'not responding' in engine.handle(viewer, viewer, '!sr b')
    assert len(catalog.calls) == 1
    now[0] += cmd.CATALOG_PAUSE_SECONDS + 0.1
    catalog.error, catalog.track = None, B
    assert 'Request saved' in engine.handle('w', 'w', '!sr b')
    assert len(catalog.calls) == 2


def test_a_search_that_fails_after_a_service_change_does_not_pause_the_new_service(store):
    new = CountingCatalog(track=B)

    class Outlived(CountingCatalog):
        def best(self, query, prefer_clean=False):
            engine.use_session(ProviderSession.apple(new))      # the streamer switches while this search waits
            return super().best(query, prefer_clean)

    engine = engine_with(store, Outlived(error=CatalogUnavailable('Search is unavailable.')), cooldown_seconds=0)
    engine.handle('v', 'viewer', '!sr b')
    assert 'Request saved' in engine.handle('w', 'someone else', '!sr b')
    assert new.calls == ['b']


def test_concurrent_requests_never_admit_more_than_the_limit(store):
    catalog = CountingCatalog(track=lambda q: {'b': B, 'c': C, 'd': D}[q], delay=0.05)
    engine = engine_with(store, catalog, max_per_viewer=1, cooldown_seconds=0)
    replies = []
    threads = [threading.Thread(target=lambda q=q: replies.append(engine.handle('v', 'viewer', f'!sr {q}')))
               for q in ('b', 'c', 'd')]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(store.active()) == 1
    assert sum('Request saved' in r for r in replies) == 1


def test_the_same_song_from_two_viewers_at_once_is_admitted_once(store):
    catalog = CountingCatalog(track=B, delay=0.05)
    engine = engine_with(store, catalog, cooldown_seconds=0)
    replies = []
    threads = [threading.Thread(target=lambda v=v: replies.append(engine.handle(v, v, '!sr b'))) for v in ('p', 'q')]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(store.active()) == 1 and sum('already in the request queue' in r for r in replies) == 1
