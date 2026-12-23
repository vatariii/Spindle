"""Stage 2: Listen, mini and micro as first-class players, and accessibility.

Compact players never activate; the micro player never clips its text (at 100, 150 and 200 %);
every player names the service in words; a late Spotify cover cannot come back after a switch;
the one track-change transition always ends on the newest song; reduced motion and hidden
windows leave nothing running; Windows contrast themes switch to system colours; shortcuts are
window-scoped; and text keeps its contrast over every background the field can reach.

Offscreen, in a throwaway data folder, with invented songs and viewers. Nothing reaches the network.
"""
import inspect
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from spindle.models import Track
from test_gui_shell import SECOND, SONG, add, pump, window  # noqa: F401  (window is a fixture)

ROOT = Path(__file__).resolve().parents[1]
THIRD = Track('Velvet Interstate', 'The Night Ferries', 'Coastline Motels', 245000, '3',
              url='https://music.apple.com/us/song/x/3')
# An invented Spotify track (a well-formed 22-character ID that belongs to no real song).
SPOTIFY_ID = 'Zz9Spindle0Test0Track1'
ORBIT = Track('Slow Orbit', 'Lune Harbor', 'Tidal Clocks', 201000, SPOTIFY_ID, provider='spotify')


@pytest.fixture(autouse=True)
def _ordinary_appearance(monkeypatch):
    """Every test starts with no contrast theme (whatever the machine running it uses) and ends
    with it off again, and with motion as conftest sets it."""
    from spindle.gui import theme
    from spindle.gui.anim import MOTION
    monkeypatch.setenv('SPINDLE_HIGH_CONTRAST', '0')
    theme.CONTRAST.set(False)
    preference = MOTION.preference
    yield
    theme.CONTRAST.set(False)
    MOTION.set_preference(preference)


def _cover_bytes(rgb=(220, 60, 140)):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    img = QImage(64, 64, QImage.Format.Format_RGB32)
    img.fill(QColor(*rgb))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, 'PNG')
    return bytes(data)


def _open_all(qapp, w):
    w.open_listen()
    w.open_mini()
    pump(qapp)
    mini = w.mini_window
    w.open_micro()
    pump(qapp)
    mini.show()                     # both compact players at once (as a streamer may leave them)
    pump(qapp)
    return w.listen_window, mini, w.micro_window


def _show_track(qapp, w, track):
    """Show ``track`` in every open player, whichever service it belongs to."""
    w.track = track
    for player in (w.listen_window, w.mini_window, w.micro_window):
        if player is not None and player.isVisible():
            player.refresh()
    pump(qapp)


# ------------------------------------------------------------------ compact players never activate

def test_compact_players_never_activate_on_refresh_track_change_hover_or_pin(qapp, window, monkeypatch):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication, QWidget
    from spindle.gui import modes
    calls = []
    monkeypatch.setattr(modes.Compact, 'activateWindow', lambda self: calls.append(('activate', self.name)),
                        raising=False)
    monkeypatch.setattr(modes.Compact, 'raise_', lambda self: calls.append(('raise', self.name)), raising=False)
    monkeypatch.setattr(modes.Compact, 'setFocus', lambda self, *a: calls.append(('focus', self.name)),
                        raising=False)
    window.open_mini()
    pump(qapp)
    window.open_micro()
    pump(qapp)
    mini, micro = window.mini_window, window.micro_window
    mini.show()
    pump(qapp)
    for track in (SONG, SECOND, THIRD, None, SONG):
        window.update_track(track)
        if track is not None:
            window.update_details({'key': (track.title, track.artist, track.album), 'thumbnail': _cover_bytes(),
                                   'position_ms': 1000, 'duration_ms': track.duration_ms, 'updated': 0,
                                   'playing': True})
        pump(qapp)
    for player in (mini, micro):
        for target in [player] + player.findChildren(QWidget):
            QApplication.sendEvent(target, QEnterEvent(QPointF(4, 4), QPointF(4, 4), QPointF(4, 4)))
            QApplication.sendEvent(target, QEvent(QEvent.Type.Leave))
        player.pin.setChecked(not player.pin.isChecked())     # flags change: the native window is remade
        pump(qapp)
        player.pin.setChecked(not player.pin.isChecked())
        pump(qapp)
        player.refresh()
    pump(qapp)
    assert calls == []
    for player in (mini, micro):
        assert player.isVisible()
        assert player.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert player.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert all(c.focusPolicy() == Qt.FocusPolicy.NoFocus for c in player.findChildren(QWidget))
        assert QApplication.focusWidget() is None or QApplication.focusWidget().window() is not player
    # And nothing in the players' own code asks for activation or focus.
    for cls in (modes.Compact, modes.MiniWindow, modes.MicroWindow, modes.StatusStrip, modes.NextLine):
        source = inspect.getsource(cls)
        for word in ('activateWindow', 'raise_(', 'setFocus(', 'SetForegroundWindow'):
            assert word not in source, (cls.__name__, word)


def test_keep_on_top_is_a_saved_preference_of_each_player(qapp, window):
    from PySide6.QtCore import Qt
    window.open_mini()
    pump(qapp)
    mini = window.mini_window
    on = mini.on_top
    mini.pin.setChecked(not on)
    pump(qapp)
    assert window.prefs.mini_on_top is (not on)
    assert bool(mini.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is (not on)
    menu = mini.show_menu()
    top = next(a for a in menu.actions() if a.data() == 'on_top')
    assert top.isCheckable() and top.isChecked() is (not on)
    menu.close()


# ------------------------------------------------------------------ the micro player never clips

MICRO_PROBE = textwrap.dedent(r'''
    import json, os, sys, tempfile, time
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['LOCALAPPDATA'] = tempfile.mkdtemp(prefix='spindle-micro-')
    os.environ['SPINDLE_HIGH_CONTRAST'] = '0'
    if sys.platform == 'win32':     # the offscreen platform finds Windows' fonts only when told where
        os.environ.setdefault('QT_QPA_FONTDIR', os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'))
    sys.path.insert(0, sys.argv[1])
    import keyring, keyring.backend

    class Memory(keyring.backend.KeyringBackend):
        priority = 1
        items = {}
        def get_password(self, s, u): return self.items.get((s, u))
        def set_password(self, s, u, p): self.items[(s, u)] = p
        def delete_password(self, s, u): self.items.pop((s, u), None)
    keyring.set_keyring(Memory())
    import spindle.gui.system as system
    system.system_reduces_motion = lambda: False
    from PySide6.QtGui import QFontInfo, QFontMetrics, QTextDocument
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle.gui import fonts
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    from spindle import ui
    from spindle.models import Track

    class Services:
        network = False
        twitch = False
    w = ui.SpindleWindow(start_services=False, services=Services())
    long_title = ('The Lighthouse Keeper Who Counted Every Wave Until the Morning Ferry Came Home '
                  '(Extended Harbour Mix)')
    artist = 'Ada Whitlock, Benedikt Sorensen & The Harbour Lights Chamber Orchestra'
    rid = w.store.add(Track('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, '2'), 'a_viewer_with_a_long_name',
                      'a_viewer_with_a_long_name', cooldown_seconds=0)[0]
    w.refresh_queue()
    out = []
    for title, who in ((long_title, artist), ('Hi', 'X')):
        w.update_track(Track(title, who, 'Night Watch', 222000, '9', playing=True))
        w.update_details({'key': (title, who, 'Night Watch'), 'thumbnail': None, 'position_ms': 3_599_000,
                          'duration_ms': 3_600_000, 'updated': time.time(), 'playing': True})
        w.open_micro()
        for _ in range(30):
            app.processEvents()
            time.sleep(0.01)
        m = w.micro_window
        m.refresh()
        app.processEvents()

        def plain(label):
            fm = label.fontMetrics()
            return {'text': label.text(), 'advance': fm.horizontalAdvance(label.text()), 'height': fm.height(),
                    'w': label.width(), 'h': label.height()}

        def rich(label):
            doc = QTextDocument()
            doc.setDefaultFont(label.font())
            doc.setDocumentMargin(0)
            doc.setHtml(label.text())
            return {'advance': doc.idealWidth(), 'height': QFontMetrics(label.font()).height(),
                    'w': label.width(), 'h': label.height()}
        geo = lambda wd: [wd.x(), wd.y(), wd.width(), wd.height(), wd.isVisible()]
        out.append({'title_text': m.title.text(), 'tooltip': m.title.toolTip(), 'name': m.title.accessibleName(),
                    'title': plain(m.title), 'times': plain(m.times), 'sub': rich(m.sub), 'next': rich(m.next),
                    'credit_natural': m.credit.natural_width(), 'credit': geo(m.credit),
                    'credit_font_px': m.credit.font_().pixelSize(),
                    'status': geo(m.status), 'attention': geo(m.attention), 'pin': geo(m.pin), 'big': geo(m.big),
                    'cover': geo(m.cover), 'window': [m.width(), m.height()], 'dpr': m.devicePixelRatioF(),
                    'full': f'{title} by {who}', 'families': [QFontInfo(x.font()).family()
                                                              for x in (m.title, m.sub, m.times)]})
    credits = []
    w.open_mini()
    w.open_listen()
    w.listen_window.setGeometry(0, 0, 1100, 700)
    for _ in range(30):
        app.processEvents()
        time.sleep(0.01)
    spotify = Track('Slow Orbit', 'Lune Harbor', 'Tidal Clocks', 201000, 'Zz9Spindle0Test0Track1', provider='spotify')
    for track in (w.track, spotify):
        w.track = track
        for name, player in (('listen', w.listen_window), ('mini', w.mini_window), ('micro', w.micro_window)):
            player.show()
            player.refresh()
            app.processEvents()
            c = player.credit
            credits.append({'player': name, 'words': c.words, 'natural': c.natural_width(), 'w': c.width(),
                            'h': c.height(), 'font_h': QFontMetrics(c.font_()).height(), 'shown': c.isVisible(),
                            'inside': player.rect().contains(c.geometry())})
    print('RESULT' + json.dumps(out))
    print('CREDITS' + json.dumps(credits))
    w.micro_window.close()
    w.store.close()
''')


@pytest.mark.parametrize('scale', ['1', '1.5', '2'])
def test_micro_text_is_never_clipped_and_the_full_title_is_in_its_tooltip(scale, tmp_path):
    env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM='offscreen', LOCALAPPDATA=str(tmp_path))
    done = subprocess.run([sys.executable, '-c', MICRO_PROBE, str(ROOT)], env=env, capture_output=True, text=True,
                          timeout=120, cwd=str(tmp_path))
    line = next((ln for ln in done.stdout.splitlines() if ln.startswith('RESULT')), None)
    assert line is not None, done.stderr[-3000:]
    results = json.loads(line[len('RESULT'):])
    assert len(results) == 2
    for r in results:
        assert r['dpr'] == pytest.approx(float(scale), abs=0.01)
        assert r['window'] == [380, 120]
        assert all(r['families']), r['families']                          # real fonts, real metrics
        for key in ('title', 'times', 'sub', 'next'):
            part = r[key]
            assert part['advance'] <= part['w'] + 0.5, (key, part)        # elided to fit, never cut off
            assert part['height'] <= part['h'], (key, part)               # the whole line height fits
        assert r['tooltip'] == r['full'] and r['name'] == r['full']        # the full title, always
        x, y, w, h, shown = r['credit']
        assert shown and r['credit_natural'] <= w, r                       # "Apple Music" in full
        assert r['credit_font_px'] >= 12                                   # no tiny labels
        assert x + w <= 380 and y + h <= 120
        boxes = [r[k] for k in ('status', 'attention', 'credit', 'pin', 'big', 'cover') if r[k][4]]
        for bx, by, bw, bh, _ in boxes:
            assert bx >= 0 and by >= 0 and bx + bw <= 380 and by + bh <= 120  # every icon inside the bar
        sx, sy, sw, sh, _ = r['status']
        assert sx + sw <= x                                                # the credit never covers status
    assert results[0]['title_text'] != results[0]['full'].split(' by ')[0]   # the long one was shortened
    assert results[1]['title_text'] == 'Hi'
    # The service's name, in every player and for both services, is never cut (real font metrics).
    line = next(ln for ln in done.stdout.splitlines() if ln.startswith('CREDITS'))
    credits = json.loads(line[len('CREDITS'):])
    assert {c['player'] for c in credits} == {'listen', 'mini', 'micro'} and len(credits) == 6
    assert {c['words'] for c in credits} >= {'Playing in Apple Music', 'Song and cover from Spotify', 'Spotify',
                                             'Apple Music'}
    for c in credits:
        assert c['shown'] and c['inside'], c
        assert c['natural'] <= c['w'] and c['font_h'] <= c['h'], c


# ------------------------------------------------------------------ the service, in words, everywhere

@pytest.mark.parametrize('provider', ['apple_music', 'spotify'])
def test_every_player_names_the_service_and_links_back_to_the_song(qapp, window, monkeypatch, provider):
    from PySide6.QtCore import Qt
    opened = []
    monkeypatch.setattr(window, 'open_url', opened.append)
    if provider == 'apple_music':
        rid = add(window, SONG, 'pixelfox')
        window.store.mark_queued(rid)
        window.refresh_queue()
        track = Track(SONG.title, SONG.artist, SONG.album, SONG.duration_ms, playing=True)   # no link of its own
        expected_link, words = SONG.url, 'Apple Music'
    else:
        track = ORBIT
        expected_link, words = f'https://open.spotify.com/track/{SPOTIFY_ID}', 'Spotify'
    listen, mini, micro = _open_all(qapp, window)
    _show_track(qapp, window, track)
    assert window.current_song_link(track) == expected_link
    for player in (listen, mini, micro):
        credit = player.credit
        assert credit.isVisible() and words in credit.words, player
        assert words in credit.accessibleName() and words in credit.toolTip()
        assert credit.link == expected_link
        assert credit.font_().pixelSize() >= 12                          # never a tiny label
        assert player.rect().contains(credit.geometry())                # (widths: the real-font probe)
        credit.click()
        assert opened[-1] == expected_link
    assert listen.credit.focusPolicy() == Qt.FocusPolicy.StrongFocus      # Tab reaches it in Listen
    assert mini.credit.focusPolicy() == micro.credit.focusPolicy() == Qt.FocusPolicy.NoFocus
    # The tray has the same link, for keyboard users of the compact players (where a tray exists).
    if window.tray is not None:
        window._fill_tray_song()
        assert window._tray_song.isVisible() and window._tray_song.data() == expected_link
        assert words in window._tray_song.text()


def test_no_link_is_offered_when_the_song_matches_no_single_request(qapp, window):
    a = add(window, SONG, 'pixelfox')
    window.store.mark_queued(a)
    other = Track(SONG.title, SONG.artist, SONG.album, SONG.duration_ms, '77', url='https://music.apple.com/us/song/x/77')
    b = add(window, other, 'tank_mom')
    window.store.mark_queued(b)
    window.refresh_queue()
    bare = Track(SONG.title, SONG.artist, SONG.album, SONG.duration_ms, playing=True)
    assert window.current_song_link(bare) == ''                     # two candidates: no guessing
    assert window.current_song_link(Track('x', 'y', url='https://example.com/x')) == ''   # never another site
    window.open_mini()
    pump(qapp)
    _show_track(qapp, window, bare)
    credit = window.mini_window.credit
    assert credit.isVisible() and credit.words == 'Apple Music' and credit.link == ''
    assert 'Click' not in credit.toolTip()


# ------------------------------------------------------------------ late Spotify art never comes back

def test_a_late_spotify_cover_is_ignored_after_the_switch_to_apple_music(qapp, window):
    session = window.session
    window.update_track(Track(ORBIT.title, ORBIT.artist, ORBIT.album, playing=True))    # Apple, same words
    key = (ORBIT.title, ORBIT.artist, ORBIT.album)
    session.set_details({'key': key, 'thumbnail': _cover_bytes(), 'provider': 'spotify', 'cover_generation': 1})
    pump(qapp)
    assert session.still() is None                    # the Spotify cover never became this song's
    session.set_details({'key': key, 'thumbnail': _cover_bytes((30, 90, 200))})
    pump(qapp)
    assert session.still() is not None and session._still_provider == 'apple_music'


def test_a_palette_read_from_an_older_or_spotify_cover_is_dropped(qapp, window):
    from spindle.gui import theme
    session = window.session
    seen = []
    session.paletteChanged.connect(seen.append)
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    key = (SONG.title, SONG.artist, SONG.album)
    session.set_details({'key': key, 'thumbnail': _cover_bytes()})
    stale = session._still_serial
    session.set_details({'key': key, 'thumbnail': _cover_bytes((10, 200, 90))})
    session._set_still(key, session.still())           # a newer cover of the same song
    seen.clear()
    vivid = theme.extract([(255, 0, 200)] * 500 + [(0, 255, 60)] * 500)
    session._on_extracted((key, stale), vivid)          # the worker finishing the older one late
    assert seen == []
    session._on_extracted((key, session._still_serial), vivid)
    assert seen == [vivid]

    # A Spotify song: its cover is shown, never read for colours, and the atmosphere stays neutral.
    session.set_track(ORBIT)
    okey = (ORBIT.title, ORBIT.artist, ORBIT.album)
    session.set_details({'key': okey, 'thumbnail': _cover_bytes(), 'provider': 'spotify'})
    pump(qapp)
    assert session.still() is not None and session._still_provider == 'spotify'
    seen.clear()
    session._on_extracted((okey, session._still_serial), vivid)
    assert seen == []
    window.track = ORBIT
    window._palette_changed(vivid)
    assert window.atmosphere.extracted == theme.NEUTRAL


# ------------------------------------------------------------------ one interruptible track change

def test_rapid_track_changes_end_on_the_newest_song_with_nothing_left_running(qapp, window):
    from spindle.gui import anim
    from spindle.gui.anim import MOTION
    MOTION.set_preference('off')
    listen, mini, micro = _open_all(qapp, window)
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    pump(qapp, 0.6)
    window.update_track(Track(SECOND.title, SECOND.artist, SECOND.album, playing=True))
    qapp.processEvents()
    qapp.processEvents()
    assert mini.change.running and micro.change.running and listen.change.running
    window.update_track(Track(THIRD.title, THIRD.artist, THIRD.album, playing=True))   # interrupts it
    qapp.processEvents()
    qapp.processEvents()
    for player in (listen, mini, micro):
        animations = player.change.transition.findChildren(__import__('PySide6.QtCore', fromlist=['x'])
                                                           .QVariantAnimation)
        assert len(animations) == 1                     # restarted, never a second one alongside
    pump(qapp, anim.TEXT / 1000 + 0.35)
    for player in (listen, mini, micro):
        assert not player.change.running
        assert all(not fx.isEnabled() and fx.opacity() == 1.0 for fx in player.change.effects)
        assert player.change.identity == ('apple_music', THIRD.title, THIRD.artist, THIRD.album)
    assert THIRD.title in mini.title.text() or mini.title.text().endswith('…')
    assert micro.title.toolTip() == f'{THIRD.title} by {THIRD.artist}'

    # Hiding mid-change ends it at once on the newest song; showing again starts nothing.
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    qapp.processEvents()
    qapp.processEvents()
    assert mini.change.running
    mini.hide()
    assert not mini.change.running and all(fx.opacity() == 1.0 for fx in mini.change.effects)
    mini.show()
    pump(qapp)
    assert not mini.change.running


def test_transition_restarts_in_place_and_finishes_on_its_end():
    from PySide6.QtCore import QObject, QVariantAnimation
    from spindle.gui import anim
    anim.MOTION.set_preference('off')
    owner = QObject()
    values, done = [], []
    t = anim.Transition(owner, 400, values.append, on_done=lambda: done.append(1))
    t.start(0.0)
    assert t.running
    t.start(0.2)                                     # a newer change: the same animation, restarted
    assert t.running and len(owner.findChildren(QVariantAnimation)) == 1
    t.finish()
    assert not t.running and t.value == 1.0 and values[-1] == 1.0 and done == [1]
    hidden = anim.Transition(owner, 400, values.append, visible=lambda: False)
    hidden.start(0.0)
    assert not hidden.running and values[-1] == 1.0  # hidden: the end at once
    anim.MOTION.set_preference('on')
    t.start(0.0)
    assert not t.running and values[-1] == 1.0       # reduced: the end at once


# ------------------------------------------------------------------ reduced motion, hidden windows

def _running_animations(widget):
    from PySide6.QtCore import QAbstractAnimation
    return [a for a in widget.findChildren(QAbstractAnimation) if a.state() == QAbstractAnimation.State.Running]


def _active_timers(widget):
    from PySide6.QtCore import QTimer
    return [t for t in widget.findChildren(QTimer) if t.isActive()]


def test_reduced_motion_runs_no_animation_in_any_player(qapp, window):
    from spindle.gui.anim import MOTION
    window.set_pref('reduce_motion', 'on')
    assert MOTION.reduced
    listen, mini, micro = _open_all(qapp, window)
    for track in (SONG, SECOND, THIRD):
        window.update_track(Track(track.title, track.artist, track.album, track.duration_ms, playing=True))
        window.update_details({'key': (track.title, track.artist, track.album), 'thumbnail': _cover_bytes(),
                               'position_ms': 0, 'duration_ms': track.duration_ms, 'updated': 0, 'playing': True})
        qapp.processEvents()
        qapp.processEvents()
        for player in (listen, mini, micro):
            assert _running_animations(player) == [], player
            assert not player.change.running
    listen._hide_controls()
    assert listen.fade.opacity() in (0.0, 1.0) and not listen._fading.running
    assert window.atmosphere._animation is None


def test_hidden_players_leave_no_timer_or_animation_running(qapp, window):
    from spindle.gui.anim import MOTION
    MOTION.set_preference('off')
    window.prefs.atmosphere = 'fluid'
    listen, mini, micro = _open_all(qapp, window)
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, SONG.duration_ms, playing=True))
    window.update_details({'key': (SONG.title, SONG.artist, SONG.album), 'thumbnail': _cover_bytes(),
                           'position_ms': 1000, 'duration_ms': SONG.duration_ms, 'updated': 0, 'playing': True})
    window.update_track(Track(SECOND.title, SECOND.artist, SECOND.album, SECOND.duration_ms, playing=True))
    qapp.processEvents()
    listen._show_controls()
    pump(qapp, 0.1)
    assert micro._clock.isActive() is False or micro.isVisible()
    mini.hide()
    micro.hide()
    listen.close()
    pump(qapp, 0.2)
    for player in (listen, mini, micro):
        assert not player.isVisible()
        assert _running_animations(player) == [], player
        assert _active_timers(player) == [], (player, [t.objectName() or t.interval() for t in _active_timers(player)])
    assert not micro._clock.isActive() and not listen.idle.isActive()


def test_the_micro_clock_runs_only_while_a_song_plays_in_a_shown_player(qapp, window):
    import time
    window.open_micro()
    pump(qapp)
    micro = window.micro_window
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, SONG.duration_ms, playing=True))
    window.update_details({'key': (SONG.title, SONG.artist, SONG.album), 'thumbnail': None, 'position_ms': 1000,
                           'duration_ms': SONG.duration_ms, 'updated': time.time(), 'playing': True})
    pump(qapp)
    assert micro._clock.isActive()
    window.update_details({'key': (SONG.title, SONG.artist, SONG.album), 'thumbnail': None, 'position_ms': 1000,
                           'duration_ms': SONG.duration_ms, 'updated': time.time(), 'playing': False})
    pump(qapp)
    assert not micro._clock.isActive()                  # paused: no once-a-second redraw


# ------------------------------------------------------------------ Windows contrast themes

def test_contrast_tokens_use_system_colours_with_strong_contrast():
    from spindle.gui import theme
    for colors in (theme.HC_DEFAULT,
                   {'window': (255, 255, 255), 'text': (0, 0, 0), 'highlight': (55, 0, 110),
                    'highlight_text': (255, 255, 255), 'hotlight': (0, 0, 159)},       # a light theme
                   {'window': (32, 32, 32), 'text': (255, 255, 255), 'highlight': (128, 128, 128),
                    'highlight_text': (0, 0, 0), 'hotlight': (117, 233, 252)}):
        tk = theme.high_contrast_tokens(colors)
        bg = tk.base
        assert tk.high_contrast and tk.neutral
        assert tk.glow == tk.art_opacity == tk.veil == 0.0             # no atmosphere, no gradients
        assert theme.contrast(tk.text, bg) >= 7.0
        for rgba in (tk.muted, tk.faint):
            assert theme.contrast(theme.over(rgba, bg), bg) >= 4.5
        for rgb in (tk.accent, tk.ok, tk.wait, tk.bad):
            assert theme.contrast(rgb, bg) >= 4.5
        assert theme.contrast(tk.focus, bg) >= 3.0
        assert theme.contrast(theme.over(tk.hair, bg), bg) >= 3.0      # outlines, not only colour
        assert theme.contrast(tk.text, theme.brightest_background(tk)) >= 7.0


def test_the_field_is_plain_in_a_contrast_theme(qapp):
    from PySide6.QtCore import QSize
    from PySide6.QtCore import QObject
    from spindle.gui import atmosphere, theme
    from spindle.gui.anim import MOTION
    MOTION.set_preference('on')                          # colour changes apply at once: nothing left running
    owner = QObject()
    atm = atmosphere.Atmosphere('fluid', 'fluid', parent=owner)
    assert atm.mode('listen') != 'off'
    theme.CONTRAST.set(True)
    atm.refresh_contrast()
    assert atm.mode('listen') == atm.mode('dashboard') == atm.mode('compact') == 'off'
    assert atm.tokens.high_contrast
    ex = theme.extract([(255, 0, 200)] * 500 + [(0, 255, 60)] * 500)
    model = atmosphere.FieldModel(ex, atm.tokens, 'fluid', 'seed')
    img = atmosphere.render_overlay(QSize(40, 30), 1.0, atm.tokens, model, 'fluid', None, [], None, 0.0)
    assert all(img.pixelColor(x, y).alpha() == 0 for x in range(0, 40, 7) for y in range(0, 30, 7))
    atm.set_album(None, ex)                              # a vivid cover changes nothing in contrast mode
    assert atm.target.high_contrast and atm.target.accent == theme.high_contrast_tokens().accent
    assert atm._animation is None


def test_the_window_follows_a_system_contrast_change(qapp, window, monkeypatch):
    from PySide6.QtCore import QEvent
    from spindle.gui import system, theme
    state = {'on': True}
    monkeypatch.setattr(system, 'high_contrast', lambda preference='system': state['on'])
    monkeypatch.setattr(system, 'system_colors', lambda: dict(theme.HC_DEFAULT))
    window.open_mini()
    pump(qapp)
    qapp.sendEvent(window, QEvent(QEvent.Type.ApplicationPaletteChange))
    pump(qapp, 0.1)
    assert theme.CONTRAST.high
    assert window.atmosphere.tokens.high_contrast and window.atmosphere.mode('listen') == 'off'
    assert window.mini_window.field.isVisible()
    state['on'] = False
    qapp.sendEvent(window, QEvent(QEvent.Type.ThemeChange))
    pump(qapp, 0.1)
    assert not theme.CONTRAST.high and not window.atmosphere.target.high_contrast


def test_contrast_detection_falls_back_to_qt_then_the_environment(qapp, monkeypatch):
    from spindle.gui import system
    monkeypatch.delenv('SPINDLE_HIGH_CONTRAST', raising=False)
    monkeypatch.setattr(system, 'windows_high_contrast', lambda: None)
    monkeypatch.setattr(system, 'qt_high_contrast', lambda: True)
    assert system.high_contrast() is True
    monkeypatch.setattr(system, 'qt_high_contrast', lambda: None)
    assert system.high_contrast() is False
    monkeypatch.setattr(system, 'windows_high_contrast', lambda: True)
    assert system.high_contrast() is True                 # Windows' own flag first
    monkeypatch.setenv('SPINDLE_HIGH_CONTRAST', '0')
    assert system.high_contrast() is False                # a forced reading (renders, tests)
    assert system.high_contrast('on') is True and system.high_contrast('off') is False


def test_the_real_readers_answer_without_failing(qapp):
    from spindle.gui import system
    assert system.windows_high_contrast() in (True, False, None)
    assert system.qt_high_contrast() in (True, False, None)
    colors = system.system_colors()
    assert {'window', 'text', 'highlight'} <= set(colors)
    assert all(len(v) == 3 and all(0 <= c <= 255 for c in v) for v in colors.values())


def test_state_is_never_colour_alone_in_the_compact_status_row(qapp, window):
    window.open_micro()
    pump(qapp)
    micro = window.micro_window
    micro.refresh()
    for _key, state, _count, label in window.status_items():
        assert label                                     # every state has words (tooltip, accessible name)
    assert micro.status.toolTip() or micro.status.accessibleName() or micro.status.accessibleDescription()


# ------------------------------------------------------------------ keyboard shortcuts

def test_shortcuts_are_registered_on_the_window_only(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut
    from spindle.gui import shortcuts
    keys = {s.key().toString(QKeySequence.SequenceFormat.PortableText) for s in window.shortcuts}
    assert {'Ctrl+1', 'Ctrl+2', 'Ctrl+3', 'Ctrl+4', 'Ctrl+5', 'Ctrl+K', 'Ctrl+,', 'F1'} <= keys
    for s in window.shortcuts:
        assert s.context() == Qt.ShortcutContext.WindowShortcut and s.parent() is window
    for s in window.findChildren(QShortcut):
        assert s.context() != Qt.ShortcutContext.ApplicationShortcut
    now_own = getattr(window.now_page, 'shortcut', None)
    if isinstance(now_own, QShortcut):
        assert not now_own.isEnabled()                    # one Ctrl+K, never two competing
    assert len(keys) == len(window.shortcuts)             # no key registered twice
    listed = {k for k, _what, _where in shortcuts.ALL}
    assert keys <= listed
    by_key = {s.key().toString(QKeySequence.SequenceFormat.PortableText): s for s in window.shortcuts}
    by_key['Ctrl+2'].activated.emit()
    pump(qapp)
    assert window.stack.currentWidget() is window.pages['studio']
    by_key['Ctrl+,'].activated.emit()
    pump(qapp)
    assert window.stack.currentWidget() is window.pages['settings']
    by_key['Ctrl+K'].activated.emit()
    pump(qapp)
    assert window.stack.currentWidget() is window.pages['now']


def test_f1_lists_every_shortcut_in_a_keyboard_usable_window(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    from spindle.gui import shortcuts
    dialog = window.show_shortcuts()
    pump(qapp)
    text = ' '.join(label.text() for label in dialog.findChildren(QLabel))
    for keys, what, _where in shortcuts.ALL:
        assert keys in text and what in text
    assert dialog.close_button.focusPolicy() != Qt.FocusPolicy.NoFocus
    assert dialog.close_button.accessibleName() or dialog.close_button.text()
    dialog.close()
    pump(qapp)
    tray_words = [a.text() for a in window.tray.contextMenu().actions()] if window.tray is not None else []
    if window.tray is not None:
        assert 'Keyboard shortcuts' in tray_words


def test_spindle_registers_no_global_hotkey_or_keyboard_hook():
    for path in (ROOT / 'spindle').rglob('*.py'):
        source = path.read_text(encoding='utf-8')
        for word in ('RegisterHotKey', 'SetWindowsHookEx', 'ApplicationShortcut', 'keyboard.add_hotkey'):
            assert word not in source, (path.name, word)


# ------------------------------------------------------------------ contrast over real backgrounds

def _px(*weighted):
    out = []
    for rgb, count in weighted:
        out += [rgb] * count
    return out


EXTREMES = {
    'very_light': _px(((250, 248, 244), 1500), ((236, 232, 226), 600)),
    'very_dark': _px(((4, 4, 6), 1500), ((18, 14, 22), 600)),
    'neon': _px(((255, 0, 200), 900), ((0, 255, 60), 900), ((20, 0, 30), 500)),
    'bright_pink': _px(((232, 150, 170), 900), ((250, 215, 230), 700), ((214, 120, 150), 500)),
    'pure_white': _px(((255, 255, 255), 2000)),
    'saturated_yellow': _px(((255, 230, 0), 1500), ((240, 200, 0), 500)),
}


@pytest.mark.parametrize('cover', sorted(EXTREMES))
@pytest.mark.parametrize('intensity', ['off', 'static', 'subtle', 'cinematic', 'fluid'])
def test_text_and_controls_keep_their_contrast_over_every_reachable_background(qapp, cover, intensity):
    from spindle.gui import theme
    from spindle.gui.atmosphere import FieldModel
    ex = theme.extract(EXTREMES[cover])
    tk = theme.tokens_for(ex, intensity)
    backgrounds = [theme.brightest_background(tk), tk.base]
    model = FieldModel(ex, tk, intensity, 'seed', text_everywhere=True)    # the dashboard: text anywhere
    backgrounds += [b['color'] for b in model.blobs] + [model.base]
    for bg in backgrounds:
        assert theme.contrast(tk.text, bg) >= 7.0, (cover, bg)              # song text: stronger than AA
        assert theme.contrast(theme.over(tk.muted, bg), bg) >= 4.5
        assert theme.contrast(theme.over(tk.faint, bg), bg) >= theme.FAINT_CONTRAST >= 4.5
        assert theme.contrast(tk.accent, bg) >= 4.5                          # handles and links are text
        assert theme.contrast(tk.focus, bg) >= theme.CONTROL_CONTRAST       # focus ring
        for status in (tk.ok, tk.wait, tk.bad):
            assert theme.contrast(status, bg) >= 4.5                         # status words and shapes


def test_every_button_shows_a_focus_ring_in_the_stylesheet(qapp, window):
    from spindle.gui import theme
    from spindle.gui.widgets import compact
    css = window._css
    rules = theme.focus_rules(window.atmosphere.tokens)
    assert compact(rules) in css
    assert css.endswith(compact(rules))          # last, so no button kind can hide it
    assert 'QPushButton[nav="true"]:focus' in rules and 'QLineEdit:focus' in rules
