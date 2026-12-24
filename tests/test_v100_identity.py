"""1.0.0 Stage 3, A1 and A2: one identity rule for credit, covers and local export, and a Spotify
sign-in replaced while work of the earlier one is still on its way.

Invented songs and viewers, and 8x8 covers in one flat colour (red for what must go, blue for what must
stay). Nothing reaches the network, Spotify or Windows Credential Manager. A cover is held at the
image host with threading.Event and released on purpose; the window's own playback reader keeps
running throughout. Nothing here sleeps to let a race happen: every wait is for a condition, with a
time limit.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from test_v091_privacy import _cover_views, spotify_window  # noqa: F401  (spotify_window is a fixture)

import spotify_sim

from spindle.gui import data as views
from spindle.local_export import ExportConfig, build_state, render_files, restrict
from spindle.models import Request, Track

TITLE, ARTIST, ALBUM = 'Paper Comets', 'The Lanterns', 'Night Ferry'
COMETS = spotify_sim.track_id(1)            # "Paper Comets" in the simulator
APPLE_ID = '9100000001'
RED, BLUE = (255, 0, 0), (0, 0, 255)
APPLE_SONG = Track(TITLE, ARTIST, ALBUM, 201000, playing=True)          # Windows' report: no ID, no link


# ------------------------------------------------------------------ helpers

def flat_png(colour) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor(*colour))
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(raw)


def flat_image(colour):
    from PySide6.QtGui import QImage
    return QImage.fromData(flat_png(colour))


def count(image, colour, tolerance=24) -> int:
    """How many pixels of ``image`` are ``colour`` (within antialiasing of the flat middle)."""
    from PySide6.QtGui import QImage
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, line, raw = image.width(), image.bytesPerLine(), bytes(image.constBits())
    found = 0
    for y in range(image.height()):
        row = raw[y * line:y * line + width * 3]
        found += sum(1 for r, g, b in zip(row[0::3], row[1::3], row[2::3])
                     if abs(r - colour[0]) <= tolerance and abs(g - colour[1]) <= tolerance
                     and abs(b - colour[2]) <= tolerance)
    return found


def drain(until, timeout=10.0) -> bool:
    """Run the event loop until ``until()`` is true, for at most ``timeout`` seconds."""
    from PySide6.QtCore import QEventLoop, QTimer
    end = time.monotonic() + timeout
    while not until():
        # Again when it was true for a moment only: the pass that saw it can still start another redraw.
        left = end - time.monotonic()
        if left <= 0:
            return False
        loop = QEventLoop()
        look = QTimer(interval=2)
        look.timeout.connect(lambda: until() and loop.quit())
        look.start()
        # A timer of its own, stopped with the wait. One left running comes due during a later test, and
        # hundreds of them keep that test's own timers waiting for seconds.
        give_up = QTimer(singleShot=True, interval=int(left * 1000) + 1)
        give_up.timeout.connect(loop.quit)
        give_up.start()
        loop.exec()
        look.stop()
        give_up.stop()
    return True


def test_a_finished_wait_leaves_no_timer_running(qapp):
    from PySide6.QtCore import QEvent, QObject, QTimer
    late = []

    class Watch(QObject):
        def eventFilter(self, item, event):
            if event.type() == QEvent.Type.Timer and isinstance(item, QTimer) and 100 < item.interval() <= 301:
                late.append(item.interval())
            return False
    for _ in range(20):
        looks = []
        assert drain(lambda: looks.append(1) or len(looks) > 1, timeout=0.3)
    watch = Watch()
    qapp.installEventFilter(watch)
    try:
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.005)
    finally:
        qapp.removeEventFilter(watch)
    assert late == []


def flush(w):
    """Everything already queued for the interface is handled, and every redraw, crossfade and flight
    it started has ended."""
    from PySide6.QtCore import QObject, Qt, Signal
    from spindle.gui.now import Flight

    class Marker(QObject):
        reached = Signal()
    for _ in range(3):              # a handler may queue one more pass (a redraw) of its own
        seen = []
        marker = Marker()
        marker.reached.connect(lambda: seen.append(1), Qt.ConnectionType.QueuedConnection)
        marker.reached.emit()
        assert drain(lambda: seen)
    assert drain(lambda: not (w.thumbs._emit_timer.isActive() or w._queue_redraw.isActive()
                              or w._compact_redraw.isActive() or w._page_redraw.isActive()
                              or any(view._fader.running for view in _cover_views(w))
                              or any(f.isVisible() for f in w.findChildren(Flight))))


class HeldCovers:
    """Spotify's image host, in front of the account's cover cache: red for the first sign-in, blue for
    any later one, at the same addresses. Each colour is held back until its ``release`` is set."""

    def __init__(self, account):
        self.account = account
        self.first = account.sign_in_id
        self.started = {'A': threading.Event(), 'B': threading.Event()}
        self.release = {'A': threading.Event(), 'B': threading.Event()}
        self.data = {'A': flat_png(RED), 'B': flat_png(BLUE)}
        account.covers.fetch = self

    def __call__(self, url):
        who = 'A' if self.account.sign_in_id == self.first else 'B'
        self.started[who].set()
        assert self.release[who].wait(20)
        return self.data[who]

    def let_go(self):
        for event in self.release.values():
            event.set()


def players(w):
    """Listen, Mini and Micro, all open beside the dashboard."""
    w.open_listen()
    for which in ('mini', 'micro'):
        w._compact(which).open()
    return w.listen_window, w.mini_window, w.micro_window


def pictures(w) -> dict:
    """What every surface that can show a cover draws now, and the pictures kept in labels."""
    from PySide6.QtWidgets import QLabel
    shown = {'now': w.now_page.hero.cover.grab().toImage(), 'studio': w.studio_page.mini_cover.grab().toImage()}
    for name in ('listen', 'mini', 'micro'):
        window = getattr(w, f'{name}_window')
        if window is not None:
            shown[name] = window.cover.grab().toImage()
            shown[name + ' window'] = window.grab().toImage()
    for owner in (w, w.listen_window, w.mini_window, w.micro_window):
        for n, label in enumerate(owner.findChildren(QLabel) if owner is not None else ()):
            if not label.pixmap().isNull():
                shown[f'label {n} {label.objectName()} in {type(owner).__name__}'] = label.pixmap().toImage()
    return shown


def assert_no(w, colour):
    """Not one pixel of ``colour`` on any surface or in anything kept to draw one from."""
    for name, image in pictures(w).items():
        assert count(image, colour) == 0, name
    still = w.session.still()
    assert still is None or count(still, colour) == 0
    for key, image in w.thumbs._memory.items():
        assert count(image, colour) == 0, key
    for view in _cover_views(w):
        kept = [pm.toImage() for pm in view._cache.values()]
        kept += [pm.toImage() for pm in (view._previous, view._shown) if pm is not None]
        kept += [view._primed[1]] if view._primed else []
        assert not any(count(image, colour) for image in kept)


def assert_shows(w, colour):
    drawn = pictures(w)
    for name in ('now', 'studio', 'listen', 'mini', 'micro'):
        if name in drawn:
            assert count(drawn[name], colour) > 20, name


def credits(w) -> dict:
    """The words that say who asked for the playing song, on each surface."""
    hero = w.now_page.hero.attribution
    said = {'window': w.current_attribution().who, 'now': hero.who if not hero.isHidden() else '',
            # Shortened to the line while the page has no width; the whole of it is the accessible name.
            'studio': w.studio_page.song_sub.accessibleName()}
    if w.listen_window is not None:
        # A long name is shortened to the line; its tooltip then has all of it.
        said['listen'] = w.listen_window.attribution.text() + w.listen_window.attribution.toolTip()
    for name in ('mini', 'micro'):
        if getattr(w, f'{name}_window') is not None:
            said[name] = getattr(w, f'{name}_window').sub.text()
    return said


def assert_credit(w, viewer, everywhere=True):
    for name, words in credits(w).items():
        assert (viewer in words) == everywhere, (name, words)


def exported(w, requesters: bool) -> dict:
    """What local export would write now, as ExportFeed builds it: the state and every file."""
    config = ExportConfig(enabled=True, folder='x', rights_confirmed=True, album=True, progress=True,
                          requesters=requesters)
    state = restrict(build_state(provider=w.export_feed.provider(), track=w.track, details=w.details,
                                 requests=w.request_views(), attribution=w.attribution_now, config=config), config)
    files = render_files(state, config, {'schema': 1})
    return {'state': state, 'text': ' '.join(b.decode('utf-8') for b in files.values() if b)}


def spotify_request(w, account, viewer, n=1, played=False) -> int:
    """A Spotify request taken under the sign-in in use now, accepted by Spotify (or retired into
    history after it was seen playing)."""
    title, artists, album, ms, _explicit = spotify_sim._SONGS[n - 1]
    track = Track(title, ', '.join(artists), album, ms, spotify_sim.track_id(n), provider='spotify')
    rid, _ = w.store.add(track, viewer, viewer, cooldown_seconds=0, sign_in_id=account.sign_in_id)
    token = w.store.claim(rid, account.sign_in_id)
    assert w.store.mark_add_in_flight(rid, token, '') and w.store.record_acceptance(rid, token, {})
    if played:
        assert w.store.retire_observed(rid, 'seen')
    w.refresh_queue()
    return rid


def apple_request(w, viewer, played=False) -> int:
    rid, _ = w.store.add(Track(TITLE, ARTIST, ALBUM, 201000, APPLE_ID, 'https://music.apple.com/us/song/x/' + APPLE_ID),
                         viewer, viewer, cooldown_seconds=0)
    w.store.mark_queued(rid)
    if played:
        w.store.change(rid, 'played')
    w.refresh_queue()
    return rid


def apple_plays(w, cover=None, song=APPLE_SONG):
    """Apple Music's own monitor reports a song, through the window's playback monitor."""
    w.monitor._apple_track(song)
    w.monitor._apple_details({'key': (song.title, song.artist, song.album), 'album_artist': '', 'position_ms': 1000,
                              'duration_ms': song.duration_ms, 'updated': None, 'playing': True, 'thumbnail': cover})
    flush(w)


def spotify_ready(w, made) -> HeldCovers:
    """Spotify set up and signed in (sign-in A), with its covers held; Apple Music still active."""
    w.music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(threading.Event())
    return HeldCovers(made['account'])


def playing_on_spotify(w) -> bool:
    return w.track is not None and w.track.provider == 'spotify'


@pytest.fixture
def window(spotify_window):  # noqa: F811
    w, made, _pump = spotify_window
    held = []

    def spotify():
        held.append(spotify_ready(w, made))
        return made['account'], made['api'], held[-1]
    w.start_spotify = spotify
    yield w
    for gate in held:
        gate.let_go()


@pytest.fixture
def on_spotify(window):
    """Spotify active under sign-in A, playing Paper Comets, its cover still held at the image host."""
    account, api, gate = window.start_spotify()
    assert window.music.switch_to('spotify')[0]
    assert gate.started['A'].wait(10) and drain(lambda: playing_on_spotify(window))
    players(window)
    flush(window)
    return window, account, api, gate


def new_sign_in(account):
    """Sign-in B, the way Settings starts it: on its own thread, while Spotify stays active."""
    before = account.covers.generation
    assert account.sign_in()
    assert drain(lambda: not account.signing_in and account.covers.generation != before)


# ------------------------------------------------------------------ the rule on its own

def request(provider='apple_music', track_id=APPLE_ID, sign_in='', status='played', **more):
    fields = dict(id=1, title=TITLE, artist=ARTIST, album=ALBUM, duration_ms=0, track_id=track_id, url='',
                  viewer_id='v', viewer_name='comet_fan', status=status, created_at='2026-12-20T20:00:00+00:00',
                  provider=provider, delivery_backend=sign_in)
    fields.update(more)
    return Request(**fields)


def playing(provider='apple_music', track_id='', sign_in='', title=TITLE):
    return SimpleNamespace(title=title, artist=ARTIST, album=ALBUM, track_id=track_id, url='', provider=provider,
                           sign_in=sign_in, playing=True)


@pytest.mark.parametrize('live', [True, False], ids=['in the queue', 'in history'])
@pytest.mark.parametrize('row, track, credited', [
    (request(), playing(), True),                                              # Apple Music names no ID: words decide
    (request(), playing('spotify', COMETS, 'one'), False),
    (request('spotify', COMETS, 'one'), playing(), False),
    (request('spotify', COMETS, 'one'), playing('spotify', COMETS, 'one'), True),
    (request('spotify', COMETS, 'one'), playing('spotify', COMETS, 'two'), False),   # the same ID, another sign-in
    (request('spotify', COMETS, ''), playing('spotify', COMETS, 'two'), False),      # stamped by nobody
    (request('spotify', COMETS, 'one'), playing('spotify', COMETS, ''), False),
    (request('spotify', COMETS, ''), playing('spotify', COMETS, ''), False),         # two unknowns are not a match
    (request('spotify', COMETS, 'one'), playing('spotify', spotify_sim.track_id(9), 'one'), False),  # IDs conflict
    (request('spotify', COMETS, 'one'), playing('spotify', '', 'one'), True),        # nothing to compare: the words
    (request('spotify', COMETS, 'one'), playing('spotify', '', 'one', 'Copper Rain'), False),
    (request(), playing(track_id='9100000002'), False),
    (request(), playing(track_id=APPLE_ID), True),
    (request(provider=''), playing(), False),                                  # not known: never taken for Apple's
    (request(provider='someday'), playing(), False),
    (request(), playing(provider=''), False),
    (request(status='removed'), playing(), False),
    (request(status='pending'), playing(), False),
], ids=range(18))
def test_a_song_is_credited_only_within_its_provider_sign_in_and_id(row, track, credited, live):
    found = views.attribution(track, [row] if live else [], [] if live else [row])
    assert (found.kind, found.who) == (('viewer', '@comet_fan') if credited else ('none', ''))


def test_a_stale_row_does_not_hide_the_right_one():
    rows = [request('spotify', COMETS, 'one', viewer_name='earlier'), request(viewer_name='apple_side'),
            request('spotify', COMETS, 'two', viewer_name='mine')]
    assert views.attribution(playing('spotify', COMETS, 'two'), [], rows).who == '@mine'


def test_a_request_from_before_providers_existed_is_apple_musics(tmp_path):
    """A history row read from a database without the provider column is a real legacy Apple Music row."""
    path = tmp_path / 'old.db'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE song_requests (id INTEGER PRIMARY KEY, title, artist, album, duration_ms, track_id, '
                 'url, viewer_id, viewer_name, status, created_at)')
    conn.execute('INSERT INTO song_requests VALUES (1,?,?,?,0,?,?,?,?,?,?)',
                 (TITLE, ARTIST, ALBUM, APPLE_ID, '', 'v', 'old_friend', 'played', '2026-11-20T20:00:00+00:00'))
    conn.commit()
    conn.close()
    history = views.History(path)
    rows = history.recent()
    history.close()
    assert views.attribution(playing(), [], rows).who == '@old_friend'
    assert views.attribution(playing('spotify', COMETS, 'one'), [], rows).kind == 'none'


def test_the_export_checks_the_credits_own_provider():
    """A credit that belongs to another provider's request is left out, whatever the caller passes."""
    config = ExportConfig(enabled=True, folder='x', rights_confirmed=True, requesters=True)

    def entry(**credit):
        return build_state(provider='apple_music', track=APPLE_SONG, details=None, requests=[], config=config,
                           attribution=SimpleNamespace(kind='viewer', who='@comet_fan', **credit))['now_playing']
    assert entry(provider='apple_music')['requester'] == 'comet_fan'
    for other in ('spotify', '', None):
        assert entry(provider=other)['requester'] is None and entry(provider=other)['is_request'] is False


def test_an_unknown_provider_is_never_exported_as_apple_music():
    config = ExportConfig(enabled=True, folder='x', rights_confirmed=True, requesters=True)
    odd = SimpleNamespace(title='Odd Song', artist='Nobody', album='', duration_ms=0, playing=True, provider='')
    row = SimpleNamespace(key='line', title='Odd Row', artist='Nobody', who='@odd', viewer='odd', provider=None)
    state = build_state(provider='apple_music', track=odd, details=None, requests=[row], config=config,
                        attribution=SimpleNamespace(kind='none', who=''))
    assert state['now_playing'] is None and state['queue'] == []


# ------------------------------------------------------------------ one provider's song after the other's

def test_the_same_session_is_still_credited_everywhere(window):
    """The control: Apple Music's own request, on every surface and in the export."""
    w = window
    apple_request(w, 'anya')
    players(w)
    apple_plays(w, flat_png(BLUE))
    assert_credit(w, '@anya')
    assert_shows(w, BLUE)
    assert exported(w, True)['state']['now_playing']['requester'] == 'anya'
    without = exported(w, False)
    assert without['state']['now_playing']['is_request'] and 'anya' not in without['text']


@pytest.mark.parametrize('played', [False, True], ids=['queued', 'played'])
@pytest.mark.parametrize('artwork', [True, False], ids=['with a cover', 'no artwork'])
def test_apple_music_to_spotify_brings_nothing_along(window, monkeypatch, played, artwork):
    w = window
    account, api, gate = w.start_spotify()
    gate.data['A'] = flat_png(BLUE)                     # Spotify's own cover of the song; Apple's is red
    if not artwork:
        api.tracks[COMETS]['album']['images'] = []
    apple_request(w, 'anya', played)
    players(w)
    apple_plays(w, flat_png(RED))
    assert_credit(w, '@anya')
    assert_shows(w, RED)
    w.thumbs._memory[APPLE_ID] = flat_image(RED)        # the request's row cover, which may stay in memory
    flights = []
    monkeypatch.setattr(w.now_page, 'fly_from_thread', lambda view, image: flights.append(view))

    assert w.music.switch_to('spotify')[0]
    flush(w)
    del w.thumbs._memory[APPLE_ID]                      # its own row may show it; nothing else may
    assert_no(w, RED)
    w.thumbs._memory[APPLE_ID] = flat_image(RED)
    assert drain(lambda: playing_on_spotify(w))         # the same title and artist
    flush(w)
    assert flights == [] and w.now_page.hero.cover._primed is None
    assert_credit(w, '@anya', everywhere=False)
    if artwork:
        gate.release['A'].set()
        assert drain(lambda: w.session.still() is not None)
        flush(w)
        assert_shows(w, BLUE)
    else:
        reads = api.count('GET', '/v1/me/player')
        for n in range(1, 5):                           # long enough to give up waiting for a cover
            w.monitor._wake.set()
            assert drain(lambda: api.count('GET', '/v1/me/player') >= reads + n)
        flush(w)
        assert w.session.still() is None
    del w.thumbs._memory[APPLE_ID]
    assert_no(w, RED)
    for requesters in (True, False):
        assert exported(w, requesters)['state']['now_playing'] is None
        assert 'anya' not in exported(w, requesters)['text']
    # History still names the service each request was for.
    assert [v.provider for v in (w.past_views() if played else w.request_views())] == ['apple_music']


@pytest.mark.parametrize('played', [False, True], ids=['queued', 'played'])
@pytest.mark.parametrize('artwork', [True, False], ids=['with a cover', 'no artwork'])
def test_spotify_to_apple_music_brings_nothing_along(on_spotify, played, artwork):
    w, account, api, gate = on_spotify
    spotify_request(w, account, 'ivor', played=played)
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None)
    flush(w)
    assert_credit(w, '@ivor')
    assert_shows(w, RED)
    assert w.music.switch_to('apple_music')[0]
    flush(w)
    assert_no(w, RED)
    apple_plays(w, flat_png(BLUE) if artwork else None)
    assert w.track is not None and w.track.provider == 'apple_music'
    assert_credit(w, '@ivor', everywhere=False)
    assert_no(w, RED)
    if artwork:
        assert_shows(w, BLUE)
    for requesters in (True, False):
        out = exported(w, requesters)
        assert out['state']['now_playing']['title'] == TITLE
        assert out['state']['now_playing']['is_request'] is False and out['state']['now_playing']['requester'] is None
        assert 'ivor' not in out['text']
    # An Apple Music request for the same song is credited, beside the Spotify one.
    apple_request(w, 'anya')
    apple_plays(w)
    assert_credit(w, '@anya')
    assert exported(w, True)['state']['now_playing']['requester'] == 'anya'
    if played:
        assert {(v.provider, v.who) for v in w.past_views()} == {('spotify', '@ivor')}


def test_the_apple_music_cover_comes_back_after_a_visit_to_spotify(window):
    """Windows gives the cover once per song. Coming back to Apple Music mid-song shows it again,
    and never Spotify's."""
    w = window
    account, api, gate = w.start_spotify()
    players(w)
    apple_plays(w, flat_png(BLUE))
    apple_plays(w)                                      # the reads after the first carry no cover
    assert w.music.switch_to('spotify')[0]
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None and count(w.session.still(), RED))
    assert w.music.switch_to('apple_music')[0]
    flush(w)
    assert_no(w, RED)
    assert_shows(w, BLUE)
    # A song that came meanwhile gets no earlier song's cover.
    apple_plays(w, song=Track('Copper Rain', ARTIST, 'Other Album', 195000, playing=True))
    assert w.music.switch_to('spotify')[0] and w.music.switch_to('apple_music')[0]
    flush(w)
    assert w.track.title == 'Copper Rain' and w.session.still() is None


def test_a_request_held_for_the_other_provider_starts_no_transition(on_spotify, monkeypatch):
    """The held Apple Music row has the same title and a cover in memory: it is not what plays."""
    w, account, api, gate = on_spotify
    held = apple_request(w, 'anya')
    mine = spotify_request(w, account, 'ivor')
    w.thumbs._memory[APPLE_ID] = flat_image(RED)
    w.thumbs._memory['spotify:' + COMETS] = flat_image(BLUE)
    flights = []
    monkeypatch.setattr(w.now_page, 'fly_from_thread', lambda view, image: flights.append((view.id, image)))
    api.play(spotify_sim.track_id(2))
    w.monitor._wake.set()
    assert drain(lambda: w.track is not None and w.track.track_id == spotify_sim.track_id(2))
    api.play(COMETS)
    w.monitor._wake.set()
    assert drain(lambda: w.track is not None and w.track.track_id == COMETS)
    assert held < mine and [rid for rid, _ in flights] == [mine]        # the request that is credited
    assert count(flights[0][1], BLUE) == 64
    assert w.current_attribution().who == '@ivor'


# ------------------------------------------------------------------ a new sign-in, with A still held

def assert_only_b(w, account, generation):
    assert_no(w, RED)
    assert_shows(w, BLUE)
    still = w.session.still()
    assert count(still, BLUE) == 64 and w.session.still_generation() == generation == account.covers.generation
    assert w.details['cover_generation'] == generation
    assert account.covers.get(COMETS) == flat_png(BLUE)


@pytest.mark.parametrize('order', ['A before B', 'A after B'])
def test_a_new_sign_in_shows_only_its_own_cover_whenever_the_earlier_one_lands(on_spotify, order):
    w, account, api, gate = on_spotify
    row = spotify_request(w, account, 'fay')
    assert w.thumbs.image('spotify:' + COMETS) is None      # the row wants the same cover: still held
    flush(w)
    assert_credit(w, '@fay')
    worker = account.covers._thread
    old = account.covers.generation

    new_sign_in(account)
    generation = account.covers.generation
    assert generation != old and not account.covers._images
    # Sign-in B reads the same song, and asks for its cover at the same address.
    assert gate.started['B'].wait(10)
    assert drain(lambda: playing_on_spotify(w))
    flush(w)
    assert_no(w, RED)
    assert_credit(w, '@fay', everywhere=False)
    if order == 'A before B':
        gate.release['A'].set()
        worker.join(10)
        assert not worker.is_alive()
        flush(w)
        assert not account.covers._images and w.session.still() is None
        assert_no(w, RED)
    gate.release['B'].set()
    assert drain(lambda: w.session.still() is not None)
    w.refresh_queue()
    assert drain(lambda: w.thumbs.image('spotify:' + COMETS) is not None)
    flush(w)
    assert_only_b(w, account, generation)
    if order == 'A after B':
        gate.release['A'].set()
        worker.join(10)
        assert not worker.is_alive()
        reads = api.count('GET', '/v1/me/player')
        w.monitor._wake.set()
        assert drain(lambda: api.count('GET', '/v1/me/player') > reads)
        flush(w)
        assert_only_b(w, account, generation)
    assert_credit(w, '@fay', everywhere=False)
    assert row in [v.id for v in w.request_views()]             # the request itself is untouched
    # Once the earlier row has left the queue, the same song asked for under B is credited.
    assert w.store.retire_observed(row, 'seen')
    spotify_request(w, account, 'bea')
    w.monitor._wake.set()
    flush(w)
    assert w.current_attribution().who == '@bea'


def test_a_new_sign_in_blanks_what_the_earlier_one_showed(on_spotify):
    """A's cover, song, timing and credit are on screen; B's answers have not come yet."""
    w, account, api, gate = on_spotify
    spotify_request(w, account, 'fay', played=True)
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None)
    flush(w)
    assert_shows(w, RED)
    assert_credit(w, '@fay')
    late = dict(w.details)
    song, session = w.track, w._active_session()

    reading, answer = threading.Event(), threading.Event()
    read = account.provider.playback

    def held_read():
        reading.set()
        assert answer.wait(20)
        return read()
    account.provider.playback = held_read
    w.monitor._wake.set()
    assert reading.wait(10)                             # A's next read is out when B signs in
    new_sign_in(account)
    flush(w)
    assert w.track is None and w.details is None and w.engine.get_current() is None
    assert_no(w, RED)
    assert_credit(w, '@fay', everywhere=False)
    # Answers of sign-in A, queued before and delivered now: nothing of them is shown.
    w.bus.track.emit(song, session)
    w.on_media(song, session)
    for stamped_for in (session, None):
        w.bus.details.emit(late, stamped_for)
    flush(w)
    assert w.track is None and w.details is None and w.engine.get_current() is None
    assert_no(w, RED)
    answer.set()                                        # A's read ends: dropped, and B's follows
    assert gate.started['B'].wait(10)
    gate.release['B'].set()
    assert drain(lambda: w.session.still() is not None)
    flush(w)
    assert_only_b(w, account, account.covers.generation)
    assert_credit(w, '@fay', everywhere=False)


def test_an_answer_of_the_new_sign_in_that_overtakes_the_news_of_it_stays(on_spotify):
    """The reader may see sign-in B before the window hears of it. The window then lets go of A first,
    and the later news does not take B's cover away."""
    w, account, api, gate = on_spotify
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None)
    w.monitor.stop()                                    # its answers are given by hand here
    flush(w)
    details, song, session = dict(w.details), w.track, w._active_session()
    account._sign_in(threading.Event())                 # the news is queued behind what follows
    generation = account.covers.generation
    from dataclasses import replace
    w._apply_track(replace(song, sign_in=account.sign_in_id), session)
    w._apply_details(dict(details, thumbnail=flat_png(BLUE), cover_generation=generation), session)
    assert count(w.session.still(), BLUE) == 64
    flush(w)                                            # now the news arrives
    assert count(w.session.still(), BLUE) == 64 and w.session.still_generation() == generation
    assert_no(w, RED)
    assert_shows(w, BLUE)


def test_a_still_of_an_earlier_generation_is_not_drawn_even_before_the_window_hears(on_spotify):
    """The covers are cleared on another thread. From that moment the still is not handed out to be
    painted, without waiting for the interface to tidy up."""
    w, account, api, gate = on_spotify
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None)
    w.monitor.stop()
    flush(w)
    assert_shows(w, RED)
    done = threading.Thread(target=account.covers.clear)
    done.start()
    done.join(10)
    assert w.session.still() is None                    # no event has been handled since
    assert count(w.now_page.hero.cover.grab().toImage(), RED) == 0


def test_a_flight_and_a_crossfade_end_with_the_cover_they_draw(on_spotify):
    from PySide6.QtCore import QRectF
    from spindle.gui.now import Flight
    w, account, api, gate = on_spotify
    gate.release['A'].set()
    assert drain(lambda: w.session.still() is not None)
    flush(w)
    flight = Flight(w, flat_image(RED), QRectF(20, 20, 80, 80), QRectF(20, 20, 80, 80), 6)
    cover = w.now_page.hero.cover
    cover._crossfade()                                  # the red cover is the one fading out
    assert cover._previous is not None and flight.isVisible()
    assert count(w.grab().toImage(), RED) > 100
    w.monitor.stop()
    account._sign_in(threading.Event())
    w._music_changed()                                  # handled at once, in this pass
    assert not flight.isVisible() and flight.image.isNull()
    assert count(w.grab().toImage(), RED) == 0
    assert_no(w, RED)


# ------------------------------------------------------------------ disconnect and closing, with A still held

@pytest.mark.parametrize('shown', [False, True], ids=['A still held', 'A on screen'])
def test_disconnect_and_delete_keeps_nothing_of_a_cover_on_its_way(on_spotify, shown):
    w, account, api, gate = on_spotify
    spotify_request(w, account, 'first_owner')
    worker = account.covers._thread
    if shown:
        gate.release['A'].set()
        assert drain(lambda: w.session.still() is not None)
        flush(w)
        assert_shows(w, RED)
        # another row's cover is on its way when the streamer disconnects
        gate.release['A'].clear()
        gate.started['A'].clear()
        account.covers.remember(spotify_sim.track_id(2), 'https://i.scdn.co/image/sim0002')
        assert account.covers.get(spotify_sim.track_id(2)) is None and gate.started['A'].wait(10)
        worker = account.covers._thread
    w.music.disconnect_and_delete()
    flush(w)
    assert w.active_provider() == 'apple_music' and w.track is None and w.details is None
    assert_no(w, RED)
    assert_credit(w, '@first_owner', everywhere=False)
    gate.release['A'].set()
    worker.join(10)
    assert not worker.is_alive()
    flush(w)
    assert not account.covers._images and w.session.still() is None and w.session.still_generation() is None
    assert_no(w, RED)
    assert w.store.active('spotify') == [] and w.past_views() == []
    # Signed in again and back on Spotify: only what is read under the new sign-in is shown.
    account._sign_in(threading.Event())
    assert w.music.switch_to('spotify')[0]
    assert gate.started['B'].wait(10)
    flush(w)
    assert_no(w, RED)
    gate.release['B'].set()
    assert drain(lambda: w.session.still() is not None)
    flush(w)
    assert_only_b(w, account, account.covers.generation)


def test_closing_keeps_nothing_of_a_cover_on_its_way(on_spotify, monkeypatch):
    from PySide6.QtWidgets import QApplication
    w, account, api, gate = on_spotify
    monkeypatch.setattr(QApplication, 'quit', staticmethod(lambda: None))      # the test run goes on
    worker, song, session = account.covers._thread, w.track, w._active_session()
    late = dict(w.details, thumbnail=flat_png(RED))             # read, and queued as the window closes
    w.bus.track.emit(song, session)
    w.bus.details.emit(late, session)
    w.close()
    gate.release['A'].set()
    worker.join(10)
    assert not worker.is_alive()
    flush(w)
    assert not account.covers._images and w.session.still() is None
    assert_no(w, RED)


# ------------------------------------------------------------------ the cover cache on its own

def test_a_fetch_left_over_from_before_a_clear_does_not_hold_up_the_next_sign_in():
    from spindle.providers.spotify.covers import SpotifyCovers
    held, started, landed = threading.Event(), threading.Event(), threading.Event()

    def fetch(url):
        if url.endswith('old'):
            started.set()
            assert held.wait(20)
            return b'old'
        return b'new'
    covers = SpotifyCovers(fetch, on_ready=lambda _id: landed.set())
    covers.remember('t1', 'https://i.scdn.co/image/old')
    covers.get('t1')
    assert started.wait(10)
    first = covers._thread
    covers.clear()
    covers.remember('t1', 'https://i.scdn.co/image/new')
    covers.get('t1')
    assert landed.wait(5)                       # while the old fetch is still out
    assert covers.get('t1') == b'new'
    held.set()
    first.join(10)
    assert not first.is_alive() and covers.get('t1') == b'new'
    second = covers._thread
    for _ in range(3):                          # an idle worker is kept, not replaced
        covers.clear()
    assert covers._thread is second and second.is_alive()
    covers.stop()
    second.join(10)
    assert not second.is_alive()


def test_the_sign_in_stamp_stays_out_of_what_is_printed():
    track = Track(TITLE, ARTIST, ALBUM, provider='spotify', sign_in='private-stamp')
    assert 'private-stamp' not in repr(track) and track == Track(TITLE, ARTIST, ALBUM, provider='spotify')
    assert json.dumps(exported_keys()) and 'sign_in' not in exported_keys()


def exported_keys() -> list:
    config = ExportConfig(enabled=True, folder='x', rights_confirmed=True, album=True, progress=True, requesters=True)
    state = build_state(provider='apple_music', track=APPLE_SONG, details=None, requests=[], config=config,
                        attribution=views.attribution(APPLE_SONG, [request(status='queued')], []))
    return sorted(set(state) | set(state['now_playing']))
