"""Stage 1 (B3): where 'Only while live' learns whether the stream is live.

Spindle follows stream.online / stream.offline on its EventSub session and reads Get Streams
once per connection, and only while the setting is on. Unknown (None) is the state whenever
Spindle cannot tell: then viewers' requests are refused (spindle.commands). Nothing here reaches
Twitch: the sockets, HTTP session and keyring are the fakes of test_stage1_twitch.
"""
import asyncio
import types

from tests.test_stage1_twitch import (CLOSE, Engine, FakeSocket, Response, chat, keepalive,  # noqa: F401
                                      setup, until, welcome)

BROADCASTER = 'broadcaster-id'


class LiveEngine(Engine):
    def __init__(self, live_only=True):
        super().__init__()
        self.settings = types.SimpleNamespace(live_only=live_only)
        self.stream_live = None


def stream_event(kind):
    return {'metadata': {'message_type': 'notification', 'message_id': f'{kind}-1',
                         'subscription_type': kind},
            'payload': {'event': {'broadcaster_user_id': BROADCASTER}}}


def revocation(kind):
    return {'metadata': {'message_type': 'revocation', 'subscription_type': kind},
            'payload': {'subscription': {'type': kind, 'status': 'authorization_revoked'}}}


def handler(replies, subscriptions, live=True, refuse=False):
    def answer(method, url, kwargs):
        if url.endswith('/helix/users'):
            return Response(200, {'data': [{'id': BROADCASTER, 'login': 'streamer'}]})
        if url.endswith('/helix/eventsub/subscriptions'):
            subscriptions.append(kwargs['json'])
            if refuse and kwargs['json']['type'].startswith('stream.'):
                return Response(403, {'message': 'subscription refused'})
            return Response(202, {'data': []})
        if '/helix/streams?' in url:
            assert url.endswith(f'streams?user_id={BROADCASTER}')
            return Response(200, {'data': [{'type': 'live', 'user_id': BROADCASTER}] if live else []})
        if url.endswith('/helix/chat/messages'):
            replies.append(kwargs['json']['message'])
            return Response(200, {'data': [{'is_sent': True, 'message_id': f'sent-{len(replies)}'}]})
        raise AssertionError(f'unexpected call {method} {url}')
    return answer


def build(setup, live_only=True, live=True, refuse=False, sockets=None):
    replies, subscriptions = [], []
    t = setup(handler=handler(replies, subscriptions, live=live, refuse=refuse),
              engine=LiveEngine(live_only), sockets=sockets)
    t.replies, t.subscriptions = replies, subscriptions
    return t


def test_live_and_offline_follow_twitch_and_the_stream_is_read_once(setup):
    socket = FakeSocket()
    t = build(setup, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome())
        await until(lambda: t.engine.stream_live is True)
        socket.feed(keepalive(), keepalive(), stream_event('stream.offline'))
        await until(lambda: t.engine.stream_live is False)
        socket.feed(stream_event('stream.online'))
        await until(lambda: t.engine.stream_live is True)
        socket.feed(CLOSE)                          # Twitch closes: unknown until read again
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    kinds = [s['type'] for s in t.subscriptions]
    assert kinds == ['channel.chat.message', 'stream.online', 'stream.offline']
    for sub in t.subscriptions[1:]:
        assert sub['condition'] == {'broadcaster_user_id': BROADCASTER}
        assert sub['transport'] == {'method': 'websocket', 'session_id': 'session-1'}
    assert t.http.count('/helix/streams?') == 1     # read once per connection, never polled
    assert t.engine.stream_live is None


def test_an_offline_stream_reads_as_offline(setup):
    socket = FakeSocket()
    t = build(setup, live=False, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome())
        await until(lambda: t.engine.stream_live is False)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())


def test_with_the_setting_off_nothing_about_the_stream_is_asked(setup):
    socket = FakeSocket()
    t = build(setup, live_only=False, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!song'))
        await until(lambda: len(t.replies) == 1)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert [s['type'] for s in t.subscriptions] == ['channel.chat.message']
    assert t.http.count('/helix/streams') == 0
    assert t.engine.stream_live is None


def test_turning_the_setting_on_while_connected_starts_watching_at_once(setup):
    socket = FakeSocket()
    t = build(setup, live_only=False, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!song'))
        await until(lambda: len(t.replies) == 1)
        t.engine.settings.live_only = True
        t.client.watch_stream()
        await until(lambda: t.engine.stream_live is True)
        t.client.watch_stream()                     # already watching: nothing is asked twice
        socket.feed(keepalive(), chat('m2', '!song'))
        await until(lambda: len(t.replies) == 2)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert [s['type'] for s in t.subscriptions] == ['channel.chat.message', 'stream.online', 'stream.offline']
    assert t.http.count('/helix/streams?') == 1


def test_a_refused_stream_subscription_leaves_chat_working_and_says_why(setup):
    socket = FakeSocket()
    t = build(setup, refuse=True, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome(), chat('m1', '!song'))
        await until(lambda: len(t.replies) == 1)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert t.engine.stream_live is None
    assert any('cannot tell whether the stream is live' in e for e in t.events)
    assert any('Connected to Twitch chat' in e for e in t.events)
    assert not any('connection failed' in e.lower() for e in t.events)


def test_a_revoked_stream_subscription_makes_the_state_unknown_and_chat_continues(setup):
    socket = FakeSocket()
    t = build(setup, sockets=[socket])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        socket.feed(welcome())
        await until(lambda: t.engine.stream_live is True)
        socket.feed(revocation('stream.online'), chat('m1', '!song'))
        await until(lambda: len(t.replies) == 1)
        assert t.engine.stream_live is None
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert not any('revoked' in e.lower() for e in t.events)


def test_a_reconnect_keeps_the_stream_subscriptions_and_a_new_connection_reads_again(setup):
    from tests.test_stage1_twitch import reconnect
    first, second, third = FakeSocket(), FakeSocket(), FakeSocket()
    t = build(setup, sockets=[first, second, third])

    async def scenario():
        task = asyncio.create_task(t.client.run())
        first.feed(welcome())
        await until(lambda: t.engine.stream_live is True)
        first.feed(reconnect())                     # Twitch moves the session: subscriptions move too
        await until(lambda: len(t.connects) == 2)
        second.feed(welcome())
        await until(lambda: len(second.delivered) == 1)
        assert t.engine.stream_live is True and t.http.count('/helix/streams?') == 1
        second.feed(CLOSE)                          # a fresh connection subscribes and reads again
        await until(lambda: len(t.connects) == 3)
        third.feed(welcome())
        await until(lambda: t.http.count('/helix/streams?') == 2 and t.engine.stream_live is True)
        t.client.stop()
        await asyncio.wait_for(task, 2)

    asyncio.run(scenario())
    assert [s['type'] for s in t.subscriptions].count('stream.online') == 2
