"""Spotify in Spindle 0.9.0: the streamer's own Spotify app, end to end, against a local simulator.

Invented songs, invented tokens and generated covers (tools/spotify_sim.py); nothing reaches the
network or Spotify. Real code everywhere else: the provider, the request engine, the delivery
worker, the store, the window's music service and the playback monitor.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

import spotify_sim  # noqa: E402

from spindle.auto_queue import AutoQueueService  # noqa: E402
from spindle.catalog import CatalogError, CatalogUnavailable  # noqa: E402
from spindle.commands import CommandEngine  # noqa: E402
from spindle.media_monitor import PlaybackMonitor  # noqa: E402
from spindle.models import Track  # noqa: E402
from spindle.providers.contracts import (Capability, Outcome, ProviderError, RateLimited, SPOTIFY,  # noqa: E402
                                         TrackRef)
from spindle.providers.session import (ProviderActivationRefused, ProviderSession, SPOTIFY_PROFILE,  # noqa: E402
                                       ensure_usable)
from spindle.providers.spotify import parse  # noqa: E402
from spindle.providers.spotify.account import normalize_client_id  # noqa: E402
from spindle.providers.spotify.provider import SignedOut  # noqa: E402
from spindle.providers.spotify.tokens import KEYRING_SERVICE  # noqa: E402
from spindle.providers.spotify.transport import NotAllowed, check_allowed  # noqa: E402
from spindle.queue_store import QueueStore, RELEASED_PROVIDERS  # noqa: E402
from spindle.settings import Settings  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def signed_in(**kw):
    acct, api = spotify_sim.account(**kw)
    acct._sign_in(__import__('threading').Event())      # the sign-in thread's work, inline
    assert acct.connection() == 'connected', acct.last_message
    return acct, api


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    acct, api = signed_in()
    session = ProviderSession.spotify(acct)
    store = QueueStore(tmp_path / 'requests.db')
    settings = Settings(cooldown_seconds=0, max_per_viewer=5)
    statuses = []
    engine = CommandEngine(store, None, settings, provider_session=session, on_status=statuses.append)
    worker = AutoQueueService(store, None, lambda: True, on_status=statuses.append, provider_session=session,
                              clock=clock)
    engine.deferred_native_delivery = True
    engine.on_request_accepted = worker.wake

    class Env:
        pass
    e = Env()
    e.__dict__.update(clock=clock, account=acct, api=api, session=session, store=store, engine=engine,
                      worker=worker, statuses=statuses, settings=settings)
    e.chat = lambda user, text, **kw: engine.handle(user.lower(), user, text, **kw)
    yield e
    worker.stop()
    acct.close()
    store.close()


def request_id(reply):
    assert 'received' in reply, reply
    return int(reply.split('#')[1].split()[0])


# The pieces -----------------------------------------------------------------------------------

def test_client_ids_and_the_credential_entry_are_spotify_s_own():
    assert normalize_client_id(' 0123456789ABCDEF0123456789abcdef ') == '0123456789abcdef0123456789abcdef'
    assert normalize_client_id('not-a-client-id') == ''
    assert KEYRING_SERVICE == 'Spindle Spotify'          # never the Twitch entry


def test_only_spotify_s_own_hosts_and_calls_are_allowed():
    check_allowed('GET', 'https://api.spotify.com/v1/search')
    check_allowed('POST', 'https://api.spotify.com/v1/me/player/queue')
    check_allowed('GET', 'https://i.scdn.co/image/abc')
    for method, url in (('POST', 'https://i.scdn.co/image/abc'), ('GET', 'https://example.com/v1/search'),
                        ('PUT', 'https://api.spotify.com/v1/me/player/play'),
                        ('POST', 'https://api.spotify.com/v1/me/player/next'),
                        ('GET', 'https://api.spotify.com/v1/me'), ('GET', 'http://api.spotify.com/v1/search')):
        with pytest.raises(NotAllowed):
            check_allowed(method, url)


def test_cover_urls_come_only_from_spotify_s_image_host():
    album = {'images': [{'url': 'https://i.scdn.co/image/big', 'width': 1000},
                        {'url': 'https://i.scdn.co/image/mid', 'width': 640},
                        {'url': 'https://elsewhere.invalid/x.jpg', 'width': 300}]}
    assert parse.artwork_url(album) == 'https://i.scdn.co/image/mid'
    assert parse.artwork_url({'images': [{'url': 'https://elsewhere.invalid/x.jpg'}]}) == ''


def test_a_spotify_session_is_usable_even_in_a_packaged_build(monkeypatch):
    acct, _api = spotify_sim.account()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    session = ensure_usable(ProviderSession.spotify(acct))
    assert session.is_spotify and session.profile.placement == 'append'
    forged = ProviderSession(SPOTIFY_PROFILE, None, acct.provider)       # not made from an account
    with pytest.raises(ProviderActivationRefused):
        ensure_usable(forged)
    with pytest.raises(ProviderActivationRefused):
        ProviderSession.spotify(object())


def test_reads_translate_waits_and_sign_in_problems():
    acct, api = signed_in()
    api.fail_next('rate_limited', times=4)
    with pytest.raises(RateLimited) as caught:
        acct.provider.playback()
    assert caught.value.retry_after >= 3 and caught.value.reason == 'rate_limited'
    acct2, _ = spotify_sim.account()
    with pytest.raises(SignedOut):
        acct2.provider.search('orbit')
    assert acct2.connection() == 'signed_out'


@pytest.mark.parametrize('fault, outcome, detail, landed', [
    (None, Outcome.ACCEPTED, '', 1),
    ('server_error', Outcome.UNCERTAIN, 'uncertain', 0),       # a 503 may or may not have added it
    ('lost_after_write', Outcome.UNCERTAIN, 'uncertain', 1),
    ('no_device', Outcome.REJECTED, 'no_active_device', 0),
    ('rate_limited', Outcome.REJECTED, 'rate_limited', 0),
])
def test_each_add_outcome_says_whether_anything_can_have_been_added(fault, outcome, detail, landed):
    acct, api = signed_in()
    if fault:
        api.fail_next(fault)
    result = acct.provider.submit(TrackRef(SPOTIFY, spotify_sim.track_id(4)), Capability.ADD_TO_QUEUE)
    assert result.outcome is outcome and result.detail == detail
    assert api.adds == landed


def test_an_add_during_a_wait_is_never_sent():
    acct, api = signed_in()
    api.fail_next('rate_limited')
    acct.provider.submit(TrackRef(SPOTIFY, spotify_sim.track_id(4)), Capability.ADD_TO_QUEUE)
    result = acct.provider.submit(TrackRef(SPOTIFY, spotify_sim.track_id(4)), Capability.ADD_TO_QUEUE)
    assert result.outcome is Outcome.NOT_SENT and result.safe_to_retry and api.adds == 0


def test_links_are_read_only_when_they_are_spotify_s_own():
    acct, _api = signed_in()
    catalog = ProviderSession.spotify(acct).catalog
    tid = spotify_sim.track_id(2)
    assert catalog.best(f'https://open.spotify.com/track/{tid}?si=abc').track_id == tid
    assert catalog.best(f'spotify:track:{tid}').title == 'Glass Harbour'
    with pytest.raises(CatalogError, match='playlist link'):
        catalog.best('https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M')
    with pytest.raises(CatalogError, match='Short links'):
        catalog.best('https://spotify.link/abcdef')
    assert not catalog.is_link('https://music.apple.com/us/song/x/101')


def test_a_clean_request_avoids_a_recording_marked_explicit():
    acct, api = signed_in()
    clean = dict(api.tracks[spotify_sim.track_id(3)], id='synth90000000000000001', explicit=False)
    api.tracks[clean['id']] = clean
    catalog = ProviderSession.spotify(acct).catalog
    assert catalog.best('static bloom').explicitness == 'explicit'
    assert catalog.best('static bloom', prefer_clean=True).track_id == clean['id']


def test_search_while_signed_out_is_unavailable_not_a_crash():
    acct, _api = spotify_sim.account()
    with pytest.raises(CatalogUnavailable):
        ProviderSession.spotify(acct).catalog.best('slow orbit')


# Requests end to end --------------------------------------------------------------------------

def test_a_chat_request_is_found_saved_and_added_to_the_spotify_queue(env):
    rid = request_id(env.chat('ada', '!sr slow orbit'))
    assert 'send it to Spotify automatically' in env.chat('ada', '!sr copper rain')
    env.worker.run_once()
    s = env.store.delivery_state(rid)
    assert s['status'] == 'queued' and s['delivery_outcome'] == 'accepted'
    assert env.api.queue[0] == spotify_sim.track_id(4) and env.api.adds == 1
    row = env.store.active('spotify')[0]
    assert row.provider == 'spotify' and row.title == 'Slow Orbit' and row.artist == 'Juniper, Ash'
    assert 'sent to Spotify' in env.chat('bo', '!queue')
    assert 'accepted request' in ' '.join(env.statuses)


def test_an_answer_lost_after_the_add_is_checked_never_resent(env):
    env.api.fail_next('lost_after_write')
    rid = request_id(env.chat('ada', '!sr glass harbour'))
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'verifying'
    for _ in range(6):
        env.clock.advance(120)
        env.worker.run_once()
    assert env.api.adds == 1                             # never sent twice
    assert env.api.calls.get('/v1/me/player/queue', 0) >= 3     # the add, then checks of the queue
    state = env.store.delivery_state(rid)
    # Spotify's queue is shared and append-only: a matching song there does not prove it was this
    # request, so the request is held for the streamer to look at, never confirmed or sent again.
    assert state['status'] == 'verifying' and state['delivery_outcome'] == 'uncertain'
    assert 'will not send it again' in env.statuses[-1]


def test_no_active_device_waits_and_sends_once_a_device_is_back(env):
    env.api.device = False
    rid = request_id(env.chat('ada', '!sr tin moon'))
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'pending' and env.api.adds == 0
    assert env.worker.health()['last_problem'] == 'no_active_device'
    env.api.device = True
    env.clock.advance(600)
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'queued' and env.api.adds == 1


def test_a_rate_limit_pauses_every_call_until_it_ends(env):
    rid = request_id(env.chat('ada', '!sr ember choir'))
    env.api.fail_next('rate_limited', times=2)
    env.worker.run_once()
    assert env.store.delivery_state(rid)['status'] == 'pending' and env.api.adds == 0
    assert env.session.paused_for(env.clock) > 0 or env.account.client.pause.remaining() > 0


def test_unrequest_only_touches_the_active_service(env):
    env.store.add(Track('Apple Song', 'Someone', track_id='101'), 'ada', 'ada', max_queue=30, max_per_viewer=5,
                  cooldown_seconds=0)
    assert 'no pending requests' in env.chat('ada', '!unrequest')
    request_id(env.chat('ada', '!sr tin moon'))
    assert 'was removed' in env.chat('ada', '!unrequest')
    assert env.store.active('spotify') == []
    assert env.store.active('apple_music')[0].title == 'Apple Song'


def test_playback_is_reported_with_spotify_s_cover_and_no_extra_reads(env):
    tracks, details = [], []
    monitor = PlaybackMonitor(lambda t, session=None: tracks.append(t), lambda s: None,
                              lambda d, session=None: details.append(d), apple=_SilentApple())
    monitor.session = env.session
    assert monitor.poll_once(env.session) > 0
    assert tracks[-1].provider == 'spotify' and tracks[-1].title == 'Paper Comets' and tracks[-1].source == 'Spotify'
    assert details[-1]['key'] == ('Paper Comets', 'The Lanterns', 'Night Ferry')
    env.account.covers.get(spotify_sim.track_id(1))
    import time
    for _ in range(100):
        if env.account.covers.get(spotify_sim.track_id(1)):
            break
        time.sleep(0.01)
    assert env.account.covers.get(spotify_sim.track_id(1)).startswith(b'\x89PNG')
    reads = env.api.calls.get('/v1/me/player', 0)
    monitor.poll_once(env.session)
    assert env.api.calls['/v1/me/player'] == reads + 1 and len(tracks) == 1     # unchanged song: no new report


def test_a_read_still_out_when_the_window_closes_reports_nothing(env, monkeypatch):
    said = []
    monitor = PlaybackMonitor(lambda *a, **k: said.append('track'), lambda s: said.append(s),
                              lambda *a, **k: said.append('details'), apple=_SilentApple())
    monitor.session = env.session
    provider = env.session.provider
    real = provider.playback

    def closing_read():
        monitor.stop()                       # the window closes while this read is out
        return real()
    monkeypatch.setattr(provider, 'playback', closing_read)
    monitor.poll_once(env.session)
    env.api.fail_next('server_error')
    monitor._stopped = True
    monkeypatch.setattr(provider, 'playback', real)
    monitor.poll_once(env.session)
    assert said == []


def test_playback_is_not_read_while_spotify_asked_spindle_to_wait(env):
    monitor = PlaybackMonitor(lambda *a, **k: None, lambda s: None, apple=_SilentApple())
    monitor.session = env.session
    env.session.pause(30, 'wait')
    reads = env.api.calls.get('/v1/me/player', 0)
    assert monitor.poll_once(env.session) > 0 and env.api.calls.get('/v1/me/player', 0) == reads


def test_following_apple_again_repeats_what_apple_music_last_reported(env):
    seen = []
    monitor = PlaybackMonitor(lambda t, session=None: seen.append((t, session)), lambda s: None,
                              apple=_SilentApple())
    song = Track('Apple Song', 'Someone', provider='apple_music')
    monitor._apple_track(song)
    monitor.session = env.session
    monitor._apple_track(Track('Ignored', 'While Spotify is active'))
    apple_session = ProviderSession.apple(None)
    monitor.follow(apple_session)
    assert seen[0] == (song, None) and seen[-1][0].title == 'Ignored' and seen[-1][1] is apple_session


class _SilentApple:
    async def run(self):
        pass

    def stop(self):
        pass


# The store: retention and deletion -------------------------------------------------------------

def _spotify_track(n=1):
    return Track(f'Song {n}', 'Artist', 'Album', 200000, spotify_sim.track_id(n), source='Spotify',
                 provider='spotify')


def test_a_normal_profile_keeps_apple_music_and_spotify_requests(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    assert store.providers == RELEASED_PROVIDERS == frozenset({'apple_music', 'spotify'})
    store.close()


def test_finished_spotify_requests_are_deleted_after_five_days_and_live_ones_stay(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    done, _ = store.add(_spotify_track(1), 'a', 'a', cooldown_seconds=0)
    live, _ = store.add(_spotify_track(2), 'b', 'b', cooldown_seconds=0)
    apple, _ = store.add(Track('Apple', 'X', track_id='101'), 'c', 'c', cooldown_seconds=0)
    store.change(done, 'played')
    store.change(apple, 'played')
    assert store.prune_spotify() == 0
    later = datetime.now(timezone.utc) + timedelta(days=6)
    assert store.prune_spotify(now=later) == 1
    ids = [r[0] for r in store.conn.execute('SELECT id FROM song_requests').fetchall()]
    assert done not in ids and live in ids and apple in ids
    store.close()


def test_disconnect_and_delete_removes_every_spotify_request_and_backup_copy(tmp_path):
    db = tmp_path / 'requests.db'
    store = QueueStore(db)
    for n in (1, 2, 3):
        store.add(_spotify_track(n), f'v{n}', f'v{n}', cooldown_seconds=0)
    store.add(Track('Apple', 'X', track_id='101'), 'c', 'c', cooldown_seconds=0)
    backup = tmp_path / 'requests.db.pre-v3-20270101.bak'
    with sqlite3.connect(str(backup)) as other:
        other.execute('CREATE TABLE song_requests (id INTEGER, title TEXT, provider TEXT)')
        other.execute("INSERT INTO song_requests VALUES (1, 'Song 1', 'spotify'), (2, 'Apple', 'apple_music')")
    restored = tmp_path / 'requests.db.before-restore-20270102.bak'
    restored.write_bytes(backup.read_bytes())
    result = store.purge_provider('spotify')
    assert result == {'deleted': 3, 'backups': 2, 'backup_failures': 0}
    with sqlite3.connect(str(restored)) as other:
        assert other.execute("SELECT COUNT(*) FROM song_requests WHERE provider='spotify'").fetchone()[0] == 0
    assert [r.title for r in store.active()] == ['Apple']
    with sqlite3.connect(str(backup)) as other:
        assert other.execute('SELECT provider FROM song_requests').fetchall() == [('apple_music',)]
    store.close()
    assert b'Song 2' not in db.read_bytes()          # compacted: the deleted rows are not left in the file


def test_covers_stay_in_memory_and_are_dropped_on_disconnect():
    acct, _api = signed_in()
    acct.covers.remember('x', 'https://i.scdn.co/image/sim0001')
    acct.covers.get('x')
    import time
    for _ in range(100):
        if acct.covers.get('x'):
            break
        time.sleep(0.01)
    assert acct.covers.get('x')
    result = acct.disconnect()
    assert acct.covers.get('x') is None and acct.connection() == 'signed_out'
    assert 'Signed out' in result.message
    with pytest.raises(SignedOut):
        acct.provider.queue()


# The window: Settings drives the Client ID, sign-in, switching and deletion ----------------------

@pytest.fixture
def spotify_window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from test_stage3_ui import NoLookups, close_window, pump
    from spindle import ui
    made = {}

    def factory(client_id, on_change):
        acct, api = spotify_sim.account(client_id=client_id, on_change=on_change)
        made['account'], made['api'] = acct, api
        return acct

    class Services:
        spotify_account_factory = staticmethod(factory)
        network = False
    w = ui.SpindleWindow(start_services=False, services=Services())
    w.session._ensure_resolver = lambda: NoLookups()
    w.resize(1280, 800)
    w.show()
    pump(qapp)
    yield w, made, (lambda: pump(qapp))
    w.monitor.stop()                         # as the real window does when it closes
    close_window(w)
    w.music.close()
    w.store.close()


def test_settings_takes_a_client_id_signs_in_switches_and_deletes(spotify_window):
    w, made, pump = spotify_window
    music = w.music
    assert music.state().headline.startswith('Not set up')
    assert 'not a Client ID' in music.set_client_id('hello')
    assert music.switch_to('spotify')[0] is False                     # nothing set up yet
    assert music.set_client_id('0123456789ABCDEF0123456789ABCDEF') == 'Saved. Now sign in to Spotify.'
    assert w.settings.spotify_client_id == '0123456789abcdef0123456789abcdef'
    assert w.runtime is not None and w.alternate_session is music.session
    made['account']._sign_in(__import__('threading').Event())
    assert music.state().connection == 'connected'

    ok, sentence = music.switch_to('spotify')
    assert ok and sentence == 'Requests now go to Spotify.' and w.settings.music_service == 'spotify'
    assert w._active_session().is_spotify and w.engine.session.is_spotify
    assert 'Client ID' in music.set_client_id('fedcba9876543210fedcba9876543210')   # refused while active
    reply = w.engine.handle('ada', 'ada', '!sr slow orbit')
    assert 'received' in reply
    w.auto_queue.run_once()
    assert made['api'].adds == 1
    pump()
    w._update_numbers()
    count, caption = w.now_page.numbers[0]
    assert (count.text(), caption.text()) == ('1', 'songs Spotify accepted')

    result = music.disconnect_and_delete()
    assert 'Deleted 1 Spotify request' in result and 'Signed out of Spotify' in result
    assert w._active_session().is_apple and w.settings.music_service == 'apple_music'
    assert w.store.active('spotify') == [] and made['account'].connection() == 'signed_out'
    assert w.store.conn.execute("SELECT COUNT(*) FROM song_requests WHERE provider='spotify'").fetchone()[0] == 0
    assert w.now_page.numbers[0][1].text() == 'songs delivered and confirmed'


def test_delivery_settings_speak_of_the_service_in_use(spotify_window):
    w, made, pump = spotify_window
    page, music = w.settings_page, w.music
    native = page.form_rows['native']
    apple_only = [page.form_rows[k] for k in ('protect', 'handoff', 'alpha')]
    assert native.title_label.text() == 'Automatically add Twitch requests to Apple Music Up Next'
    assert not any(getattr(r, 'suppressed', False) for r in apple_only)

    music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(__import__('threading').Event())
    assert music.switch_to('spotify')[0]
    pump()
    assert native.title_label.text() == 'Automatically add Twitch requests to Spotify'
    assert 'Spotify queue' in native.description_label.text()
    assert page.form.native_queue_enabled.accessibleName() == 'Automatically add Twitch requests to Spotify'
    assert all(r.suppressed and r.isHidden() for r in apple_only)
    page.search.setText('game-safe')                     # a search does not bring Apple Music rows back
    assert all(r.isHidden() for r in apple_only)
    page.search.setText('')

    assert music.switch_to('apple_music')[0]
    pump()
    assert native.title_label.text() == 'Automatically add Twitch requests to Apple Music Up Next'
    assert not any(r.suppressed for r in apple_only)
    page.search.setText('game-safe')
    assert not page.form_rows['protect'].isHidden()


def test_switching_waits_while_a_request_is_unresolved(spotify_window):
    w, made, pump = spotify_window
    music = w.music
    music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(__import__('threading').Event())
    assert music.switch_to('spotify')[0]
    made['api'].fail_next('lost_after_write')
    made['api'].fail_next('read_failed', times=50)          # the check cannot finish yet
    w.engine.handle('ada', 'ada', '!sr copper rain')
    w.auto_queue.run_once()
    ok, sentence = music.switch_to('apple_music')
    assert not ok and sentence                               # refused, and it says why
    assert w._active_session().is_spotify


def test_the_window_remembers_spotify_across_restarts(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from test_stage3_ui import NoLookups, close_window
    from spindle import ui
    from spindle.settings import Settings as S
    s = S.load()
    s.spotify_client_id, s.music_service = '0123456789abcdef0123456789abcdef', 'spotify'
    s.save()
    acct, _api = signed_in()

    class Services:
        spotify_account_factory = staticmethod(lambda client_id, on_change: acct)
        network = False
    w = ui.SpindleWindow(start_services=False, services=Services())
    w.session._ensure_resolver = lambda: NoLookups()
    try:
        assert w._active_session().is_spotify
        w.settings_page.refresh_music()
        assert w.settings_page.music_section.state.text().startswith('Connected to Spotify')
    finally:
        w.monitor.stop()                         # as the real window does when it closes
        close_window(w)
        w.music.close()
        w.store.close()


# The Apple Music path takes the same attempt lock (PLAN.md 5.3, item 4) -------------------------

class _BlockingApple:
    """An Apple Music backend whose add waits until the test lets it answer."""
    def __init__(self):
        self.calls, self.entered, self.release = [], __import__('threading').Event(), __import__('threading').Event()

    def enqueue(self, track, first_request=False):
        from spindle.native_queue import Delivery
        self.calls.append(track.title)
        self.entered.set()
        self.release.wait(5)
        return Delivery(True, 'Verified in Apple Music Up Next.')


def _apple_worker(tmp_path, backend):
    store = QueueStore(tmp_path / 'requests.db')
    store.add(Track('Apple Song', 'Someone', 'Album', 180000, '101', 'https://music.apple.com/us/song/x/101'),
              'ada', 'ada', cooldown_seconds=0)
    worker = AutoQueueService(store, backend, lambda: True, lambda s: None, alpha_enabled=lambda: False)
    return store, worker


def test_a_switch_waits_while_apple_music_is_being_sent_a_request(tmp_path):
    import threading
    from spindle.providers.session import ProviderSwitchBlocked
    backend = _BlockingApple()
    store, worker = _apple_worker(tmp_path, backend)
    acct, _api = signed_in()
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    try:
        assert backend.entered.wait(3)
        with pytest.raises(ProviderSwitchBlocked, match='being sent'):
            worker.switch_provider(ProviderSession.spotify(acct))
    finally:
        backend.release.set()
        runner.join(5)
    assert store.queued('apple_music')[0].title == 'Apple Song'
    store.close()


def test_a_switch_that_lands_after_the_request_was_chosen_sends_nothing_to_apple_music(tmp_path):
    backend = _BlockingApple()
    backend.release.set()
    store, worker = _apple_worker(tmp_path, backend)
    acct, _api = signed_in()
    chosen = store.deliverable

    def deliverable_then_switch(provider=None):
        rows = chosen(provider)
        worker._install(ProviderSession.spotify(acct))      # another thread's switch, between choose and claim
        return rows
    store.deliverable = deliverable_then_switch
    worker.run_once()
    assert backend.calls == []
    assert store.delivery_state(store.pending('apple_music')[0].id)['status'] == 'pending'
    store.close()


def test_spotify_s_own_error_text_is_never_kept_or_shown():
    from spindle.providers.spotify.api import _error
    body = b'{"error":{"status":400,"message":"Device Living Room of someone@example.com is odd"}}'
    for status in (400, 409, 418):
        text = str(_error(status, body, {}))
        assert 'Living Room' not in text and 'example.com' not in text and str(status) in text


# Twitch gets the same first-class Disconnect (PLAN.md 5.3, item 2) -------------------------------

class _MemoryKeyring:
    def __init__(self):
        self.items = {}

    def get_password(self, service, user):
        return self.items.get((service, user))

    def set_password(self, service, user, value):
        self.items[(service, user)] = value

    def delete_password(self, service, user):
        import keyring.errors
        if (service, user) not in self.items:
            raise keyring.errors.PasswordDeleteError('none')
        del self.items[(service, user)]


def test_disconnect_twitch_leaves_chat_and_deletes_only_the_twitch_login(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    import keyring
    from test_stage3_ui import NoLookups, close_window, pump
    from spindle import twitch, ui
    memory = _MemoryKeyring()
    for name in ('get_password', 'set_password', 'delete_password'):
        monkeypatch.setattr(keyring, name, getattr(memory, name))
    memory.set_password(twitch.KEYRING_SERVICE, 'twitch-client', '{"access_token": "dummy"}')
    memory.set_password(KEYRING_SERVICE, 'refresh:abc', 'dummy-refresh')      # Spotify's entry is left alone
    w = ui.SpindleWindow(start_services=False)
    w.session._ensure_resolver = lambda: NoLookups()
    try:
        w.settings.twitch_client_id = 'twitch-client'
        w.show_page('settings')
        w.settings_page.refresh()
        assert not w.settings_page.disconnect_button.isHidden()

        class Running:
            running, stopped = True, False

            def stop(self):
                self.stopped = True
        client = w.twitch = Running()
        w.twitch_state = 'connected'
        monkeypatch.setattr(w, 'confirm', lambda *a, **k: True)
        assert w.disconnect_twitch() is True
        assert client.stopped and w.twitch is None and w.twitch_state == 'offline'
        assert memory.get_password(twitch.KEYRING_SERVICE, 'twitch-client') is None
        assert memory.get_password(KEYRING_SERVICE, 'refresh:abc') == 'dummy-refresh'
        assert w.settings_page.disconnect_button.isHidden()
        monkeypatch.setattr(w, 'confirm', lambda *a, **k: False)
        assert w.disconnect_twitch() is False                # Cancel changes nothing
    finally:
        w.monitor.stop()                         # as the real window does when it closes
        close_window(w)
        w.music.close()
        w.store.close()
