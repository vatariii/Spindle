"""AutoQueueService with the background delivery alpha (mock adapter)."""
from spindle.auto_queue import QUARANTINE_AFTER_CHECKS, AutoQueueService
from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.queue_store import QueueStore

SONG = Track('Happier Than Ever', 'Billie Eilish', 'Happier Than Ever', 298000, '1',
             explicitness='explicit')
SECOND = Track('good 4 u', 'Olivia Rodrigo', 'SOUR', 178000, '2', explicitness='explicit')


class Native:
    """Mock adapter. ``plan`` decides what each background attempt does."""

    def __init__(self, plan):
        self.plan = list(plan)
        self.background_calls = 0
        self.legacy_calls = 0
        self.checks = 0
        self.present = False
        self.seen_tracks = []

    def enqueue_background(self, track, gate):
        self.background_calls += 1
        self.seen_tracks.append(track)
        step = self.plan.pop(0)
        return step(gate)

    def enqueue(self, track, first_request=False):
        self.legacy_calls += 1
        return Delivery(False, 'Game-safe mode is waiting for Apple Music focus.')

    def check_present(self, track):
        self.checks += 1
        return Delivery(self.present, 'checked')


def adds(gate):
    assert gate({'state': 'empty', 'rows': []})
    return Delivery(True, 'confirmed', add_attempted=True)


def fails_before_add(gate):
    return Delivery(False, 'No exact explicit match')


def times_out_before_gate(gate):
    return Delivery(False, 'Apple Music did not respond in time.', uncertain=True)


def adds_but_unverified(gate):
    assert gate({'state': 'empty', 'rows': []})
    return Delivery(False, 'not confirmed', uncertain=True, add_attempted=True)


def gate_committed_but_reported_clean(gate):
    assert gate({'state': 'empty', 'rows': []})
    return Delivery(False, 'misreported pre-add failure')


def interference_before_add(gate):
    return Delivery(False, 'Apple Music became the foreground window.', interference=True)


def worker_for(tmp_path, native, alpha=True, **kw):
    store = QueueStore(tmp_path / 'requests.db')
    worker = AutoQueueService(store, native, lambda: True, alpha_enabled=lambda: alpha, **kw)
    worker._wait = lambda delay: None
    return store, worker


def add(store, track=SONG):
    request_id, _ = store.add(track, 'fan', 'viewer', cooldown_seconds=0)
    return request_id


def test_verified_background_delivery_marks_queued(tmp_path):
    native = Native([adds])
    store, worker = worker_for(tmp_path, native)
    try:
        request_id = add(store)
        worker._deliver_one()
        assert [r.id for r in store.queued()] == [request_id]
        assert native.legacy_calls == 0
        assert native.seen_tracks[0].explicitness == 'explicit'
    finally:
        store.close()


def test_pre_add_failure_releases_for_retry(tmp_path):
    native = Native([fails_before_add])
    store, worker = worker_for(tmp_path, native)
    try:
        add(store)
        worker._deliver_one()
        assert len(store.pending()) == 1 and store.verifying() == []
    finally:
        store.close()


def test_timeout_before_gate_is_released_because_nothing_was_added(tmp_path):
    native = Native([times_out_before_gate])
    store, worker = worker_for(tmp_path, native)
    try:
        add(store)
        worker._deliver_one()
        assert len(store.pending()) == 1
    finally:
        store.close()


def test_uncertain_add_is_never_retried_even_after_restart(tmp_path):
    native = Native([adds_but_unverified])
    store, worker = worker_for(tmp_path, native)
    request_id = add(store)
    worker._deliver_one()
    assert store.delivery_state(request_id)['delivery_phase'] == 'add_in_flight'
    for _ in range(3):
        worker.next_retry[request_id] = 0
        worker._deliver_one()
    assert native.background_calls == 1 and native.checks == 3
    store.close()

    reopened, restarted = worker_for(tmp_path, native)
    try:
        restarted._deliver_one()
        assert native.background_calls == 1  # restart only checks
        native.present = True
        restarted.next_retry[request_id] = 0
        restarted._deliver_one()
        assert [r.id for r in reopened.queued()] == [request_id]
    finally:
        reopened.close()


def test_database_overrides_adapter_that_misreports_a_committed_add(tmp_path):
    native = Native([gate_committed_but_reported_clean])
    store, worker = worker_for(tmp_path, native)
    try:
        request_id = add(store)
        worker._deliver_one()
        assert store.pending() == []
        assert store.delivery_state(request_id)['delivery_phase'] == 'add_in_flight'
    finally:
        store.close()


def test_uncertain_request_blocks_later_requests_in_fifo_order(tmp_path):
    native = Native([adds_but_unverified, adds])
    store, worker = worker_for(tmp_path, native)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        worker.next_retry[first] = 0
        worker._deliver_one()
        assert native.background_calls == 1  # second request waits
    finally:
        store.close()


def test_interference_trips_alpha_and_falls_back_to_protected_path(tmp_path):
    reasons = []
    native = Native([interference_before_add])
    store, worker = worker_for(tmp_path, native, on_interference=reasons.append)
    try:
        request_id = add(store)
        worker._deliver_one()
        assert worker.alpha_tripped and reasons
        assert len(store.pending()) == 1
        worker.next_retry[request_id] = 0
        worker._deliver_one()
        assert native.background_calls == 1 and native.legacy_calls == 1
        worker.reset_alpha()
        assert not worker.alpha_tripped
    finally:
        store.close()


def test_unresolved_uncertain_add_is_quarantined_with_guidance(tmp_path):
    messages = []
    native = Native([adds_but_unverified])
    store, worker = worker_for(tmp_path, native, on_status=messages.append)
    try:
        request_id = add(store)
        worker._deliver_one()
        for _ in range(QUARANTINE_AFTER_CHECKS + 1):
            worker.next_retry[request_id] = 0
            worker._deliver_one()
        request = store.verifying()[0]
        assert request.delivery_phase == 'quarantined'
        assert any('press ✓' in m for m in messages)
        assert native.background_calls == 1
    finally:
        store.close()


def test_alpha_off_uses_existing_path(tmp_path):
    native = Native([])
    store, worker = worker_for(tmp_path, native, alpha=False)
    try:
        add(store)
        worker._deliver_one()
        assert native.legacy_calls == 1 and native.background_calls == 0
    finally:
        store.close()


def test_clean_request_reaches_adapter(tmp_path):
    native = Native([adds])
    store, worker = worker_for(tmp_path, native)
    try:
        clean = Track('Kill Bill', 'SZA', 'SOS', 153000, '9', explicitness='cleaned', clean_requested=True)
        add(store, clean)
        worker._deliver_one()
        assert native.seen_tracks[0].clean_requested is True
    finally:
        store.close()
