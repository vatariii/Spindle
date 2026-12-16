"""The copy of Playing Next taken before an add is kept only while it is needed.

Spindle saves the list of songs in Playing Next just before an add, so that after a restart it can
tell whether the add went in. Once the request has left the "being checked" state, that list (other
songs the streamer had queued) has no use. It is cleared as soon as the request is confirmed, and
any left over from a finished request is cleared the next time Spindle opens the database.
"""
import sqlite3

from spindle.models import Track
from spindle.queue_store import QueueStore

SONG = Track('Paper Comets', 'Hollow Orchard', 'Lantern Season', 201000, '301',
             url='https://music.apple.com/us/song/x/301')
PLAYING_NEXT = {'rows': ['Glass Harbour — Mira Vell', 'Slow Signal — The Copperleaf']}


def snapshot_of(path, rid):
    con = sqlite3.connect(path)
    try:
        return con.execute('SELECT before_snapshot FROM song_requests WHERE id=?', (rid,)).fetchone()[0]
    finally:
        con.close()


def in_flight(store):
    rid, _ = store.add(SONG, 'v1', 'lanternfish', cooldown_seconds=0)
    token = store.claim(rid, 'legacy', owner='test')
    assert store.mark_add_in_flight(rid, token, PLAYING_NEXT)
    return rid


def test_a_confirmed_request_keeps_no_copy_of_playing_next(tmp_path):
    path = tmp_path / 'requests.db'
    store = QueueStore(path)
    try:
        rid = in_flight(store)
        assert store.delivery_state(rid)['before_snapshot'] == PLAYING_NEXT   # needed while being checked
        assert store.mark_queued(rid)
        assert snapshot_of(path, rid) == ''
    finally:
        store.close()


def test_a_finished_request_loses_its_copy_when_spindle_next_opens(tmp_path):
    path = tmp_path / 'requests.db'
    store = QueueStore(path)
    try:
        played = in_flight(store)
        assert store.owner_mark_played(played)
        checking = in_flight(store)
    finally:
        store.close()
    assert snapshot_of(path, played) != ''
    QueueStore(path).close()
    assert snapshot_of(path, played) == ''
    # A request still being checked keeps it: it is what tells Spindle whether the add went in.
    assert snapshot_of(path, checking) != ''
