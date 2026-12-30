"""1.0.0: what Spindle may do with a viewer's points follows the Twitch connection (D-06), and
pasted commands and refused redemptions of other rewards are handled (D-13).

Real parts: the request database, the ledger, the command engine, the Twitch client and the window.
Fakes: the EventSub socket, the Helix session (it records every call, so "nothing was sent" is
counted, not assumed) and the keyring. Threads meet on events and barriers; nothing sleeps to wait.
"""
import asyncio
import sqlite3
import threading
import types

import keyring
import pytest
import requests

from spindle import channel_points as cp
from spindle import twitch
from spindle.channel_points import ChannelPoints, MANAGE_SCOPE, Redemption
from spindle.commands import CommandEngine
from spindle.gui import points_attention
from spindle.models import Track
from spindle.queue_store import QueueStore
from spindle.twitch import TwitchClient
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)
from tests.test_stage1_rewards import (BROADCASTER, CLOSE, FakeHTTP, FakeSocket, OTHER_REWARD, REWARD, Response,
                                       Twitch, admit, chat, key, notification, redemption, revocation, row, run_client,
                                       settings, shown, until, welcome, world)  # noqa: F401  (world is a fixture)
from tests.test_stage1_twitch import reconnect
from tests.test_stage2_points import manual_review, patches, redemption_calls, studio, wait_for

SCOPES = set(twitch.SCOPES.split()) | {MANAGE_SCOPE}
WAIT = 5            # the longest any test waits for another thread; reached only when it fails


def client_for(points, engine, events, client_id='client-id', user=BROADCASTER, scopes=SCOPES):
    """A signed-in client whose reader is not running, as ``run`` leaves it just before the welcome."""
    client = TwitchClient(client_id, engine, events.append, events.append, rewards=points)
    client.token = {'access_token': f'fake-{client_id}', 'refresh_token': 'fake-refresh', 'expires_at': 9e12}
    client.user_id, client.user_name = user, 'streamer'
    client.granted_scopes, client.broadcaster_type = set(scopes), 'affiliate'
    client.running = True
    return client


def connect(w, client=None, session='session-1', **kw):
    """Channel Points set up on a new EventSub session, through the client's own code."""
    client = client or client_for(w.points, w.engine, w.events, **kw)
    client._subscribe_rewards(session)
    w.client = client
    return client


def in_thread(work):
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def later():
    return cp._now() + cp.timedelta(seconds=cp.RETRY_SECONDS + 1)


def request_row(w, request_id):
    return tuple(w.store.conn.execute('SELECT * FROM song_requests WHERE id=?', (request_id,)).fetchone())


# ------------------------------------------------------------------------------- D-06: loss before the choice

def test_leaving_twitch_ends_what_spindle_may_do_with_points(world):
    w = world()
    client = connect(w)
    manual_review(w)
    seen, before = shown(w), row(w)
    assert w.points.status_of(before).actions == ('refund', 'fulfil', 'leave')
    client.stop()
    ident = w.points.identity()
    assert ident.broadcaster_id == '' and ident.client_id == '' and not ident.can_manage
    assert ident.session != seen['identity'].session
    assert w.points.status_of(row(w)).actions == ('leave',)
    for choice in ('refund', 'fulfil'):
        answer = w.points.streamer_decides(key(), choice, **seen)               # the dialog shown before
        assert not answer and 'changed since this was shown' in answer.sentence
        assert not w.points.streamer_decides(key(), choice, **shown(w))         # and one shown after
    w.points.sync_once(client)
    assert row(w) == before and redemption_calls(w) == []


def test_the_end_of_a_session_is_said_once_and_only_by_its_owner(world):
    w = world()
    client = connect(w)
    heard = []
    w.points.add_listener(lambda: heard.append(threading.get_ident()))
    client.stop()
    session = w.points.session
    client.stop()
    client.stop()
    assert heard == [threading.get_ident()] and w.points.session == session


def test_a_dropped_connection_ends_the_session_and_the_next_welcome_starts_another(world, monkeypatch):
    w = world()
    manual_review(w)
    first, second = FakeSocket(), FakeSocket()
    seen = {}

    async def scenario(task):
        first.feed(welcome('session-1'))
        await until(lambda: len(w.fake.subscriptions) == 2)
        seen.update(shown(w))
        assert seen['identity'].broadcaster_id == BROADCASTER and seen['identity'].can_manage
        first.feed(CLOSE)
        await until(lambda: w.points.identity().broadcaster_id == '')           # not welcomed again yet
        assert not w.points.streamer_decides(key(), 'refund', **seen)
        second.feed(welcome('session-2'))
        await until(lambda: len(w.fake.subscriptions) == 4)
        assert w.points.status_of(row(w)).actions == ('refund', 'fulfil', 'leave')
        assert not w.points.streamer_decides(key(), 'refund', **seen)           # the old dialog stays refused

    run_client(w, monkeypatch, [first, second], scenario)
    assert any('Twitch disconnected' in e for e in w.events)                    # the window shows it too
    assert row(w).points == 'manual_review' and patches(w) == []
    assert w.points.identity().broadcaster_id == ''                             # and run() ended the second


def test_moving_to_another_eventsub_server_is_not_a_lost_session(world, monkeypatch):
    w = world()
    manual_review(w)
    first, second = FakeSocket(), FakeSocket()

    async def scenario(task):
        first.feed(welcome('session-1'))
        await until(lambda: len(w.fake.subscriptions) == 2)
        seen = shown(w)
        first.feed(reconnect())
        await until(lambda: first.closed)
        assert w.points.identity() == seen['identity']                          # in between, too
        second.feed(welcome('session-1b'), notification('n9', redemption('moved', 'synthetic song moved',
                                                                         user_id='v9')))
        await until(lambda: row(w, 'moved') is not None and row(w, 'moved').intake == 'admitted')
        assert w.points.identity() == seen['identity']
        assert w.points.streamer_decides(key(), 'refund', **seen).changed       # the open dialog is still good
        await until(lambda: row(w).points == 'refunded')

    connects = run_client(w, monkeypatch, [first, second], scenario)
    assert connects[1].startswith('wss://eventsub.wss.twitch.tv/') and connects[1] != connects[0]
    assert len(w.fake.subscriptions) == 2 and patches(w) == ['redemption-1']    # nothing subscribed twice


def test_a_move_that_never_arrives_is_a_lost_session_and_everything_is_subscribed_again(world, monkeypatch):
    w = world()
    first, moved, fresh = FakeSocket(), FakeSocket(), FakeSocket()

    async def scenario(task):
        first.feed(welcome('session-1'))
        await until(lambda: len(w.fake.subscriptions) == 2)
        first.feed(reconnect())
        moved.feed(CLOSE)                                                       # closed before its welcome
        await until(lambda: w.points.identity().broadcaster_id == '')
        fresh.feed(welcome('session-3'), chat('c1', '!sr after the move'))
        await until(lambda: len(w.fake.replies) == 1)

    run_client(w, monkeypatch, [first, moved, fresh], scenario)
    assert [s['transport']['session_id'] for s in w.fake.subscriptions] == ['session-1'] * 2 + ['session-3'] * 2


# ------------------------------------------------------------------------- D-06: after the choice, before the send

def test_a_confirmed_choice_waits_out_a_lost_session_and_is_sent_once(world):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    client.stop()
    client.running = True               # a sync pass that began just before stop() sees it like this
    w.points.sync_once(client)
    assert row(w).points == 'refund_pending' and row(w).writes == 0 and redemption_calls(w) == []
    waiting = w.points.status_of(row(w))
    assert waiting.label == 'refunding' and 'connected' in waiting.sentence     # not "is returning" while offline
    again = connect(w)
    for _ in range(3):
        w.points.sync_once(again)
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']


def test_nothing_is_sent_before_channel_points_are_set_up_on_the_connection(world, monkeypatch):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    client.stop()
    socket, passes = FakeSocket(), []
    real = w.points.sync_once
    monkeypatch.setattr(w.points, 'sync_once', lambda c, **kw: (real(c, **kw), passes.append(1)))
    w.points.granted_scopes = SCOPES    # what run_client's sign-in stand-in hands to the client
    w.client = client_for(w.points, w.engine, w.events)

    async def scenario(task):
        await until(lambda: len(passes) >= 3)                                   # connected, no welcome yet
        assert redemption_calls(w) == [] and row(w).points == 'refund_pending'
        socket.feed(welcome())
        await until(lambda: row(w).points == 'refunded')

    run_client(w, monkeypatch, [socket], scenario)
    assert patches(w) == ['redemption-1']


def test_a_session_lost_while_the_login_is_renewed_sends_nothing(world):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    renewing, go = threading.Event(), threading.Event()
    client.token['expires_at'] = 0                                              # the pass must renew it first

    def refresh():
        renewing.set()
        assert go.wait(WAIT)
        client.token = {'access_token': 'fake-new', 'refresh_token': 'r2', 'expires_at': 9e12}
    client._refresh = refresh
    sync = in_thread(lambda: w.points.sync_once(client))
    assert renewing.wait(WAIT)
    client.stop()                                                               # returns at once, mid-renewal
    go.set()
    sync.join(WAIT)
    assert not sync.is_alive() and redemption_calls(w) == []
    assert row(w).points == 'refund_pending' and row(w).writes == 0             # never sent, so not counted
    w.points.sync_once(connect(w))
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']


def test_a_refused_write_is_not_repeated_for_a_session_that_ended_meanwhile(world):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'fulfil', **shown(w)).changed
    w.fake.script['PATCH'].append(Response(401, {'message': 'Invalid OAuth token'}))

    def refresh():                                                              # after the 401: Disconnect
        client.token = {'access_token': 'fake-new', 'refresh_token': 'r2', 'expires_at': 9e12}
        client.stop()
    client._refresh = refresh
    w.points.sync_once(client)
    assert patches(w) == ['redemption-1']                                       # the refused one only
    assert row(w).points == 'fulfil_pending' and w.points.problem == ''


# --------------------------------------------------------------------------------------- D-06: during the send

@pytest.mark.parametrize('answer', ['arrives', 'is lost'])
def test_a_session_lost_during_the_send_never_sends_twice(world, answer):
    w = world()
    client = connect(w)
    manual_review(w)
    manual_review(w, 'second')
    for rid in ('redemption-1', 'second'):
        assert w.points.streamer_decides(key(rid), 'refund', **shown(w, key(rid))).changed
    sent, go = threading.Event(), threading.Event()

    def applied(params, kwargs):
        w.fake.status[params['id']] = kwargs['json']['status']                  # Twitch did it
        sent.set()
        assert go.wait(WAIT)
        if answer == 'is lost':
            raise requests.ConnectionError('the connection was closed')
        return Response(200, {'data': [{'id': params['id'], 'status': 'CANCELED'}]})
    w.fake.script['PATCH'].append(applied)
    sync = in_thread(lambda: w.points.sync_once(client))
    assert sent.wait(WAIT)
    assert row(w).points == 'refund_sending'                                    # saved before it went out
    client.stop()                                                               # does not wait for Twitch
    again = connect(w)
    w.points.sync_once(again)                                                   # one pass at a time
    assert patches(w) == ['redemption-1']
    go.set()
    sync.join(WAIT)
    assert not sync.is_alive()
    assert row(w).points == ('refunded' if answer == 'arrives' else 'refund_sending')
    assert row(w, 'second').points == 'refund_pending'                          # the old pass went no further
    for _ in range(3):
        w.points.sync_once(again, now=later())
    assert row(w).points == row(w, 'second').points == 'refunded'
    assert patches(w) == ['redemption-1', 'second']                             # read back, never written again
    assert w.http.count('/redemptions', 'GET') == (0 if answer == 'arrives' else 1)


def test_an_unclear_write_is_read_only_by_the_account_and_app_that_made_it(world):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    w.fake.script['PATCH'].append(requests.Timeout('read timed out'))
    w.points.sync_once(client)
    assert row(w).points == 'refund_sending'
    client.stop()
    calls = len(redemption_calls(w))
    w.points.sync_once(connect(w, user='another-account'), now=later())
    assert row(w).points == 'refund_sending' and len(redemption_calls(w)) == calls
    w.client.stop()
    w.points.sync_once(connect(w), now=later())                                 # the same account again: reads
    assert redemption_calls(w)[calls:] == ['GET'] and row(w).points == 'refund_pending'


# ---------------------------------------------------------- D-06: another client, account or reward; late old work

def test_reconnecting_with_another_client_id_never_changes_what_the_first_one_took(world):
    w = world()
    client = connect(w)
    manual_review(w)
    seen = shown(w)
    assert w.points.streamer_decides(key(), 'refund', **seen).changed
    client.stop()
    w.points.sync_once(connect(w, client_id='another-client'))
    assert row(w).points == 'manual_review' and 'another Twitch Client ID' in row(w).reason
    status = w.points.status_of(row(w))
    assert status.label == 'permission unavailable' and status.actions == ('leave',)
    assert not w.points.streamer_decides(key(), 'refund', **shown(w))
    assert redemption_calls(w) == []
    w.client.stop()
    w.points.sync_once(connect(w))                                              # the first app again
    assert row(w).points == 'manual_review' and redemption_calls(w) == []       # asks; nothing goes by itself
    assert not w.points.streamer_decides(key(), 'refund', **seen)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    w.points.sync_once(w.client)
    assert patches(w) == ['redemption-1'] and row(w).points == 'refunded'


def test_choosing_another_reward_makes_an_open_dialog_stale_and_keeps_earlier_obligations(world):
    w = world()
    client = connect(w)
    manual_review(w)
    manual_review(w, 'decided')
    assert w.points.streamer_decides(key('decided'), 'refund', **shown(w, key('decided'))).changed
    seen = shown(w)
    w.fake.rewards[OTHER_REWARD] = {'id': OTHER_REWARD, 'title': 'Other', 'cost': 50, 'is_enabled': True}
    w.points.choose_reward({'id': OTHER_REWARD, 'title': 'Other', 'managed': True})
    assert w.prefs.channel_points_reward_id == OTHER_REWARD
    assert not w.points.streamer_decides(key(), 'refund', **seen)
    client.stop()
    again = connect(w)
    w.points.sync_once(again)
    w.points.sync_once(again)
    sent = [(k['params']['id'], k['params']['reward_id']) for m, _, k in w.http.calls if m == 'PATCH']
    assert sent == [('decided', REWARD)]                                        # its own reward, once
    assert row(w).points == 'manual_review' and row(w, 'decided').points == 'refunded'


def test_nothing_late_from_an_old_connection_reaches_the_new_one(world):
    w = world()
    old = connect(w)
    old.stop()
    new = connect(w, client_id='another-client', user='another-account')
    ident = w.points.identity()
    assert (ident.broadcaster_id, ident.client_id) == ('another-account', 'another-client') and ident.can_manage
    old.stop()                                                                  # its run() ends again, late
    old._subscribe_rewards('late-session')                                      # a worker that was still busy
    w.fake.rewards.clear()
    assert w.points.verify_reward(old, BROADCASTER) is False                    # "the reward is gone", for it
    assert w.points.identity() == ident and w.points.problem == ''
    assert new.running and w.points.availability().can_admit


def test_a_late_refusal_of_an_old_connection_does_not_take_the_new_one_s_permission(world):
    w = world()
    old = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    old._refresh = lambda: setattr(old, 'token', {'access_token': 'x', 'refresh_token': 'y', 'expires_at': 9e12})
    sent, go = threading.Event(), threading.Event()

    def refused(params, kwargs):
        sent.set()
        assert go.wait(WAIT)
        return Response(401, {'message': 'Missing scope'})
    w.fake.script['PATCH'].append(refused)
    sync = in_thread(lambda: w.points.sync_once(old))
    assert sent.wait(WAIT)
    old.stop()
    connect(w)
    ident = w.points.identity()
    go.set()
    sync.join(WAIT)
    assert not sync.is_alive()
    assert w.points.identity() == ident and ident.can_manage and w.points.problem == ''
    assert row(w).points == 'refund_pending' and patches(w) == ['redemption-1']


def test_a_late_notification_keeps_the_app_it_came_in_under(world):
    w = world()
    old = connect(w)
    searching, go = threading.Event(), threading.Event()
    receive = w.points.ledger.receive

    def slow(item):
        searching.set()
        assert go.wait(WAIT)
        return receive(item)
    w.points.ledger.receive = slow
    w.fake.status['redemption-1'] = 'UNFULFILLED'

    async def handle():
        await old._process_redemption('redemption', 'n1', redemption(text='nothing matches'))
    old._send = lambda text: asyncio.sleep(0)
    worker = in_thread(lambda: asyncio.run(handle()))
    assert searching.wait(WAIT)
    old.stop()
    new = connect(w, client_id='another-client')
    go.set()
    worker.join(WAIT)
    assert not worker.is_alive()
    assert row(w).client_id == 'client-id' and row(w).managed
    w.points.sync_once(new)
    assert redemption_calls(w) == [] and row(w).points == 'manual_review'


def test_a_late_notification_after_a_disconnect_keeps_its_app_too(world):
    w = world()
    old = connect(w)
    old.stop()

    async def handle():
        await old._process_redemption('redemption', 'n1', redemption(text='nothing matches'))
    old._send = lambda text: asyncio.sleep(0)
    asyncio.run(handle())
    assert row(w).client_id == 'client-id' and row(w).managed and row(w).points == 'refund_pending'
    assert redemption_calls(w) == []


def test_a_redemption_recorded_on_another_account_is_not_taken_into_this_one(world, monkeypatch):
    w = world()
    w.points.ledger.receive(Redemption('another-account', REWARD, 'theirs', managed=True, client_id='client-id',
                                       user_id='v1', user_name='fan', user_input='synthetic song'))
    w.points.ledger.receive(Redemption(BROADCASTER, REWARD, 'ours', managed=True, client_id='client-id',
                                       user_id='v2', user_name='fan', user_input='synthetic song ours'))
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome(), chat('c1', '!sr a later one'))
        await until(lambda: any('A Later One' in r for r in w.fake.replies))

    run_client(w, monkeypatch, [socket], scenario)
    theirs = w.points.ledger.get(('another-account', REWARD, 'theirs'))
    assert theirs.intake == 'received' and theirs.request_id is None and theirs.intake_tries == 0
    assert row(w, 'ours').intake == 'admitted' and len(w.store.active()) == 2
    assert len(w.fake.replies) == 2


# ------------------------------------------------------------------------- D-06: repeated clicks, restart, revocation

def test_the_same_choice_from_two_places_at_once_is_saved_and_sent_once(world):
    w = world()
    client = connect(w)
    manual_review(w)
    seen, together, answers = shown(w), threading.Barrier(8), []

    def click():
        together.wait(WAIT)
        answers.append(w.points.streamer_decides(key(), 'refund', **seen))
    threads = [in_thread(click) for _ in range(8)]
    for t in threads:
        t.join(WAIT)
    assert len(answers) == 8 and sum(a.changed for a in answers) == 1 and all(a.ok for a in answers)
    for _ in range(3):
        w.points.sync_once(client)
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']


def test_a_choice_and_a_disconnect_at_the_same_moment_never_end_half_done(world):
    w = world()
    for n in range(12):
        rid = f'race-{n}'
        client = connect(w)
        manual_review(w, rid)
        seen, together, answers = shown(w, key(rid)), threading.Barrier(2), []

        def click():
            together.wait(WAIT)
            answers.append(w.points.streamer_decides(key(rid), 'refund', **seen))
        t = in_thread(click)
        together.wait(WAIT)
        client.stop()
        t.join(WAIT)
        (answer,) = answers
        assert row(w, rid).points == ('refund_pending' if answer.changed else 'manual_review')
        client.running = True
        w.points.sync_once(client)
    assert redemption_calls(w) == []                                            # nothing after any stop()


def test_a_restart_keeps_the_choice_and_sends_it_once_when_the_same_account_connects(world):
    w = world()
    client = connect(w)
    manual_review(w)
    assert w.points.streamer_decides(key(), 'refund', **shown(w)).changed
    client.stop()
    w.store.close()
    w.store = QueueStore(w.path)
    w.engine = CommandEngine(w.store, w.catalog, w.prefs)
    w.points = ChannelPoints(w.store, w.engine, w.prefs)
    early = client_for(w.points, w.engine, w.events)
    w.points.sync_once(early)                                                   # running, but not set up yet
    assert row(w).points == 'refund_pending' and redemption_calls(w) == []
    assert w.points.identity().broadcaster_id == ''
    w.points.sync_once(connect(w))
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']
    w.store.close()


def test_a_revoked_points_subscription_stops_the_points_and_not_the_chat(world, monkeypatch):
    w = world()
    manual_review(w)
    socket = FakeSocket()

    async def scenario(task):
        socket.feed(welcome())
        await until(lambda: len(w.fake.subscriptions) == 2)
        seen = shown(w)
        socket.feed(revocation(cp.REDEMPTION_ADD), chat('c1', '!sr after revoke'))
        await until(lambda: len(w.fake.replies) == 1)                           # chat goes on
        assert w.client.running
        assert w.points.permission_refused and not w.points.identity().can_manage
        assert not w.points.streamer_decides(key(), 'refund', **seen)
        assert w.points.status_of(row(w)).label == 'permission unavailable'
        admit(w, 'refused', 'nothing matches', user_id='v5')                    # a refund falls due
        for _ in range(3):
            w.points.sync_once(w.client)
        assert row(w, 'refused').points == 'refund_pending' and redemption_calls(w) == []

    run_client(w, monkeypatch, [socket], scenario)
    assert not any('connection failed' in e.lower() for e in w.events)
    assert w.points.availability().state == 'disabled'


def test_a_removed_permission_is_not_asked_again_and_again(world):
    w = world()
    client = connect(w)
    client._refresh = lambda: setattr(client, 'token', {'access_token': 'x', 'refresh_token': 'y',
                                                        'expires_at': 9e12})
    admit(w, text='nothing matches')
    w.fake.script['PATCH'].extend([Response(401, {'message': 'Missing scope'})] * 6)
    for _ in range(4):
        w.points.sync_once(client)
    assert len(patches(w)) == 2 and row(w).points == 'refund_pending'           # one try, one after renewing
    w.fake.script['PATCH'].clear()
    client.stop()
    w.points.sync_once(connect(w))                                              # allowed again
    assert row(w).points == 'refunded' and len(patches(w)) == 3


def test_a_rate_limit_holds_every_redemption_not_only_the_first(world):
    w = world()
    client = connect(w)
    for n in range(3):
        admit(w, f'r{n}', f'nothing matches {n}', user_id=f'v{n}')
    moment = cp._now()
    w.fake.script['PATCH'].append(Response(429, {'message': 'Too Many Requests'},
                                           {'Ratelimit-Reset': str(moment.timestamp() + 60)}))
    for seconds in (0, 5, 30, 59):
        w.points.sync_once(client, now=moment + cp.timedelta(seconds=seconds))
    assert len(redemption_calls(w)) == 1
    client.stop()
    again = connect(w)
    w.points.sync_once(again, now=moment + cp.timedelta(seconds=30))            # a reconnect does not reset it
    assert len(redemption_calls(w)) == 1
    w.points.sync_once(again, now=moment + cp.timedelta(seconds=61))
    assert sorted(patches(w)) == ['r0', 'r0', 'r1', 'r2']
    assert {row(w, f'r{n}').points for n in range(3)} == {'refunded'}


# ------------------------------------------------------------------------------- the client: stop means stop

def test_a_client_stopped_before_its_thread_ran_never_starts(world, monkeypatch):
    w = world()
    asked = []
    client = client_for(w.points, w.engine, w.events)

    def connect_to(url, **kw):
        asked.append(url)
        client.running = False          # ends the run a stopped client should not have begun
        raise OSError('no test socket')
    monkeypatch.setattr(twitch.websockets, 'connect', connect_to)
    client.running = False
    client.authorize = lambda: asked.append('authorize')
    client.stop()                                                               # Reconnect clicked twice
    asyncio.run(client.run())
    assert asked == [] and not client.running and w.http.calls == []


def test_a_login_deleted_by_disconnect_is_not_saved_again_by_a_renewal_in_flight(world, monkeypatch):
    w = world()
    monkeypatch.setattr(twitch, 'keyring', keyring)     # conftest's in-memory one, which can also delete
    client = connect(w)
    client._save_token()
    assert twitch.saved_login_exists('client-id')
    asked, go = threading.Event(), threading.Event()

    def token(method, url, kwargs):
        asked.set()
        assert go.wait(WAIT)
        return Response(200, {'access_token': 'fake-late', 'refresh_token': 'fake-late-r', 'expires_in': 3600})
    w.http.handler = token
    renewal = in_thread(client._refresh)
    assert asked.wait(WAIT)
    client.stop()
    assert twitch.forget_saved_login('client-id')
    go.set()
    renewal.join(WAIT)
    assert not renewal.is_alive() and not twitch.saved_login_exists('client-id')
    fresh = client_for(w.points, w.engine, w.events)                            # signing in again saves as before
    fresh._save_token()
    assert twitch.saved_login_exists('client-id')


def test_a_reconnect_still_keeps_a_login_renewed_by_the_old_connection(world):
    w = world()
    client = connect(w)
    client.stop()
    client.token = {'access_token': 'renewed', 'refresh_token': 'renewed', 'expires_at': 9e12}
    client._save_token()                # Twitch renewal tokens work once: losing this would mean signing in again
    assert client_for(w.points, w.engine, w.events)._load_token()['refresh_token'] == 'renewed'


def test_an_old_connection_ending_late_does_not_forget_that_the_stream_is_live(world):
    w = world()
    old, new = client_for(w.points, w.engine, w.events), client_for(w.points, w.engine, w.events)
    old._set_live(True)
    old.stop()
    new._set_live(True)
    old._set_live(None)                                                         # its run() ends only now
    assert w.engine.stream_live is True
    old._set_live(False)
    assert w.engine.stream_live is True
    new._set_live(None)
    assert w.engine.stream_live is None


# ------------------------------------------------------------------------------- D-06 in the window

@pytest.fixture
def desk(qapp, window, monkeypatch):  # noqa: F811
    """The window connected to the fake Twitch with Channel Points on, one redemption needing a
    choice, and Studio on it."""
    fake = Twitch()
    http = FakeHTTP(fake.handler)
    monkeypatch.setattr(twitch.requests, 'Session', lambda: http)
    s = window.settings
    s.channel_points_enabled, s.channel_points_reward_id = True, REWARD
    s.channel_points_reward_title, s.channel_points_reward_managed = 'Request a song', True
    events = []
    w = types.SimpleNamespace(window=window, points=window.points, engine=window.engine, store=window.store,
                              fake=fake, http=http, events=events, qapp=qapp, prefs=s)
    window.twitch = connect(w)
    window.twitch_state = 'connected'

    def take(rid, managed=True):
        fake.status[rid] = 'UNFULFILLED'
        item = Redemption(*key(rid), managed=managed, client_id='client-id', user_id=f'v-{rid}', user_name='fan',
                          user_input='Paper Comets', cost=500, points='awaiting' if managed else 'external')
        assert window.points.ledger.receive(item)
        return item

    def ask(rid='redemption-1'):
        item = take(rid)
        track = Track(f'Song {rid}', 'Artist', 'Album', 180_000, f'id-{rid}')
        with window.store.admission_hook(window.points.ledger.admission_hook(item.key)):
            window.store.add(track, f'v-{rid}', 'fan', cooldown_seconds=0, max_per_viewer=10)
        window.store.owner_mark_played(row(w, rid).request_id)
        window.points.reconcile()

    def refused_external(rid='ext-1'):
        take(rid, managed=False)
        assert window.points.ledger.refuse(key(rid), 'No Apple Music song matched that request.')
    w.ask, w.refused_external = ask, refused_external
    yield w
    if window.twitch is not None:
        window.twitch.stop()
    window.twitch = None


def test_disconnecting_takes_refund_and_complete_off_the_screen(desk, monkeypatch):
    w = desk
    w.ask()
    section = studio(w.window, w.qapp)
    section.expand()
    assert set(section.rows[0].buttons) == {'refund', 'fulfil', 'leave'}
    w.window._disconnect_twitch()
    assert wait_for(w.qapp, lambda: set(section.rows[0].buttons) == {'leave', 'twitch'})
    assert 'Twitch is not connected with Channel Points' in section.state.text()
    assert 'Twitch is not connected' in section.rows[0].sentence.text()
    assert row(w).points == 'manual_review' and redemption_calls(w) == []


def test_a_dropped_connection_shows_in_studio_while_the_client_keeps_trying(desk):
    w = desk
    w.ask()
    section = studio(w.window, w.qapp)
    section.expand()
    ended = in_thread(lambda: w.points.session_ended(w.window.twitch))          # as the client's own thread does
    ended.join(WAIT)
    assert wait_for(w.qapp, lambda: set(section.rows[0].buttons) == {'leave', 'twitch'})
    assert w.window.twitch.running and 'Twitch is not connected with Channel Points' in section.state.text()


def test_confirming_after_twitch_disconnected_changes_nothing_and_says_so(desk, monkeypatch):
    w = desk
    w.ask()
    section = studio(w.window, w.qapp)
    section.expand()
    before = row(w)

    def confirm(*a, **kw):                                                      # the dialog is open meanwhile
        w.window._disconnect_twitch()
        return True
    monkeypatch.setattr(w.window, 'confirm', confirm)
    section.rows[0].buttons['refund'].click()
    assert wait_for(w.qapp, lambda: not section._busy and not section.result.isHidden())
    assert 'changed since this was shown' in section.result.text() and 'Returning' not in section.result.text()
    assert row(w) == before and redemption_calls(w) == []


def test_clicking_again_while_it_asks_or_saves_does_nothing_more(desk, monkeypatch):
    w = desk
    w.ask()
    section = studio(w.window, w.qapp)
    section.expand()
    asked, item = [], section.rows[0].row

    def confirm(*a, **kw):
        asked.append(1)
        if len(asked) < 5:
            section.decide(item, 'refund')                                      # a second click under the dialog
        return True
    monkeypatch.setattr(w.window, 'confirm', confirm)
    section.decide(item, 'refund')
    section.decide(item, 'refund')
    assert wait_for(w.qapp, lambda: not section._busy and row(w).points == 'refund_pending')
    assert asked == [1]
    for _ in range(3):
        w.points.sync_once(w.window.twitch)
    assert patches(w) == ['redemption-1'] and row(w).points == 'refunded'


def test_status_lines_of_a_connection_that_was_left_do_not_change_the_window(qapp, window, monkeypatch):  # noqa: F811
    from spindle import ui
    from tests.test_stage1_points_ui import FakeClient, connect as fake_clients
    fake_clients(window, monkeypatch)
    made = []

    class Client(FakeClient):
        def __init__(self, client_id, engine, on_status, on_message, on_device_code=None, **kw):
            super().__init__(client_id, engine, on_status, on_message, on_device_code, **kw)
            self.on_status, self.on_device_code = on_status, on_device_code
            made.append(self)
    monkeypatch.setattr(ui, 'TwitchClient', Client)
    codes = []
    monkeypatch.setattr(ui, 'DeviceCodeDialog', lambda *a: codes.append(a))
    window.connect_twitch()
    old = made[-1]
    in_thread(lambda: old.on_status('Connected to Twitch chat as @streamer')).join(WAIT)    # queued, not shown yet
    window._disconnect_twitch()
    pump(qapp)
    assert window.twitch is None and window.twitch_state == 'offline'
    window.connect_twitch()
    new = made[-1]
    new.on_status('Connected to Twitch chat as @streamer')
    pump(qapp)
    assert new is not old and window.twitch_state == 'connected'
    old.on_status('Twitch connection failed: Twitch authorization timed out or was canceled.')
    old.on_status('2 chat commands left unprocessed because Spindle left Twitch chat.')
    old.on_device_code('ABCD', 'https://www.twitch.tv/activate')
    pump(qapp)
    assert window.twitch_state == 'connected' and codes == []
    assert any('left unprocessed' in line for line in window.activity)          # still told
    new.on_status('Twitch disconnected: it went quiet. Reconnecting in 5 s.')
    pump(qapp)
    assert window.twitch_state != 'connected'


def test_settings_offer_to_allow_again_once_twitch_refused_the_permission(desk):
    w = desk
    section = w.window.settings_page.points_section
    section.refresh()
    assert section.allow_button.isHidden()                                      # allowed
    w.points.permission_lost('Twitch ended the Channel Points subscription.', w.window.twitch)
    section.refresh()
    assert not section.allow_button.isHidden()


def test_rewards_listed_for_one_account_are_not_offered_to_the_next(desk):
    w = desk
    section = w.window.settings_page.points_section
    section._finished('list', [{'id': REWARD, 'title': 'Request a song', 'cost': 500, 'managed': True}])
    assert section.list.count() == 1 and 'Connect Twitch to see your rewards' not in section.state.text()
    old = section.list.item(0).data(256)
    asked, go = threading.Event(), threading.Event()

    def slow():
        asked.set()
        assert go.wait(WAIT)
        return [old]
    section._run('list', slow)
    assert asked.wait(WAIT)
    w.window.twitch.stop()
    w.window.twitch = connect(w, client_id='another-client', user='another-account')
    section.refresh()
    assert section.list.count() == 0
    go.set()                                                                    # the first account's answer, late
    assert wait_for(w.qapp, lambda: not section._busy)
    assert section.list.count() == 0


def test_a_reward_created_as_the_account_changed_is_not_chosen_for_the_next_one(desk):
    w = desk
    section = w.window.settings_page.points_section
    asked, go = threading.Event(), threading.Event()

    def slow():
        asked.set()
        assert go.wait(WAIT)
        return {'id': OTHER_REWARD, 'title': 'Request a song', 'cost': 500, 'managed': True}
    section._run('create', slow)
    assert asked.wait(WAIT)
    w.window.twitch.stop()
    w.window.twitch = connect(w, client_id='another-client', user='another-account')
    go.set()
    assert wait_for(w.qapp, lambda: not section._busy)
    assert w.prefs.channel_points_reward_id == REWARD and 'was not chosen here' in section.state.text()


# ------------------------------------------------------------------------------- D-13: pasted request commands

@pytest.mark.parametrize('typed, searched', [
    ('!sr Paper Comets', 'Paper Comets'),
    ('!SR Paper Comets', 'Paper Comets'),
    ('!Request  Paper   Comets', 'Paper   Comets'),
    ('!songrequest\tPaper Comets', 'Paper Comets'),
    ('  !sr\nPaper Comets  ', 'Paper Comets'),
    ('!sr\u00a0Paper Comets', 'Paper Comets'),
    ('!srlive Paper Comets', '!srlive Paper Comets'),
    ('!sr: Paper Comets', '!sr: Paper Comets'),
    ('!requests Paper Comets', '!requests Paper Comets'),
    ('Paper !sr Comets', 'Paper !sr Comets'),
    ('sr Paper Comets', 'sr Paper Comets'),
    ('!sr !sr Paper Comets', '!sr Paper Comets'),
    ('!sr https://music.apple.com/us/song/x/1234567890?i=1234567890',
     'https://music.apple.com/us/song/x/1234567890?i=1234567890'),
    ('!sr https://music.apple.com/us/album/a/1?i=2', 'https://music.apple.com/us/album/a/1?i=2'),
])
def test_one_leading_request_command_is_not_part_of_the_song(world, typed, searched):
    w = world()
    admit(w, text=typed)
    assert w.catalog.searches == [searched]
    assert row(w).intake == 'admitted' and row(w).user_input == typed.strip()   # kept as the viewer typed it


@pytest.mark.parametrize('typed', ['!sr Paper Comets (clean)', 'Paper Comets (clean)'])
def test_a_pasted_command_keeps_the_clean_wish(world, monkeypatch, typed):
    w = world()
    wishes, best = [], w.catalog.best
    monkeypatch.setattr(w.catalog, 'best', lambda query, prefer_clean=False: (
        wishes.append((query, prefer_clean)), best(query))[1])
    admit(w, text=typed)
    assert wishes == [('Paper Comets', True)]


@pytest.mark.parametrize('typed', ['!sr', '!SR ', ' !request\n', '!songrequest\u00a0', '!sr (clean)'])
def test_a_command_with_nothing_after_it_is_refused_and_refunded(world, typed):
    w = world()
    client = connect(w)
    reply = admit(w, text=typed)
    assert reply and 'points will be returned' in reply
    assert w.catalog.searches == [] and w.store.active() == [] and row(w).intake == 'refused'
    w.points.sync_once(client)
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']


@pytest.mark.parametrize('typed', ['!block artist Paper Comets', '!sr !block artist Paper Comets', '!sr off', 'off',
                                   '!sr\n!sr off', '!request !remove 1', '!queue', '!sr !unrequest', '!song'])
@pytest.mark.parametrize('who', ['viewer-1', BROADCASTER])
def test_a_redemption_can_only_ever_request_a_song(world, tmp_path, typed, who):
    from spindle.policy import Blocklist
    w = world()
    w.engine.policy = Blocklist(tmp_path)
    w.store.add(Track('Waiting', 'Artist', track_id='w1'), who, 'fan', cooldown_seconds=0, max_per_viewer=10)
    said = []
    real = w.engine.handle

    def handle(user_id, name, message, is_moderator=False, is_broadcaster=False, roles=(), *, redeemed=False):
        said.append((message.split(None, 1)[0], is_moderator, redeemed))
        return real(user_id, name, message, is_moderator, is_broadcaster, roles, redeemed=redeemed)
    w.engine.handle = handle
    admit(w, text=typed, user_id=who)
    assert said == [('!sr', False, True)]
    assert w.prefs.requests_enabled is True and w.engine.policy.rules('artist') == []
    assert 'Waiting' in [r.title for r in w.store.active()]


# ------------------------------------------------------------------------------- D-13: dismissing here

def refused_external(w, rid='redemption-1'):
    admit(w, rid, 'nothing matches', user_id=f'v-{rid}')
    assert row(w, rid).points == 'external' and row(w, rid).intake == 'refused'
    return row(w, rid)


@pytest.fixture
def outside(world):
    return world(prefs=settings(channel_points_reward_managed=False), scopes=(cp.READ_SCOPE,),
                 fake=Twitch(managed=False))


def test_a_refused_redemption_of_another_reward_can_be_dismissed_here_only(outside):
    w = outside
    client = connect(w, scopes={cp.READ_SCOPE})
    kept, _ = w.store.add(Track('Waiting', 'Artist', track_id='w1'), 'c', 'chatter', cooldown_seconds=0)
    before_request = request_row(w, kept)
    item = refused_external(w)
    status = w.points.status_of(item, None)
    assert status.dismissable and status.actions == ()                          # nothing about the points
    calls = len(w.http.calls)
    done = w.points.dismiss(key(), shown_version=item.version)
    assert done.ok and done.changed and done.sentence == 'Dismissed here. Handle the points in Twitch.'
    after = row(w)
    assert after.points == 'left_to_streamer' and after.intake == 'refused' and not after.managed
    assert 'dismiss' in after.reason and 'No Apple Music song matched' in after.reason      # both kept
    assert w.points.ledger.attention() == ([], 0)
    again = w.points.dismiss(key(), shown_version=item.version)                 # a second click
    assert again.ok and not again.changed and row(w) == after
    assert not w.points.status_of(after, None).dismissable and 'Twitch' in w.points.status_of(after, None).sentence
    # A replay, the outbox, a reconcile and a restart leave it alone.
    assert w.points.process(redemption(text='nothing matches'), 'msg-replay', broadcaster_user_id=BROADCASTER) is None
    assert w.points.reconcile() == [] and w.points.ledger.due(later()) == []
    w.points.sync_once(client, now=later())
    assert row(w) == after and len(w.http.calls) == calls and request_row(w, kept) == before_request
    w.store.close()
    store = QueueStore(w.path)
    ledger = cp.RedemptionLedger(store)
    assert ledger.get(key()) == after and ledger.attention() == ([], 0)
    store.close()


def test_dismissing_follows_what_was_shown_and_never_touches_spindle_s_own_reward(world):
    w = world(prefs=settings(channel_points_auto_refund=False))
    connect(w)
    admit(w, text='nothing matches')                                            # Spindle's reward: refund held
    manual_review(w, 'ask')
    for rid in ('redemption-1', 'ask'):
        item = row(w, rid)
        assert not w.points.status_of(item).dismissable
        assert not w.points.dismiss(key(rid), shown_version=item.version)
        assert row(w, rid) == item
    w.prefs.channel_points_reward_managed = False
    refused_external(w, 'ext')
    old = row(w, 'ext').version
    w.points.ledger.note(key('ext'), 'Something else.')
    stale = w.points.dismiss(key('ext'), shown_version=old)
    assert not stale and 'changed since it was shown' in stale.sentence and row(w, 'ext').points == 'external'
    admit(w, 'taken', 'synthetic song taken', user_id='v7')                     # external and in the queue
    assert row(w, 'taken').points == 'external' and row(w, 'taken').intake == 'admitted'
    assert not w.points.dismiss(key('taken'), shown_version=row(w, 'taken').version)
    assert not w.points.dismiss(key('nowhere'), shown_version=0)
    assert redemption_calls(w) == []


def test_dismissing_needs_no_twitch_connection(outside):
    w = outside
    client = connect(w, scopes={cp.READ_SCOPE})
    item = refused_external(w)
    client.stop()
    calls = len(w.http.calls)
    assert w.points.dismiss(key(), shown_version=item.version).changed
    assert len(w.http.calls) == calls


def test_the_ledger_table_is_the_stage_2_one(tmp_path):
    """Dismissing and ending a session fit the existing table: a Stage 2 file opens as it is."""
    path = tmp_path / 'queue.db'
    store = QueueStore(path)
    store.conn.execute(cp._CREATE)
    now = cp._iso(cp._now())
    rows = [('b', 'r', 'held', 'client-id', 1, 'refused', 'refund_held', 0),
            ('b', 'r', 'outbox', 'client-id', 1, 'refused', 'refund_pending', 1),
            ('b', 'r', 'unclear', 'client-id', 1, 'refused', 'refund_sending', 1),
            ('b', 'o', 'ext', '', 0, 'refused', 'external', 0)]
    store.conn.executemany('INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, client_id, '
                           'managed, intake, points, writes, reason, created_at, updated_at, version) VALUES '
                           f"(?,?,?,?,?,?,?,?,'why','{now}','{now}',2)", rows)
    store.conn.commit()
    columns = [r[1] for r in store.conn.execute('PRAGMA table_info(reward_redemptions)')]
    before = [tuple(r) for r in store.conn.execute('SELECT * FROM reward_redemptions ORDER BY redemption_id')]
    version = store.schema_version()
    store.close()
    for _ in range(2):                                                          # the first start, and the next
        store = QueueStore(path)
        ledger = cp.RedemptionLedger(store)
        assert store.backup is None and store.schema_version() == version
        assert [r[1] for r in store.conn.execute('PRAGMA table_info(reward_redemptions)')] == columns
        assert [tuple(r) for r in
                store.conn.execute('SELECT * FROM reward_redemptions ORDER BY redemption_id')] == before
        assert ledger.attention()[1] == 3
        store.close()
    # What a dismissal writes is a state Stage 2 already knows and does not list.
    store = QueueStore(path)
    assert cp.RedemptionLedger(store).dismiss(('b', 'o', 'ext'), expect_version=2)
    points = store.conn.execute("SELECT points FROM reward_redemptions WHERE redemption_id='ext'").fetchone()[0]
    assert points in cp.POINTS_DONE
    store.close()
    with sqlite3.connect(path) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


def test_dismiss_here_in_studio_asks_nothing_and_sends_nothing(desk, monkeypatch):
    w = desk
    w.refused_external()
    monkeypatch.setattr(points_attention, 'open_url', lambda url: pytest.fail('opened Twitch without a click'))
    monkeypatch.setattr(w.window, 'confirm', lambda *a, **k: pytest.fail('nothing to confirm'))
    section = studio(w.window, w.qapp)
    section.expand()
    (case,) = section.rows
    assert set(case.buttons) == {'dismiss', 'twitch'}
    button = case.buttons['dismiss']
    assert button.text() == 'Dismiss here' and 'Handle the points in Twitch' in button.toolTip()
    assert button.accessibleName() == 'Dismiss the redemption of @fan here'
    calls = len(w.http.calls)
    button.click()
    button.click()
    assert wait_for(w.qapp, lambda: not section._busy and section.rows == [])
    assert section.result.text() == 'Dismissed here. Handle the points in Twitch.'
    assert section.count.text() == 'nothing needs you'
    assert row(w, 'ext-1').points == 'left_to_streamer' and row(w, 'ext-1').version == 2
    assert sum('Dismissed here' in line for line in w.window.activity) == 1
    w.points.process(redemption('ext-1'), 'again', broadcaster_user_id=BROADCASTER)
    w.window.points_feed.reload()
    assert section.rows == [] and len(w.http.calls) == calls
