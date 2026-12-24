"""Stage 2 B4: Channel Points in Studio (Apple Music only, off by default).

The ledger is the only authority: the interface reads it in bounded queries and sends the
streamer's choices back as compare-and-set decisions through the existing outbox. Nothing here
reaches Twitch: the Helix session, the client and the keyring are fakes from the Stage 1 tests, and
every ID, viewer and song is made up.
"""
import time
import types

import pytest
import requests

from spindle import channel_points as cp
from spindle.channel_points import (ChannelPoints, Identity, MANAGE_SCOPE, Redemption, points_status,
                                    reward_queue_url)
from spindle.commands import CommandEngine
from spindle.gui import points_attention
from spindle.models import Track
from spindle.queue_store import QueueStore
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)
from tests.test_stage1_points_ui import FakeClient
from tests.test_stage1_rewards import (BROADCASTER, REWARD, Response, Twitch, admit, key, row, settings, shown,
                                       world)  # noqa: F401  (world is a fixture)

SPOTIFY = types.SimpleNamespace(name='spotify', is_apple=False, profile=types.SimpleNamespace(display_name='Spotify'))


class Statements:
    """Every SQL statement the connection runs while active (sqlite3's own trace callback)."""

    def __init__(self, conn):
        self.conn, self.seen = conn, []

    def __enter__(self):
        self.conn.set_trace_callback(self.seen.append)
        return self

    def __exit__(self, *exc):
        self.conn.set_trace_callback(None)

    def selects(self, table='reward_redemptions'):
        return [s for s in self.seen if s.lstrip().upper().startswith('SELECT') and table in s]

    def touching(self, table='reward_redemptions'):
        return [s for s in self.seen if table in s]


def manual_review(w, rid='redemption-1'):
    """A paid request marked played without Apple Music's confirmation: the streamer decides."""
    admit(w, rid, f'synthetic song {rid}', user_id=f'viewer-{rid}')
    w.store.owner_mark_played(row(w, rid).request_id)
    w.points.reconcile()
    assert row(w, rid).points == 'manual_review'


def patches(w):
    return w.http.writes()


def redemption_calls(w):
    return [m for m, u, _ in w.http.calls if u.endswith('/custom_rewards/redemptions')]


# ------------------------------------------------------------------------------------- bounded reads

def test_the_points_of_many_requests_are_read_in_one_query(world):
    w = world()
    for i in range(3):
        admit(w, f'r{i}', f'synthetic song {i}', user_id=f'v{i}')
    chat_id, _ = w.store.add(Track('Chat Song', 'Artist', track_id='c1'), 'c', 'chatter', cooldown_seconds=0,
                             max_per_viewer=10)
    ids = [row(w, f'r{i}').request_id for i in range(3)] + [chat_id, 99999]
    with Statements(w.store.conn) as trace:
        found = w.points.ledger.for_requests(ids)
    assert len(trace.selects()) == 1 and len(trace.touching()) == 1
    assert sorted(found) == sorted(ids[:3]) and chat_id not in found
    assert {r.redemption_id for r in found.values()} == {'r0', 'r1', 'r2'}


def test_the_attention_list_covers_cases_with_and_without_a_request(world):
    w = world(prefs=settings(channel_points_auto_refund=False))
    manual_review(w, 'linked')                                      # a decision is needed
    admit(w, 'refused', 'nothing matches', user_id='v2')            # refused: no request, refund held
    admit(w, 'gone', 'synthetic song gone', user_id='v3')
    gone_request = row(w, 'gone').request_id
    w.store.conn.execute('DELETE FROM song_requests WHERE id=?', (gone_request,))   # the request row is missing
    w.store.conn.commit()
    w.points.reconcile()
    w.points.ledger.receive(Redemption(*key('recorded'), managed=True, user_name='late', user_input='a song'))
    admit(w, 'fine', 'synthetic song fine', user_id='v5')           # awaiting: nothing to look at
    with Statements(w.store.conn) as trace:
        items, total = w.points.ledger.attention()
    assert len(trace.touching()) == 1                               # one query, count included
    got = {item.redemption_id: (item.points, present) for item, present in items}
    assert total == 4 and got == {
        'linked': ('manual_review', True), 'refused': ('refund_held', None),
        'gone': ('manual_review', False), 'recorded': ('awaiting', None)}
    labels = {item.redemption_id: points_status(item, w.points.identity(), request_present=present).label
              for item, present in items}
    assert labels == {'linked': 'needs a look', 'refused': 'held for you', 'gone': 'needs a look',
                      'recorded': 'awaiting'}
    assert 'no longer in Spindle' in w.points.status_of(row(w, 'gone')).sentence
    page, total = w.points.ledger.attention(limit=2, offset=2)       # paginated, same total
    assert total == 4 and [i.redemption_id for i, _ in page] == [i.redemption_id for i, _ in items][2:]


def test_an_external_refusal_without_a_request_is_listed_with_only_the_twitch_link(world):
    w = world(prefs=settings(channel_points_reward_managed=False), scopes=(cp.READ_SCOPE,), fake=Twitch(managed=False))
    admit(w, 'redemption-1', 'nothing matches')
    items, total = w.points.ledger.attention()
    assert total == 1 and items[0][1] is None
    status = w.points.status_of(items[0][0], items[0][1])
    assert status.label == 'external, read only' and status.actions == () and status.twitch_link
    assert 'not created by Spindle' in status.sentence and '500 points' in status.sentence
    for decision in ('refund', 'fulfil', 'leave'):
        assert not w.points.streamer_decides(key(), decision, **shown(w))
    assert row(w).points == 'external' and not any('/redemptions' in u for _, u, _ in w.http.calls)


# ------------------------------------------------------------------------------------- the pure helper

IDENT = Identity(BROADCASTER, 'client-id', REWARD, True, True, 1)


def item(points, **kw):
    base = dict(managed=True, client_id='client-id', intake='admitted', request_id=1, cost=500, user_name='fan')
    base.update(kw)
    return Redemption(BROADCASTER, REWARD, 'r', points=points, **base)


@pytest.mark.parametrize('points, label, actions', [
    ('awaiting', 'awaiting', ()),
    ('fulfil_pending', 'completing', ()),
    ('fulfil_sending', 'completing', ()),
    ('refund_pending', 'refunding', ()),
    ('refund_sending', 'refunding', ()),
    ('refunded', 'refunded', ()),
    ('fulfilled', 'completed', ()),
    ('refund_held', 'held for you', ('refund', 'leave')),
    ('manual_review', 'needs a look', ('refund', 'fulfil', 'leave')),
    ('left_to_streamer', 'left to you', ()),
])
def test_each_state_offers_only_the_choices_valid_for_it(points, label, actions):
    status = points_status(item(points, reason='Spindle did not take the request.'), IDENT)
    assert (status.label, status.actions) == (label, actions)
    assert status.sentence.endswith('.') and status.sentence.count('. ') == 0      # one sentence


@pytest.mark.parametrize('ident, label', [
    (Identity(), 'needs a look'),                                                   # not connected yet
    (Identity('another-account', 'client-id', REWARD, True, True, 1), 'permission unavailable'),
    (Identity(BROADCASTER, 'another-client', REWARD, True, True, 1), 'permission unavailable'),
    (Identity(BROADCASTER, 'client-id', REWARD, True, False, 1), 'permission unavailable'),
])
def test_without_the_identity_to_write_only_leave_and_the_twitch_link_are_offered(ident, label):
    status = points_status(item('manual_review', reason='It was marked played.'), ident)
    assert status.label == label and status.actions == ('leave',) and status.twitch_link


def test_the_sentence_says_whose_reward_it_is_and_what_can_happen_to_the_points():
    held = points_status(item('refund_held', reason='Removed before Spindle sent it to Apple Music.'), IDENT)
    assert "Spindle's own reward" in held.sentence and 'automatic refunds are off' in held.sentence
    assert '500 points' in held.sentence and 'removed before' in held.sentence
    chosen = points_status(item('fulfil_pending', reason=f'{cp.STREAMER_CHOICE} complete it.'), IDENT)
    assert 'does not mean the song played' in chosen.sentence
    external = points_status(item('external', managed=False), IDENT)
    assert external.actions == () and external.twitch_link and 'cannot complete or refund' in external.sentence
    recorded = points_status(item('awaiting', intake='received', request_id=None), IDENT)
    assert recorded.label == 'awaiting' and 'not taken into the queue yet' in recorded.sentence


def test_the_reward_queue_link_is_twitch_s_own_page():
    assert reward_queue_url('Streamer_1') == 'https://www.twitch.tv/popout/streamer_1/reward-queue'
    assert reward_queue_url('a/../b') == 'https://www.twitch.tv/popout/ab/reward-queue'
    assert reward_queue_url('') == 'https://dashboard.twitch.tv/'


# ------------------------------------------------------------------------------------- decisions

def test_a_decision_goes_through_the_outbox_and_is_not_evidence_of_delivery(world):
    w = world()
    manual_review(w)
    request_id = row(w).request_id
    before = dict(w.store.conn.execute('SELECT status, delivery_phase, delivery_outcome FROM song_requests '
                                       'WHERE id=?', (request_id,)).fetchone())
    result = w.points.streamer_decides(key(), 'fulfil', **shown(w))
    assert result.ok and result.changed and row(w).points == 'fulfil_pending'
    assert patches(w) == []                                         # saved only; the outbox sends it
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfilled' and patches(w) == ['redemption-1']
    after = dict(w.store.conn.execute('SELECT status, delivery_phase, delivery_outcome FROM song_requests '
                                      'WHERE id=?', (request_id,)).fetchone())
    assert after == before and after['delivery_outcome'] != 'confirmed'


def test_a_stale_dialog_is_refused_and_nothing_is_changed(world):
    w = world()
    manual_review(w)
    seen = shown(w)                                                 # the dialog is shown
    w.points.ledger.note(key(), 'Something else happened meanwhile.')   # same state, newer version
    result = w.points.streamer_decides(key(), 'refund', **seen)
    assert not result and 'changed since it was shown' in result.sentence
    assert row(w).points == 'manual_review'
    seen = shown(w)
    w.points.ledger.ask_streamer(key(), 'again')                    # no-op (already asked): version unchanged
    assert w.points.streamer_decides(key(), 'leave', **seen).ok
    w.points.sync_once(w.client)
    assert patches(w) == []


def test_a_replayed_decision_is_idempotent(world):
    w = world()
    manual_review(w)
    seen = shown(w)
    first = w.points.streamer_decides(key(), 'refund', **seen)
    again = w.points.streamer_decides(key(), 'refund', **seen)       # a double click or a replay
    assert first.changed and again.ok and not again.changed
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded'
    late = w.points.streamer_decides(key(), 'refund', **seen)
    assert late.ok and not late.changed
    other = w.points.streamer_decides(key(), 'fulfil', **seen)      # the opposite, from the same old dialog
    assert not other
    w.points.sync_once(w.client)
    assert patches(w) == ['redemption-1'] and w.fake.status['redemption-1'] == 'CANCELED'


def test_a_restart_in_the_middle_of_the_outbox_reads_before_writing(world):
    w = world()
    manual_review(w, 'r1')
    manual_review(w, 'r2')
    assert w.points.streamer_decides(key('r1'), 'fulfil', **shown(w, key('r1')))
    assert w.points.streamer_decides(key('r2'), 'refund', **shown(w, key('r2')))
    assert w.points.ledger.begin_write(key('r1'), 'fulfil')      # committed, then Spindle stopped ...
    w.fake.status['r1'] = 'FULFILLED'                            # ... after Twitch applied it
    w.store.close()
    store = QueueStore(w.path)
    points = ChannelPoints(store, CommandEngine(store, w.catalog, w.prefs), w.prefs)
    points.client_id, points.granted_scopes = 'client-id', {MANAGE_SCOPE}
    points.session_started(BROADCASTER)
    points.sync_once(w.client)
    assert points.ledger.get(key('r1')).points == 'fulfilled' and points.ledger.get(key('r2')).points == 'refunded'
    assert patches(w) == ['r2']                                  # r1 was read, never written again
    store.close()


def test_an_account_reward_or_client_change_refuses_and_never_touches_the_redemption(world):
    w = world()
    manual_review(w)
    admit(w, 'queued', 'synthetic song queued', user_id='v9')
    w.store.mark_queued(row(w, 'queued').request_id)
    w.points.reconcile()
    assert row(w, 'queued').points == 'fulfil_pending'
    seen = shown(w)
    # Another Twitch account connects (a new session): the dialog is stale, and the old account's
    # redemptions wait untouched for a connection as that account.
    w.client.user_id = 'another-account'
    w.points.session_started('another-account')
    assert not w.points.streamer_decides(key(), 'refund', **seen)
    status = w.points.status_of(row(w))
    assert status.label == 'permission unavailable' and status.actions == ('leave',)
    assert not w.points.streamer_decides(key(), 'refund', **shown(w))
    w.points.sync_once(w.client)
    assert redemption_calls(w) == [] and row(w, 'queued').points == 'fulfil_pending'
    # Back on the original account: the outbox goes on under its own identity.
    w.client.user_id = BROADCASTER
    w.points.session_started(BROADCASTER)
    w.points.sync_once(w.client)
    assert row(w, 'queued').points == 'fulfilled' and patches(w) == ['queued']
    # A reconnect, another chosen reward, another Client ID: each makes a shown dialog stale.
    seen = shown(w)
    w.points.session_started(BROADCASTER)
    assert not w.points.streamer_decides(key(), 'fulfil', **seen)
    seen = shown(w)
    w.prefs.channel_points_reward_id = 'reward-other'
    assert not w.points.streamer_decides(key(), 'fulfil', **seen)
    w.prefs.channel_points_reward_id = REWARD
    seen = shown(w)
    w.points.client_id = 'another-client'
    assert not w.points.streamer_decides(key(), 'fulfil', **seen)
    assert w.points.status_of(row(w)).label == 'permission unavailable'
    assert row(w).points == 'manual_review' and patches(w) == ['queued']


def test_an_unclear_write_offers_nothing_until_twitch_is_read(world):
    w = world()
    manual_review(w)
    assert w.points.streamer_decides(key(), 'fulfil', **shown(w))
    w.fake.script['PATCH'].append(requests.Timeout('read timed out'))
    w.points.sync_once(w.client)
    assert row(w).points == 'fulfil_sending'
    status = w.points.status_of(row(w))
    assert status.label == 'completing' and status.actions == ()
    assert [i.redemption_id for i, _ in w.points.ledger.attention()[0]] == ['redemption-1']
    assert not w.points.streamer_decides(key(), 'refund', **shown(w))
    later = cp._now() + cp.timedelta(seconds=cp.RETRY_SECONDS + 1)
    w.points.sync_once(w.client, now=later)                      # reads UNFULFILLED, then writes again
    w.points.sync_once(w.client, now=later)
    assert row(w).points == 'fulfilled' and len(patches(w)) == 2


def test_after_a_failed_write_a_new_choice_reads_twitch_before_writing(world):
    w = world()
    manual_review(w)
    w.fake.managed = False                                       # Twitch refuses: 403
    assert w.points.streamer_decides(key(), 'fulfil', **shown(w))
    w.points.sync_once(w.client)
    assert row(w).points == 'manual_review' and row(w).writes == 1
    w.fake.managed = True
    calls_before = len(redemption_calls(w))
    assert w.points.streamer_decides(key(), 'refund', **shown(w))
    assert row(w).points == 'refund_sending'                     # no blind write: check first
    assert w.points.status_of(row(w)).actions == ()
    w.points.sync_once(w.client)
    w.points.sync_once(w.client)
    assert redemption_calls(w)[calls_before:] == ['GET', 'PATCH']
    assert row(w).points == 'refunded'


def test_with_automatic_refunds_off_a_refusal_is_held_for_the_streamer(world):
    w = world(prefs=settings(channel_points_auto_refund=False))
    admit(w, text='nothing matches')
    w.points.sync_once(w.client)
    assert row(w).points == 'refund_held' and patches(w) == []
    status = w.points.status_of(row(w), None)
    assert status.label == 'held for you' and status.actions == ('refund', 'leave')
    assert not w.points.streamer_decides(key(), 'fulfil', **shown(w))    # not valid for a held refund
    assert w.points.streamer_decides(key(), 'refund', **shown(w))
    w.points.sync_once(w.client)
    assert row(w).points == 'refunded' and patches(w) == ['redemption-1']


def test_a_lost_permission_makes_choices_unavailable(world):
    w = world()
    manual_review(w)
    seen = shown(w)
    w.points._permission_lost('Twitch no longer allows Spindle to manage Channel Points.')
    assert not w.points.streamer_decides(key(), 'refund', **seen)
    assert w.points.status_of(row(w)).label == 'permission unavailable'
    w.points.session_started(BROADCASTER)                        # signed in again
    assert w.points.status_of(row(w)).actions == ('refund', 'fulfil', 'leave')


def test_switching_to_spotify_keeps_apple_obligations_inspectable_and_unchanged(world):
    w = world()
    manual_review(w, 'ask')
    admit(w, 'queued', 'synthetic song queued', user_id='v9')
    w.store.mark_queued(row(w, 'queued').request_id)
    w.points.reconcile()
    before = {r.redemption_id: (r.points, r.version, r.request_id, r.broadcaster_id) for r in w.points.ledger.select()}
    w.engine.session = SPOTIFY                                   # the provider switch
    assert w.points.availability().state == 'unavailable_provider'
    w.points.reconcile()
    assert {r.redemption_id: (r.points, r.version, r.request_id, r.broadcaster_id)
            for r in w.points.ledger.select()} == before
    assert [i.redemption_id for i, _ in w.points.ledger.attention()[0]] == ['ask']
    reply = admit(w, 'new', 'synthetic song new', user_id='v10')  # nothing new is taken for Spotify
    assert 'Apple Music only' in reply and row(w, 'new').request_id is None
    w.points.sync_once(w.client)                                 # the Apple obligation completes as before
    assert row(w, 'queued').points == 'fulfilled' and row(w, 'ask').points == 'manual_review'
    assert w.points.streamer_decides(key('ask'), 'refund', **shown(w, key('ask')))


def test_an_earlier_table_gets_the_version_column_and_keeps_its_rows(tmp_path):
    path = tmp_path / 'queue.db'
    store = QueueStore(path)
    old = cp._CREATE.replace('    version INTEGER NOT NULL DEFAULT 0,\n', '')
    assert 'version' not in old
    store.conn.execute(old)
    store.conn.execute("INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, points, created_at, "
                       "updated_at) VALUES ('b','r','x','manual_review','2026-12-16T00:00:00+00:00', "
                       "'2026-12-16T00:00:00+00:00')")
    store.conn.commit()
    ledger = cp.RedemptionLedger(store)
    got = ledger.get(('b', 'r', 'x'))
    assert got.points == 'manual_review' and got.version == 0
    ledger.note(('b', 'r', 'x'), 'n')
    assert ledger.get(('b', 'r', 'x')).version == 1
    store.close()


def test_listeners_hear_each_change_and_a_broken_one_is_ignored(world):
    w = world()
    heard = []

    def broken():
        raise RuntimeError('a closed window')
    w.points.add_listener(broken)
    w.points.add_listener(lambda: heard.append(1))
    manual_review(w)
    assert heard
    count = len(heard)
    w.points.ledger.attention()
    w.points.ledger.for_requests([1])
    assert len(heard) == count                                   # reading never notifies


# ------------------------------------------------------------------------------------- the window

SONGS = [Track(f'Song {i}', f'Artist {i}', 'Album', 180_000, str(3000 + i),
               url=f'https://music.apple.com/us/song/x/{3000 + i}') for i in range(4)]


def paid(window, track, redemption, managed=True):
    ledger = window.points.ledger
    item = Redemption('b-1', 'reward-1', redemption, managed=managed, user_id='v', user_name='fan',
                      user_input=track.title, reward_title='Request a song', cost=500,
                      points='awaiting' if managed else 'external', client_id='client-id' if managed else '')
    assert ledger.receive(item)
    with window.store.admission_hook(ledger.admission_hook(item.key)):
        request_id, _ = window.store.add(track, 'v', 'fan', cooldown_seconds=0, max_per_viewer=10)
    return request_id


def connected(window):
    points = window.points
    points.client_id, points.granted_scopes = 'client-id', {MANAGE_SCOPE}
    points.session_started('b-1')
    window.twitch = FakeClient('client-id', None, None, None, rewards=points)
    window.twitch.running, window.twitch.user_id, window.twitch.user_name = True, 'b-1', 'streamer'


def studio(window, qapp):
    window.show_page('studio')
    pump(qapp, 0.1)
    window.refresh_queue()
    window.points_feed.reload()
    return window.studio_page.points_attention


def wait_for(qapp, condition, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pump(qapp, 0.02)
        if condition():
            return True
    return False


def test_the_section_is_hidden_while_off_and_nothing_needs_attention(qapp, window):
    section = studio(window, qapp)
    assert window.settings.channel_points_enabled is False and section.isHidden()
    window.settings.channel_points_enabled = True
    window.points_feed.reload()
    assert not section.isHidden() and section.count.text() == 'nothing needs you'
    assert 'reward' in section.state.text().lower() or 'twitch' in section.state.text().lower()
    assert section.scroll.isHidden()
    window.settings.channel_points_enabled = False
    rid = paid(window, SONGS[0], 'left-over')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    window.points_feed.reload()
    assert not section.isHidden()                                # off, but something needs a look
    section.expand()
    assert 'off' in section.state.text() and len(section.rows) == 1


def test_a_case_offers_valid_choices_and_refund_is_confirmed_first(qapp, window, monkeypatch):
    window.settings.channel_points_enabled = True
    connected(window)
    rid = paid(window, SONGS[1], 'red-1')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    section = studio(window, qapp)
    section.expand()
    (case,) = section.rows
    assert set(case.buttons) == {'refund', 'fulfil', 'leave'}
    assert case.buttons['refund'].accessibleName() == 'Refund 500 points to @fan'
    assert case.buttons['fulfil'].accessibleName() == 'Complete the redemption of @fan'
    assert case.state.text() == 'Needs a look' and case.state.accessibleName() == 'Status: needs a look'
    asked = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, confirm, detail='': asked.append((title, detail)) or False)
    case.buttons['refund'].click()
    assert asked[0][0] == 'Return the points?' and window.points.ledger.get(('b-1', 'reward-1', 'red-1')).points == \
        'manual_review'
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    section.rows[0].buttons['refund'].click()
    assert wait_for(qapp, lambda: not section._busy)
    assert window.points.ledger.get(('b-1', 'reward-1', 'red-1')).points == 'refund_pending'
    assert 'Returning the 500 points' in section.result.text()
    assert section.rows == [] and section.count.text() == 'nothing needs you'


def test_complete_says_it_is_not_a_delivery_confirmation(qapp, window, monkeypatch):
    window.settings.channel_points_enabled = True
    connected(window)
    rid = paid(window, SONGS[1], 'red-2')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    section = studio(window, qapp)
    details = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, confirm, detail='': details.append(detail) or False)
    section.expand()
    section.rows[0].buttons['fulfil'].click()
    assert 'does not tell Spindle the song was placed' in details[0]


def test_a_dialog_that_went_stale_while_open_changes_nothing(qapp, window, monkeypatch):
    window.settings.channel_points_enabled = True
    connected(window)
    rid = paid(window, SONGS[2], 'red-3')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    section = studio(window, qapp)
    k = ('b-1', 'reward-1', 'red-3')

    def meanwhile(*a, **kw):
        window.points.ledger.note(k, 'Changed while the dialog was open.')
        return True
    monkeypatch.setattr(window, 'confirm', meanwhile)
    section.expand()
    section.rows[0].buttons['fulfil'].click()
    assert wait_for(qapp, lambda: not section._busy)
    assert window.points.ledger.get(k).points == 'manual_review'
    assert 'changed since it was shown' in section.result.text()


def test_an_external_case_only_links_to_twitch_on_a_click(qapp, window, monkeypatch):
    window.settings.channel_points_enabled = True
    connected(window)
    window.points.ledger.receive(Redemption('b-1', 'reward-1', 'ext-1', managed=False, user_name='fan',
                                            user_input='a song', cost=300, points='external'))
    window.points.ledger.refuse(('b-1', 'reward-1', 'ext-1'), 'No Apple Music song matched that request.')
    opened = []
    monkeypatch.setattr(points_attention, 'open_url', opened.append)
    section = studio(window, qapp)
    section.expand()
    (case,) = section.rows
    assert set(case.buttons) == {'dismiss', 'twitch'} and opened == []
    case.buttons['twitch'].click()
    assert opened == ['https://www.twitch.tv/popout/streamer/reward-queue']


def test_the_inspector_shows_the_points_line_of_a_paid_request_only(qapp, window):
    window.settings.channel_points_enabled = True
    connected(window)
    chat_id, _ = window.store.add(SONGS[0], 'c', 'chatter', cooldown_seconds=0, max_per_viewer=10)
    rid = paid(window, SONGS[3], 'red-4')
    studio(window, qapp)
    inspector = window.studio_page.inspector
    assert window.studio_page.select_request(rid)
    pump(qapp)
    assert inspector.points_line.label.text() == 'Channel Points: awaiting · 500 points'
    assert 'Waiting for Apple Music to confirm' in inspector.points_line.label.accessibleDescription()
    assert not inspector.points_line.isHidden()
    assert window.studio_page.select_request(chat_id)
    pump(qapp)
    assert inspector.points_line.isHidden()
    assert points_attention.request_label(window, rid) == 'awaiting'


def test_painting_reads_nothing_from_the_ledger(qapp, window):
    window.settings.channel_points_enabled = True
    connected(window)
    rid = paid(window, SONGS[1], 'red-5')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    section = studio(window, qapp)
    window.studio_page.select_request(rid)
    pump(qapp)
    section.expand()                                             # its rows are painted too
    assert len(section.rows) == 1
    with Statements(window.store.conn) as trace:
        section.grab()
        window.studio_page.inspector.grab()
        section.render()
        points_attention.request_line(window, rid)
    assert trace.touching() == []


def test_ledger_changes_reach_the_section_coalesced(qapp, window):
    window.settings.channel_points_enabled = True
    connected(window)
    section = studio(window, qapp)
    section.expand()
    reloads = []
    window.points_feed.updated.connect(lambda: reloads.append(1))
    ids = [paid(window, SONGS[i], f'burst-{i}') for i in range(3)]
    for rid in ids:
        window.store.owner_mark_played(rid)
    window.points.reconcile()
    assert wait_for(qapp, lambda: len(section.rows) == 3)
    assert len(reloads) == 1                                     # many changes, one reload


def test_the_section_opens_in_place_of_the_inspector_and_a_selection_brings_it_back(qapp, window):
    window.settings.channel_points_enabled = True
    connected(window)
    rid = paid(window, SONGS[2], 'red-6')
    window.store.owner_mark_played(rid)
    window.points.reconcile()
    first, _ = window.store.add(SONGS[0], 'c', 'chatter', cooldown_seconds=0, max_per_viewer=10)
    chat_id, _ = window.store.add(SONGS[3], 'd', 'other', cooldown_seconds=0, max_per_viewer=10)
    section = studio(window, qapp)
    inspector = window.studio_page.inspector
    assert window.studio_page.select_request(first)
    assert section.body.isHidden() and not inspector.isHidden()          # folded: one line
    assert section.count.text() == '1 to look at, 1 need your choice'
    assert section.toggle_button.accessibleName() == 'Show Channel Points redemptions'
    section.toggle_button.click()
    assert not section.body.isHidden() and inspector.isHidden()
    assert section.toggle_button.text() == 'Hide'
    assert window.studio_page.select_request(chat_id)
    pump(qapp)
    assert section.body.isHidden() and not inspector.isHidden()
