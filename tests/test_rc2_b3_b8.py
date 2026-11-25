"""B3: interference during reconciliation; B8: legacy bridge future lifecycle (RC2)."""
import threading
import time
from concurrent.futures import Future

from spindle.auto_queue import AutoQueueService
from spindle.models import Track
from spindle.native_queue import Delivery, NativeQueueBridge, _settle
from spindle.queue_store import QueueStore

SONG = Track('Needed Me', 'Rihanna', 'ANTI', 191000, 'id-1', 'https://music.apple.com/us/song/x/1')
LATER = Track('Kiss It Better', 'Rihanna', 'ANTI', 253000, 'id-2', 'https://music.apple.com/us/song/x/2')
TOOK_FOCUS = 'Apple Music took focus during the check.'


class Background:
    """Background-delivery native queue: records every call, never adds anything itself."""

    def __init__(self, checks):
        self.checks = list(checks)
        self.check_calls = 0
        self.enqueued = []
        self.background_alpha = True

    def check_present(self, track):
        self.check_calls += 1
        return self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]

    def enqueue_background(self, track, gate, position='next'):
        self.enqueued.append(track.title)
        return Delivery(True, 'Added.')

    def enqueue(self, track, first_request=False):
        self.enqueued.append(track.title)
        return Delivery(True, 'Added.')


def in_flight(store, track, viewer='v'):
    """A background attempt that committed add_in_flight: Apple Music may have the song."""
    rid = store.add(track, viewer, viewer, cooldown_seconds=0)[0]
    token = store.claim(rid, 'uia2')
    assert store.mark_add_in_flight(rid, token, {'rows': []})
    return rid, token


def service(store, native, events, tripped):
    s = AutoQueueService(store, native, lambda: True, events.append, alpha_enabled=lambda: True,
                         on_interference=tripped.append, retry_seconds=0.001, max_retry_seconds=0.002)
    s._wait = lambda seconds: None
    return s


def test_interference_during_a_reconcile_check_pauses_background_delivery(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    rid, _ = in_flight(store, SONG)
    store.add(LATER, 'w', 'w', cooldown_seconds=0)
    native = Background([Delivery(False, TOOK_FOCUS, uncertain=True, interference=True)])
    events, tripped = [], []
    worker = service(store, native, events, tripped)
    worker._deliver_one()
    assert worker.alpha_tripped and tripped == [TOOK_FOCUS]
    assert native.background_alpha is False                  # the background path stops at once
    assert any('Background delivery paused' in e for e in events)
    state = store.delivery_state(rid)
    assert state['status'] == 'verifying' and state['delivery_phase'] == 'add_in_flight'   # verification-only
    assert native.enqueued == []
    assert worker.failure_count.get(rid, 0) == 0             # interference is not evidence the song is absent
    assert worker.next_retry[rid] - time.monotonic() > 25    # and the next check waits
    store.close()


def test_after_interference_no_further_check_runs_until_its_wait_is_over(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    in_flight(store, SONG)
    native = Background([Delivery(False, TOOK_FOCUS, uncertain=True, interference=True)])
    worker = service(store, native, [], [])
    for _ in range(20):
        worker._deliver_one()
    assert native.check_calls == 1 and native.enqueued == []
    store.close()


def test_safe_reconciliation_still_confirms_the_request(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    rid, _ = in_flight(store, SONG)
    native = Background([Delivery(True, 'The song is in Apple Music Playing Next.')])
    events, tripped = [], []
    worker = service(store, native, events, tripped)
    worker._deliver_one()
    assert store.delivery_state(rid)['status'] == 'queued'
    assert not worker.alpha_tripped and tripped == [] and native.background_alpha is True
    store.close()


def test_warning_only_notifications_are_recorded_but_do_not_pause(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    rid, _ = in_flight(store, SONG)
    native = Background([Delivery(False, 'Not visible yet.', uncertain=True, warnings=('focus event seen',))])
    worker = service(store, native, [], [])
    worker._deliver_one()
    assert not worker.alpha_tripped and native.background_alpha is True
    assert store.delivery_state(rid)['status'] == 'verifying'
    store.close()


def test_a_claim_released_after_interference_cannot_be_committed_by_a_stale_attempt(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    rid = store.add(SONG, 'v', 'v', cooldown_seconds=0)[0]
    stale_token = store.claim(rid, 'uia2')                   # attempt stopped before add_in_flight
    native = Background([Delivery(False, TOOK_FOCUS, uncertain=True, interference=True)])
    worker = service(store, native, [], [])
    worker._deliver_one()                                    # reconcile releases the never-sent claim
    assert store.delivery_state(rid)['status'] == 'pending'
    assert not store.mark_add_in_flight(rid, stale_token, {})   # the claim-token gate still holds
    assert native.check_calls == 0
    store.close()


# ------------------------------------------------------------------------------- B8

class Blocking:
    """Legacy backend whose first deliver blocks until released."""

    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.calls = []

    def deliver(self, track, first_request=False):
        self.calls.append(track.title)
        self.started.set()
        if len(self.calls) == 1:
            self.release.wait(5)
        return Delivery(True, 'Verified title and artist in Apple Music Playing Next.')

    def verify_present(self, track):
        return Delivery(False, 'Track not yet visible.')


def test_a_task_that_never_started_is_reported_as_not_sent_and_is_never_run():
    backend = Blocking()
    bridge = NativeQueueBridge(backend_factory=lambda: backend, timeout=0.3)
    first = {}
    runner = threading.Thread(target=lambda: first.setdefault('r', bridge.enqueue(SONG)))
    runner.start()
    assert backend.started.wait(2)
    second = bridge.enqueue(LATER)                 # waits behind the first and times out unstarted
    assert not second.verified and not second.uncertain
    assert 'nothing was sent' in second.reason.lower()
    runner.join(2)
    assert first['r'].uncertain                    # the first was running: it may have reached Apple Music
    backend.release.set()
    time.sleep(0.3)
    assert backend.calls == [SONG.title]           # the cancelled task never ran
    bridge.shutdown()


def test_a_running_task_that_times_out_stays_uncertain():
    backend = Blocking()
    bridge = NativeQueueBridge(backend_factory=lambda: backend, timeout=0.2)
    result = bridge.enqueue(SONG)
    assert result.uncertain and not result.verified
    backend.release.set()
    bridge.shutdown()


def test_an_exception_is_a_plain_failure_and_the_worker_keeps_going():
    class Failing:
        calls = 0

        def deliver(self, track, first_request=False):
            Failing.calls += 1
            if Failing.calls == 1:
                raise RuntimeError('Apple Music Playing Next button was not found.')
            return Delivery(True, 'Verified.')

    bridge = NativeQueueBridge(backend_factory=Failing, timeout=2)
    failed = bridge.enqueue(SONG)
    assert not failed.verified and not failed.uncertain and 'not found' in failed.reason
    assert bridge.enqueue(LATER).verified
    bridge.shutdown()


def test_completing_a_future_twice_keeps_the_first_result():
    future = Future()
    assert future.set_running_or_notify_cancel()
    _settle(future, Delivery(True, 'first'))
    _settle(future, Delivery(False, 'second'))     # no InvalidStateError
    assert future.result().reason == 'first'
    cancelled = Future()
    cancelled.cancel()
    _settle(cancelled, Delivery(True, 'late'))     # a cancelled future is left alone
    assert cancelled.cancelled()


def test_shutdown_cancels_queued_work_and_refuses_new_work():
    backend = Blocking()
    bridge = NativeQueueBridge(backend_factory=lambda: backend, timeout=3)
    runner = threading.Thread(target=bridge.enqueue, args=(SONG,))
    runner.start()
    assert backend.started.wait(2)
    waiting = {}
    queued = threading.Thread(target=lambda: waiting.setdefault('r', bridge.enqueue(LATER)))
    queued.start()
    time.sleep(0.1)
    bridge.shutdown()
    queued.join(2)
    assert not waiting['r'].verified and not waiting['r'].uncertain      # never sent
    after = bridge.enqueue(SONG)
    assert not after.verified and not after.uncertain and 'closing' in after.reason.lower()
    backend.release.set()
    runner.join(2)
    time.sleep(0.2)
    assert backend.calls == [SONG.title]
    assert not bridge.worker.is_alive()
