"""1.1.0, found in review: points after a retried unclear add, what viewers are told while a redemption
would be refused, and what the screens and backups say and keep. Fakes only, as in
tests/test_v110_spotify_points.py."""
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from spindle import channel_points as cp
from spindle.gui import data as views
from spindle.gui.studio import journey_steps
from spindle.queue_store import QueueStore
from tests.test_stage1_rewards import REWARD, admit, redemption, row, settings, world  # noqa: F401
from tests.test_v091_privacy import spotify_window  # noqa: F401
from tests.test_v100_identity import window  # noqa: F401
from tests.test_v110_spotify_points import desk, redeem, send, spotify_request  # noqa: F401


def unclear_then(w, answer):
    """An add without an answer, sent again by the streamer, and what that one is answered."""
    request_id = spotify_request(w)
    send(w, request_id, 'uncertain')
    assert w.store.quarantine(request_id, 'No answer.')
    assert w.store.retry_uncertain(request_id, acknowledge_duplicate_risk=True)
    if answer:
        send(w, request_id, answer)
    return request_id


# ------------------------------------------------------------------ points

@pytest.mark.parametrize('answer', ['not_sent', 'rejected', 'unavailable', ''])
@pytest.mark.parametrize('how', ['remove', 'clear', 'delete'])
def test_an_unclear_add_is_never_forgotten_by_a_later_refusal(world, answer, how):  # noqa: F811
    w = world()
    request_id = unclear_then(w, answer)
    assert w.points.preview_removal([request_id]) == {'refund': 0, 'external': 0, 'held': 0, 'review': 1}
    assert w.points.ledger.preview_delete('spotify', True) == {'refund': 0, 'yours': 1, 'external': 0}
    if how == 'delete':
        w.points.delete_provider('spotify')
    elif how == 'clear':
        assert w.store.clear_pending([request_id]) == [request_id]
    else:
        assert w.store.owner_remove(request_id)
    w.points.sync_once(w.client)
    assert row(w, 'r1').points == 'manual_review' and w.fake.status == {'r1': 'UNFULFILLED'}


def test_an_unclear_add_that_is_accepted_later_completes(world):  # noqa: F811
    w = world()
    unclear_then(w, 'accepted')
    w.points.sync_once(w.client)
    assert w.fake.status == {'r1': 'FULFILLED'}


@pytest.mark.parametrize('woken', [False, True])
def test_another_sign_in_does_not_lose_the_proof_that_nothing_was_added(world, woken):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    send(w, request_id, 'not_sent')
    assert w.store.return_to_line(request_id)
    assert w.store.set_aside_other_sign_ins('spotify', 'sign-in-2', 'Another account.') == [request_id]
    if woken:
        assert w.store.return_to_line(request_id, ('spotify', 'sign-in-2'))
    assert w.points.preview_removal([request_id])['refund'] == 1
    assert w.store.owner_remove(request_id)
    w.points.sync_once(w.client)
    assert w.fake.status == {'r1': 'CANCELED'}


def test_a_claim_that_never_became_a_write_is_returned_when_everything_is_deleted(world):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    assert w.store.claim(request_id, 'sign-in-1', 'another worker')
    assert w.points.ledger.preview_delete('spotify', True)['refund'] == 1
    w.points.delete_provider('spotify')
    assert row(w, 'r1').points == 'refund_pending'


def test_an_external_row_stays_as_long_as_its_request(world):  # noqa: F811
    w = world()
    request_id = spotify_request(w, managed=False)
    now = cp._now()
    assert w.points.ledger.prune(now + timedelta(days=40)) == 0
    assert w.points.delete_note('spotify').strip().startswith('1 came from a reward Spindle did not create: refund it')
    assert w.store.owner_remove(request_id)
    assert w.points.ledger.prune(now + timedelta(days=4)) == 0
    assert w.points.ledger.prune(now + timedelta(days=6)) == 1


def test_a_100_database_gets_the_marker_and_10_reads_it_as_before(tmp_path):
    path = tmp_path / 'queue.db'
    QueueStore(path).close()
    with sqlite3.connect(path) as raw:
        raw.execute('ALTER TABLE song_requests DROP COLUMN add_unclear')
    raw.close()
    store = QueueStore(path)
    assert store.schema_version() == 2 and store.backup is None
    assert 'add_unclear' in {r[1] for r in store.conn.execute('PRAGMA table_info(song_requests)')}
    QueueStore(path).close()                # a second window
    store.close()


def test_a_copy_keeps_no_viewers_name_even_with_open_points(world):  # noqa: F811
    w = world()
    spotify_request(w)
    copy = w.path.with_name(w.path.name + '.before-restore-x.bak')
    with sqlite3.connect(copy) as other:
        w.store.conn.backup(other)
    other.close()
    w.points.delete_provider('spotify')
    w.store.compact('spotify')
    with sqlite3.connect(copy) as other:
        assert other.execute('SELECT user_name, user_id, user_input FROM reward_redemptions').fetchall() == [('', '', '')]
    other.close()
    assert row(w, 'r1').user_name == 'fan'


# ------------------------------------------------------------------ what viewers are told

@pytest.mark.parametrize('live,given_up,said', [(False, False, 'when the stream is live'), (None, True, 'cannot tell yet')])
def test_nobody_is_sent_to_the_reward_while_the_stream_is_offline(world, live, given_up, said):  # noqa: F811
    w = world(prefs=settings(channel_points_only=True, live_only=True))
    w.engine.points_open, w.engine.stream_live, w.engine.live_given_up = w.points.open_to_viewers, live, given_up
    assert said in w.engine.handle('v', 'fan', '!sr synthetic song')
    w.engine.stream_live = True
    assert 'Redeem "Request a song"' in w.engine.handle('v', 'fan', '!sr synthetic song')


def test_viewers_get_the_rewards_name_as_it_is_now(world):  # noqa: F811
    w = world(prefs=settings(channel_points_only=True))
    event = redemption('r1')
    event['reward']['title'] = 'Play my tune'
    w.fake.status['r1'] = 'UNFULFILLED'
    w.points.process(event, 'm1')
    assert 'Redeem "Play my tune"' in w.engine.handle('v', 'other', '!sr synthetic song')
    other = redemption('r2', reward='another')
    other['reward']['title'] = 'Hydrate'
    w.points.process(other, 'm2')
    assert w.prefs.channel_points_reward_title == 'Play my tune'


def test_a_reward_last_seen_paused_is_not_promised(world):  # noqa: F811
    w = world(prefs=settings(channel_points_only=True))
    w.engine.points_open, w.engine.points_paused = w.points.open_to_viewers, w.points.reward_paused
    w.points._reward_seen({'id': REWARD, 'title': 'Request a song'}, paused=True)
    assert 'Redeem "Request a song" when it is available' in w.engine.handle('v', 'fan', '!sr synthetic song')
    admit(w)
    assert 'Redeem "Request a song" and type' in w.engine.handle('v', 'other', '!sr synthetic song')


# ------------------------------------------------------------------ the screens

def test_a_paid_request_is_not_said_to_come_from_chat(desk):  # noqa: F811
    w = desk
    w.chat_log.insert(0, {'who': 'bea', 'message': '!sr glass harbour', 'time': '12:00'})
    request_id = redeem(w, 'r1', 'slow orbit', 'bea').request_id
    w.refresh_queue()
    request = next(r for r in w.store.active() if r.id == request_id)
    view = next(v for v in w._views if v.id == request_id)
    assert w.paid_with_points(request_id) and w.chat_message_for(view) == ''
    assert journey_steps(view, True, True)[0][1] == 'Redeemed with Channel Points'
    assert journey_steps(view, True, False)[0][1] == 'Received in Twitch chat'
    w.show_page('studio')
    w.studio_page.inspector.show_view(view)
    assert w.studio_page.inspector.journey.steps[0][1] == 'Redeemed with Channel Points'
    request = replace(request, status='queued', delivery_backend='sign-in-1')     # sent under this sign-in
    track = type('T', (), dict(title=request.title, artist=request.artist, album=request.album, provider='spotify',
                               track_id=request.track_id, duration_ms=request.duration_ms, sign_in='sign-in-1'))()
    assert views.is_request_for(request, track)
    assert 'with Channel Points at' in views.attribution(track, [request], [], {request_id}).detail
    assert 'in Twitch chat at' in views.attribution(track, [request], []).detail


def test_now_and_studio_say_why_nobody_can_request(desk):  # noqa: F811
    w = desk
    w.settings.channel_points_reward_id = w.settings.channel_points_reward_title = ''
    w.settings.channel_points_only = True
    assert not w.points.open_to_viewers()
    assert w.how_viewers_request() == w.points.availability().sentence
    assert 'viewers cannot request songs' in w.how_viewers_request()
    w.settings.channel_points_only = False
    assert w.how_viewers_request() == ('Viewers can type !sr and a song in chat. Channel Points requests are not being '
                                       'taken right now.')
    w.settings.channel_points_enabled = False
    assert w.how_viewers_request() == 'Viewers can type !sr followed by a song and artist in chat.'
