"""0.9.1: Spotify covers leave every cache and view on disconnect, switch away and a new sign-in (F-01).

Invented songs and generated covers from tools/spotify_sim.py, or plain bytes in the unit tests;
nothing reaches the network, Spotify or Windows Credential Manager. Races are driven with events,
not sleeps: a fetch is held open while the cache is cleared, then released.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

import spotify_sim  # noqa: E402

from spindle.providers.spotify.covers import SpotifyCovers  # noqa: E402


# SpotifyCovers on its own -------------------------------------------------------------------

class HeldFetch:
    """A fetch that waits until released, so a clear can land while it is out."""

    def __init__(self, data=b'\x89PNG invented cover'):
        self.data = data
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(self, url):
        self.calls += 1
        self.started.set()
        assert self.release.wait(5)
        return self.data


def wait_for(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def test_a_cover_fetched_across_a_clear_is_thrown_away_and_not_announced():
    fetch = HeldFetch()
    landed = []
    covers = SpotifyCovers(fetch, on_ready=landed.append)
    covers.remember('t1', 'https://i.scdn.co/image/invented1')
    before = covers.generation
    assert covers.get('t1') is None
    assert fetch.started.wait(5)
    covers.clear()                                  # disconnect while the image is on its way
    assert covers.generation != before
    fetch.release.set()
    assert wait_for(lambda: 't1' not in covers._pending)
    assert covers.get('t1') is None and not covers._images and landed == []
    assert not covers._failed                       # a discarded fetch is not a failure either


def test_a_queued_fetch_from_before_a_clear_never_runs():
    fetch = HeldFetch()
    covers = SpotifyCovers(fetch)
    covers.remember('t1', 'https://i.scdn.co/image/invented1')
    covers.remember('t2', 'https://i.scdn.co/image/invented2')
    covers.get('t1')
    assert fetch.started.wait(5)
    covers.get('t2')                                # waits behind t1
    covers.clear()
    fetch.release.set()
    assert wait_for(lambda: not covers._pending)
    assert fetch.calls == 1 and not covers._images


def test_stop_during_a_fetch_keeps_nothing():
    fetch = HeldFetch()
    covers = SpotifyCovers(fetch)
    covers.remember('t1', 'https://i.scdn.co/image/invented1')
    covers.get('t1')
    assert fetch.started.wait(5)
    covers.stop()
    fetch.release.set()
    time.sleep(0.05)
    assert not covers._images and covers.get('t1') is None


def test_generations_are_unique_across_caches():
    a, b = SpotifyCovers(lambda u: b''), SpotifyCovers(lambda u: b'')
    assert a.generation != b.generation             # a new account's covers never match an old stamp
    old = a.generation
    a.clear()
    assert a.generation not in (old, b.generation)


def test_a_cover_after_a_clear_is_fetched_again_for_the_new_generation():
    fetch = HeldFetch()
    fetch.release.set()
    landed = []
    covers = SpotifyCovers(fetch, on_ready=landed.append)
    covers.remember('t1', 'https://i.scdn.co/image/invented1')
    covers.get('t1')
    assert wait_for(lambda: covers.get('t1') is not None)
    covers.clear()
    assert covers.get('t1') is None                  # the URL went with the clear: nothing is fetched
    covers.remember('t1', 'https://i.scdn.co/image/invented1')
    covers.get('t1')
    assert wait_for(lambda: covers.get('t1') is not None) and fetch.calls == 2


# A new sign-in -------------------------------------------------------------------------------

def test_a_new_sign_in_empties_the_cover_cache():
    acct, api = spotify_sim.account()
    acct._sign_in(threading.Event())
    acct.covers.remember('t1', 'https://i.scdn.co/image/invented1')
    acct.covers._images['t1'] = b'invented'
    before = acct.covers.generation
    acct._sign_in(threading.Event())                # signed in again (perhaps as someone else)
    assert acct.covers.generation != before and not acct.covers._images and not acct.covers._urls
    acct.close()


# The window -----------------------------------------------------------------------------------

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
    yield w, made, (lambda seconds=0.05: pump(qapp, seconds))
    w.monitor.stop()
    close_window(w)
    w.music.close()
    w.store.close()


class _SilentApple:
    async def run(self):
        pass

    def stop(self):
        pass


def _spotify_showing_covers(w, made, pump):
    """Spotify active and playing, with its cover in the hero, a request row cover in memory and
    every cover view painted."""
    from spindle.media_monitor import PlaybackMonitor
    from spindle.providers.spotify.account import SpotifyAccount  # noqa: F401  (import check only)
    music = w.music
    music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(threading.Event())
    assert music.switch_to('spotify')[0]
    pump()
    w.engine.handle('ada', 'ada', '!sr slow orbit')
    w.auto_queue.run_once()
    session = w._active_session()
    monitor = PlaybackMonitor(w.on_media, lambda s: None, w.on_media_details, apple=_SilentApple())
    monitor.session = session
    covers = made['account'].covers
    monitor.poll_once(session)
    assert wait_for(lambda: covers.get(spotify_sim.track_id(1)) is not None)
    monitor.poll_once(session)                      # now with the cover
    pump(0.2)
    w.refresh_queue()
    row_key = 'spotify:' + spotify_sim.track_id(4)    # Slow Orbit's row
    w.thumbs.image(row_key)
    assert wait_for(lambda: covers.get(spotify_sim.track_id(4)) is not None)
    assert w.thumbs.image(row_key) is not None
    w.open_mini()
    pump(0.3)
    for view in _cover_views(w):
        view.grab()                                 # paint: fills each view's pixmap cache
    return monitor, row_key


def _cover_views(w):
    from spindle.gui.covers import CoverView
    found = list(w.findChildren(CoverView))
    for child in (w.mini_window, w.micro_window, w.listen_window):
        if child is not None:
            found += child.findChildren(CoverView)
    return found


def _spotify_keys(w):
    return [k for k in w.thumbs._memory if str(k).startswith('spotify:')]


def _assert_no_spotify_artwork(w):
    assert _spotify_keys(w) == []
    assert w.session.still() is None
    for view in _cover_views(w):
        assert view._cache == {} and view._previous is None and view._primed is None
    assert not (w.details and w.details.get('thumbnail'))


def test_disconnect_and_delete_removes_spotify_covers_from_every_view_and_cache(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    assert _spotify_keys(w) and w.session.still() is not None
    assert any(view._cache for view in _cover_views(w))
    assert w.details and w.details.get('thumbnail')

    result = w.music.disconnect_and_delete()
    pump(0.2)
    assert 'Signed out of Spotify' in result
    _assert_no_spotify_artwork(w)
    w.open_mini()                                   # reopening a compact window brings nothing back
    pump(0.2)
    _assert_no_spotify_artwork(w)


def test_switching_to_apple_music_removes_spotify_covers(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    w.thumbs._memory['apple_music:9100000001'] = w.thumbs._memory[_spotify_keys(w)[0]].copy()   # an Apple cover
    ok, _ = w.music.switch_to('apple_music')
    assert ok
    pump(0.2)
    _assert_no_spotify_artwork(w)
    assert 'apple_music:9100000001' in w.thumbs._memory           # Apple's covers stay
    assert not made['account'].covers._images                       # and nothing stays in the Spotify cache
    w.refresh_queue()
    for view in _cover_views(w):
        view.grab()
    pump(0.2)
    assert _spotify_keys(w) == []                                   # painting does not fetch them again


def test_a_late_playback_answer_from_before_the_purge_cannot_restore_a_cover(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    stale = dict(w.details)                          # read and queued before the disconnect
    session = w._active_session()
    w.music.disconnect_and_delete()
    pump(0.2)
    w.bus.details.emit(stale, session)               # delivered after it
    w.bus.details.emit(stale, None)
    pump(0.2)
    _assert_no_spotify_artwork(w)


def test_a_new_sign_in_drops_covers_and_ignores_answers_stamped_before_it(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    stale = dict(w.details)
    session = w._active_session()
    # The window's own playback reader would read again under the new sign-in and may bring that
    # sign-in's cover back at any moment (see the next test); stopped here, so only the earlier
    # sign-in's covers and answers are in play.
    w.monitor.stop()
    made['account']._sign_in(threading.Event())     # signed in again while Spotify stays active
    pump(0.3)
    assert _spotify_keys(w) == [] and w.session.still() is None
    w.bus.details.emit(stale, session)               # an answer read under the earlier sign-in
    pump(0.2)
    assert w.session.still() is None


def test_after_a_new_sign_in_only_a_cover_read_under_it_comes_back(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    before = w.session.still()
    made['account']._sign_in(threading.Event())
    generation = made['account'].covers.generation
    w.monitor._wake.set()                            # the window's reader reads now, under the new sign-in

    def returned():
        pump(0.05)
        return w.session.still() is not None
    assert wait_for(returned, timeout=10.0)
    assert w.session.still() is not before           # a new image, not the earlier sign-in's
    assert w.details.get('cover_generation') == generation


@pytest.mark.parametrize('order', ['earlier cover lands first', 'earlier cover lands last'])
def test_with_the_reader_running_only_the_new_sign_ins_cover_is_drawn(spotify_window, order):
    """The same event with the window's own reader left running, as in the app: both sign-ins play the
    same song at the same cover address, red under the first and blue under the second, each held
    back until it is released. The wider set of cases is in test_v100_identity.py."""
    from test_v100_identity import BLUE, RED, HeldCovers, assert_no, assert_shows, count, drain, flush
    w, made, _pump = spotify_window
    song = spotify_sim.track_id(1)
    w.music.set_client_id('0123456789abcdef0123456789abcdef')
    account = made['account']
    account._sign_in(threading.Event())
    gate = HeldCovers(account)                       # the red cover, held
    try:
        assert w.music.switch_to('spotify')[0]
        w.open_mini()
        assert gate.started['A'].wait(10)
        worker = account.covers._thread
        account._sign_in(threading.Event())
        generation = account.covers.generation
        assert gate.started['B'].wait(10)            # the reader asked again, under the new sign-in
        if order == 'earlier cover lands first':
            gate.release['A'].set()
            worker.join(10)
            assert not worker.is_alive()
            flush(w)
            assert not account.covers._images and w.session.still() is None
            assert_no(w, RED)
        gate.release['B'].set()
        assert drain(lambda: w.session.still() is not None)
        if order == 'earlier cover lands last':
            gate.release['A'].set()
            worker.join(10)
            assert not worker.is_alive()
        flush(w)
        assert_no(w, RED)
        assert_shows(w, BLUE)
        assert count(w.session.still(), BLUE) == 64 and w.session.still_generation() == generation
        assert list(account.covers._images) == [song] and account.covers.get(song) == gate.data['B']
        assert w.details['cover_generation'] == generation == account.covers.generation
    finally:
        gate.let_go()


def test_changing_the_client_id_drops_covers(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    assert w.music.switch_to('apple_music')[0]
    pump()
    old = made['account']
    w.music.set_client_id('fedcba9876543210fedcba9876543210')
    pump(0.2)
    assert not old.covers._images
    _assert_no_spotify_artwork(w)


def test_apple_music_covers_are_untouched_when_spotify_was_never_used(spotify_window):
    w, made, pump = spotify_window
    from PySide6.QtGui import QImage
    img = QImage(8, 8, QImage.Format.Format_RGB32)
    w.thumbs._memory['apple_music:9100000002'] = img
    w.thumbs._memory['123456'] = img
    w._forget_spotify_artwork()
    assert 'apple_music:9100000002' in w.thumbs._memory and '123456' in w.thumbs._memory


def test_switching_away_while_a_cover_is_on_its_way_keeps_nothing(spotify_window):
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    covers = made['account'].covers
    held = HeldFetch()
    covers.fetch = held
    covers.remember(spotify_sim.track_id(2), 'https://i.scdn.co/image/invented-held')
    w.thumbs.image('spotify:' + spotify_sim.track_id(2))             # a row asks for its cover
    assert held.started.wait(5)
    assert w.music.switch_to('apple_music')[0]                        # switched while it is on its way
    pump(0.2)
    held.release.set()
    assert wait_for(lambda: not covers._pending)
    pump(0.3)                                                         # a late 'landed' repaint, if any
    assert not covers._images
    _assert_no_spotify_artwork(w)


def test_switching_back_to_spotify_does_not_bring_old_covers_back(spotify_window):
    """After a switch away and back, a cover appears again only by being fetched again for the new
    session (the window reads playback anew), never from anything kept from before."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    old_size = w.session.still().size()
    assert w.music.switch_to('apple_music')[0]
    pump(0.2)
    _assert_no_spotify_artwork(w)
    fresh = QImage(5, 3, QImage.Format.Format_RGB32)          # a cover unlike any shown before
    fresh.fill(0x336699)
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    fresh.save(buffer, 'PNG')
    covers = made['account'].covers
    fetched = []
    covers.fetch = lambda url: fetched.append(url) or bytes(raw)
    assert w.music.switch_to('spotify')[0]
    pump(0.3)
    w.refresh_queue()
    for view in _cover_views(w):
        view.grab()
    pump(0.3)
    still = w.session.still()
    assert still is None or (fetched and still.size() == fresh.size() != old_size)
    for key in _spotify_keys(w):
        assert fetched and w.thumbs._memory[key].size() == fresh.size()


def test_a_failed_credential_delete_is_reported_and_covers_still_go(spotify_window):
    from spindle.providers.spotify.tokens import Cleared
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)
    store = made['account'].auth.store
    store.clear = lambda: Cleared.FAILED                              # Credential Manager refuses
    result = w.music.disconnect_and_delete()
    pump(0.2)
    assert 'could not be removed from Windows Credential Manager' in result
    assert not made['account'].covers._images
    _assert_no_spotify_artwork(w)


def test_a_failed_request_delete_changes_nothing_and_says_so(spotify_window):
    import sqlite3
    w, made, pump = spotify_window
    _spotify_showing_covers(w, made, pump)

    def broken(_provider, before=None):
        raise sqlite3.OperationalError('database is locked')
    w.store.delete_provider = broken
    result = w.music.disconnect_and_delete()
    pump(0.2)
    assert 'Nothing was changed' in result
    assert made['account'].connection() == 'connected'               # still signed in, still Spotify:
    assert _spotify_keys(w)                                           # its covers honestly stay


def test_an_apple_music_still_is_not_forgotten_with_spotify(qapp):
    from types import SimpleNamespace
    from PySide6.QtGui import QImage
    from spindle.gui.artwork import ArtworkSession
    from spindle.gui.prefs import UiPrefs
    session = ArtworkSession(UiPrefs(), network=False)
    track = SimpleNamespace(title='Slow Orbit', artist='Invented Band', album='Paper Moons', playing=True,
                            provider='apple_music')
    session.set_track(track)
    session._set_still(('Slow Orbit', 'Invented Band', 'Paper Moons'), QImage(8, 8, QImage.Format.Format_RGB32))
    assert session.forget_still('spotify') is False and session.still() is not None
    track.provider = 'spotify'
    session._set_still(('Slow Orbit', 'Invented Band', 'Paper Moons'), QImage(8, 8, QImage.Format.Format_RGB32))
    assert session.forget_still('spotify') is True and session.still() is None
    assert session.palette() is not None
