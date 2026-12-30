"""Spindle 0.9.0 final corrections, against the local Spotify simulator (invented songs and tokens).

- A request is only ever sent through the Spotify sign-in it was taken under. After a new sign-in or a
  new Client ID, waiting requests are set aside, never sent to another account; Wake sends them with
  the sign-in in use now, because the streamer chose to.
- Disconnect and delete, Client ID changes and provider switching run as one step with request intake
  and delivery.
- A saved sign-in that Windows Credential Manager will not delete is never used again, and deleting it
  is tried again at every start.
- Accepted, observed playing and confirmed stay three different things in the activity feed.
- The privacy notice says what reaches Twitch chat.
- Spindle 0.7.0, opened on a 0.9.0 database, cannot send a Spotify request to Apple Music.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / 'tools', ROOT / 'tests'):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import spotify_sim  # noqa: E402
from test_v090_spotify import env, request_id, signed_in  # noqa: E402,F401  (the env fixture)

from spindle.providers.contracts import Capability, Outcome  # noqa: E402
from spindle.providers.spotify.errors import AuthRequired  # noqa: E402
from spindle.providers.spotify.tokens import (KEYRING_SERVICE, Cleared, KeyringTokenStore,  # noqa: E402
                                              SIGN_IN_PREFIX)
from spindle.queue_store import ACCOUNT_CHANGED, QueueStore  # noqa: E402

CLIENT_A = '0123456789abcdef0123456789abcdef'
CLIENT_B = 'fedcba9876543210fedcba9876543210'


def resign(account):
    """A new interactive sign-in (the same or another Spotify account: Spindle cannot tell)."""
    account._sign_in(threading.Event())
    assert account.connection() == 'connected', account.last_message


class WinVaultKeyring:
    pass


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def get_keyring(self):
        return WinVaultKeyring()

    def set_password(self, service, account, value):
        self.values[(service, account)] = value

    def get_password(self, service, account):
        return self.values.get((service, account))

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


# Sign-in ids ------------------------------------------------------------------------------------

def test_a_sign_in_gets_an_id_saved_with_it_and_kept_through_refreshes():
    acct, _api = signed_in()
    try:
        first = acct.auth.sign_in_id
        assert first.startswith(SIGN_IN_PREFIX) and len(first) == len(SIGN_IN_PREFIX) + 16
        refresh, saved = acct.auth.store.load_sign_in()
        assert refresh and saved == first
        acct.auth.refresh_now()                              # a rotation keeps the sign-in
        assert acct.auth.sign_in_id == first and acct.auth.store.load_sign_in()[1] == first
        resign(acct)                                         # a new sign-in is a new id
        assert acct.auth.sign_in_id not in ('', first)
    finally:
        acct.close()


def test_a_sign_in_saved_before_ids_existed_becomes_a_sign_in_of_its_own():
    kr = FakeKeyring()
    kr.set_password(KEYRING_SERVICE, f'refresh:{CLIENT_A}', json.dumps({'refresh_token': 'invented-refresh'}))
    acct, _api = spotify_sim.account(store=KeyringTokenStore(CLIENT_A, kr))
    try:
        sid = acct.auth.sign_in_id
        assert sid.startswith(SIGN_IN_PREFIX)
        saved = json.loads(kr.values[(KEYRING_SERVICE, f'refresh:{CLIENT_A}')])
        assert saved == {'refresh_token': 'invented-refresh', 'sign_in': sid}     # nothing else is kept
    finally:
        acct.close()


def test_a_token_is_only_handed_out_for_its_own_sign_in(env):
    sid = env.account.auth.sign_in_id
    assert env.account.auth.access_token(sid)
    with pytest.raises(AuthRequired):
        env.account.auth.access_token('spotify@0000000000000000')
    ref = env.account.provider.search('slow orbit')[0].ref if hasattr(env.account.provider, 'search') else None
    if ref is not None:
        result = env.account.provider.submit(ref, Capability.ADD_TO_QUEUE, sign_in_id='spotify@0000000000000000')
        assert result.outcome is Outcome.NOT_SENT
    assert env.api.adds == 0


# Requests stay with the sign-in they were taken under -------------------------------------------

def test_requests_are_stamped_and_a_new_sign_in_sets_waiting_ones_aside(env):
    first = env.account.auth.sign_in_id
    rid = request_id(env.chat('ada', '!sr slow orbit'))
    assert env.store.delivery_state(rid)['delivery_backend'] == first
    resign(env.account)
    env.worker.run_once()
    state = env.store.delivery_state(rid)
    assert env.api.adds == 0                                         # never sent with the new sign-in
    assert state['status'] == 'pending' and state['delivery_phase'] == 'set_aside'
    assert state['delivery_outcome'] == ACCOUNT_CHANGED
    assert any('set aside. Nothing was sent' in s for s in env.statuses)
    env.worker.run_once()
    assert env.api.adds == 0                                         # it stays aside on its own

    env.worker.wake(rid)                                             # the streamer chooses to send it
    state = env.store.delivery_state(rid)
    assert state['delivery_backend'] == env.account.auth.sign_in_id and state['delivery_outcome'] == ''
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'queued' and env.api.adds == 1


def test_a_request_taken_while_signed_in_survives_a_token_refresh(env):
    rid = request_id(env.chat('ada', '!sr tin moon'))
    env.account.auth.refresh_now()
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'queued' and env.api.adds == 1


def test_a_request_sent_with_an_earlier_sign_in_is_never_checked_against_the_new_one(env):
    env.api.fail_next('lost_after_write')
    env.api.fail_next('read_failed', times=50)
    rid = request_id(env.chat('ada', '!sr glass harbour'))
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'verifying' and env.api.adds == 1
    resign(env.account)
    queue_reads = env.api.calls.get('/v1/me/player/queue', 0)
    for _ in range(3):
        env.clock.advance(120)
        env.worker.run_once()
    state = env.store.delivery_state(rid)
    assert state['delivery_phase'] == 'quarantined' and env.api.adds == 1          # never sent again
    assert env.api.calls.get('/v1/me/player/queue', 0) == queue_reads             # nothing read for it
    assert any('earlier Spotify sign-in' in s for s in env.statuses)


def test_playback_through_a_new_sign_in_is_no_evidence_about_an_earlier_one(env):
    old = request_id(env.chat('ada', '!sr tin moon'))
    env.worker.run_once()
    assert env.store.delivery_state(old)['status'] == 'queued'
    resign(env.account)
    new = request_id(env.chat('bo', '!sr ember choir'))
    env.worker.run_once()
    assert env.store.delivery_state(new)['status'] == 'queued'
    old_track = env.store.delivery_state(old)
    rows = {r.id: r for r in env.store.queued('spotify')}
    for rid in (old, new):
        env.api.play(rows[rid].track_id)
        for _ in range(3):
            env.clock.advance(20)
            env.worker.run_once()
    seen = {rid: (env.store.delivery_state(rid)['observation'] or {}).get('observation') for rid in (old, new)}
    assert seen[old] != 'matching_track_playing'                    # the earlier sign-in's request
    assert seen[new] == 'matching_track_playing'                    # the current one's is watched
    assert not any(f'request #{old} ' in s and 'observed playing' in s for s in env.statuses)
    assert old_track['status'] == 'queued'


def test_the_switch_summary_counts_requests_that_stay_aside(env):
    from spindle.providers.runtime import SwitchSummary
    s = SwitchSummary('apple_music', 'spotify', False, (), 0, 0, 0, {}, set_aside=2)
    assert '2 Spotify requests set aside or taken with a different Spotify sign-in stay set aside' in s.sentence()


# The window: Client ID changes, disconnect and delete, credential failures ----------------------

@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from test_stage3_ui import NoLookups, close_window, pump
    from spindle import ui
    made, forgets, opened = {'accounts': [], 'apis': []}, [], []

    def factory(client_id, on_change):
        acct, api = spotify_sim.account(client_id=client_id, on_change=on_change)
        made['accounts'].append(acct)
        made['apis'].append(api)
        return acct

    def forget(client_id):
        forgets.append(client_id)
        return made.get('forget_result', Cleared.DELETED)

    def build():
        class Services:
            spotify_account_factory = staticmethod(factory)
            spotify_forget = staticmethod(forget)
            network = False
        w = ui.SpindleWindow(start_services=False, services=Services())
        w.session._ensure_resolver = lambda: NoLookups()
        opened.append(w)
        return w

    def close(w):
        w.monitor.stop()
        close_window(w)
        w.music.close()
        w.store.close()
        opened.remove(w)

    yield build, close, made, forgets, (lambda: pump(qapp))
    for w in list(opened):
        close(w)


def _spotify_on(w, made, client_id=CLIENT_A):
    assert w.music.set_client_id(client_id).startswith('Saved.')
    resign(made['accounts'][-1])
    assert w.music.switch_to('spotify')[0]


def test_a_new_client_id_sets_waiting_requests_aside_and_never_sends_them_through_it(window):
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    made['apis'][-1].device = False                           # it waits in line
    rid = request_id(w.engine.handle('ada', 'ada', '!sr slow orbit'))
    w.auto_queue.run_once()
    assert w.store.delivery_state(rid)['status'] == 'pending'
    assert w.music.switch_to('apple_music')[0]

    message = w.music.set_client_id(CLIENT_B)
    assert message.startswith('Saved. Now sign in to Spotify.')
    assert '1 waiting Spotify request taken for the previous app was set aside; nothing was sent.' in message
    state = w.store.delivery_state(rid)
    assert state['delivery_phase'] == 'set_aside' and state['delivery_outcome'] == ACCOUNT_CHANGED
    assert made['accounts'][0].connection() == 'signed_out'        # the old app's sign-in is gone

    resign(made['accounts'][-1])
    assert 'set aside until you choose' in w.music.switch_summary('spotify')
    assert w.music.switch_to('spotify')[0]
    w.auto_queue.run_once()
    assert made['apis'][-1].adds == 0 and made['apis'][0].adds == 0

    w.auto_queue.wake(rid)                                    # the streamer chooses to send it
    w.auto_queue.run_once()
    assert made['apis'][-1].adds == 1 and w.store.delivery_state(rid)['status'] == 'queued'


def test_disconnect_and_delete_is_one_step_with_intake_and_delivery(window):
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    request_id(w.engine.handle('ada', 'ada', '!sr slow orbit'))
    seen = {}
    purge = w.store.delete_provider

    def watched(provider, before=None):
        def probe():
            seen['intake_free'] = w.engine.intake_lock.acquire(timeout=0.2)
            if seen['intake_free']:
                w.engine.intake_lock.release()
            seen['delivery_free'] = w.auto_queue._attempt_lock.acquire(timeout=0.2)
            if seen['delivery_free']:
                w.auto_queue._attempt_lock.release()
        t = threading.Thread(target=probe)
        t.start()
        t.join()
        return purge(provider, before=before)
    w.store.delete_provider = watched
    result = w.music.disconnect_and_delete()
    assert seen == {'intake_free': False, 'delivery_free': False}       # nothing taken or sent meanwhile
    assert 'Deleted 1 Spotify request' in result
    assert w._active_session().is_apple and w.engine.session.is_apple
    assert w.auto_queue.session is None or w.auto_queue.session.is_apple
    assert w.settings.music_service == 'apple_music'


def test_disconnect_and_delete_changes_nothing_when_the_requests_cannot_be_deleted(window):
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    rid = request_id(w.engine.handle('ada', 'ada', '!sr slow orbit'))

    def broken(provider, before=None):
        raise sqlite3.OperationalError('disk I/O error')
    w.store.delete_provider = broken
    result = w.music.disconnect_and_delete()
    assert 'Nothing was changed' in result
    assert made['accounts'][-1].connection() == 'connected'
    assert w._active_session().is_spotify and w.settings.music_service == 'spotify'
    assert w.store.delivery_state(rid)['status'] == 'pending'


def test_a_running_send_blocks_the_one_step_and_nothing_runs(window):
    from spindle.providers.runtime import ProviderSwitchBlocked
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    ran = []
    held, release = threading.Event(), threading.Event()

    def sender():
        with w.auto_queue._attempt_lock:
            held.set()
            release.wait(5)
    t = threading.Thread(target=sender)
    t.start()
    held.wait(5)
    try:
        with pytest.raises(ProviderSwitchBlocked):
            w.runtime.exclusive(lambda: ran.append(1), fallback=w.apple_session, wait=0.05)
    finally:
        release.set()
        t.join()
    assert ran == [] and w._active_session().is_spotify


def test_a_sign_in_that_cannot_be_deleted_is_never_used_and_deletion_is_retried(window):
    build, close, made, forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    account = made['accounts'][-1]
    account.auth.store.clear = lambda: Cleared.FAILED                     # Credential Manager refuses
    result = w.music.disconnect_and_delete()
    assert 'could not be removed' in result and 'tries to delete it again each time it starts' in result
    assert w.settings.spotify_undeleted_sign_ins == [CLIENT_A]
    close(w)

    made['forget_result'] = Cleared.FAILED                                # still refused at the next start
    w = build()
    assert forgets == [CLIENT_A]
    account = made['accounts'][-1]
    assert account.auth.sign_in_id == '' and account.connection() == 'signed_out'   # never used
    assert 'could not be deleted' in w.music.state().message
    assert w.settings.spotify_undeleted_sign_ins == [CLIENT_A]
    close(w)

    made['forget_result'] = Cleared.DELETED                               # deleted at last
    w = build()
    assert forgets == [CLIENT_A, CLIENT_A]
    assert w.settings.spotify_undeleted_sign_ins == []


def test_a_new_remembered_sign_in_replaces_one_that_could_not_be_deleted(window):
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    account = made['accounts'][-1]
    account.auth.store.clear = lambda: Cleared.FAILED
    w.music.disconnect_and_delete()
    assert w.settings.spotify_undeleted_sign_ins == [CLIENT_A]
    account.auth.store.persistent = True                                 # as Credential Manager is
    resign(account)
    assert w.settings.spotify_undeleted_sign_ins == []


def test_changing_the_client_id_reports_a_sign_in_that_could_not_be_deleted(window):
    build, _close, made, _forgets, _pump = window
    w = build()
    _spotify_on(w, made)
    assert w.music.switch_to('apple_music')[0]
    made['accounts'][-1].auth.store.clear = lambda: Cleared.FAILED
    message = w.music.set_client_id(CLIENT_B)
    assert 'could not be deleted from Windows Credential Manager' in message
    assert w.settings.spotify_undeleted_sign_ins == [CLIENT_A] and w.settings.spotify_client_id == CLIENT_B


# What the feed calls things -------------------------------------------------------------------

@pytest.mark.parametrize('line,kind', [
    ('Spotify accepted request #3: Slow Orbit — Juniper. It was not seen in the queue.', 'accepted'),
    ('Matching track observed playing for request #3 (Slow Orbit — Juniper).', 'playing'),
    ('Request #3 is still waiting; nothing was added to Spotify. Spindle tries again in 30 s.', 'attention'),
    ('Request #3 is still waiting; nothing was added to Apple Music. Spindle tries again in 30 s.', 'attention'),
    ('2 Spotify requests were taken with a different Spotify sign-in and were set aside. Nothing was sent.',
     'attention'),
    ('Request #4 was confirmed in Apple Music Up Next.', 'confirmed'),
])
def test_accepted_observed_and_confirmed_stay_apart_in_the_feed(line, kind):
    from spindle.gui.now import classify
    assert classify(line) == kind


def test_spotify_chat_replies_say_received_not_added(env):
    reply = env.chat('ada', '!sr slow orbit')
    assert 'received' in reply and 'send it to Spotify automatically' in reply
    assert 'accepted' not in reply and 'added' not in reply


# Privacy notice -------------------------------------------------------------------------------

def test_the_privacy_notice_says_what_reaches_twitch_chat():
    from spindle.gui.music_settings import PRIVACY
    text = ' '.join(PRIVACY.split())
    assert 'Twitch chat' in text and '!song' in text and '!sr' in text
    assert 'Nothing from Spotify is sent anywhere else' not in text
    doc = ' '.join((ROOT / 'docs' / 'SPOTIFY_PRIVACY_AND_TERMS.md').read_text(encoding='utf-8').split())
    assert 'Twitch chat' in doc and 'songs you chose yourself' in doc


# Spindle 0.7.0 opened on a 0.9.0 database ------------------------------------------------------

def test_spindle_0_7_0_cannot_send_a_spotify_request_to_apple_music(env, tmp_path):
    from legacy_v070.queue_store import QueueStore as OldStore
    from spindle.models import Track
    rid = request_id(env.chat('ada', '!sr slow orbit'))
    apple, _ = env.store.add(Track('Apple Song', 'Someone', track_id='101'), 'bo', 'bo', max_queue=30,
                             max_per_viewer=5, cooldown_seconds=0)
    old = OldStore(env.store.path)
    try:
        for backend in ('legacy', 'uia2'):
            assert old.claim(rid, backend) is None                  # refused, unchanged
        state = env.store.delivery_state(rid)
        assert state['status'] == 'pending' and state['delivery_backend'] == env.account.auth.sign_in_id
        assert old.claim(apple, 'legacy')                            # Apple Music requests still work
    finally:
        old.conn.close()
    assert env.store.claim(rid, env.account.auth.sign_in_id, owner='w')     # 0.9.0 itself is not blocked


def test_the_guard_is_in_every_database_0_9_0_opens(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        names = [r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")]
        assert 'song_requests_keep_provider' in names
    finally:
        store.close()
