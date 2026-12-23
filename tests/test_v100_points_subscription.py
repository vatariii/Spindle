"""1.0.0: the redemption subscription follows the chosen reward, and says so honestly.

Choosing or creating a reward, changing it, and coming back to Apple Music while connected end with one
live subscription for that reward, or with a sentence and a button. A refusal lasts for one connection,
a busy Twitch is asked again when it said to, and a paid request that was only recorded is taken on the
next connection once Spindle knows what it needs to know.

Real parts: the request database, the ledger, the command engine, the Twitch client and the window.
Fakes: the EventSub socket, the Helix session (which keeps subscriptions per session, as Twitch does)
and the keyring.
"""
import asyncio
import threading
import types

import pytest
import requests

from spindle import channel_points as cp
from spindle import twitch
from spindle.twitch import TwitchClient
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)
from tests.test_stage1_live import revocation as stream_revocation, stream_event
from tests.test_stage1_rewards import (BROADCASTER, CLOSE, FakeHTTP, FakeSocket, OTHER_REWARD, REWARD, Response,
                                       Twitch, chat, key, notification, redemption, revocation, row, run_client,
                                       settings, until, welcome, world)  # noqa: F401  (world is a fixture)
from tests.test_stage1_twitch import reconnect
from tests.test_stage2_points import wait_for
from tests.test_v100_twitch_lifecycle import client_for, connect, in_thread

MINE = {'id': REWARD, 'title': 'Request a song', 'managed': True}
OTHER = {'id': OTHER_REWARD, 'title': 'Other', 'managed': True}
SPOTIFY = types.SimpleNamespace(name='spotify', is_apple=False, profile=types.SimpleNamespace(display_name='Spotify'))


class LiveTwitch(Twitch):
    """The fake Twitch, which also keeps its subscriptions: one per type and condition on a session (a second
    is a 409), listed and deleted by id; a move of the session (``moved``) takes them along."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.rewards[OTHER_REWARD] = {'id': OTHER_REWARD, 'title': 'Other', 'cost': 50, 'is_enabled': True}
        self.held = {}                      # subscription id -> body
        self.script['DELETE'] = []
        self.script['STREAMS'] = []         # answers to Get Streams; then ``live``
        self.live = True
        self.moved = {}
        self.deleted = []

    def handler(self, method, url, kwargs):
        if '/helix/streams?' in url:
            if self.script['STREAMS']:
                return self._scripted('STREAMS')
            return Response(200, {'data': [{'type': 'live'}] if self.live else []})
        if '/helix/eventsub/subscriptions' in url:
            if method == 'GET':
                return Response(200, {'data': [
                    {'id': i, 'status': 'enabled', 'type': b['type'], 'condition': b['condition'],
                     'transport': b['transport']} for i, b in self.held.items()]})
            if method == 'DELETE':
                if self.script['DELETE']:
                    return self._scripted('DELETE')
                sub = url.rsplit('id=', 1)[1]
                self.deleted.append(sub)
                return Response(204 if self.held.pop(sub, None) else 404, {})
            body = kwargs['json']
            self.subscriptions.append(body)
            if self.script['SUB'] and body['type'] == cp.REDEMPTION_ADD:
                answer = self._scripted('SUB', body)
                if answer is not None:
                    return answer
            if any(b['type'] == body['type'] and b['condition'] == body['condition']
                   and b['transport']['session_id'] == body['transport']['session_id'] for b in self.held.values()):
                return Response(409, {'message': 'subscription already exists'})
            return Response(202, {'data': [{'id': self.keep(body), 'status': 'enabled'}]})
        return super().handler(method, url, kwargs)

    def _scripted(self, which, *args):
        answer = self.script[which].pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer(*args) if callable(answer) else answer

    def keep(self, body):
        sub = f'sub-{len(self.subscriptions)}'
        self.held[sub] = body
        return sub

    def on(self, session='session-1'):
        """The rewards whose redemptions this session gets."""
        return sorted(b['condition'].get('reward_id') for b in self.held.values()
                      if b['type'] == cp.REDEMPTION_ADD and b['transport']['session_id'] == session)

    def asked(self):
        return [b['condition'].get('reward_id') for b in self.subscriptions if b['type'] == cp.REDEMPTION_ADD]


@pytest.fixture
def live(world):  # noqa: F811
    def make(**kw):
        w = world(fake=LiveTwitch(), **{'prefs': settings(), **kw})
        scopes = w.points.granted_scopes
        w.points.session_ended()            # ``world`` begins connected; here only the client's welcome does that
        w.points.granted_scopes = scopes    # what the sign-in will say (``run_client`` reads it here)
        return w
    return make


def sentence(w):
    return w.points.availability().sentence


def takes(w, title='Request a song'):
    return sentence(w).startswith(f'Spindle takes song requests from "{title}"')


def recorded(w, rid='redemption-1', text='synthetic song', reward=REWARD, **kw):
    """A paid request as a crash or a close leaves it: recorded, neither taken nor refused."""
    w.fake.status[rid] = 'UNFULFILLED'
    assert w.points.ledger.receive(cp.Redemption(
        *key(rid, reward), managed=True, client_id='client-id', user_id=f'v-{rid}', user_name='fan',
        user_input=text, cost=500, **kw))


# ------------------------------------------------------------------------------- TW-1: the chosen reward

def test_choosing_the_first_reward_while_connected_takes_its_redemptions(live, monkeypatch):
    w = live(prefs=settings(channel_points_reward_id='', channel_points_reward_title=''))
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: w.points.identity().broadcaster_id == BROADCASTER)
        await asyncio.sleep(0.05)
        assert w.fake.asked() == []
        w.points.choose_reward(MINE)
        assert not takes(w)                                                     # not before Twitch said yes
        await until(lambda: takes(w))
        assert w.fake.on() == [REWARD]
        w.fake.status['redemption-1'] = 'UNFULFILLED'
        socket.feed(notification('n1', redemption()))
        await until(lambda: row(w) is not None and row(w).intake == 'admitted')
        w.points.choose_reward(MINE)                                            # the same one again
        await asyncio.sleep(0.05)
        assert takes(w) and w.fake.asked() == [REWARD]                          # and never a second one
        assert w.points.problem == ''

    run_client(w, monkeypatch, [socket], scenario)
    assert not takes(w) and 'not connected' in sentence(w)                      # nor once Twitch was left


def test_changing_the_reward_leaves_one_subscription_and_keeps_what_was_paid(live, monkeypatch):
    w = live()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: takes(w))
        recorded(w, 'paid-before')                                              # with the first reward
        w.points.choose_reward(OTHER)
        assert not takes(w, 'Other')
        await until(lambda: takes(w, 'Other') and w.fake.on() == [OTHER_REWARD])
        socket.feed(notification('n2', redemption('new', 'synthetic song new', reward=OTHER_REWARD, user_id='v2')))
        w.fake.status['new'] = 'UNFULFILLED'
        await until(lambda: row(w, 'new', OTHER_REWARD) is not None
                    and row(w, 'new', OTHER_REWARD).intake == 'admitted')
        for reward in (MINE, OTHER, MINE):                                      # there and back, quickly
            w.points.choose_reward(reward)
        await until(lambda: takes(w) and w.fake.on() == [REWARD])
        await asyncio.sleep(0.05)
        assert w.fake.on() == [REWARD] and w.points.problem == ''
        socket.feed(CLOSE)

    second = FakeSocket()

    async def both(task):
        await scenario(task)
        w.points.choose_reward(OTHER)
        second.feed(welcome('session-2'))
        await until(lambda: takes(w, 'Other') and w.fake.on('session-2') == [OTHER_REWARD])
        await until(lambda: row(w, 'paid-before').intake == 'admitted')         # of the reward left behind

    run_client(w, monkeypatch, [socket, second], both)
    assert row(w, 'paid-before').points == 'awaiting' and w.http.writes() == []


def test_a_reward_chosen_while_twitch_moves_the_session_is_followed_after_the_move(live, monkeypatch):
    w = live()
    first, second = FakeSocket(), FakeSocket()

    async def scenario(task):
        first.feed(welcome())
        await until(lambda: takes(w))
        first.feed(reconnect())
        await until(lambda: first.closed)
        w.points.choose_reward(OTHER)
        await asyncio.sleep(0.05)
        assert w.fake.asked() == [REWARD] and not takes(w, 'Other')
        second.feed(welcome())
        await until(lambda: takes(w, 'Other') and w.fake.on() == [OTHER_REWARD])

    run_client(w, monkeypatch, [first, second], scenario)


def test_coming_back_to_apple_music_while_connected_takes_redemptions(live, monkeypatch):
    w = live()
    apple, w.engine.session = w.engine.session, SPOTIFY
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: w.points.identity().broadcaster_id == BROADCASTER)
        await asyncio.sleep(0.05)
        assert w.fake.asked() == []
        w.engine.session = apple
        assert not takes(w)
        w.points.follow_reward()                                                # as the window does on the switch
        await until(lambda: takes(w))
        w.engine.session = SPOTIFY
        w.points.follow_reward()
        await asyncio.sleep(0.05)
        w.engine.session = apple
        w.points.follow_reward()
        await asyncio.sleep(0.05)
        assert takes(w) and w.fake.on() == [REWARD] and w.fake.asked() == [REWARD]

    run_client(w, monkeypatch, [socket], scenario)


def test_the_earlier_reward_is_let_go_even_when_twitch_is_busy_at_first(live, monkeypatch):
    monkeypatch.setattr(cp, 'FOLLOW_RETRY_SECONDS', 0.05)
    w = live()
    w.fake.script['DELETE'] = [Response(503, {}), requests.ConnectionError('reset')]
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: takes(w))
        w.points.choose_reward(OTHER)
        await until(lambda: w.fake.on() == [OTHER_REWARD])
        assert takes(w, 'Other') and w.fake.asked() == [REWARD, OTHER_REWARD]

    run_client(w, monkeypatch, [socket], scenario)


def test_a_reward_that_is_gone_says_so_and_choosing_another_one_works(live, monkeypatch):
    w = live()
    del w.fake.rewards[REWARD]
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: 'no longer exists' in w.points.problem)
        assert w.fake.asked() == [] and not w.points.availability().can_admit
        w.points.choose_reward(OTHER)
        await until(lambda: takes(w, 'Other'))
        assert w.fake.on() == [OTHER_REWARD]

    run_client(w, monkeypatch, [socket], scenario)


def test_a_late_refusal_about_the_reward_left_behind_says_nothing_about_the_new_one(live):
    w = live()
    client = client_for(w.points, w.engine, w.events)

    def refused(body):
        w.points.choose_reward(OTHER)                                           # while Twitch thinks about it
        return Response(403, {'message': 'not for this one'})
    w.fake.script['SUB'] = [refused]
    client._subscribe_rewards('session-1')
    assert w.points.problem == '' and not takes(w, 'Other')
    client._follow_reward()
    assert takes(w, 'Other') and w.fake.on() == [OTHER_REWARD]


@pytest.mark.parametrize('answer', ['503', 'reset'])
def test_a_removal_with_a_lost_answer_is_never_taken_as_still_subscribed(live, answer):
    w = live()
    client = connect(w)

    def applied_but_lost():
        w.fake.held = {i: b for i, b in w.fake.held.items() if b['condition']['reward_id'] != REWARD}
        if answer == 'reset':
            raise requests.ConnectionError('reset')
        return Response(503, {'message': 'Service Unavailable'})
    w.fake.script['DELETE'] = [applied_but_lost]
    w.points.choose_reward(OTHER)
    client._follow_reward()
    assert takes(w, 'Other') and w.fake.on() == [OTHER_REWARD]
    w.points.choose_reward(MINE)                                                # back to the one that is gone
    w.points._follow_at = None
    client._follow_reward()
    assert w.fake.on() == [REWARD] and takes(w)


def test_a_conflict_about_a_subscription_that_is_not_there_is_not_ready(live):
    w = live()
    w.fake.script['SUB'] = [Response(409, {'message': 'subscription already exists'})]
    connect(w)
    assert w.fake.on() == [] and not takes(w)
    assert 'refused the subscription' in sentence(w)                            # and Settings offer to reconnect


def test_a_subscription_that_ends_while_others_are_let_go_is_no_problem(live):
    w = live()
    client = connect(w)
    w.fake.script['DELETE'] = [Response(503, {})]
    w.points.choose_reward(OTHER)
    client._follow_reward()                                                     # both are there now
    assert w.fake.on() == sorted([REWARD, OTHER_REWARD])
    w.fake.rewards['third'] = {'id': 'third', 'title': 'Third', 'cost': 5, 'is_enabled': True}

    def ended():
        for sub in [i for i, b in w.fake.held.items() if b['condition']['reward_id'] != 'third']:
            del w.fake.held[sub]
        for reward in (REWARD, OTHER_REWARD):                                   # what the reading loop does meanwhile
            client._reward_revoked({'payload': {'subscription': {'condition': {'reward_id': reward}}}})
        return Response(404, {})
    w.fake.script['DELETE'] = [ended]
    w.points.choose_reward({'id': 'third', 'title': 'Third', 'managed': True})
    w.points._follow_at = None
    client._follow_reward()
    assert takes(w, 'Third') and w.fake.on() == ['third']


def test_a_setup_that_failed_in_spindle_itself_is_tried_again(live, monkeypatch):
    monkeypatch.setattr(cp, 'FOLLOW_RETRY_SECONDS', 0.05)
    w = live()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: takes(w))
        w.fake.script['SUB'] = [RuntimeError('the credential vault is locked')]
        w.points.choose_reward(OTHER)
        await until(lambda: takes(w, 'Other') and w.fake.on() == [OTHER_REWARD])

    run_client(w, monkeypatch, [socket], scenario)
    assert any('could not be set up' in e for e in w.events)


def test_the_end_of_the_earlier_reward_s_subscription_does_not_stop_the_new_one(live, monkeypatch):
    w = live()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: takes(w))
        w.points.choose_reward(OTHER)
        await until(lambda: w.fake.on() == [OTHER_REWARD])
        late = revocation(cp.REDEMPTION_ADD)
        late['payload']['subscription']['condition'] = {'reward_id': REWARD}
        socket.feed(late, chat('c1', '!sr still here'))
        await until(lambda: len(w.fake.replies) == 1)
        assert takes(w, 'Other') and not w.points.permission_refused
        late = revocation(cp.REDEMPTION_ADD)
        late['payload']['subscription']['condition'] = {'reward_id': OTHER_REWARD}
        socket.feed(late)
        await until(lambda: w.points.permission_refused)
        assert not takes(w, 'Other')

    run_client(w, monkeypatch, [socket], scenario)


# ------------------------------------------------------------------------------- TW-2: a refusal is not for ever

def test_a_permission_allowed_again_takes_redemptions_again(live):
    w = live()
    client = connect(w)
    w.points.permission_lost('Twitch ended the Channel Points subscription.', client)
    assert not w.points.availability().can_admit
    w.points.choose_reward(MINE)                                                # does not bring a permission back
    assert not w.points.availability().can_admit and 'Twitch ended' in sentence(w)
    client.stop()
    connect(w, session='session-2')
    assert w.points.availability().can_admit and takes(w)
    assert w.fake.on('session-2') == [REWARD]


def test_a_refused_subscription_is_tried_again_on_the_next_connection(live):
    w = live()
    w.fake.script['SUB'] = [Response(400, {'message': 'bad request'})]
    client = connect(w)
    assert 'refused the subscription' in w.points.problem and not takes(w)
    client.stop()
    connect(w, session='session-2')
    assert w.points.problem == '' and takes(w) and w.fake.on('session-2') == [REWARD]


def test_a_client_that_was_stopped_does_not_clear_what_the_new_one_was_told(live):
    w = live()
    old = connect(w)
    old.stop()
    w.fake.script['SUB'] = [Response(403, {'message': 'no'})]
    connect(w, session='session-2')
    problem = w.points.problem
    assert problem
    old._subscribe_rewards('late-session')
    assert w.points.problem == problem


def test_a_busy_twitch_is_asked_again_by_itself_on_the_same_connection(live, monkeypatch):
    monkeypatch.setattr(cp, 'FOLLOW_RETRY_SECONDS', 0.05)
    w = live()

    def applied_but_503(body):
        w.fake.keep(body)                                                       # it took it, and said it had not
        return Response(503, {'message': 'Service Unavailable'})
    w.fake.script['SUB'] = [requests.ConnectionError('reset'), applied_but_503]
    socket = FakeSocket()
    seen = []

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr a song'))
        await until(lambda: len(w.fake.replies) == 1)                           # chat never waits for it
        await until(lambda: seen.append(sentence(w)) or takes(w))
        assert w.fake.on() == [REWARD]

    connects = run_client(w, monkeypatch, [socket], scenario)
    assert len(connects) == 1 and len(w.fake.asked()) == 2                      # read back, not sent a third time
    assert any('tries again' in s for s in seen)
    assert any('Channel Points' in e and 'tries again' in e for e in w.events)


@pytest.mark.parametrize('headers', [{'Retry-After': '600'}, 'reset', {}])
def test_the_wait_twitch_asks_for_is_kept_also_across_a_reconnect(live, headers):
    w = live()
    if headers == 'reset':
        headers = {'Ratelimit-Reset': str(cp._now().timestamp() + 600)}
    w.fake.script['SUB'] = [Response(429, {'message': 'Too Many Requests'}, headers)]
    client = connect(w)
    assert w.points.problem == '' and not takes(w) and 'tries again' in sentence(w)
    client._follow_reward()
    client.stop()
    client = connect(w, session='session-2')
    client._follow_reward()
    assert w.fake.asked() == [REWARD] and 'tries again' in sentence(w)          # not before the time it named
    left = w.points._follow_at - cp.time.monotonic()
    assert 590 < left <= 601 if headers else 25 < left <= cp.RATE_LIMIT_SECONDS
    w.points._follow_at = cp.time.monotonic()
    client._follow_reward()
    assert takes(w) and w.fake.on('session-2') == [REWARD]


@pytest.mark.parametrize('named', ['1e300', '99999999999999', 'Fri, 31 Dec 9999 23:59:59 GMT'])
def test_a_wait_that_cannot_be_meant_is_not_for_ever_and_can_be_shown(live, named):
    w = live()
    w.fake.script['SUB'] = [Response(429, {}, {'Retry-After': named})]
    connect(w)
    assert 'tries again' in sentence(w)
    assert w.points._follow_at <= cp.time.monotonic() + 24 * 3600       # a difference of the two is rounded


def test_a_rate_limit_while_checking_the_reward_waits_too(live):
    w = live()
    normal = w.http.handler
    w.http.handler = lambda method, url, kwargs: (
        Response(429, {}, {'Retry-After': '120'}) if url.endswith('/custom_rewards') else normal(method, url, kwargs))
    client = connect(w)
    assert w.fake.asked() == [] and w.points.problem == '' and 'tries again' in sentence(w)
    w.http.handler = normal
    client._follow_reward()
    assert w.fake.asked() == []
    w.points._follow_at = cp.time.monotonic()
    client._follow_reward()
    assert takes(w)


def test_a_login_refused_while_following_a_reward_stops_the_client(live, monkeypatch):
    w = live()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: takes(w))
        normal = w.http.handler

        def refused(method, url, kwargs):
            if 'id.twitch.tv' in url:
                return Response(400, {'message': 'Invalid refresh token'})
            return Response(401, {'message': 'Invalid OAuth token'}) if 'eventsub' in url else normal(method, url, kwargs)
        w.http.handler = refused
        w.points.choose_reward(OTHER)
        await asyncio.wait_for(asyncio.shield(task), 2)

    run_client(w, monkeypatch, [socket], scenario)
    assert any('revoked or has expired' in e for e in w.events) and not takes(w, 'Other')


# ------------------------------------------------------------------------------- TW-3: what was only recorded

def test_recorded_requests_wait_for_the_stream_and_are_taken_when_it_is_known(live, monkeypatch):
    w = live(prefs=settings(live_only=True))
    recorded(w)
    w.fake.live = True
    socket = FakeSocket()

    async def scenario(task):
        await until(lambda: w.client._commands is not None)
        await asyncio.sleep(0.05)
        assert row(w).intake == 'received' and row(w).intake_tries == 0         # nothing before the welcome
        socket.feed(welcome())
        await until(lambda: row(w).intake != 'received')

    run_client(w, monkeypatch, [socket], scenario)
    assert row(w).intake == 'admitted' and row(w).points == 'awaiting' and row(w).intake_tries == 1
    assert len(w.store.active()) == 1 and w.catalog.searches == ['synthetic song']


def test_an_unknown_live_state_leaves_a_paid_request_as_it_is(live):
    w = live(prefs=settings(live_only=True))
    recorded(w)
    assert w.points.admit_recorded(key()) is None
    assert row(w).intake == 'received' and row(w).intake_tries == 0 and w.points.reconcile() == []
    assert 'cannot tell yet' in w.engine.handle('v1', 'fan', '!sr a song')      # chat is answered as before
    w.engine.stream_live = False
    assert 'when the stream is live' in w.points.admit_recorded(key())
    assert row(w).intake == 'refused' and row(w).points == 'refund_pending'


def test_a_connection_lost_in_the_middle_of_taking_one_does_not_refuse_it(live, monkeypatch):
    w = live(prefs=settings(live_only=True))
    recorded(w)
    w.engine.stream_live = True
    begin = w.points.ledger.begin_intake

    def lost(k):
        w.engine.stream_live = None
        return begin(k)
    monkeypatch.setattr(w.points.ledger, 'begin_intake', lost)
    for _ in range(cp.MAX_INTAKE_TRIES + 2):
        w.engine.stream_live = True
        assert w.points.admit_recorded(key()) is None
        assert row(w).intake == 'received' and row(w).intake_tries == 0
    monkeypatch.undo()


def test_a_paid_request_left_when_the_connection_dropped_is_taken_on_the_next(live, monkeypatch):
    w = live(prefs=settings(live_only=True))
    first, second = FakeSocket(), FakeSocket()
    w.fake.status.update({'redemption-1': 'UNFULFILLED'})
    hold, busy = threading.Event(), threading.Event()
    best = w.catalog.best

    def slow(query, **kw):
        busy.set()
        assert hold.wait(5)
        return best(query, **kw)
    w.catalog.best = slow

    async def scenario(task):
        first.feed(welcome())
        await until(lambda: takes(w))
        first.feed(chat('c1', '!sr something slow', user_id='v9'), notification('n1', redemption()))
        await until(lambda: busy.is_set() and len(first.delivered) == 3)
        first.feed(CLOSE)
        await until(lambda: w.engine.stream_live is None)
        hold.set()
        await until(lambda: row(w) is not None)
        await asyncio.sleep(0.05)
        assert row(w).intake == 'received' and row(w).intake_tries == 0
        second.feed(welcome('session-2'))
        await until(lambda: row(w).intake == 'admitted')

    run_client(w, monkeypatch, [first, second], scenario)
    assert row(w).points == 'awaiting' and len(w.store.active()) == 2 and w.http.writes() == []


def test_a_live_state_twitch_gives_later_releases_what_waited(live, monkeypatch):
    monkeypatch.setattr(twitch, 'LIVE_RETRY_SECONDS', 0.05)
    w = live(prefs=settings(live_only=True))
    w.fake.script['STREAMS'] = [Response(503, {}), requests.ConnectionError('reset')]
    recorded(w)
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: row(w).intake == 'admitted')

    run_client(w, monkeypatch, [socket], scenario)
    assert row(w).intake_tries == 1 and len(w.store.active()) == 1
    assert any('waits until Twitch says whether the stream is live' in e for e in w.events)     # not in silence
    kinds = [s['type'] for s in w.fake.subscriptions]
    assert kinds.count('stream.online') == kinds.count('stream.offline') == 1   # only the reading is repeated


@pytest.mark.parametrize('how', ['refused', 'never answers', 'revoked'])
def test_when_twitch_cannot_say_whether_it_is_live_the_points_go_back(live, monkeypatch, how):
    monkeypatch.setattr(twitch, 'LIVE_RETRY_SECONDS', 0.01)
    w = live(prefs=settings(live_only=True))
    if how == 'refused':
        w.fake.script['STREAMS'] = [Response(403, {'message': 'no'})] * 9
    elif how == 'never answers':
        w.fake.script['STREAMS'] = [Response(503, {})] * 99
    if how != 'revoked':
        recorded(w)
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        if how == 'revoked':
            await until(lambda: w.engine.stream_live is True)
            socket.feed(stream_revocation('stream.online'))
            await until(lambda: w.engine.stream_live is None)
            w.fake.status['redemption-1'] = 'UNFULFILLED'
            socket.feed(notification('n1', redemption()))
        await until(lambda: w.fake.status.get('redemption-1') == 'CANCELED')

    run_client(w, monkeypatch, [socket], scenario)
    assert row(w).intake == 'refused' and w.http.writes() == ['redemption-1']
    assert any('cannot tell yet' in r and 'points will be returned' in r for r in w.fake.replies)


def test_what_waited_for_the_live_state_is_taken_in_the_order_it_came(live):
    w = live(prefs=settings(live_only=True))
    for rid in ('zz-first', 'mm-second', 'aa-third'):
        recorded(w, rid)
        assert w.points.admit_recorded(key(rid)) is None
    w.engine.stream_live = True
    assert w.points.released() == [key('zz-first'), key('mm-second'), key('aa-third')]
    assert w.points.released() == []


@pytest.mark.parametrize('lost', [Response(503, {}), requests.ConnectionError('reset')])
def test_a_last_look_that_ends_after_the_connection_dropped_refuses_nothing(live, lost):
    w = live(prefs=settings(live_only=True))
    recorded(w)
    client = connect(w)
    client._watch_connection, client._live_tries = client._connection, twitch.LIVE_TRIES - 1

    def dropped():
        client._session_id = None                                               # the reading loop, meanwhile
        client._set_live(None)
        if isinstance(lost, Exception):
            raise lost
        return lost
    w.fake.script['STREAMS'] = [dropped]
    client._look_whether_live()
    assert w.points.admit_recorded(key()) is None and row(w).intake == 'received'   # the next connection may know
    client._connection += 1                                                     # and it does
    client._session_id = 'session-2'
    client._look_whether_live()
    assert w.points.released() == [key()] and w.points.admit_recorded(key())
    assert row(w).intake == 'admitted'


def test_turning_only_while_live_off_releases_what_waited(live, monkeypatch):
    w = live(prefs=settings(live_only=True))
    w.fake.script['STREAMS'] = [Response(503, {})] * 99
    recorded(w)
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: any('waits until' in e for e in w.events))
        w.prefs.live_only = False
        await until(lambda: row(w).intake == 'admitted')

    run_client(w, monkeypatch, [socket], scenario)
    assert row(w).points == 'awaiting'


def test_an_admission_that_failed_is_tried_again_at_the_next_connection_only(live, monkeypatch):
    w = live()
    handle, tries = w.engine.handle, []

    def fails(*a, **kw):
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError('database is locked')
        return handle(*a, **kw)
    w.engine.handle = fails
    w.fake.status['redemption-1'] = 'UNFULFILLED'
    first, second = FakeSocket(), FakeSocket()

    async def scenario(task):
        first.feed(welcome(), notification('n1', redemption()))
        await until(lambda: any('tries again at the next connection' in e for e in w.events))
        await asyncio.sleep(0.1)
        assert len(tries) == 1 and row(w).intake == 'received'
        first.feed(CLOSE)
        second.feed(welcome('session-2'))
        await until(lambda: row(w).intake == 'admitted')

    run_client(w, monkeypatch, [first, second], scenario)
    assert len(tries) == 2 and row(w).intake_tries == 2 and len(w.store.active()) == 1


def test_a_request_that_keeps_failing_is_refused_after_the_limit_over_connections(live, monkeypatch):
    w = live()
    tries = []

    def fails(*a, **kw):
        tries.append(1)
        raise RuntimeError('database is locked')
    w.engine.handle = fails
    recorded(w)
    sockets = [FakeSocket() for _ in range(cp.MAX_INTAKE_TRIES + 1)]

    async def scenario(task):
        for n, socket in enumerate(list(sockets), 1):
            socket.feed(welcome(f'session-{n}'))
            if n <= cp.MAX_INTAKE_TRIES:
                await until(lambda: len(tries) == n)
                socket.feed(CLOSE)
        await until(lambda: w.fake.status['redemption-1'] == 'CANCELED')

    run_client(w, monkeypatch, list(sockets), scenario)
    assert len(tries) == cp.MAX_INTAKE_TRIES and w.http.writes() == ['redemption-1']


# ------------------------------------------------------------------------------- LIFE-3: leaving during a sign-in

def test_stopping_during_a_sign_in_ends_its_wait_at_once(monkeypatch):
    asked = []

    def handler(method, url, kwargs):
        if url.endswith('/oauth2/device'):
            return Response(200, {'user_code': 'ABCD', 'verification_uri': 'https://www.twitch.tv/activate',
                                  'device_code': 'dev', 'interval': 5, 'expires_in': 1800})
        asked.append(url)
        return Response(400, {'message': 'authorization_pending'})
    monkeypatch.setattr(twitch.requests, 'Session', lambda: FakeHTTP(handler))
    monkeypatch.setattr(twitch.webbrowser, 'open', lambda url: shown.set())
    shown = threading.Event()
    client = TwitchClient('client-id', None, lambda m: None, lambda m: None)
    client.running = True
    ended = []

    def sign_in():
        try:
            client.authorize()
        except twitch.TwitchError as exc:
            ended.append(str(exc))
    thread = in_thread(sign_in)
    assert shown.wait(5)
    client.stop()
    thread.join(1)
    assert not thread.is_alive() and 'canceled' in ended[0] and asked == []


# ------------------------------------------------------------------------------- in the window

@pytest.fixture
def desk(qapp, window, monkeypatch):  # noqa: F811
    """The window with Channel Points on and a client of its own, connected through a fake socket."""
    fake = LiveTwitch()
    http = FakeHTTP(fake.handler)
    monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
    monkeypatch.setattr(twitch, 'REWARDS_SYNC_SECONDS', 0.02)
    s = window.settings
    s.channel_points_enabled, s.twitch_client_id = True, 'client-id'
    monkeypatch.setattr(TwitchClient, 'authorize', lambda self: (
        setattr(self, 'granted_scopes', set(twitch.SCOPES.split()) | {cp.MANAGE_SCOPE}),
        setattr(self, 'token', {'access_token': 'fake', 'refresh_token': 'fake', 'expires_at': 9e12})))
    sockets = []

    def connect_to(url, **kw):
        sockets.append(FakeSocket())
        sockets[-1].feed(welcome(f'session-{len(sockets)}'))
        return sockets[-1]
    monkeypatch.setattr(twitch.websockets, 'connect', connect_to)
    window.show_page('settings')
    section = window.settings_page.points_section
    w = types.SimpleNamespace(window=window, points=window.points, fake=fake, http=http, qapp=qapp, prefs=s,
                              section=section, sockets=sockets)
    yield w
    threads = [t for t in threading.enumerate() if 'witch' in t.name]
    if window.twitch is not None:
        window.twitch.stop()
    for t in threads:
        t.join(5)
    window.twitch = None


def test_settings_say_ready_only_once_twitch_confirmed_the_reward(desk):
    w = desk
    w.window.connect_twitch()
    assert wait_for(w.qapp, lambda: w.window.twitch_state == 'connected')
    assert 'Choose the reward' in w.section.state.text()
    hold = threading.Event()
    w.fake.script['SUB'] = [lambda body: hold.wait(5) and None]
    w.section._use(MINE)
    assert 'setting up' in w.section.state.text() and w.section.reconnect_button.isHidden()
    hold.set()
    assert wait_for(w.qapp, lambda: w.section.state.text().startswith('Spindle takes song requests from "Request a'))
    assert w.fake.on() == [REWARD] and w.section.reconnect_button.isHidden()
    w.window._disconnect_twitch()
    pump(w.qapp)
    w.section.refresh()
    assert 'Spindle takes song requests' not in w.section.state.text()


def test_settings_offer_to_reconnect_when_twitch_refused_the_reward(desk):
    w = desk
    w.window.connect_twitch()
    assert wait_for(w.qapp, lambda: w.window.twitch_state == 'connected')
    w.fake.script['SUB'] = [Response(400, {'message': 'bad request'})]
    w.section._use(MINE)
    assert wait_for(w.qapp, lambda: 'refused the subscription' in w.section.state.text())
    assert not w.section.reconnect_button.isHidden()
    w.section.reconnect_button.click()
    assert wait_for(w.qapp, lambda: w.section.state.text().startswith('Spindle takes song requests from "Request a'))
    assert w.fake.on('session-2') == [REWARD] and w.section.reconnect_button.isHidden()


def test_switching_channel_points_off_and_on_again_follows_the_reward(desk):
    w = desk
    w.prefs.channel_points_reward_id, w.prefs.channel_points_reward_managed = REWARD, True
    w.window.connect_twitch()
    assert wait_for(w.qapp, lambda: w.fake.on() == [REWARD])
    w.section.enabled.setChecked(False)
    w.sockets[0].inbox._loop.call_soon_threadsafe(w.sockets[0].feed, CLOSE)
    w.window.twitch._pause = lambda seconds: asyncio.sleep(0)
    assert wait_for(w.qapp, lambda: len(w.sockets) == 2 and w.window.twitch_state == 'connected')
    assert w.fake.on('session-2') == []
    w.section.enabled.setChecked(True)
    assert wait_for(w.qapp, lambda: w.fake.on('session-2') == [REWARD])
    assert wait_for(w.qapp, lambda: w.section.state.text().startswith('Spindle takes song requests from'))


def test_the_window_follows_the_reward_on_the_way_back_to_apple_music(desk, monkeypatch):
    w = desk
    asked = []
    monkeypatch.setattr(w.points, 'follow_reward', lambda: asked.append(w.window.engine.session.name))
    w.window._provider_switched(w.window._active_session())
    assert asked == ['apple_music']
