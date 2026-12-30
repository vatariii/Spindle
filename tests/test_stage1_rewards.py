"""Stage 1 B5: Channel Points song requests.

Nothing here reaches Twitch, Apple Music or the Windows Credential Manager: the EventSub socket,
the Helix session and keyring are fakes, every ID and token is made up, and no reward or point
balance anywhere is changed.
"""
import asyncio
import json
import sqlite3
import threading
import types

import pytest
import requests

from spindle import twitch
from spindle import channel_points as cp
from spindle.channel_points import ChannelPoints, RewardsError
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.queue_store import QueueError, QueueStore, SCHEMA_VERSION
from spindle.settings import Settings
from spindle.twitch import TwitchClient

BROADCASTER = 'broadcaster-id'
REWARD = 'reward-spindle'
OTHER_REWARD = 'reward-dashboard'
CLOSE = object()


# ------------------------------------------------------------------------------------- fakes

class Catalog:
    def __init__(self):
        self.searches = []

    def best(self, query, prefer_clean=False):
        self.searches.append(query)
        if 'nothing' in query:
            from spindle.catalog import CatalogError
            raise CatalogError('No Apple Music song matched that request.')
        slug = ''.join(ch for ch in query.lower() if ch.isalnum())[:20]
        return Track(query.title(), 'Synthetic Artist', 'Synthetic Album', 180000, f'id-{slug}',
                     f'https://music.apple.com/us/song/{slug}/1')


class Response:
    def __init__(self, status, data=None, headers=None):
        self.status_code, self._data = status, data if data is not None else {}
        self.text = json.dumps(self._data)
        self.headers = headers or {}

    def json(self):
        return self._data


class FakeHTTP:
    """Stands in for requests.Session. handler(method, url, kwargs) returns a Response or raises."""

    def __init__(self, handler):
        self.handler, self.calls, self.closed = handler, [], False
        self.lock = threading.Lock()

    def request(self, method, url, timeout=None, **kwargs):
        with self.lock:
            self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)

    def close(self):
        self.closed = True

    def count(self, fragment, method=None):
        return sum(1 for m, url, _ in self.calls if url.endswith(fragment) and (method is None or m == method))

    def writes(self):
        return [(k.get('params') or {}).get('id') for m, u, k in self.calls
                if m == 'PATCH' and u.endswith('/redemptions')]


class Twitch:
    """A tiny fake of the Channel Points part of Helix: redemptions with a status, writable only
    while UNFULFILLED (as Twitch documents). ``script`` gives canned answers per call, in order."""

    def __init__(self, managed=True, broadcaster_type='affiliate'):
        self.status = {}                    # redemption id -> UNFULFILLED / FULFILLED / CANCELED
        self.managed = managed
        self.broadcaster_type = broadcaster_type
        self.rewards = {REWARD: {'id': REWARD, 'title': 'Request a song', 'cost': 500, 'is_enabled': True,
                                 'should_redemptions_skip_request_queue': False}}
        self.script = {'PATCH': [], 'GET': [], 'SUB': []}
        self.subscriptions = []
        self.replies = []

    def handler(self, method, url, kwargs):
        params = kwargs.get('params') or {}
        if url.endswith('/helix/users'):
            return Response(200, {'data': [{'id': BROADCASTER, 'login': 'streamer',
                                            'broadcaster_type': self.broadcaster_type}]})
        if url.endswith('/helix/eventsub/subscriptions'):
            self.subscriptions.append(kwargs['json'])
            if self.script['SUB'] and kwargs['json']['type'] == cp.REDEMPTION_ADD:
                return self.script['SUB'].pop(0)
            return Response(202, {'data': []})
        if url.endswith('/helix/chat/messages'):
            self.replies.append(kwargs['json']['message'])
            return Response(200, {'data': [{'is_sent': True, 'message_id': f'sent-{len(self.replies)}'}]})
        if url.endswith('/custom_rewards/redemptions'):
            if self.script[method]:
                answer = self.script[method].pop(0)
                if isinstance(answer, BaseException):
                    raise answer
                if callable(answer):
                    answer = answer(params, kwargs)
                if answer is not None:
                    return answer
            if self.broadcaster_type not in ('affiliate', 'partner') or not self.managed:
                return Response(403, {'message': 'Forbidden'})
            rid = params['id']
            if params.get('reward_id') not in self.rewards or rid not in self.status:
                return Response(404, {'message': 'Not Found'})
            if method == 'GET':
                return Response(200, {'data': [{'id': rid, 'status': self.status[rid]}]})
            if self.status[rid] != 'UNFULFILLED':
                return Response(404, {'message': 'Not Found'})
            self.status[rid] = kwargs['json']['status']
            return Response(200, {'data': [{'id': rid, 'status': self.status[rid]}]})
        if url.endswith('/channel_points/custom_rewards'):
            if self.broadcaster_type not in ('affiliate', 'partner'):
                return Response(403, {'message': 'The broadcaster is not a partner or affiliate.'})
            if method == 'POST':
                reward = {'id': 'reward-new', 'title': kwargs['json']['title'], 'cost': kwargs['json']['cost'],
                          **kwargs['json']}
                self.rewards['reward-new'] = reward
                return Response(200, {'data': [reward]})
            ids = params.get('id')
            found = [r for r in self.rewards.values() if ids in (None, r['id'])]
            if params.get('only_manageable_rewards') == 'true' and not self.managed:
                found = []
            if ids is not None and not found and ids not in self.rewards:
                return Response(404, {'message': 'Not Found'})
            return Response(200, {'data': found})
        raise AssertionError(f'unexpected call {method} {url}')


class FakeKeyring:
    def __init__(self):
        self.saved = {}

    def get_password(self, service, user):
        return self.saved.get((service, user))

    def set_password(self, service, user, value):
        self.saved[(service, user)] = value


def settings(**changes):
    base = dict(cooldown_seconds=0, channel_points_enabled=True, channel_points_reward_id=REWARD,
                channel_points_reward_title='Request a song', channel_points_reward_managed=True)
    base.update(changes)
    return Settings(**base)


def redemption(rid='redemption-1', text='synthetic song', user_id='viewer-1', user='fan', reward=REWARD,
               status='unfulfilled'):
    return {'id': rid, 'broadcaster_user_id': BROADCASTER, 'broadcaster_user_login': 'streamer',
            'user_id': user_id, 'user_login': user, 'user_name': user, 'user_input': text, 'status': status,
            'reward': {'id': reward, 'title': 'Request a song', 'cost': 500, 'prompt': 'Type a song'},
            'redeemed_at': '2026-12-16T12:00:00Z'}


def key(rid='redemption-1', reward=REWARD):
    return (BROADCASTER, reward, rid)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A real request database and command engine, a fake Twitch, and a Twitch client that is
    'connected' (no socket) for the sync worker."""
    monkeypatch.setattr(twitch, 'keyring', FakeKeyring())

    def build(prefs=None, fake=None, scopes=(cp.MANAGE_SCOPE,), provider_session=None):
        fake = fake or Twitch()
        http = FakeHTTP(fake.handler)
        monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
        store = QueueStore(tmp_path / 'queue.db')
        prefs = prefs or settings()
        catalog = Catalog()
        engine = CommandEngine(store, catalog, prefs)
        if provider_session is not None:
            engine.session = provider_session
        events = []
        points = ChannelPoints(store, engine, prefs, events.append)
        points.granted_scopes = set(twitch.SCOPES.split()) | set(scopes)
        points.broadcaster_type = fake.broadcaster_type
        points.client_id = 'client-id'
        points.session_started(BROADCASTER)     # as the client does when it sets Channel Points up
        client = TwitchClient('client-id', engine, events.append, events.append, rewards=points)
        client.token = {'access_token': 'fake-access', 'refresh_token': 'fake-refresh', 'expires_at': 9e12}
        client.user_id, client.user_name = BROADCASTER, 'streamer'
        client.running = True
        return types.SimpleNamespace(store=store, engine=engine, points=points, client=client, http=http,
                                     fake=fake, events=events, catalog=catalog, prefs=prefs, path=tmp_path / 'queue.db')
    return build


def admit(w, rid='redemption-1', text='synthetic song', **kw):
    w.fake.status.setdefault(rid, 'UNFULFILLED')
    return w.points.process(redemption(rid, text, **kw), f'msg-{rid}', broadcaster_user_id=BROADCASTER)


def row(w, rid='redemption-1', reward=REWARD):
    return w.points.ledger.get(key(rid, reward))


def shown(w, k=None):
    """What the interface showed for a redemption: its state, version and the identity then."""
    item = w.points.ledger.get(k or key())
    return dict(shown_points=item.points, shown_version=item.version, identity=w.points.identity())


# ------------------------------------------------------------------------------------- scopes and opt-in

def test_chat_scopes_are_unchanged_and_the_extra_scope_is_the_least_one():
    assert twitch.SCOPES == 'user:read:chat user:write:chat'
    assert cp.requested_scopes(twitch.SCOPES) == twitch.SCOPES
    assert cp.requested_scopes(twitch.SCOPES, cp.MANAGE_SCOPE) == twitch.SCOPES + ' channel:manage:redemptions'
    assert cp.scope_for(managed=False) == 'channel:read:redemptions'
    assert cp.scope_for(managed=True) == 'channel:manage:redemptions'
    assert cp.has_scope({cp.MANAGE_SCOPE}, cp.READ_SCOPE) and not cp.has_scope({cp.READ_SCOPE}, cp.MANAGE_SCOPE)
    assert Settings().channel_points_enabled is False                  # off by default


def _auth_client(monkeypatch, validate_scopes, ask_extra):
    keys = FakeKeyring()
    monkeypatch.setattr(twitch, 'keyring', keys)
    monkeypatch.setattr(TwitchClient, '_wait_for_answer', lambda self, seconds: None)
    monkeypatch.setattr(twitch.webbrowser, 'open', lambda url: None)
    asked = []

    def handler(method, url, kwargs):
        if url.endswith('/oauth2/validate'):
            return Response(200, {'client_id': 'client-id', 'scopes': validate_scopes})
        if url.endswith('/oauth2/device'):
            asked.append(kwargs['data']['scopes'])
            return Response(200, {'user_code': 'ABCD', 'verification_uri': 'https://www.twitch.tv/activate',
                                  'device_code': 'dev', 'interval': 5, 'expires_in': 1800})
        if url.endswith('/oauth2/token'):
            return Response(200, {'access_token': 'fake-new', 'refresh_token': 'fake-r2', 'expires_in': 3600,
                                  'scope': kwargs['data']['scopes'].split()})
        raise AssertionError(url)
    http = FakeHTTP(handler)
    monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
    client = TwitchClient('client-id', None, lambda m: None, lambda m: None,
                          extra_scopes=cp.MANAGE_SCOPE, ask_extra_scopes=ask_extra)
    keys.set_password(twitch.KEYRING_SERVICE, 'client-id', json.dumps({'access_token': 'fake-old',
                                                                       'refresh_token': 'r', 'expires_at': 9e12}))
    client.running = True
    return client, asked


def test_existing_logins_are_never_asked_to_sign_in_again(monkeypatch):
    client, asked = _auth_client(monkeypatch, ['user:read:chat', 'user:write:chat'], ask_extra=False)
    client.authorize()
    assert asked == []                                                  # no device flow, no new consent
    assert client.granted_scopes == {'user:read:chat', 'user:write:chat'}


def test_allowing_channel_points_asks_for_exactly_one_more_scope(monkeypatch):
    client, asked = _auth_client(monkeypatch, ['user:read:chat', 'user:write:chat'], ask_extra=True)
    client.authorize()
    assert asked == ['user:read:chat user:write:chat channel:manage:redemptions']
    assert cp.MANAGE_SCOPE in client.granted_scopes


def test_a_login_that_already_allows_it_is_kept(monkeypatch):
    client, asked = _auth_client(monkeypatch, ['user:read:chat', 'user:write:chat', cp.MANAGE_SCOPE], ask_extra=True)
    client.authorize()
    assert asked == []


def test_availability_explains_every_disabled_state():
    s = settings()
    ready = cp.availability(s, provider='apple_music', granted_scopes={cp.MANAGE_SCOPE}, broadcaster_type='partner')
    assert ready.state == 'ready' and ready.can_manage
    assert cp.availability(Settings(), provider='apple_music').state == 'off'
    spotify = cp.availability(s, provider='spotify', granted_scopes={cp.MANAGE_SCOPE}, broadcaster_type='partner')
    assert spotify.state == 'ready' and spotify.can_manage and 'Spotify accepts the song' in spotify.sentence
    other = cp.availability(s, provider='synthetic', granted_scopes={cp.MANAGE_SCOPE}, broadcaster_type='partner')
    assert other.state == 'unavailable_provider' and not other.can_admit
    plain = cp.availability(s, provider='apple_music', granted_scopes={cp.MANAGE_SCOPE}, broadcaster_type='')
    assert plain.state == 'not_eligible' and 'Affiliate or Partner' in plain.sentence and 'Chat requests keep working' in plain.sentence
    missing = cp.availability(s, provider='apple_music', granted_scopes={'user:read:chat'}, broadcaster_type='affiliate')
    assert missing.state == 'needs_permission' and not missing.can_admit
    external = cp.availability(settings(channel_points_reward_managed=False), provider='apple_music',
                               granted_scopes={cp.READ_SCOPE}, broadcaster_type='affiliate')
    assert external.state == 'ready_external' and external.can_admit and not external.can_manage
    assert 'cannot complete or refund' in external.sentence
    assert cp.availability(settings(channel_points_reward_id=''), provider='apple_music').state == 'no_reward'


# ------------------------------------------------------------------------------------- EventSub through the client

class FakeSocket:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.delivered = []
        self.closed = False

    def feed(self, *messages):
        for message in messages:
            self.inbox.put_nowait(message)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.inbox.get()
        if item is CLOSE:
            raise StopAsyncIteration
        self.delivered.append(item)
        return json.dumps(item)


def welcome(session='session-1'):
    return {'metadata': {'message_type': 'session_welcome'},
            'payload': {'session': {'id': session, 'keepalive_timeout_seconds': 10}}}


def notification(message_id, event):
    return {'metadata': {'message_type': 'notification', 'message_id': message_id,
                         'subscription_type': cp.REDEMPTION_ADD},
            'payload': {'subscription': {'type': cp.REDEMPTION_ADD}, 'event': event}}


def chat(message_id, text, user='fan', user_id='viewer-1'):
    return {'metadata': {'message_type': 'notification', 'message_id': message_id,
                         'subscription_type': 'channel.chat.message'},
            'payload': {'event': {'message_id': f'chat-{message_id}', 'chatter_user_id': user_id,
                                  'chatter_user_name': user, 'message': {'text': text}, 'badges': []}}}


def revocation(kind):
    return {'metadata': {'message_type': 'revocation', 'subscription_type': kind},
            'payload': {'subscription': {'type': kind, 'status': 'authorization_revoked'}}}


async def until(condition, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not condition():
        if loop.time() > end:
            raise AssertionError('condition not reached in time')
        await asyncio.sleep(0.005)


def run_client(w, monkeypatch, sockets, scenario):
    monkeypatch.setattr(twitch, 'REWARDS_SYNC_SECONDS', 0.02)
    connects = []

    def connect(url, **kw):
        connects.append(url)
        if sockets:
            return sockets.pop(0)
        w.client.running = False
        raise OSError('no more test sockets')

    async def pause(seconds):
        pass

    monkeypatch.setattr(twitch.websockets, 'connect', connect)
    w.client._pause = pause
    w.client.authorize = lambda: setattr(w.client, 'granted_scopes', w.points.granted_scopes)

    async def main():
        task = asyncio.create_task(w.client.run())
        await scenario(task)
        w.client.stop()
        await asyncio.wait_for(task, 2)
    asyncio.run(main())
    return connects


def test_the_redemption_subscription_is_requested_with_the_documented_contract(world, monkeypatch):
    w = world()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome('session-7'))
        await until(lambda: len(w.fake.subscriptions) == 2)

    run_client(w, monkeypatch, [socket], scenario)
    chat_sub, points_sub = w.fake.subscriptions
    assert chat_sub['type'] == 'channel.chat.message'
    assert points_sub == {'type': 'channel.channel_points_custom_reward_redemption.add', 'version': '1',
                          'condition': {'broadcaster_user_id': BROADCASTER, 'reward_id': REWARD},
                          'transport': {'method': 'websocket', 'session_id': 'session-7'}}


def test_without_the_feature_nothing_about_rewards_is_asked_or_subscribed(world, monkeypatch):
    w = world(prefs=settings(channel_points_enabled=False))
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr a song'))
        await until(lambda: len(w.fake.replies) == 1)
        await asyncio.sleep(0.05)

    run_client(w, monkeypatch, [socket], scenario)
    assert [s['type'] for s in w.fake.subscriptions] == ['channel.chat.message']
    assert not any('custom_rewards' in url for _, url, _ in w.http.calls)
    assert w.points.ledger.select() == []


def test_turned_off_mid_session_a_late_redemption_is_refused_and_refunded(world):
    w = world()
    w.prefs.channel_points_enabled = False
    reply = admit(w)
    assert 'off right now' in reply and w.store.active() == [] and w.catalog.searches == []
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded'


def test_duplicates_and_a_replay_after_reconnect_admit_once(world, monkeypatch):
    w = world()
    w.fake.status['redemption-1'] = 'UNFULFILLED'
    first, second = FakeSocket(), FakeSocket()

    async def scenario(task):
        first.feed(welcome(), notification('n1', redemption()), notification('n1', redemption()), CLOSE)
        await until(lambda: len(w.fake.replies) == 1)
        # A new session (after a dropped connection) brings the same redemption under a new message id.
        second.feed(welcome('session-2'), notification('n2', redemption()))
        await until(lambda: len(second.delivered) == 2)
        await asyncio.sleep(0.05)

    run_client(w, monkeypatch, [first, second], scenario)
    assert len(w.store.active()) == 1
    assert len(w.fake.replies) == 1 and 'with Channel Points' in w.fake.replies[0]
    assert w.catalog.searches == ['synthetic song']                     # searched once, too
    assert row(w).event_message_id == 'n1'


def test_chat_and_points_overlap_are_handled_in_order_and_the_paid_copy_is_refunded(world, monkeypatch):
    w = world()
    w.fake.status['redemption-1'] = 'UNFULFILLED'
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr synthetic song'), notification('n1', redemption()))
        await until(lambda: w.fake.status['redemption-1'] == 'CANCELED')

    run_client(w, monkeypatch, [socket], scenario)
    assert len(w.store.active()) == 1                                   # the chat request
    assert w.fake.replies[0].startswith('♫ Request')
    assert 'already in the request queue' in w.fake.replies[1] and 'points will be returned' in w.fake.replies[1]
    assert row(w).points == 'refunded' and len(w.http.writes()) == 1


def test_a_revoked_points_subscription_turns_points_off_and_chat_keeps_working(world, monkeypatch):
    w = world()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), revocation(cp.REDEMPTION_ADD), chat('c1', '!sr after revoke'))
        await until(lambda: len(w.fake.replies) == 1)

    run_client(w, monkeypatch, [socket], scenario)
    assert 'Chat requests keep working' in w.points.problem
    assert w.points.availability().state == 'disabled'
    assert not any('revoked or has expired' in e for e in w.events)


def test_a_refused_points_subscription_never_breaks_chat(world, monkeypatch):
    w = world()
    w.fake.script['SUB'].append(Response(403, {'message': 'subscription missing proper authorization'}))
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr still works'))
        await until(lambda: len(w.fake.replies) == 1)

    run_client(w, monkeypatch, [socket], scenario)
    assert 'refused the subscription' in w.points.problem
    assert w.client.running is False                     # stopped by the test, not by the refusal
    assert not any('revoked' in e for e in w.events)


def test_an_ineligible_channel_gets_a_disabled_state_not_a_broken_connection(world, monkeypatch):
    w = world(fake=Twitch(broadcaster_type=''))
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr a song'))
        await until(lambda: len(w.fake.replies) == 1)

    run_client(w, monkeypatch, [socket], scenario)
    assert [s['type'] for s in w.fake.subscriptions] == ['channel.chat.message']
    assert w.points.availability().state == 'not_eligible'
    assert any('Affiliate or Partner' in e for e in w.events)
    with pytest.raises(RewardsError, match='Affiliate or Partner'):
        cp.create_reward(w.client, BROADCASTER)
    assert 'reward-new' not in w.fake.rewards


def test_a_missing_reward_disables_points_before_subscribing(world, monkeypatch):
    w = world()
    w.fake.rewards.clear()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: len(w.fake.subscriptions) == 1)
        await asyncio.sleep(0.05)

    run_client(w, monkeypatch, [socket], scenario)
    assert len(w.fake.subscriptions) == 1
    assert 'no longer exists' in w.points.problem


def test_disconnect_stops_writes_and_keeps_the_outbox(world, monkeypatch):
    w = world()
    admit(w)
    request_id = row(w).request_id
    w.store.mark_queued(request_id)
    w.client.stop()                                        # left chat: nothing is sent any more
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_pending' and w.http.writes() == []
    w.client.running = True                                # connected again
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfilled' and len(w.http.writes()) == 1


def test_the_sync_task_ends_with_the_client(world, monkeypatch):
    w = world()
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: w.client._rewards_sync is not None)

    run_client(w, monkeypatch, [socket], scenario)
    assert w.client._rewards_sync is None


# ------------------------------------------------------------------------------------- admission and identity

def test_the_durable_identity_is_broadcaster_reward_and_redemption(world):
    w = world()
    reply = admit(w)
    assert reply.startswith('♫ @fan requested Synthetic Song — Synthetic Artist with Channel Points. Not yet in')
    item = row(w)
    assert item.key == key() and item.event_message_id == 'msg-redemption-1' and item.intake == 'admitted'
    assert item.request_id == w.store.active()[0].id and item.points == 'awaiting' and item.managed
    # The same redemption again, under any message id, is never admitted twice.
    assert w.points.process(redemption(), 'msg-replay', broadcaster_user_id=BROADCASTER) is None
    assert len(w.store.active()) == 1


def test_another_reward_or_channel_is_ignored(world):
    w = world()
    assert admit(w, reward=OTHER_REWARD) is None
    other = redemption()
    other['broadcaster_user_id'] = 'someone-else'
    assert w.points.process(other, 'x', broadcaster_user_id=BROADCASTER) is None
    assert w.store.active() == [] and w.points.ledger.select() == []


def test_admission_and_its_ledger_row_commit_together(world):
    w = world()
    item = cp.Redemption(*key(), managed=True, user_input='synthetic song', user_name='fan')
    assert w.points.ledger.receive(item)
    # Another window admitted it a moment ago: the request this one saves is rolled back with it.
    with w.store.lock:
        w.store.conn.execute("UPDATE reward_redemptions SET intake='admitted', request_id=999")
        w.store.conn.commit()
    with w.store.admission_hook(w.points.ledger.admission_hook(key())):
        with pytest.raises(QueueError, match='already handled'):
            w.store.add(Track('Song', 'Artist', track_id='t1'), 'viewer-1', 'fan', cooldown_seconds=0)
    assert w.store.active() == []
    # The hook is one-shot and per thread: the next ordinary request is not tied to anything.
    w.store.add(Track('Song', 'Artist', track_id='t1'), 'viewer-1', 'fan', cooldown_seconds=0)
    assert len(w.store.active()) == 1


def test_a_crash_between_recording_and_admitting_is_admitted_once_on_restart(world):
    w = world()
    w.fake.status['redemption-1'] = 'UNFULFILLED'
    item = cp.Redemption(*key(), event_message_id='n1', managed=True, user_id='viewer-1', user_name='fan',
                         user_input='synthetic song')
    assert w.points.ledger.receive(item)               # ... and Spindle stops here
    w.store.close()
    store = QueueStore(w.path)
    engine = CommandEngine(store, w.catalog, w.prefs)
    points = ChannelPoints(store, engine, w.prefs)
    assert [r.key for r in points.resume()] == [key()]
    assert 'requested Synthetic Song' in points.admit_recorded(key())
    assert points.admit_recorded(key()) is None        # a second resume does nothing
    assert len(store.active()) == 1 and points.ledger.get(key()).intake == 'admitted'
    store.close()


def test_a_crash_between_admission_and_the_redemption_update_is_reconciled_on_restart(world):
    w = world()
    admit(w)
    w.store.mark_queued(row(w).request_id)             # confirmed in Playing Next, then Spindle stops
    w.store.close()
    store = QueueStore(w.path)
    points = ChannelPoints(store, CommandEngine(store, w.catalog, w.prefs), w.prefs)
    points.client_id = 'client-id'
    points.session_started(BROADCASTER)                 # nothing is written before Twitch connected again
    points.sync_once(w.client)
    assert points.ledger.get(key()).points == 'fulfilled'
    assert w.fake.status['redemption-1'] == 'FULFILLED' and len(w.http.writes()) == 1
    store.close()


def test_a_crash_during_the_write_reads_twitch_before_writing_again(world):
    w = world()
    admit(w)
    w.store.mark_queued(row(w).request_id)
    w.points.reconcile()
    assert w.points.ledger.begin_write(key(), 'fulfil')    # committed, then the process died
    w.fake.status['redemption-1'] = 'FULFILLED'             # ... after Twitch had applied it
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfilled'
    assert w.http.writes() == [] and w.http.count('/redemptions', 'GET') == 1


def test_an_unsupported_service_refuses_points_requests_and_never_admits_them(world, monkeypatch):
    other = types.SimpleNamespace(name='synthetic', is_apple=False, profile=types.SimpleNamespace(display_name='Test'))
    w = world(provider_session=other)
    reply = admit(w)
    assert 'do not work with this music service' in reply and 'points will be returned' in reply
    assert w.store.active() == [] and w.catalog.searches == []
    assert w.points.availability().state == 'unavailable_provider'
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded'
    # The ledger itself refuses to tie such a request to a redemption.
    monkeypatch.setattr(cp, 'PLAYERS', {'apple_music': 'Apple Music'})
    w.points.ledger.receive(cp.Redemption(*key('r2'), managed=True))
    with w.store.admission_hook(w.points.ledger.admission_hook(key('r2'))):
        with pytest.raises(QueueError, match='this music service'):
            w.store.add(Track('S', 'A', track_id='sp1', provider='spotify'), 'v', 'fan', cooldown_seconds=0)
    assert w.store.active() == []


def test_a_reward_that_skips_the_queue_is_never_refunded(world):
    w = world()
    reply = admit(w, text='nothing matches')
    assert 'Spindle cannot return points' not in reply
    w2 = row(w)
    assert w2.points == 'refund_pending'
    # A reward that skips Twitch's request queue: the redemption arrives already FULFILLED.
    reply = w.points.process(redemption('redemption-2', 'nothing at all', user_id='v2', status='fulfilled'), 'm2',
                             broadcaster_user_id=BROADCASTER)
    skipped = row(w, 'redemption-2')
    assert skipped.points == 'external' and not skipped.managed and skipped.twitch_status == 'FULFILLED'
    assert 'Spindle cannot return points' in reply
    w.points.sync_once(w.client)
    assert w.http.writes() == ['redemption-1']


# ------------------------------------------------------------------------------------- fulfilment and refunds

def test_fulfil_only_after_apple_music_confirmed_the_placement(world):
    w = world()
    admit(w)
    request_id = row(w).request_id
    for _ in range(2):
        w.points.sync_once(w.client)
    assert row(w).points == 'awaiting' and w.http.writes() == []          # waiting is not placement
    token = w.store.claim(request_id, 'uia2')
    w.store.mark_add_in_flight(request_id, token, [])
    w.store.mark_uncertain(request_id, token, 'timed out')
    w.points.sync_once(w.client)
    assert row(w).points == 'awaiting' and w.http.writes() == []          # an uncertain add is not either
    w.store.mark_queued(request_id)
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfilled' and w.http.writes() == ['redemption-1']
    w.points.sync_once(w.client)
    assert len(w.http.writes()) == 1


def test_removing_a_confirmed_song_from_tracking_never_refunds_it(world):
    w = world()
    admit(w)
    request_id = row(w).request_id
    w.store.mark_queued(request_id)
    assert w.store.owner_remove(request_id)
    counts = w.points.requests_changed([request_id])
    assert counts['fulfil'] == 1 and counts['refund'] == 0
    w.points.sync_once(w.client)
    assert w.fake.status['redemption-1'] == 'FULFILLED'


def test_clearing_pending_refunds_once(world):
    w = world()
    admit(w, 'redemption-1', 'first song', user_id='v1')
    admit(w, 'redemption-2', 'second song', user_id='v2')
    ids = [r.id for r in w.store.pending()]
    assert w.points.preview_removal(ids) == {'refund': 2, 'external': 0, 'held': 0, 'review': 0}
    for request_id in ids:
        w.store.remove_pending(request_id)                  # what Clear Pending does
    assert w.points.requests_changed(ids)['refund'] == 2
    w.points.requests_changed(ids)                           # told twice: still one refund each
    for _ in range(3):
        w.points.sync_once(w.client)
    assert sorted(w.http.writes()) == ['redemption-1', 'redemption-2']
    assert {row(w, r).points for r in ('redemption-1', 'redemption-2')} == {'refunded'}
    assert all(k['json'] == {'status': 'CANCELED'} for m, u, k in w.http.calls if m == 'PATCH')


def test_a_request_that_was_sent_is_never_refunded_on_guesswork(world):
    w = world()
    admit(w)
    request_id = row(w).request_id
    token = w.store.claim(request_id, 'uia2')
    w.store.mark_add_in_flight(request_id, token, [])
    w.store.mark_uncertain(request_id, token, 'timed out')
    w.store.quarantine(request_id, 'could not tell')
    w.store.owner_resolve(request_id)                       # the streamer stops tracking it
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and w.http.writes() == []
    assert 'cannot tell' in row(w).reason
    assert [r.key for r in w.points.ledger.needing_attention()] == [key()]
    # The streamer decides; only then is anything written.
    assert w.points.streamer_decides(key(), 'refund', **shown(w))
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded' and len(w.http.writes()) == 1


@pytest.mark.parametrize('backend', ['uia2', 'legacy'])
def test_a_request_sent_again_by_the_streamer_and_then_removed_is_not_refunded_on_guesswork(world, backend):
    """Its first add may be in Apple Music, whichever way it was delivered."""
    w = world()
    admit(w)
    request_id = row(w).request_id
    token = w.store.claim(request_id, backend)
    if backend == 'uia2':
        assert w.store.mark_add_in_flight(request_id, token, [])
    else:
        assert w.store.settle_uncertain_claim(request_id, 'timed out')      # it says so only afterwards
    assert w.store.quarantine(request_id, 'could not tell')
    assert w.store.retry_uncertain(request_id, acknowledge_duplicate_risk=True)
    # What Clear Pending says beforehand is what happens then: no refund is promised.
    assert w.points.preview_removal([request_id]) == {'refund': 0, 'external': 0, 'held': 0, 'review': 1}
    assert w.store.owner_remove(request_id)                 # before the second add is sent
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and w.http.writes() == []


def test_a_rejected_send_proves_nothing_was_placed_and_is_refunded(world):
    w = world()
    admit(w)
    request_id = row(w).request_id
    token = w.store.claim(request_id, 'uia2')
    w.store.mark_add_in_flight(request_id, token, [])
    w.store.release_refused(request_id, token, 'no exact match', 'rejected', set_aside=True)
    w.store.remove_pending(request_id)
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded'


def test_marked_played_without_confirmation_waits_for_the_streamer(world):
    w = world()
    admit(w)
    w.store.owner_mark_played(row(w).request_id)
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and w.http.writes() == []


def test_with_automatic_refunds_off_refunds_wait_for_the_streamer(world):
    w = world(prefs=settings(channel_points_auto_refund=False))
    reply = admit(w, text='nothing matches')
    assert 'streamer can return your points' in reply
    w.points.sync_once(w.client)
    assert row(w).points == 'refund_held' and w.http.writes() == []
    assert w.points.streamer_decides(key(), 'leave', **shown(w))
    assert row(w).points == 'left_to_streamer'
    w.points.sync_once(w.client)
    assert w.http.writes() == []


def test_an_external_reward_is_never_written_to(world):
    w = world(prefs=settings(channel_points_reward_managed=False), scopes=(cp.READ_SCOPE,),
              fake=Twitch(managed=False))
    reply = admit(w, 'redemption-1', 'nothing matches', user_id='v1')
    assert 'Spindle cannot return points for this reward' in reply
    admit(w, 'redemption-2', 'a real song', user_id='v2')
    w.store.mark_queued(row(w, 'redemption-2').request_id)
    w.points.sync_once(w.client)
    assert {row(w, r).points for r in ('redemption-1', 'redemption-2')} == {'external'}
    assert w.http.writes() == [] and not any('/redemptions' in u for _, u, _ in w.http.calls)
    assert 'cannot complete or refund' in row(w).describe()
    assert [r.redemption_id for r in w.points.ledger.needing_attention()] == ['redemption-1']
    assert not w.points.streamer_decides(key(), 'refund', **shown(w))  # Spindle may not, so it does not offer


def test_rewards_are_listed_as_managed_or_read_only_and_creation_changes_nothing_else(world):
    w = world(fake=Twitch(managed=False))
    w.fake.rewards[OTHER_REWARD] = {'id': OTHER_REWARD, 'title': 'Hydrate', 'cost': 100}
    listed = cp.list_rewards(w.client, BROADCASTER)
    assert {r['id']: r['managed'] for r in listed} == {REWARD: False, OTHER_REWARD: False}
    before = {k: dict(v) for k, v in w.fake.rewards.items()}
    created = cp.create_reward(w.client, BROADCASTER, cost=300)
    assert created['managed'] and created['input_required'] and not created['skips_queue']
    post = [k['json'] for m, u, k in w.http.calls if m == 'POST' and u.endswith('/custom_rewards')]
    assert post == [{'title': 'Request a song', 'cost': 300, 'prompt': post[0]['prompt'], 'is_enabled': True,
                     'is_user_input_required': True, 'should_redemptions_skip_request_queue': False}]
    assert {k: v for k, v in w.fake.rewards.items() if k != 'reward-new'} == before
    assert not any(m in ('PATCH', 'DELETE') for m, _, _ in w.http.calls)


# ------------------------------------------------------------------------------------- Twitch errors

def _ready_to_fulfil(w):
    admit(w)
    w.store.mark_queued(row(w).request_id)


def test_a_timeout_reads_the_status_and_never_writes_twice(world):
    w = world()
    _ready_to_fulfil(w)

    def applied_then_lost(params, kwargs):
        w.fake.status[params['id']] = 'FULFILLED'           # Twitch applied it; the answer never came
        raise requests.Timeout('read timed out')
    w.fake.script['PATCH'].append(applied_then_lost)
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_sending'
    later = cp._now() + cp.timedelta(seconds=cp.RETRY_SECONDS + 1)
    w.points.sync_once(w.client, now=later)
    assert row(w).points == 'fulfilled'
    assert len(w.http.writes()) == 1 and w.http.count('/redemptions', 'GET') == 1


def test_a_timeout_that_did_not_apply_is_written_again_only_after_reading_it_open(world):
    w = world()
    _ready_to_fulfil(w)
    w.fake.script['PATCH'].append(requests.ConnectionError('reset'))
    w.points.sync_once(w.client)
    later = cp._now() + cp.timedelta(seconds=cp.RETRY_SECONDS + 1)
    w.points.sync_once(w.client, now=later)                  # reads UNFULFILLED, puts it back
    w.points.sync_once(w.client, now=later)                  # then writes once more
    assert row(w).points == 'fulfilled' and len(w.http.writes()) == 2
    assert row(w).writes == 2


def test_unreadable_status_ends_in_manual_review(world):
    w = world()
    _ready_to_fulfil(w)
    w.fake.script['PATCH'].append(requests.Timeout('t'))
    w.fake.script['GET'].extend([Response(503, {'message': 'Service Unavailable'})] * cp.MAX_CHECKS)
    moment = cp._now()
    w.points.sync_once(w.client, now=moment)
    for n in range(cp.MAX_CHECKS):
        moment += cp.timedelta(seconds=cp.RETRY_SECONDS + 1)
        w.points.sync_once(w.client, now=moment)
    assert row(w).points == 'manual_review' and len(w.http.writes()) == 1


def test_a_401_renews_the_token_once_and_repeats_the_write(world):
    w = world()
    _ready_to_fulfil(w)
    refreshes = []

    def refresh():
        refreshes.append(1)
        w.client.token = {'access_token': 'fake-new', 'refresh_token': 'r2', 'expires_at': 9e12}
    w.client._refresh = refresh
    w.fake.script['PATCH'].append(Response(401, {'message': 'Invalid OAuth token'}))
    w.points.sync_once(w.client)
    assert refreshes == [1] and row(w).points == 'fulfilled' and len(w.http.writes()) == 2


def test_a_revoked_scope_holds_everything_and_says_so(world):
    w = world()
    _ready_to_fulfil(w)
    admit(w, 'redemption-2', 'nothing matches', user_id='v2')
    w.client._refresh = lambda: setattr(w.client, 'token', {'access_token': 'fake-new', 'refresh_token': 'r',
                                                            'expires_at': 9e12})
    w.fake.script['PATCH'].extend([Response(401, {'message': 'Missing scope'})] * 2)
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_pending'                  # refused before acting: back in the outbox
    assert row(w, 'redemption-2').points == 'refund_pending'   # nothing else was tried
    assert len(w.http.writes()) == 2
    assert 'permission was removed' in w.points.problem and w.points.availability().state == 'disabled'


def test_a_429_waits_for_the_reset_time(world):
    w = world()
    _ready_to_fulfil(w)
    reset = cp._now().timestamp() + 60
    w.fake.script['PATCH'].append(Response(429, {'message': 'Too Many Requests'}, {'Ratelimit-Reset': str(reset)}))
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_pending' and len(w.http.writes()) == 1
    w.points.sync_once(w.client)
    assert len(w.http.writes()) == 1                           # not before the reset
    w.points.sync_once(w.client, now=cp._now() + cp.timedelta(seconds=61))
    assert row(w).points == 'fulfilled' and len(w.http.writes()) == 2


def test_a_5xx_is_unclear_and_read_back(world):
    w = world()
    _ready_to_fulfil(w)
    w.fake.script['PATCH'].append(Response(500, {'message': 'Internal Server Error'}))
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_sending'
    w.points.sync_once(w.client, now=cp._now() + cp.timedelta(seconds=cp.RETRY_SECONDS + 1))
    assert row(w).points == 'fulfil_pending'                   # read: still open
    assert w.http.count('/redemptions', 'GET') == 1


def test_a_redemption_already_handled_in_twitch_is_adopted_not_overwritten(world):
    w = world()
    admit(w, text='nothing matches')                            # refused: refund due
    w.fake.status['redemption-1'] = 'FULFILLED'                 # the streamer completed it in Twitch
    w.points.sync_once(w.client)
    item = row(w)
    assert item.points == 'fulfilled' and item.twitch_status == 'FULFILLED' and 'done in Twitch' in item.reason
    assert len(w.http.writes()) == 1                            # the one refused write, nothing after


def test_a_deleted_reward_or_redemption_goes_to_manual_review(world):
    w = world()
    _ready_to_fulfil(w)
    w.fake.rewards.clear()
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and 'no longer has' in row(w).reason


def test_forbidden_means_another_app_owns_it(world):
    w = world()
    _ready_to_fulfil(w)
    w.fake.managed = False
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and 'only the app that created the reward' in row(w).reason


def test_another_client_id_never_changes_old_redemptions(world):
    w = world()
    _ready_to_fulfil(w)
    w.points.client_id = 'another-client'
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and w.http.writes() == []


# ------------------------------------------------------------------------------------- schema

def test_the_ledger_table_leaves_the_request_schema_alone(world):
    w = world()
    assert w.store.schema_version() == SCHEMA_VERSION
    admit(w)
    w.store.close()
    # An older Spindle opens the same file: the request table is exactly as it expects.
    with sqlite3.connect(w.path) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {'song_requests', 'reward_redemptions'} <= tables
        assert conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0] == 1
    reopened = QueueStore(w.path)
    assert reopened.backup is None and len(reopened.active()) == 1      # no upgrade, no backup needed
    reopened.close()


def test_one_request_can_belong_to_one_redemption_only(world):
    w = world()
    admit(w)
    request_id = row(w).request_id
    w.points.ledger.receive(cp.Redemption(*key('r2'), managed=True))
    with pytest.raises(sqlite3.IntegrityError):
        with w.store.lock:
            try:
                w.store.conn.execute("UPDATE reward_redemptions SET request_id=? WHERE redemption_id='r2'",
                                     (request_id,))
            finally:
                w.store.conn.rollback()


def test_finished_rows_are_pruned_after_the_retention_period(world):
    w = world()
    admit(w, text='nothing matches')
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded'
    assert w.points.ledger.prune(cp._now() + cp.timedelta(days=cp.RETENTION_DAYS + 1)) == 1
    assert w.points.ledger.select() == []


def test_an_admission_that_keeps_crashing_is_refused_after_a_few_tries(world):
    w = world()

    def broken(*args):
        raise RuntimeError('synthetic crash')
    w.engine.handle = broken
    for _ in range(cp.MAX_INTAKE_TRIES):
        assert admit(w) is None or w.points.admit_recorded(key()) is None
        assert row(w).intake == 'received'
    reply = w.points.admit_recorded(key())
    assert 'could not process' in reply and row(w).intake == 'refused'
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded' and w.store.active() == []
