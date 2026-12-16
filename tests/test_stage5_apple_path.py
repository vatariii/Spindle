"""Stage 5 reliability pass on the Apple Music path.

* A foreground add that ends uncertain, or that Spindle stopped part way through, becomes
  "sent, checking only": the streamer can check it, mark it played or mark it resolved at
  once, and it is listed with the requests that need them. It is never sent again on its own.
* Remove compares against the request as it was shown: a request the worker picked up in the
  meantime is left alone.
* Marking played keeps a confirmation Spindle already had (0.7.0 rows carry it in their phase).
"""
import sqlite3

from spindle.auto_queue import QUARANTINE_AFTER_CHECKS, AutoQueueService
from spindle.gui import data as views
from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.queue_store import QueueStore

from test_stage3_ui import APPLE_SONG, apple_row, apple_window, view  # noqa: F401  (fixture)

OTHER = Track('Paper Lanterns', 'Juno Vale', 'Night Market', 200000, '202',
              url='https://music.apple.com/us/song/y/202')


class Native:
    """A stand-in Apple Music adapter that counts every add and every read."""

    def __init__(self, add=None, present=False):
        self.adds = 0
        self.reads = 0
        self.add = add or Delivery(False, 'Apple Music did not answer after Add to Queue.', uncertain=True)
        self.present = present

    def enqueue(self, track, first_request=False):
        self.adds += 1
        return self.add

    def check_present(self, track):
        self.reads += 1
        return Delivery(self.present, 'Not in Playing Next.' if not self.present else 'Found.')


def worker_for(store, native, messages=None):
    worker = AutoQueueService(store, native, lambda: True,
                              on_status=(messages.append if messages is not None else None))
    worker._wait = lambda delay: None
    return worker


def state(store, rid):
    s = store.delivery_state(rid)
    return s['status'], s['delivery_phase'], s['delivery_outcome']


# ---------------------------------------------------------------- uncertain foreground add

def test_uncertain_foreground_add_can_be_settled_at_once(apple_window):
    w = apple_window
    rid, _ = w.store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
    native = Native()
    worker_for(w.store, native)._deliver_one()
    assert native.adds == 1
    assert state(w.store, rid) == ('verifying', 'add_in_flight', 'uncertain')
    assert 'did not answer' in w.store.delivery_state(rid)['last_reason']

    v = view(w, rid)
    assert v.key == 'checking'
    assert v.actions == ('open', 'check', 'played', 'resolve')
    assert [x.id for x in w.unresolved_views()] == [rid]       # tray and compact "needs you"
    from spindle.gui.studio import inspector_note
    assert 'Mark resolved stops tracking it' in inspector_note(v)

    w._request_action(rid, 'resolve')
    assert state(w.store, rid)[:2] == ('removed', 'owner_resolved')


def test_uncertain_foreground_add_can_be_marked_played(apple_window):
    w = apple_window
    rid, _ = w.store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
    worker_for(w.store, Native())._deliver_one()
    view(w, rid)
    w._request_action(rid, 'played')
    assert state(w.store, rid)[:2] == ('played', 'owner_played')


def test_uncertain_foreground_add_is_checked_never_sent_again(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
        second, _ = store.add(OTHER, 'v2', 'lowtide', cooldown_seconds=0)
        native = Native()
        worker = worker_for(store, native)
        worker._deliver_one()
        for _ in range(4):
            worker.next_retry[rid] = 0
            worker._deliver_one()
        assert native.adds == 1 and native.reads == 4
        assert state(store, rid)[:2] == ('verifying', 'add_in_flight')
        assert store.delivery_state(second)['status'] == 'pending'   # first in, first out, as in 0.7.0
        native.present = True
        worker.next_retry[rid] = 0
        worker._deliver_one()
        assert state(store, rid) == ('queued', 'verified', 'confirmed')
    finally:
        store.close()


def test_foreground_attempt_interrupted_by_a_crash_is_checked_only(tmp_path):
    path = tmp_path / 'requests.db'
    store = QueueStore(path)
    rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
    assert store.begin_delivery(rid)            # Spindle stopped here, during the click
    store.close()

    store = QueueStore(path)
    try:
        native = Native()
        worker_for(store, native)._deliver_one()
        assert native.adds == 0 and native.reads == 1
        assert state(store, rid) == ('verifying', 'add_in_flight', 'uncertain')
        assert 'Spindle stopped while adding' in store.delivery_state(rid)['last_reason']
    finally:
        store.close()


def test_background_claim_without_add_in_flight_is_still_released(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
        assert store.claim(rid, 'uia2')
        assert not store.settle_uncertain_claim(rid, 'x')
        native = Native()
        worker_for(store, native)._deliver_one()
        assert native.adds == 0 and native.reads == 0
        assert state(store, rid)[:2] == ('pending', '')
    finally:
        store.close()


def test_settle_never_touches_another_provider_or_a_settled_row(tmp_path):
    store = QueueStore(tmp_path / 'requests.db', providers=frozenset({'apple_music', 'synthetic'}))
    try:
        other = Track('Signal Fire', 'Test Artist', 'Test Album', 180000, 'syn-1', provider='synthetic')
        rid, _ = store.add(other, 'v1', 'quietfox', cooldown_seconds=0)
        # 0.9.0: the database refuses an Apple-path claim ('legacy'/'uia2') of another provider's
        # request (the 0.7.0 downgrade guard). A claim with no backend still reaches settle, whose
        # provider check is what this test is about.
        assert store.claim(rid, 'legacy', owner='w') is None
        assert store.claim(rid, '', owner='w')
        assert not store.settle_uncertain_claim(rid, 'x')
        apple, _ = store.add(APPLE_SONG, 'v2', 'lowtide', cooldown_seconds=0)
        token = store.claim(apple, 'legacy')
        store.mark_add_in_flight(apple, token, {})
        store.quarantine(apple, 'Could not confirm it in Playing Next.')
        assert not store.settle_uncertain_claim(apple, 'x')
        assert state(store, apple)[:2] == ('verifying', 'quarantined')
    finally:
        store.close()


def test_quarantine_message_names_the_actions_that_exist(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    messages = []
    try:
        rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
        worker = worker_for(store, Native(), messages)
        worker._deliver_one()
        for _ in range(QUARANTINE_AFTER_CHECKS + 1):
            worker.next_retry[rid] = 0
            worker._deliver_one()
        assert state(store, rid)[:2] == ('verifying', 'quarantined')
        said = next(m for m in messages if 'could not be confirmed' in m)
        assert 'Mark played' in said and 'Mark resolved' in said
        assert '×' not in said and '✓' not in said
    finally:
        store.close()


# ---------------------------------------------------------------- remove compares and sets

def test_remove_leaves_a_request_the_worker_picked_up_after_it_was_shown(apple_window):
    w = apple_window
    rid = apple_row(w, 'pending')
    assert 'remove' in view(w, rid).actions
    assert w.store.begin_delivery(rid)          # the worker claims it before the click lands
    w._request_action(rid, 'remove')
    assert state(w.store, rid)[:2] == ('verifying', 'claimed')
    assert 'changed before your action (now being sent)' in w.entries[0][1]


def test_remove_still_works_for_waiting_and_placed_requests(apple_window):
    w = apple_window
    waiting = apple_row(w, 'pending')
    placed, _ = w.store.add(OTHER, 'v2', 'lowtide', cooldown_seconds=0)
    w.store.claim(placed, 'legacy')
    assert w.store.mark_queued(placed)
    view(w, waiting)
    w._request_action(waiting, 'remove')
    w._request_action(placed, 'remove')
    assert w.store.delivery_state(waiting)['status'] == 'removed'
    assert w.store.delivery_state(placed)['status'] == 'removed'


def test_remove_refused_by_the_store_for_a_request_being_checked(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
        token = store.claim(rid, 'legacy')
        store.mark_add_in_flight(rid, token, {})
        assert not store.owner_remove(rid)
        assert not store.owner_remove(rid, expect=('verifying', 'add_in_flight'))
        assert store.delivery_state(rid)['status'] == 'verifying'
    finally:
        store.close()


# ---------------------------------------------------------------- confirmation kept

def test_marking_a_confirmed_request_played_keeps_the_confirmation(tmp_path):
    path = tmp_path / 'requests.db'
    store = QueueStore(path)
    try:
        new, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
        old, _ = store.add(OTHER, 'v2', 'lowtide', cooldown_seconds=0)
        for rid in (new, old):
            store.claim(rid, 'legacy')
            assert store.mark_queued(rid)
        # A row placed by 0.7.0 carries its confirmation only in the 'verified' phase.
        with sqlite3.connect(path) as raw:
            raw.execute("UPDATE song_requests SET delivery_outcome='' WHERE id=?", (old,))
        for rid in (new, old):
            assert store.owner_mark_played(rid, expect=('queued', 'verified'))
            assert state(store, rid) == ('played', 'owner_played', 'confirmed')
    finally:
        store.close()
    stats = views.History(path).stats('all', None)
    assert (stats.confirmed, stats.played) == (2, 2)
