"""Presentation adapters never overstate a request's state and never write to the store."""
from datetime import datetime, timedelta, timezone

from spindle.gui import data as d
from spindle.models import Track
from spindle.queue_store import QueueStore

SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '1', url='https://music.apple.com/us/song/x/1')
SECOND = Track('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, '2', url='https://music.apple.com/us/song/x/2')
THIRD = Track('Velvet Interstate', 'The Night Ferries', 'Coastline', 245000, '3', url='https://music.apple.com/us/song/x/3')


def store_with(tmp_path, *tracks, viewer='fan'):
    store = QueueStore(tmp_path / 'requests.db')
    ids = [store.add(t, viewer + str(i), f'{viewer}{i}', cooldown_seconds=0)[0] for i, t in enumerate(tracks)]
    return store, ids


def views(store, **kw):
    opts = dict(native_enabled=True, background_line=True, protect_foreground=True)
    opts.update(kw)
    return d.view_requests(store.active(), **opts)


def test_background_line_labels_follow_play_next_one_at_a_time(tmp_path):
    store, (a, b, c) = store_with(tmp_path, SONG, SECOND, THIRD)
    try:
        store.mark_queued(a)
        v = views(store)
        assert [x.key for x in v] == ['next', 'line', 'line']
        assert v[0].label == 'Next in Apple Music, confirmed'
        assert v[1].label == 'In line, goes in when Saltwater Hymn starts playing'
        assert v[2].label == "In Spindle's line"
        assert 'wake' in v[1].actions and 'check' not in v[0].actions
    finally:
        store.close()


def test_nothing_reads_as_confirmed_before_the_backend_confirms_it(tmp_path):
    store, (a, b) = store_with(tmp_path, SONG, SECOND)
    try:
        token = store.claim(a, 'uia2')
        assert views(store)[0].key == 'placing'
        store.mark_add_in_flight(a, token, {})
        v = views(store)[0]
        assert v.key == 'checking' and 'Confirming without sending it again' in v.label
        assert 'check' in v.actions and 'wake' not in v.actions   # only verification for a sent request
        store.quarantine(a, 'Could not read Playing Next.')
        v = views(store)[0]
        assert v.key == 'look' and v.detail == 'Could not read Playing Next.'
    finally:
        store.close()


def test_game_safe_and_disabled_modes_say_what_they_wait_for(tmp_path):
    store, _ = store_with(tmp_path, SONG)
    try:
        assert 'game-safe' in views(store, background_line=False)[0].label
        assert views(store, native_enabled=False)[0].key == 'off'
    finally:
        store.close()


def test_reason_tracker_keeps_the_backends_own_reason():
    tracker = d.ReasonTracker()
    rid = tracker.observe('Automatic queue request #12 pending; will retry without interrupting the active game. '
                          'Apple Music search did not show an exact explicit match for this song, so nothing was added.')
    assert rid == 12
    assert tracker.reasons[12].startswith('Apple Music search did not show an exact explicit match')
    tracker.forget_missing({3})
    assert 12 not in tracker.reasons


def test_attribution_requires_an_exact_match(tmp_path):
    store, (a, b) = store_with(tmp_path, SONG, SECOND)
    try:
        store.mark_queued(a)
        playing = Track('Saltwater Hymn', 'Mira Okafor', playing=True)
        assert d.attribution(playing, store.active(), []).who == '@fan0'
        other = Track('Saltwater Hymn (Live)', 'Mira Okafor', playing=True)
        assert d.attribution(other, store.active(), []).kind == 'none'
    finally:
        store.close()


def test_history_and_stats_are_read_only_and_honest(tmp_path):
    store, (a, b, c) = store_with(tmp_path, SONG, SECOND, THIRD)
    try:
        store.mark_queued(a)
        store.change(a, 'played')
        store.change(b, 'removed')
        before = (tmp_path / 'requests.db').read_bytes()
        history = d.History(tmp_path / 'requests.db')
        assert [r.title for r in history.recent()] == ['Paper Comets', 'Saltwater Hymn']
        stats = history.stats('All time', None)
        assert (stats.received, stats.confirmed, stats.played, stats.removed, stats.requesters) == (3, 1, 1, 1, 3)
        future = history.stats('This session', datetime.now(timezone.utc) + timedelta(hours=1))
        assert future.received == 0
        assert (tmp_path / 'requests.db').read_bytes() == before
    finally:
        store.close()


def test_missing_database_gives_empty_history(tmp_path):
    history = d.History(tmp_path / 'none.db')
    assert history.recent() == [] and history.stats('All time', None).received == 0
