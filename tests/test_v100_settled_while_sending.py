"""The streamer settles a request (Mark played, Mark resolved) while its add is still on its way, or while
Spindle still reads the queue after the service took it. Spindle then never sends it again, and keeps what
became of the add, also when no one clicked and the song was seen playing before its add was answered. A soak
found an add that no request accounted for.

Invented songs on the local simulator, everything on one thread: the streamer acts at an exact moment of the
send. Nothing reaches the network."""
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.append(str(TOOLS))

import spotify_sim  # noqa: E402
import stage3_soak  # noqa: E402

from spindle.auto_queue import AutoQueueService  # noqa: E402
from spindle.commands import CommandEngine  # noqa: E402
from spindle.gui import data as views  # noqa: E402
from spindle.models import Track  # noqa: E402
from spindle.native_queue import Delivery  # noqa: E402
from spindle.providers.session import ProviderSession  # noqa: E402
from spindle.queue_store import QueueStore  # noqa: E402
from spindle.settings import Settings  # noqa: E402

SONG = spotify_sim.track_id(8)
# Where the streamer can act: before the add is on its way (Spindle reads the queue first), as it leaves, once
# it landed and before the answer is in, and after the answer, while Spindle reads the queue again.
MOMENTS = ('claimed', 'leaving', 'landed', 'answered')
# What Spotify makes of the add -> (adds that landed, what Spindle may say about it).
ANSWERS = {'taken': (1, 'accepted'), 'lost_after_write': (1, 'uncertain'), 'server_error': (0, 'uncertain'),
           'no_device': (0, 'rejected'), 'rate_limited': (0, 'rejected'), 'expired': (1, 'accepted')}


class Sending:
    """One request on its way to the simulated Spotify, and something that happens at one moment of it."""

    def __init__(self, tmp_path):
        self.now, self.said = 1000.0, []
        self.account, self.api = spotify_sim.account()
        self.account._sign_in(threading.Event())
        self.store = QueueStore(tmp_path / 'requests.db')
        self.worker = AutoQueueService(self.store, None, lambda: True, on_status=self.said.append,
                                       provider_session=ProviderSession.spotify(self.account), clock=lambda: self.now)
        self.request = self.ask('ada')

    def ask(self, viewer):
        track = Track('Velvet Static', 'Oro Lane', 'Coastal', 176000, SONG, provider='spotify')
        return self.store.add(track, viewer, viewer, cooldown_seconds=0, sign_in_id=self.account.sign_in_id)[0]

    def send(self, moment, happens, answer='taken'):
        """One pass of the delivery worker. ``happens`` is called once, at ``moment``."""
        reach, seen, waiting = self.account.transport.handler, [], [True]

        def at(name):
            if waiting[0] and name == moment:
                waiting[0] = False
                happens()

        def handler(method, url, *rest):
            if not url.endswith('/me/player/queue'):
                return reach(method, url, *rest)
            if method == 'GET':
                at('answered' if seen else 'claimed')
                return reach(method, url, *rest)
            at('leaving')
            if not seen and answer != 'taken':
                self.api.fail_next(answer)
            seen.append(method)
            try:
                return reach(method, url, *rest)
            finally:
                at('landed')
        self.account.transport.handler = handler
        self.worker.run_once()
        self.account.transport.handler = reach
        return not waiting[0]

    def settle(self, action):
        """The streamer's click on the row as it is shown at this moment. False: Spindle did nothing."""
        row = self.store.delivery_state(self.request)
        shown = row['status'], row['delivery_phase']
        if action == 'resolve':
            return self.store.owner_resolve(self.request, 'Spotify', expect=shown)
        if action == 'played':
            return self.store.owner_mark_played(self.request, expect=shown)
        return self.store.owner_remove(self.request, expect=shown)

    def go_on(self, passes=12):
        """The worker's next passes, minutes apart, with nothing more in the way."""
        for _ in range(passes):
            self.now += 400
            self.account.client.pause.until = 0.0
            self.worker.run_once()

    @property
    def state(self):
        return self.store.delivery_state(self.request)

    def unaccounted(self):
        return stage3_soak.adds_too_many('spotify', self.api.landed, stage3_soak.adds_recorded(self.store.conn))

    def close(self):
        self.worker.stop()
        self.account.close()
        self.store.close()


@pytest.fixture
def sending(tmp_path):
    sending = Sending(tmp_path)
    yield sending
    sending.close()


def test_the_streamer_is_offered_both_while_the_add_is_on_its_way(sending):
    offered = []

    def look():
        shown, = views.view_requests(sending.store.active(), native_enabled=True, background_line=False,
                                     protect_foreground=True, active_provider='spotify')
        offered.extend(shown.actions)
    assert sending.send('answered', look)
    assert {'played', 'resolve'} <= set(offered)


@pytest.mark.parametrize('answer', ANSWERS)
@pytest.mark.parametrize('action, status, phase', [('resolve', 'removed', 'owner_resolved'),
                                                   ('played', 'played', 'owner_played')])
@pytest.mark.parametrize('moment', MOMENTS[1:])
def test_what_became_of_the_add_is_kept_and_it_is_never_sent_again(sending, moment, action, status, phase, answer):
    landed, outcome = ANSWERS[answer]
    done, at_once = [], []

    def click():
        done.append(sending.settle(action))
        at_once.append(sending.unaccounted())       # also if Spindle never gets to the answer
    if not sending.send(moment, click, answer):
        assert moment == 'answered' and outcome != 'accepted'   # the queue is only read again after a yes
        return
    assert done == [True] and at_once == [[]]
    after = sending.state
    assert (after['status'], after['delivery_phase']) == (status, phase)        # the streamer's word stands
    assert after['delivery_outcome'] == outcome and after['attempts'] == 1
    assert not any('is still waiting' in line for line in sending.said)
    posts = sending.api.count('POST', '/v1/me/player/queue')
    sending.go_on()
    assert sending.api.count('POST', '/v1/me/player/queue') == posts
    assert sending.api.adds == landed and sending.unaccounted() == []
    assert sending.state['delivery_outcome'] == outcome


@pytest.mark.parametrize('answer', ANSWERS)
@pytest.mark.parametrize('action', ['resolve', 'played', 'remove', 'clear', 'wake', 'check', 'unrequest', 'retry'])
@pytest.mark.parametrize('moment', MOMENTS)
def test_no_click_at_any_moment_makes_one_request_two_adds(sending, moment, action, answer):
    def click():
        if action == 'clear':
            sending.store.clear_pending([sending.request])
        elif action == 'wake':
            sending.worker.wake(sending.request)
        elif action == 'check':
            sending.worker.request_check(sending.request)
        elif action == 'unrequest':
            sending.store.remove_own('ada', 'spotify')
        elif action == 'retry':                     # only offered once Spindle has stopped looking for the song
            assert not sending.store.retry_uncertain(sending.request, acknowledge_duplicate_risk=True)
        else:
            sending.settle(action)
    sending.send(moment, click, answer)
    assert sending.unaccounted() == []
    sending.go_on()
    assert sending.api.adds <= 1 and sending.unaccounted() == []


def test_the_same_song_asked_for_again_is_a_request_of_its_own(sending):
    """As in the soak: settled in the middle of the send, then another viewer wants the song."""
    assert sending.send('answered', lambda: sending.settle('resolve'))
    sending.request = sending.ask('ben')
    sending.go_on(1)
    assert sending.api.landed == {SONG: 2} and sending.unaccounted() == []


def test_an_add_sent_twice_is_still_found(sending):
    """The soak's check, with a real duplicate: the same request put on its way two times."""
    submit = sending.worker.session.provider.submit
    sending.worker.session.provider.submit = lambda *a, **k: (submit(*a, **k), submit(*a, **k))[1]
    assert sending.send('answered', lambda: sending.settle('resolve'))
    assert sending.unaccounted() == [(SONG, 2, 1)]


# ------------------------------------------------------------------------------------------------ the store

def test_only_the_answer_to_the_settled_attempt_is_taken(sending):
    store, request = sending.store, sending.request
    token = store.claim(request, sending.account.sign_in_id)
    assert store.mark_add_in_flight(request, token, None) and store.owner_resolve(request, 'Spotify')
    assert not store.record_late_answer(request, 'another attempt', 'accepted')
    assert not store.record_late_answer(request, '', 'accepted')
    assert store.delivery_state(request)['delivery_outcome'] == 'uncertain'     # sent, and nobody knows
    assert store.record_late_answer(request, token, 'accepted')
    assert not store.record_late_answer(request, token, 'rejected')             # one answer, once
    assert store.delivery_state(request)['delivery_outcome'] == 'accepted'
    assert not store.record_acceptance(request, token) and not store.release_unsubmitted(request, token)
    with pytest.raises(ValueError):
        store.record_late_answer(request, token, 'probably')


def test_a_request_that_was_never_sent_says_so_when_it_is_marked_played(sending):
    assert sending.settle('played')
    assert sending.state['delivery_outcome'] == '' and sending.state['attempts'] == 0


# ------------------------------------------------------------------------------------------- Apple Music

@pytest.mark.parametrize('answer, outcome', [
    (Delivery(True, 'Verified (invented).'), 'confirmed'),
    (Delivery(False, 'Playing Next could not be read (invented).', uncertain=True), 'uncertain')])
@pytest.mark.parametrize('action', ['owner_resolve', 'owner_mark_played'])
def test_apple_music_in_the_background_keeps_it_too(tmp_path, monkeypatch, action, answer, outcome):
    store = QueueStore(tmp_path / 'requests.db')
    worker = AutoQueueService(store, None, lambda: True, alpha_enabled=lambda: True)
    request, _ = store.add(Track('Slow Orbit', 'Juniper', 'Satellites', 228000, '1566'), 'ada', 'ada')

    def deliver(track, gate, position):
        assert gate({'rows': []})                           # from here on it may be in Apple Music
        assert getattr(store, action)(request, expect=('verifying', 'add_in_flight'))
        return answer
    monkeypatch.setattr(type(worker.apple), 'can_gate', property(lambda self: True))
    monkeypatch.setattr(worker, '_apple_adapter', worker.apple)
    monkeypatch.setattr(worker.apple, 'deliver_gated', deliver)
    try:
        worker.run_once()
        after = store.delivery_state(request)
        assert (after['status'], after['delivery_outcome']) == (
            'removed' if action == 'owner_resolve' else 'played', outcome)
    finally:
        worker.stop()
        store.close()

@pytest.mark.parametrize('answer, outcome', [
    (Delivery(True, 'Verified (invented).'), 'confirmed'),
    (Delivery(False, 'Playing Next could not be read (invented).', uncertain=True), 'uncertain')])
def test_a_song_that_starts_before_its_add_is_answered_keeps_it_too(tmp_path, monkeypatch, answer, outcome):
    """No click this time: Apple Music starts the song while Spindle still reads Playing Next, so the chat
    engine records the request as played before the answer is in."""
    store = QueueStore(tmp_path / 'requests.db')
    worker = AutoQueueService(store, None, lambda: True, alpha_enabled=lambda: True)
    engine = CommandEngine(store, None, Settings())
    song = Track('Slow Orbit', 'Juniper', 'Satellites', 228000, '1566')
    request, _ = store.add(song, 'ada', 'ada')
    engine.set_current(Track('Velvet Static', 'Oro Lane', 'Coastal', 176000, '1567', playing=True))
    at_once = []

    def deliver(track, gate, position):
        assert gate({'rows': []})
        engine.set_current(replace(song, playing=True))
        at_once.append(stage3_soak.adds_too_many('apple_music', {'1566': 1}, stage3_soak.adds_recorded(store.conn)))
        return answer
    monkeypatch.setattr(type(worker.apple), 'can_gate', property(lambda self: True))
    monkeypatch.setattr(worker, '_apple_adapter', worker.apple)
    monkeypatch.setattr(worker.apple, 'deliver_gated', deliver)
    try:
        worker.run_once()
        after = store.delivery_state(request)
        assert at_once == [[]]
        assert (after['status'], after['delivery_outcome'], after['attempts']) == ('played', outcome, 1)
    finally:
        worker.stop()
        store.close()


def test_a_song_seen_playing_before_anything_was_sent_records_no_send(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    request, _ = store.add(Track('Slow Orbit', 'Juniper', 'Satellites', 228000, '1566'), 'ada', 'ada')
    token = store.claim(request, 'uia2')
    assert store.change(request, 'played') and store.delivery_state(request)['delivery_outcome'] == ''
    assert not store.mark_add_in_flight(request, token, None)       # and it cannot be sent any more
    assert not store.record_late_answer(request, token, 'confirmed')
    store.close()
