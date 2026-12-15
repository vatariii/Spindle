"""AutoQueueService with the background delivery alpha (mock adapter)."""
import time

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
        self.positions = []
        self.check_results = []
        self.check_calls = 0

    def enqueue_background(self, track, gate, position='next'):
        self.background_calls += 1
        self.seen_tracks.append(track)
        self.positions.append(position)
        step = self.plan.pop(0)
        return step(gate)

    def enqueue(self, track, first_request=False):
        self.legacy_calls += 1
        return Delivery(False, 'Game-safe mode is waiting for Apple Music focus.')

    def check_present(self, track):
        self.checks += 1
        if self.check_results:
            return self.check_results.pop(0)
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


def test_interference_stops_the_attempt_and_retries_in_the_background(tmp_path):
    # Owner decision: background delivery never pauses itself. The attempt stops, the request
    # goes back in line, and after the wait it is tried again on the background path.
    reasons, messages = [], []
    native = Native([interference_before_add, adds])
    native.background_alpha = True
    store, worker = worker_for(tmp_path, native, on_interference=reasons.append, on_status=messages.append)
    try:
        request_id = add(store)
        worker._deliver_one()
        assert reasons and len(store.pending()) == 1
        assert native.background_alpha is True                       # never switched off here
        assert worker._alpha_active()
        assert worker.next_retry[request_id] - time.monotonic() > 25   # Apple Music is left alone a while
        assert worker.permanent_failures.get(request_id, 0) == 0        # never counts toward setting it aside
        assert any('Background delivery stays on' in m and 'before anything was added' in m for m in messages)
        assert not any('paused' in m.lower() or 'turned off' in m.lower() for m in messages)
        worker._deliver_one()                                          # still waiting: nothing touched
        assert native.background_calls == 1
        worker.next_retry[request_id] = 0
        worker._deliver_one()
        assert native.background_calls == 2 and native.legacy_calls == 0
        assert [r.id for r in store.queued()] == [request_id]
    finally:
        store.close()


def test_repeated_interference_never_sets_the_request_aside_or_switches_paths(tmp_path):
    native = Native([interference_before_add] * 6)
    store, worker = worker_for(tmp_path, native)
    try:
        request_id = add(store)
        for _ in range(6):
            worker.next_retry[request_id] = 0
            worker._deliver_one()
        assert native.background_calls == 6 and native.legacy_calls == 0
        assert [r.id for r in store.pending()] == [request_id]
    finally:
        store.close()


def test_interference_after_a_confirmed_add_still_marks_it_queued(tmp_path):
    def adds_but_focus_seen(gate):
        assert gate({'state': 'empty', 'rows': []})
        return Delivery(True, 'confirmed. Apple Music took focus during the attempt, so it stopped safely.',
                        interference=True, add_attempted=True)
    messages = []
    native = Native([adds_but_focus_seen])
    store, worker = worker_for(tmp_path, native, on_status=messages.append)
    try:
        request_id = add(store)
        worker._deliver_one()
        assert [r.id for r in store.queued()] == [request_id]
        assert any('added and confirmed' in m and 'stays on' in m for m in messages)
        assert worker._alpha_active()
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
        # The guidance names the actions the window offers (there is no ✓ or × any more).
        assert any('Mark played' in m and 'Mark resolved' in m for m in messages)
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


# ------------------------------------------------ one request at a time

from spindle.auto_queue import AutoQueueService as _AQS  # noqa: E402

THIRD = Track('Snooze', 'SZA', 'SOS', 201000, '3', explicitness='explicit')


def playing(title, artist):
    return Track(title, artist, '', 0, '', playing=True)


class NowPlaying:
    def __init__(self, track):
        self.track = track

    def __call__(self):
        return self.track


def feeder(tmp_path, native, now):
    return worker_for(tmp_path, native, now_playing=now)


def test_requests_are_placed_one_at_a_time_with_play_next(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        assert native.positions == ['next'] and [r.id for r in store.queued()] == [first]
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 1  # second waits for the first to start
        assert native.checks == 0            # same song still playing: no need to look
    finally:
        store.close()


def test_next_request_is_placed_when_the_previous_one_starts_playing(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        add(store)
        second = add(store, SECOND)
        worker._deliver_one()
        now.track = playing(SONG.title, SONG.artist)  # the first request starts
        worker._deliver_one()
        assert native.background_calls == 2 and native.positions == ['next', 'next']
        assert [r.id for r in store.queued()] == [second]
    finally:
        store.close()


def test_waiting_request_still_in_playing_next_keeps_the_line_waiting(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        add(store)
        add(store, SECOND)
        worker._deliver_one()
        now.track = playing('Haunted', 'Laufey')  # the streamer played something else first
        native.check_results = [Delivery(True, 'still there')]
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 1 and native.checks == 1
    finally:
        store.close()


def test_skipped_or_removed_request_lets_the_line_move_on(tmp_path):
    messages = []
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    worker.on_status = messages.append
    try:
        first = add(store)
        second = add(store, SECOND)
        worker._deliver_one()
        now.track = playing('Haunted', 'Laufey')
        native.check_results = [Delivery(False, 'not there')]
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 2
        assert [r.id for r in store.queued()] == [second]
        assert first not in [r.id for r in store.active()]
        assert any('no longer in Apple Music Playing Next' in m for m in messages)
    finally:
        store.close()


def test_unreadable_queue_keeps_the_line_waiting(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        now.track = playing('Haunted', 'Laufey')
        native.check_results = [Delivery(False, 'could not read', uncertain=True)]
        worker._deliver_one()
        assert native.background_calls == 1 and [r.id for r in store.queued()] == [first]
    finally:
        store.close()


def test_after_a_restart_the_waiting_request_is_checked_first(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    add(store)
    add(store, SECOND)
    worker._deliver_one()
    store.close()
    reopened, restarted = feeder(tmp_path, native, now)
    try:
        native.check_results = [Delivery(True, 'still there')]
        restarted._deliver_one()
        assert native.checks == 1 and native.background_calls == 1
    finally:
        reopened.close()


def test_request_for_the_song_already_playing_waits_for_its_own_turn(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing(SONG.title, SONG.artist))  # requested song is playing now
    store, worker = feeder(tmp_path, native, now)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 1 and [r.id for r in store.queued()] == [first]
    finally:
        store.close()


def test_old_path_is_unchanged_when_background_delivery_is_off(tmp_path):
    native = Native([])
    store, worker = worker_for(tmp_path, native, alpha=False, now_playing=NowPlaying(None))
    try:
        add(store)
        add(store, SECOND)
        worker._deliver_one()
        assert native.legacy_calls == 1 and native.background_calls == 0
    finally:
        store.close()


def test_line_does_not_stall_when_windows_reports_no_song(tmp_path, monkeypatch):
    import spindle.auto_queue as aq
    clock = [1000.0]
    monkeypatch.setattr(aq.time, 'monotonic', lambda: clock[0])
    native = Native([adds, adds])
    now = NowPlaying(None)  # Windows exposes no media information
    store, worker = feeder(tmp_path, native, now)
    try:
        add(store)
        second = add(store, SECOND)
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 1 and native.checks == 0  # no instant re-check
        clock[0] += 61
        native.check_results = [Delivery(True, 'still there')]
        worker._deliver_one()
        worker._deliver_one()
        assert native.checks == 1 and native.background_calls == 1  # next look in a minute
        clock[0] += 61
        native.check_results = [Delivery(False, 'not there')]
        worker._deliver_one()
        worker._deliver_one()
        assert native.background_calls == 2 and [r.id for r in store.queued()] == [second]
    finally:
        store.close()


def test_moment_without_song_information_does_not_trigger_a_check(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        now.track = None  # Windows reports nothing for a moment between songs
        worker._deliver_one()
        assert native.checks == 0 and [r.id for r in store.queued()] == [first]
        now.track = playing(SONG.title, SONG.artist)  # then the request starts
        worker._deliver_one()
        assert native.background_calls == 2
        assert store.delivery_state(first)['status'] == 'played'
    finally:
        store.close()


def test_request_that_started_during_the_check_is_played_not_removed(tmp_path):
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        now.track = playing('Haunted', 'Laufey')

        def check(track):
            native.checks += 1
            now.track = playing(SONG.title, SONG.artist)  # it starts while Spindle looks
            return Delivery(False, 'not there')

        native.check_present = check
        worker._deliver_one()
        assert store.delivery_state(first)['status'] == 'played'
    finally:
        store.close()


def test_focus_change_during_a_check_waits_without_changing_the_request(tmp_path):
    seen = []
    native = Native([adds, adds])
    now = NowPlaying(playing('Lovesick', 'Laufey'))
    store, worker = feeder(tmp_path, native, now)
    worker.on_interference = seen.append
    try:
        first = add(store)
        add(store, SECOND)
        worker._deliver_one()
        now.track = playing('Haunted', 'Laufey')
        native.check_results = [Delivery(False, 'not there. Apple Music took focus during the check.',
                                         interference=True)]
        worker._deliver_one()
        assert seen and worker._alpha_active()
        assert [r.id for r in store.queued()] == [first]  # not marked removed
        assert native.background_calls == 1
        checks = native.checks
        for _ in range(10):                               # no tight loop of checks: it waits
            worker._deliver_one()
        assert native.checks == checks and native.background_calls == 1
    finally:
        store.close()


def test_background_claim_left_by_a_closed_spindle_goes_back_in_line(tmp_path):
    # Seen live: Spindle closed right after an attempt stopped, before the
    # request was released. "claimed" proves Play Next was never sent.
    native = Native([adds])
    store, worker = worker_for(tmp_path, native)
    try:
        request_id = add(store)
        assert store.claim(request_id, 'uia2')
        worker._deliver_one()
        assert native.checks == 0
        assert store.delivery_state(request_id)['status'] == 'pending'
        worker._deliver_one()
        assert native.background_calls == 1
    finally:
        store.close()


def test_legacy_claim_is_still_only_checked(tmp_path):
    # The game-safe path does not record add_in_flight before its write, so
    # "claimed" proves nothing there.
    native = Native([adds])
    native.present = False
    store, worker = worker_for(tmp_path, native)
    try:
        request_id = add(store)
        assert store.claim(request_id, 'legacy')
        worker._deliver_one()
        assert native.checks == 1 and native.background_calls == 0
        assert store.delivery_state(request_id)['status'] == 'verifying'
    finally:
        store.close()


def test_playing_remix_credited_to_the_lead_artist_counts_as_played():
    from spindle.native_queue import played_track_match
    now = Track('yes, and? (Remix)', 'Ariana Grande', 'eternal sunshine', 0, '', playing=True)
    assert played_track_match('yes, and? (Remix)', 'Ariana Grande & Mariah Carey', now)
    assert not played_track_match('yes, and?', 'Ariana Grande & Mariah Carey', now)
    assert not played_track_match('yes, and? (Remix)', 'Mariah Carey', now)
