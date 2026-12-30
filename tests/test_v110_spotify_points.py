"""1.1.0: Channel Points requests for Spotify: when the points are taken or returned, what the ledger keeps
and what "Disconnect and delete" does with it.

Fakes only: an invented Twitch (tests/test_stage1_rewards.py), the Spotify stand-in of
tools/spotify_sim.py, throwaway databases. No account, reward or point balance is touched.
"""
import sqlite3
from datetime import timedelta

import pytest

from spindle import channel_points as cp
from spindle.commands import Reply
from spindle.models import Said, Track
from spindle.queue_store import QueueStore, forget_redemption_words
from tests.test_stage1_rewards import (REWARD, admit, key, redemption, row, settings,  # noqa: F401
                                       world)
from tests.test_v091_privacy import spotify_window  # noqa: F401
from tests.test_v100_deleted_words import SPOTIFYS, everything
from tests.test_v100_identity import drain, flush, players, playing_on_spotify, window  # noqa: F401
from tests.test_v100_trial_switch import delete, to_spotify


def spotify_request(w, rid='r1', user='fan', managed=True, sign_in='sign-in-1'):
    """A redemption admitted for Spotify, as ChannelPoints._admit records it."""
    w.fake.status.setdefault(rid, 'UNFULFILLED')
    item = cp.Redemption(*key(rid), managed=managed, user_id=f'id-{user}', user_name=user, cost=500,
                         user_input='slow orbit', client_id='client-id', points='awaiting' if managed else 'external')
    assert w.points.ledger.receive(item)
    with w.store.admission_hook(w.points.ledger.admission_hook(item.key)):
        request_id, _ = w.store.add(Track('Slow Orbit', 'Ivory Lanes', track_id=f'sp-{rid}', provider='spotify'),
                                    f'id-{user}-{rid}', user, cooldown_seconds=0, sign_in_id=sign_in)
    return request_id


def send(w, request_id, answer):
    """The delivery worker's own steps for one add, ending in ``answer``."""
    w.store.conn.execute("UPDATE song_requests SET status='verifying', delivery_phase='add_in_flight', "
                         "attempt_token='t', attempts=attempts+1 WHERE id=?", (request_id,))
    w.store.conn.commit()
    if answer == 'accepted':
        assert w.store.record_acceptance(request_id, 't')
    elif answer == 'uncertain':
        assert w.store.mark_uncertain(request_id, 't', 'No answer.')
    else:
        assert w.store.release_refused(request_id, 't', 'Refused.', answer, set_aside=True)


# ------------------------------------------------------------------ when points are taken or returned

def test_accepted_by_spotify_completes_the_redemption_once(world):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    w.points.reconcile()
    assert row(w, 'r1').points == 'awaiting' and row(w, 'r1').provider == 'spotify'
    assert 'Waiting for Spotify to accept' in w.points.status_of(row(w, 'r1')).sentence
    send(w, request_id, 'accepted')
    w.points.reconcile()
    assert row(w, 'r1').points == 'fulfil_pending'
    assert w.points.status_of(row(w, 'r1')).sentence.startswith('Spotify accepted the song, so Spindle is completing')
    w.points.sync_once(w.client)
    w.points.sync_once(w.client)
    assert row(w, 'r1').points == 'fulfilled' and w.http.writes() == ['r1']


@pytest.mark.parametrize('answer', ['not_sent', 'rejected', 'unavailable'])
def test_not_added_waits_and_returns_the_points_once_it_is_removed(world, answer):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    send(w, request_id, answer)
    w.points.reconcile()
    assert row(w, 'r1').points == 'awaiting'            # it can still be tried again
    assert w.store.owner_remove(request_id)
    w.points.sync_once(w.client)
    assert row(w, 'r1').points == 'refunded' and w.fake.status['r1'] == 'CANCELED'
    assert 'Apple' not in row(w, 'r1').reason


@pytest.mark.parametrize('settle', ['owner_mark_played', 'owner_resolve'])
def test_an_unclear_add_is_left_to_the_streamer(world, settle):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    send(w, request_id, 'uncertain')
    w.points.sync_once(w.client)
    assert row(w, 'r1').points == 'awaiting' and w.http.writes() == []
    assert getattr(w.store, settle)(request_id)
    w.points.sync_once(w.client)
    item = row(w, 'r1')
    assert item.points == 'manual_review' and w.http.writes() == []
    assert 'Spotify' in item.reason and 'Apple' not in item.reason and 'Playing Next' not in item.reason
    assert w.points.status_of(item).actions == ('refund', 'fulfil', 'leave')


def test_accepted_only_counts_for_spotify(world):  # noqa: F811
    w = world()
    admit(w)
    w.store.conn.execute("UPDATE song_requests SET status='queued', delivery_outcome='accepted'")
    w.store.conn.commit()
    w.points.reconcile()
    assert row(w).points == 'awaiting' and row(w).provider == 'apple_music'


# ------------------------------------------------------------------ the deletion of Spotify requests

def test_deleting_spotifys_requests_settles_their_points_first(world):  # noqa: F811
    w = world()
    waiting, accepted, unclear, retried = (spotify_request(w, r, r) for r in ('wait', 'took', 'ask', 'again'))
    send(w, accepted, 'accepted')
    send(w, unclear, 'uncertain')
    send(w, retried, 'rejected')
    admit(w, 'apple', 'synthetic song', user_id='v9')
    assert w.points.delete_provider('spotify') == 4
    assert {r: row(w, r).points for r in ('wait', 'took', 'ask', 'again', 'apple')} == {
        'wait': 'refund_pending', 'took': 'fulfil_pending', 'ask': 'manual_review', 'again': 'refund_pending',
        'apple': 'awaiting'}
    assert [r.provider for r in w.store.active()] == ['apple_music']
    assert row(w, 'apple').user_input == 'synthetic song'
    for r in ('wait', 'took', 'ask', 'again'):
        assert row(w, r).user_input == '' and row(w, r).user_name == r      # not settled yet: the name stays
    w.points.sync_once(w.client)
    assert w.fake.status == {'wait': 'CANCELED', 'took': 'FULFILLED', 'ask': 'UNFULFILLED', 'again': 'CANCELED',
                             'apple': 'UNFULFILLED'}
    assert [i.redemption_id for i, _ in w.points.ledger.attention()[0]] == ['ask']
    assert w.points.delete_provider('spotify') == 0
    assert row(w, 'ask').user_name == 'ask' and row(w, 'took').user_name == '' and row(w, 'took').user_id == ''


def test_with_automatic_refunds_off_the_streamer_decides(world):  # noqa: F811
    w = world(prefs=settings(channel_points_auto_refund=False))
    spotify_request(w)
    w.points.delete_provider('spotify')
    assert row(w, 'r1').points == 'refund_held'
    assert w.points.status_of(row(w, 'r1'), False).actions == ('refund', 'leave')


def test_a_deletion_that_fails_changes_no_points(world):  # noqa: F811
    w = world()
    spotify_request(w)
    before = row(w, 'r1')
    w.store.conn.execute("CREATE TRIGGER no BEFORE DELETE ON song_requests BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.Error):
        w.points.delete_provider('spotify')
    assert row(w, 'r1') == before and len(w.store.active()) == 1 and not w.store.conn.in_transaction


def test_a_refusal_that_names_a_song_is_forgotten(world):  # noqa: F811
    w = world(prefs=settings(channel_points_reward_managed=False))
    ledger = w.points.ledger
    ledger.receive(cp.Redemption(*key('x'), user_id='v', user_name='fan', user_input='slow orbit', points='external'))
    ledger.refuse(key('x'), 'Slow Orbit is longer than the 10-minute request limit.', 'spotify')
    finished = spotify_request(w, 'done', managed=False)
    live = spotify_request(w, 'live', managed=False)
    send(w, finished, 'accepted')
    w.store.owner_mark_played(finished)
    w.points.delete_provider('spotify')
    assert live and 'Orbit' not in str(ledger.select()) and 'orbit' not in str(ledger.select())
    # Only what the streamer may still want to handle in Twitch stays on the list, with who it was.
    assert {i.redemption_id: i.user_name for i, _ in ledger.attention()[0]} == {'x': 'fan', 'live': 'fan'}


def test_backups_forget_too_and_one_without_the_table_is_left_alone(world, tmp_path):  # noqa: F811
    w = world()
    spotify_request(w)
    backup = w.path.with_name(w.path.name + '.pre-v9.x.bak')
    with sqlite3.connect(backup) as copy:
        w.store.conn.backup(copy)
    copy.close()
    w.points.delete_provider('spotify')
    assert w.store.compact('spotify')['backups'] == 1
    with sqlite3.connect(backup) as copy:
        assert copy.execute('SELECT user_input FROM reward_redemptions').fetchall() == [('',)]
        assert copy.execute('SELECT COUNT(*) FROM song_requests').fetchone() == (0,)
    copy.close()
    assert b'low orbit' not in backup.read_bytes()
    empty = sqlite3.connect(':memory:')
    assert forget_redemption_words(empty, 'spotify') == 0
    empty.close()


# ------------------------------------------------------------------ how long it is kept

def test_finished_spotify_rows_go_after_five_days_and_apple_musics_after_thirty(world):  # noqa: F811
    w = world()
    admit(w, 'apple')
    spotify_request(w, 'spot')
    for r in ('apple', 'spot'):
        w.store.owner_remove(row(w, r).request_id)
    w.points.sync_once(w.client)
    now = cp._now()
    assert w.points.ledger.prune(now + timedelta(days=4)) == 0
    assert w.points.ledger.prune(now + timedelta(days=6)) == 1
    assert (row(w, 'spot').user_name, row(w, 'spot').user_id, row(w, 'spot').user_input) == ('', '', '')
    assert row(w, 'apple').user_name == 'fan' and row(w, 'apple').points == 'refunded'
    assert w.store.prune_spotify(now + timedelta(days=6)) == 1
    assert w.points.ledger.prune(now + timedelta(days=6)) == 1 and row(w, 'spot') is None    # with its request
    assert w.points.ledger.prune(now + timedelta(days=31)) == 1 and row(w, 'apple').user_name == ''


def test_a_finished_request_stays_until_its_points_are_decided(world):  # noqa: F811
    w = world()
    request_id = spotify_request(w)
    send(w, request_id, 'accepted')
    assert w.store.retire_observed(request_id, 'Seen playing.')
    later = cp._now() + timedelta(days=6)
    assert w.store.prune_spotify(later) == 0            # Spindle was closed before it decided
    w.points.prune()
    assert row(w, 'r1').points == 'fulfil_pending'
    assert w.store.prune_spotify(later) == 1


def test_a_100_table_opens_and_its_rows_are_apple_musics(tmp_path):
    store = QueueStore(tmp_path / 'queue.db')
    old = cp._CREATE.replace("    provider TEXT NOT NULL DEFAULT '',\n", '')
    assert 'provider' not in old
    store.conn.execute(old)
    store.conn.execute("INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, managed, intake, points, "
                       "user_input, created_at, updated_at) VALUES ('b','r','x',1,'admitted','manual_review','a song', "
                       "'2026-12-30T00:00:00+00:00','2026-12-30T00:00:00+00:00')")
    store.conn.commit()
    assert store.prune_spotify() == 0 and store.delete_provider('spotify') == 0     # before it is upgraded
    ledger = cp.RedemptionLedger(store)
    item = ledger.get(('b', 'r', 'x'))
    assert item.provider == '' and item.player == 'Apple Music' and item.user_input == 'a song'
    store.delete_provider('spotify')
    assert ledger.get(('b', 'r', 'x')).user_input == 'a song'
    store.close()


# ------------------------------------------------------------------ points only, and what is said

def test_points_only_never_says_chat_keeps_working(world):  # noqa: F811
    w = world(prefs=settings(channel_points_only=True))
    w.engine.points_open = w.points.open_to_viewers
    assert w.points.open_to_viewers()
    assert 'Redeem "Request a song"' in w.engine.handle('v', 'fan', '!sr synthetic song')
    assert admit(w).startswith('♫ @fan requested ')      # the redemption itself is taken
    w.points.disable(f'"Request a song" no longer exists. {cp.CHAT_WORKS}')
    assert not w.points.open_to_viewers()
    assert 'cannot be taken right now' in w.engine.handle('v', 'fan', '!sr synthetic song')
    for said in (w.points.availability().sentence, w.events[-1]):
        assert 'keep working' not in said and 'viewers cannot request songs' in said
    w.prefs.channel_points_only = False
    assert w.points.availability().sentence.endswith(cp.CHAT_WORKS)


def test_not_connected_is_not_open_to_viewers(world):  # noqa: F811
    w = world()
    w.points.session_ended()
    assert not w.points.open_to_viewers()


def test_the_answer_in_chat_says_whether_it_may_name_a_spotify_song(world):  # noqa: F811
    w = world()
    said = Reply('♫ Request #1 received: Slow Orbit — Ivory Lanes. Spindle will send it to Spotify automatically.', 1,
                 'Slow Orbit — Ivory Lanes', 'Spindle will send it to Spotify automatically.')
    said.spotify_since = 5.0
    item = cp.Redemption(*key(), user_name='fan', managed=True)
    reply = w.points._reply(item, said, admitted=True)
    assert reply == ('♫ @fan requested Slow Orbit — Ivory Lanes with Channel Points. Spindle will send it to Spotify '
                     'automatically.')
    assert isinstance(reply, Said) and reply.spotify_since == 5.0 and reply.request_id == 1
    refused = w.points._reply(item, 'Song requests are currently closed.', admitted=False)
    assert refused == '@fan Song requests are currently closed. Your points will be returned.'
    assert refused.spotify_since is None


# ------------------------------------------------------------------ in the window, with the Spotify stand-in

@pytest.fixture
def desk(window):  # noqa: F811
    w = window
    account, w.api, gate = w.start_spotify()
    gate.let_go()
    w.account = account
    s = w.settings
    s.channel_points_enabled = s.channel_points_only = s.channel_points_reward_managed = True
    s.channel_points_reward_id, s.channel_points_reward_title, s.cooldown_seconds = REWARD, 'Request a song', 0
    to_spotify(w)
    assert drain(lambda: playing_on_spotify(w))
    players(w)
    return w


def redeem(w, rid, text, user):
    return w.points.process(redemption(rid, text, user_id=f'id-{user}', user=user), f'm-{rid}')


def test_a_redemption_goes_to_spotify_and_its_words_go_with_disconnect_and_delete(desk):
    w = desk
    first = redeem(w, 'r1', 'slow orbit', 'bea')
    assert first.startswith('♫ @bea requested Slow Orbit — ') and 'with Channel Points. Spindle will send it' in first
    assert first.spotify_since is not None
    assert 'use Channel Points here' in w.engine.handle('id-cleo', 'cleo', '!sr glass harbour')
    w.auto_queue.run_once()
    w.points.reconcile()
    ledger = w.points.ledger
    assert ledger.get(key('r1')).points == 'fulfil_pending'
    assert redeem(w, 'r2', 'glass harbour', 'dana').request_id
    missing = redeem(w, 'r3', 'https://music.apple.com/us/song/x/1', 'eli')
    assert 'not from Spotify' in missing and ledger.get(key('r3')).points == 'refund_pending'
    w.bus.chat.emit(Said(f'Replied: {first}', first.spotify_since))
    flush(w)
    assert 'Slow Orbit' in str(everything(w))
    delete(w)
    flush(w)
    assert ledger.get(key('r2')).points == 'refund_pending' and ledger.get(key('r1')).points == 'fulfil_pending'
    assert w.store.active('spotify') == []
    kept = str(ledger.select()) + str(everything(w))
    assert not [word for word in SPOTIFYS if word in kept] and 'slow orbit' not in str(ledger.select())


def test_a_refused_spotify_request_is_stored_as_spotifys(desk):
    w = desk
    w.settings.max_duration_minutes = 1
    reply = redeem(w, 'r1', 'slow orbit', 'bea')
    assert 'longer than' in reply and reply.endswith('Your points will be returned.')
    item = w.points.ledger.get(key('r1'))
    assert item.provider == 'spotify' and item.points == 'refund_pending' and 'Slow Orbit' not in item.reason
