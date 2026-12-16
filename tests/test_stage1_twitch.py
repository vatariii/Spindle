"""Stage 1 (F-07): the Twitch reader keeps reading while chat commands are handled in order,
keepalive timeouts, reconnects and shutdown, and one token refresh after an HTTP 401.

Nothing here reaches Twitch or the Windows Credential Manager: the WebSocket, the HTTP
session and keyring are fakes, and every token is made up.
"""
import asyncio
import json
import sys
import threading
import types

import pytest
import requests

try:
    import keyring  # noqa: F401
except ImportError:
    sys.modules['keyring'] = types.SimpleNamespace(get_password=lambda *a: None, set_password=lambda *a: None)

from spindle import twitch
from spindle.twitch import TwitchClient, TwitchError

RECONNECT_URL = 'wss://eventsub.wss.twitch.tv/ws?id=next'
CLOSE = object()


# ------------------------------------------------------------------------------- fakes

class FakeKeyring:
    def __init__(self):
        self.saved = {}
        self.errors = types.SimpleNamespace(PasswordDeleteError=KeyError)

    def get_password(self, service, user):
        return self.saved.get((service, user))

    def set_password(self, service, user, value):
        self.saved[(service, user)] = value

    def delete_password(self, service, user):
        self.saved.pop((service, user))


class FakeSocket:
    """One EventSub connection, fed by the test through an asyncio queue."""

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


class Response:
    def __init__(self, status, data):
        self.status_code, self._data = status, data
        self.text = json.dumps(data)

    def json(self):
        return self._data


class FakeHTTP:
    """Stands in for requests.Session. handler(method, url, kwargs) returns a Response."""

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
        return sum(1 for m, url, _ in self.calls if fragment in url and (method is None or m == method))


class Engine:
    """CommandEngine stand-in: a message containing 'slow' blocks on `gate`."""

    def __init__(self):
        self.gate = threading.Event()
        self.started = threading.Event()
        self.finished = threading.Event()
        self.handled = []

    def handle(self, sender_id, sender_name, message, is_moderator, is_broadcaster, roles=()):
        if 'slow' in message:
            self.started.set()
            assert self.gate.wait(5), 'the test never released the slow search'
        self.handled.append(message)
        if 'slow' in message:
            self.finished.set()
        return f'ok: {message}'


def welcome(keepalive=10):
    return {'metadata': {'message_type': 'session_welcome'},
            'payload': {'session': {'id': 'session-1', 'keepalive_timeout_seconds': keepalive}}}


def keepalive():
    return {'metadata': {'message_type': 'session_keepalive'}, 'payload': {}}


def chat(message_id, text, user='fan', user_id='viewer-1'):
    return {'metadata': {'message_type': 'notification', 'message_id': message_id,
                         'subscription_type': 'channel.chat.message'},
            'payload': {'event': {'message_id': f'chat-{message_id}', 'chatter_user_id': user_id,
                                  'chatter_user_name': user, 'message': {'text': text}, 'badges': []}}}


def reconnect(url=RECONNECT_URL):
    return {'metadata': {'message_type': 'session_reconnect'},
            'payload': {'session': {'id': 'session-1', 'reconnect_url': url}}}


def twitch_handler(replies, subscribe=None):
    """Helix as Twitch answers a valid login: users, subscriptions, chat receipts."""
    def handler(method, url, kwargs):
        if url.endswith('/helix/users'):
            return Response(200, {'data': [{'id': 'broadcaster-id', 'login': 'streamer'}]})
        if url.endswith('/helix/eventsub/subscriptions'):
            return subscribe(method, url, kwargs) if subscribe else Response(202, {'data': []})
        if url.endswith('/helix/chat/messages'):
            replies.append(kwargs['json']['message'])
            return Response(200, {'data': [{'is_sent': True, 'message_id': f'sent-{len(replies)}'}]})
        raise AssertionError(f'unexpected call {method} {url}')
    return handler


async def until(condition, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not condition():
        if loop.time() > end:
            raise AssertionError('condition not reached in time')
        await asyncio.sleep(0.005)


@pytest.fixture
def setup(monkeypatch):
    """A client whose run() is wired to fake sockets, a fake HTTP session and keyring."""
    monkeypatch.setattr(twitch, 'keyring', FakeKeyring())

    def build(handler=None, engine=None, sockets=None):
        replies, events, pauses, connects = [], [], [], []
        engine = engine or Engine()
        http = FakeHTTP(handler or twitch_handler(replies))
        monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
        sockets = sockets if sockets is not None else [FakeSocket()]
        client = TwitchClient('client-id', engine, events.append, events.append)
        client.authorize = lambda: None
        client.token = {'access_token': 'fake-access', 'refresh_token': 'fake-refresh', 'expires_at': 9e12}

        def connect(url, **kw):
            connects.append(url)
            if sockets:
                return sockets.pop(0)
            client.running = False          # nothing more planned: end the test run
            raise OSError('no more test sockets')

        async def pause(seconds):
            pauses.append(seconds)

        monkeypatch.setattr(twitch.websockets, 'connect', connect)
        client._pause = pause
        return types.SimpleNamespace(client=client, engine=engine, http=http, replies=replies,
                                     events=events, pauses=pauses, connects=connects)
    return build


# ------------------------------------------------------------------------------- reading never waits for a search

def test_a_slow_search_never_stops_reading_and_replies_keep_their_order(setup):
    socket = FakeSocket()
    t = setup(sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!sr slow song'))
        await until(t.engine.started.is_set)
        # While the first search is held, Twitch keeps talking and Spindle keeps listening.
        socket.feed(keepalive(), chat('m2', '!sr second song'), keepalive(), chat('m3', '!song'))
        await until(lambda: len(socket.delivered) == 6)
        assert t.engine.handled == [] and t.replies == []       # the first is still blocked
        assert t.client._commands.qsize() == 2                   # the other two wait in line
        t.engine.gate.set()
        await until(lambda: len(t.replies) == 3)
        assert t.replies == ['ok: !sr slow song', 'ok: !sr second song', 'ok: !song']
        assert t.engine.handled == ['!sr slow song', '!sr second song', '!song']
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert not any('disconnected' in e.lower() for e in t.events)


# ------------------------------------------------------------------------------- duplicates and reconnects

def test_a_duplicate_is_handled_once_even_across_a_reconnect_and_the_queue_survives_it(setup):
    first, second = FakeSocket(), FakeSocket()
    t = setup(sockets=[first, second])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        first.feed(welcome(), chat('m1', '!sr slow one'), chat('m1', '!sr slow one'),
                   chat('m2', '!sr two'), reconnect())
        await until(lambda: len(t.connects) == 2)
        # The new session repeats m2 and brings m3 while m1 is still being searched.
        second.feed(welcome(), chat('m2', '!sr two'), chat('m3', '!sr three'))
        await until(lambda: len(second.delivered) == 3)
        assert first.closed and t.engine.handled == []
        t.engine.gate.set()
        await until(lambda: len(t.replies) == 3)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert t.engine.handled == ['!sr slow one', '!sr two', '!sr three']
    assert t.connects[1] == RECONNECT_URL
    assert t.http.count('eventsub/subscriptions') == 1          # the moved session keeps its subscription
    assert not any('unprocessed' in e for e in t.events)


# ------------------------------------------------------------------------------- keepalive

def test_silence_past_the_keepalive_timeout_reconnects(setup, monkeypatch):
    monkeypatch.setattr(twitch, 'KEEPALIVE_MARGIN_SECONDS', 0.05)
    quiet, lively = FakeSocket(), FakeSocket()
    t = setup(sockets=[quiet, lively])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        lively.feed(welcome(keepalive=0.1))
        # Keepalives arriving in time keep the first connection alive past its timeout...
        quiet.feed(welcome(keepalive=0.1))
        for _ in range(6):
            await asyncio.sleep(0.05)
            quiet.feed(keepalive())
        assert t.connects == ['wss://eventsub.wss.twitch.tv/ws']
        # ...then silence ends it, and Spindle connects again.
        await until(lambda: len(t.connects) == 2)
        assert quiet.closed
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert any('went quiet' in e and 'Reconnecting in 5 s' in e for e in t.events)
    assert t.pauses[0] == 5


# ------------------------------------------------------------------------------- overload

def test_a_full_queue_drops_the_command_says_so_and_never_answers_it(setup, monkeypatch):
    monkeypatch.setattr(twitch, 'COMMAND_QUEUE_SIZE', 1)
    socket = FakeSocket()
    t = setup(sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!sr slow one'))
        await until(t.engine.started.is_set)
        socket.feed(chat('m2', '!sr two'), chat('m3', '!sr secret third song', user='late_fan'),
                    chat('m4', 'just chatting'))
        await until(lambda: len(socket.delivered) == 5)
        t.engine.gate.set()
        await until(lambda: len(t.replies) == 2)
        await asyncio.sleep(0.05)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    dropped = [e for e in t.events if 'overloaded' in e]
    assert len(dropped) == 1
    assert '!sr' in dropped[0] and '@late_fan' in dropped[0] and 'secret' not in dropped[0]
    assert t.engine.handled == ['!sr slow one', '!sr two']
    assert t.replies == ['ok: !sr slow one', 'ok: !sr two']


# ------------------------------------------------------------------------------- 401 and token refresh

def token_handler(state, helix_ok=None, refresh_status=200, barrier=None):
    """Helix refuses 'fake-old' with 401 and accepts 'fake-new'; the token endpoint renews."""
    def handler(method, url, kwargs):
        if url.startswith('https://id.twitch.tv/oauth2/token'):
            state['refreshes'] += 1
            if refresh_status != 200:
                return Response(refresh_status, {'message': 'Invalid refresh token'})
            return Response(200, {'access_token': 'fake-new', 'refresh_token': 'fake-refresh-2',
                                  'expires_in': 3600})
        auth = kwargs['headers']['Authorization']
        if auth == 'Bearer fake-old':
            if barrier is not None:
                barrier.wait(2)
            return Response(401, {'message': 'Invalid OAuth token'})
        assert auth == 'Bearer fake-new'
        return (helix_ok or (lambda m, u, k: Response(200, {'data': [{'id': 'b', 'login': 's'}]})))(method, url, kwargs)
    return handler


def http_client(monkeypatch, handler):
    store = FakeKeyring()
    monkeypatch.setattr(twitch, 'keyring', store)
    http = FakeHTTP(handler)
    monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
    events = []
    client = TwitchClient('client-id', None, events.append, events.append)
    client.user_id = 'b'
    client.token = {'access_token': 'fake-old', 'refresh_token': 'fake-refresh', 'expires_at': 9e12}
    return client, http, store, events


def test_an_expired_access_token_refreshes_once_and_repeats_the_call(monkeypatch):
    state = {'refreshes': 0}
    sent = []

    def ok(method, url, kwargs):
        if url.endswith('chat/messages'):
            sent.append(kwargs['json']['message'])
            return Response(200, {'data': [{'is_sent': True, 'message_id': 'sent-1'}]})
        return Response(200, {'data': [{'id': 'b', 'login': 's'}]})

    client, http, store, events = http_client(monkeypatch, token_handler(state, helix_ok=ok))
    assert client._helix('GET', 'users')['data'][0]['login'] == 's'
    assert state['refreshes'] == 1 and http.count('/helix/users') == 2
    assert client.token['access_token'] == 'fake-new'
    assert json.loads(store.saved[(twitch.KEYRING_SERVICE, 'client-id')])['refresh_token'] == 'fake-refresh-2'

    # A chat reply refused with 401 was not posted: it is sent once more after the refresh.
    client.token = {**client.token, 'access_token': 'fake-old'}
    asyncio.run(client._send('hello'))
    assert sent == ['hello'] and state['refreshes'] == 2 and http.count('chat/messages') == 2
    assert 'sent-1' in client._sent_id_set


def test_a_refused_refresh_stops_with_login_revoked_and_never_loops(setup):
    state = {'refreshes': 0}
    socket = FakeSocket()

    def subscribe(method, url, kwargs):
        return Response(401, {'message': 'Invalid OAuth token'})

    t = setup(sockets=[socket], handler=None)
    replies = []
    base = twitch_handler(replies, subscribe=subscribe)

    def handler(method, url, kwargs):
        if url.startswith('https://id.twitch.tv/oauth2/token'):
            state['refreshes'] += 1
            return Response(400, {'message': 'Invalid refresh token'})
        return base(method, url, kwargs)

    t.http.handler = handler

    async def scenario():
        socket.feed(welcome())
        await asyncio.wait_for(t.client.run(), 2)

    asyncio.run(scenario())
    assert state['refreshes'] == 1 and t.http.count('eventsub/subscriptions') == 1
    assert len(t.connects) == 1 and t.pauses == [] and t.client.running is False
    assert 'login was revoked' in t.events[-1] and 'Reconnect Twitch' in t.events[-1]
    assert not any('fake-' in e for e in t.events)                   # tokens never reach the log
    assert t.http.closed


def test_a_refused_refresh_while_replying_stops_the_client(setup):
    socket = FakeSocket()
    t = setup(sockets=[socket])
    replies = []
    base = twitch_handler(replies)
    t.client.token = {'access_token': 'fake-old', 'refresh_token': 'fake-refresh', 'expires_at': 9e12}

    def handler(method, url, kwargs):
        if url.startswith('https://id.twitch.tv/oauth2/token'):
            return Response(400, {'message': 'Invalid refresh token'})
        if url.endswith('chat/messages'):
            return Response(401, {'message': 'Invalid OAuth token'})
        return base(method, url, kwargs)

    t.http.handler = handler

    async def scenario():
        socket.feed(welcome(), chat('m1', '!song'))
        await asyncio.wait_for(t.client.run(), 2)

    asyncio.run(scenario())
    assert t.client.running is False and len(t.connects) == 1
    assert 'login was revoked' in t.events[-1]
    assert t.http.count('oauth2/token') == 1 and t.http.count('chat/messages') == 1


def test_concurrent_401s_share_one_refresh(monkeypatch):
    state = {'refreshes': 0}
    barrier = threading.Barrier(2)
    client, http, store, events = http_client(monkeypatch, token_handler(state, barrier=barrier))
    results, errors = [], []

    def call():
        try:
            results.append(client._helix('GET', 'users'))
        except Exception as exc:          # pragma: no cover - reported by the assertion
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert errors == [] and len(results) == 2
    assert state['refreshes'] == 1
    assert http.count('/helix/users') == 4                           # each refused once, repeated once


@pytest.mark.parametrize('failure', [requests.ConnectionError('reset'), requests.Timeout('slow')])
def test_a_chat_reply_lost_to_the_network_is_never_sent_twice(monkeypatch, failure):
    def handler(method, url, kwargs):
        raise failure

    client, http, store, events = http_client(monkeypatch, handler)
    client.token = {**client.token, 'access_token': 'fake-new'}
    with pytest.raises(requests.RequestException):
        asyncio.run(client._send('hello'))
    assert http.count('chat/messages') == 1

    client.engine = types.SimpleNamespace(handle=lambda *a: 'reply')
    asyncio.run(client._process_chat_event(chat('m1', '!song')['payload']['event']))
    assert http.count('chat/messages') == 2                          # one per command, no repeats
    assert any('reply failed' in e for e in events)


def test_a_403_stays_a_permission_error_and_is_not_refreshed(monkeypatch):
    state = {'refreshes': 0}

    def handler(method, url, kwargs):
        if 'oauth2/token' in url:
            state['refreshes'] += 1
        return Response(403, {'message': 'Missing scope'})

    client, http, store, events = http_client(monkeypatch, handler)
    with pytest.raises(twitch.TwitchAuthError):
        client._helix('POST', 'eventsub/subscriptions', {})
    assert state['refreshes'] == 0 and http.count('eventsub') == 1


# ------------------------------------------------------------------------------- shutdown

def test_stop_during_a_command_ends_run_cancels_the_worker_and_closes_http(setup):
    socket = FakeSocket()
    t = setup(sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!sr slow one'), chat('m2', '!sr two'))
        await until(t.engine.started.is_set)
        await until(lambda: len(socket.delivered) == 3)
        worker = t.client._worker
        stopper = threading.Thread(target=t.client.stop)      # the interface stops from its own thread
        stopper.start()
        await asyncio.wait_for(task, 1)                       # returns while the search is still held
        stopper.join(1)
        assert worker.cancelled() and t.client._worker is None
        assert t.http.closed and socket.closed and t.client.running is False
        assert not t.engine.finished.is_set()
        t.engine.gate.set()                                   # the held search ends on its own
        await until(t.engine.finished.is_set)
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert t.replies == []                                    # nothing is sent after stop
    assert t.engine.handled == ['!sr slow one']
    assert any('1 chat command left unprocessed' in e for e in t.events)
    assert len(t.connects) == 1


def test_stop_before_the_reader_starts_returns_at_once(setup):
    t = setup(sockets=[FakeSocket()])
    t.client.running = True
    t.client.stop()

    async def scenario():
        t.client.running = False
        await asyncio.wait_for(t.client._listen(), 1)

    asyncio.run(scenario())
    assert t.connects == []


def test_twitch_errors_are_still_twitch_errors():
    assert issubclass(twitch.TwitchUnauthorized, twitch.TwitchAuthError)
    assert issubclass(twitch.TwitchLoginRevoked, twitch.TwitchAuthError)
    assert issubclass(twitch.TwitchAuthError, TwitchError)
    assert twitch.SCOPES == 'user:read:chat user:write:chat'
