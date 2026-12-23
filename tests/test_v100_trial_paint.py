"""1.0.0 trial long run, painting: a song that changes no colour fades nothing, software drawing keeps
one large image instead of two, closed compact players keep none, and a cover is decoded once.

Offscreen (so always software drawing), in a throwaway profile, with invented songs and flat covers.
Nothing reaches the network, Spotify or Windows Credential Manager.
"""
import pytest

from spindle.models import Track
from test_gui_artwork import details, png, session  # noqa: F401  (session is a fixture)
from test_gui_shell import pump, window  # noqa: F401  (window is a fixture)
from test_v091_privacy import spotify_window  # noqa: F401  (a fixture)
from test_v100_identity import drain, flush, spotify_ready

import spotify_sim

LONG = Track('The Long Way Round the Harbour Wall Before the Last Ferry Leaves for the Winter', 'Mira Okafor',
             'Low Tide Choir', 222000, playing=True)


@pytest.fixture(autouse=True)
def _motion_allowed(monkeypatch):
    """Motion on, no forced software motion, and no contrast theme before or after."""
    from spindle.gui import theme
    from spindle.gui.anim import MOTION
    monkeypatch.delenv('SPINDLE_SOFTWARE_MOTION', raising=False)
    monkeypatch.setattr(MOTION, '_reduced', False)
    theme.CONTRAST.set(False)
    yield
    theme.CONTRAST.set(False)


def vivid():
    from spindle.gui import theme
    return theme.extract([(255, 0, 200)] * 500 + [(0, 200, 60)] * 500)


def flat_cover():
    from PySide6.QtGui import QImage
    return QImage.fromData(png((200, 40, 40)))


def settle(atm):
    """End the running colour fade now."""
    if atm._animation is not None:
        atm._animation.stop()
    atm._done()


def neutral(atm):
    """What every Spotify song gives the atmosphere (ui._palette_changed)."""
    from spindle.gui import theme
    atm.set_album(None, theme.NEUTRAL)


def record_overlays(monkeypatch):
    """Every overlay built from now on: (size of its field, the cover's place, the places of the words)."""
    from spindle.gui import atmosphere
    drawn, real = [], atmosphere.render_overlay

    def record(size, dpr, tokens, model, mode, cover, texts, *rings):
        drawn.append((size.toTuple(), cover, list(texts)))
        return real(size, dpr, tokens, model, mode, cover, texts, *rings)
    monkeypatch.setattr(atmosphere, 'render_overlay', record)
    return drawn


# ------------------------------------------------------------------ a song that changes no colour

def test_an_album_that_changes_nothing_starts_no_fade(qapp):
    from PySide6.QtCore import QObject
    from spindle.gui.atmosphere import Atmosphere
    owner = QObject()
    atm = Atmosphere('cinematic', 'fluid', owner)
    neutral(atm)
    assert atm.album_key and atm._animation is not None         # the first one is always taken in
    settle(atm)
    news, generation = [], atm.generation
    atm.albumChanged.connect(lambda: news.append('album'))
    atm.changed.connect(lambda: news.append('tokens'))
    neutral(atm)
    assert news == [] and atm.generation == generation and atm._animation is None

    atm.set_album(flat_cover(), vivid())                        # colours came: a fade
    assert 'album' in news and atm._animation is not None
    settle(atm)
    neutral(atm)                                                # and went: one more, which a second
    leaving = atm._animation                                    # neutral song neither ends nor restarts
    assert leaving is not None
    neutral(atm)
    assert atm._animation is leaving
    settle(atm)


def test_mode_and_contrast_changes_still_reach_a_neutral_atmosphere(qapp):
    from PySide6.QtCore import QObject
    from spindle.gui import theme
    from spindle.gui.atmosphere import Atmosphere
    owner = QObject()
    atm = Atmosphere('cinematic', 'fluid', owner)
    neutral(atm)
    settle(atm)
    news = []
    atm.albumChanged.connect(lambda: news.append(1))
    atm.set_modes(dashboard='fluid')
    assert len(news) == 1 and atm.target == theme.current_tokens(theme.NEUTRAL, 'fluid')
    settle(atm)
    theme.CONTRAST.set(True)
    atm.refresh_contrast()
    assert len(news) == 2 and atm.tokens.high_contrast
    neutral(atm)
    assert len(news) == 2
    theme.CONTRAST.set(False)
    neutral(atm)                                # the theme went and nobody has said so yet: followed
    assert len(news) == 3 and not atm.target.high_contrast
    settle(atm)


def test_a_spotify_song_change_fades_and_rebuilds_nothing(spotify_window, monkeypatch):  # noqa: F811
    w, made, _pump = spotify_window
    gate = spotify_ready(w, made)
    gate.let_go()
    assert w.music.switch_to('spotify')[0]
    assert drain(lambda: w.session.still() is not None and w.session._still_provider == 'spotify')
    flush(w)
    settle(w.atmosphere)
    _pump(0.3)                                  # a rebuild for the layout that is still due
    drawn, news = record_overlays(monkeypatch), []
    w.atmosphere.albumChanged.connect(lambda: news.append(1))
    made['api'].play(spotify_sim.track_id(2))
    w.monitor._wake.set()
    assert drain(lambda: w.track is not None and w.track.track_id == spotify_sim.track_id(2)
                 and w.session.song_key()[0] == w.track.title and w.session.still_key() == w.session.song_key())
    flush(w)
    assert w.session.still() is not None        # the new song's cover is there all the same
    assert news == [] and w.atmosphere._animation is None and w.field._previous_static is None
    assert drawn == []


def test_the_shade_behind_the_words_follows_a_new_title_in_every_visible_field(qapp, window, monkeypatch):  # noqa: F811
    window.set_pref('atmosphere', 'fluid')
    window.open_listen()
    listen = window.listen_window
    neutral(window.atmosphere)
    settle(window.atmosphere)
    pump(qapp, 0.4)
    assert window.field.size() != listen.field.size()
    drawn = record_overlays(monkeypatch)
    window.update_track(LONG)
    neutral(window.atmosphere)
    assert window.atmosphere._animation is None
    pump(qapp, 0.4)
    for field, words in ((window.field, window._text_rects()), (listen.field, listen._text_rects())):
        built = [texts for size, _cover, texts in drawn if size == field.size().toTuple()]
        assert words and built and built[-1] == words, field.surface


def test_a_fluid_dashboard_behind_a_compact_player_is_built_again_when_it_returns(qapp, window):  # noqa: F811
    window.set_pref('atmosphere', 'fluid')
    neutral(window.atmosphere)
    settle(window.atmosphere)
    window.open_mini()
    pump(qapp, 0.3)
    window.update_track(LONG)
    neutral(window.atmosphere)
    assert window.field._key is None                    # its shade is still the earlier title's
    window.show_dashboard()
    assert window.field._key is not None                # before its first frame
    pump(qapp, 0.2)


def test_the_glow_behind_the_cover_comes_back_after_a_change_while_hidden(qapp, window, monkeypatch):  # noqa: F811
    """A hidden page cannot say where its cover is, so a field built then has no glow or rings. The next
    song used to put that right by rebuilding everything; it still does, without the fade."""
    window.atmosphere.set_album(flat_cover(), vivid())
    settle(window.atmosphere)
    window.open_mini()
    pump(qapp, 0.3)
    drawn = record_overlays(monkeypatch)
    neutral(window.atmosphere)                          # colours went while the dashboard was hidden
    settle(window.atmosphere)
    window.show_dashboard()
    pump(qapp, 0.3)
    neutral(window.atmosphere)
    pump(qapp, 0.3)
    covers = [cover for size, cover, _texts in drawn if size == window.field.size().toTuple()]
    assert covers and covers[-1] is not None


# ------------------------------------------------------------------ one large image in software drawing

def test_software_drawing_keeps_the_finished_image_and_no_overlay(qapp, window, monkeypatch):  # noqa: F811
    field, atm = window.field, window.atmosphere
    pump(qapp, 0.3)
    assert field._gpu is None and field._static is not None and field._overlay is None
    before = field._static
    atm.set_album(flat_cover(), vivid())
    assert field._previous_static is before and field._static is not before
    assert field._overlay is None and field._previous_overlay is None
    repaints = []
    monkeypatch.setattr(field, 'update', lambda *a: repaints.append(1))
    field._repaint_timer.stop()
    field._last_paint_request = 0.0
    atm._step(0.5)
    assert repaints                                     # the fade is still drawn step by step
    settle(atm)
    assert field._previous_static is None


def test_showing_an_unchanged_dashboard_again_builds_nothing(qapp, window, monkeypatch):  # noqa: F811
    pump(qapp, 0.3)
    drawn = record_overlays(monkeypatch)
    window.hide()
    window.show()
    assert drawn == []


def test_forced_software_motion_keeps_its_overlay(qapp, monkeypatch):
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QWidget
    from spindle.gui.atmosphere import Atmosphere, Field
    monkeypatch.setenv('SPINDLE_SOFTWARE_MOTION', '1')
    owner, root = QObject(), QWidget()
    root.resize(480, 270)
    field = Field(Atmosphere('fluid', 'fluid', owner), root)
    field.setGeometry(root.rect())
    root.show()
    assert field.animated() and field._static is None and field._overlay is not None
    root.close()


def test_until_a_new_size_is_built_the_finished_image_is_stretched_over_it(qapp):
    from PySide6.QtCore import QObject
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QWidget
    from spindle.gui.atmosphere import Atmosphere, Field
    owner, root = QObject(), QWidget()
    atm = Atmosphere('static', 'static', owner)
    atm.set_album(None, vivid())
    settle(atm)
    root.resize(480, 270)
    field = Field(atm, root)
    field.setGeometry(root.rect())
    root.show()
    whole = QImage(field._static)
    field.setGeometry(0, 0, 240, 135)
    assert field._resize_timer.isActive() and field._key[0] == (480, 270)       # not built for it yet
    shown = field.grab().toImage()
    for x, y in ((20, 20), (120, 67), (220, 30), (60, 110)):
        a, b = shown.pixelColor(x, y), whole.pixelColor(x * 2, y * 2)
        assert max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue())) <= 8, (x, y)
    root.close()


# ------------------------------------------------------------------ closed compact players

@pytest.mark.parametrize('which', ['mini', 'micro'])
def test_a_closed_compact_player_keeps_no_background_and_opens_with_one(qapp, window, which):  # noqa: F811
    def kept(field):
        return [image for image in (field._static, field._previous_static, field._overlay, field._previous_overlay,
                                    field._frame, field._previous_frame) if image is not None]
    player = window._compact(which)
    player.open()
    pump(qapp, 0.3)
    field = player.field
    assert kept(field)
    before = field.grab().toImage()
    player.hide()
    assert kept(field) == []
    window.atmosphere.modesChanged.emit()               # Reduce motion or a mode chosen meanwhile
    assert kept(field) == []
    player.open()
    assert field._static is not None                    # built before the event loop can paint it
    assert field.grab().toImage() == before
    field.geometry_changed()
    player.hide()                                       # with that rebuild still due: it must not come now
    pump(qapp, 0.2)
    assert kept(field) == []


# ------------------------------------------------------------------ covers decoded once

def test_a_spotify_cover_is_decoded_only_when_it_will_be_used(qapp, session, monkeypatch):  # noqa: F811
    from spindle.gui import artwork
    decoded, real = [], artwork.image_from_bytes
    monkeypatch.setattr(artwork, 'image_from_bytes', lambda data: (data and decoded.append(1), real(data))[1])

    def song(title, album='Tidal Clocks'):
        return Track(title, 'Lune Harbor', album, 201000, provider='spotify', playing=True)

    def read(track, cover=png((200, 40, 40)), generation=1):
        session.set_details(dict(details(track, cover), provider='spotify', cover_generation=generation))
    first = song('Slow Orbit')
    session.set_track(first)
    for _ in range(5):
        read(first)
    assert len(decoded) == 1 and session.still() is not None and session.still_is_current()
    read(first, generation=2)                           # read again after the covers were cleared
    assert len(decoded) == 2 and session.still_generation() == 2
    same_album = song('Low Water')
    session.set_track(same_album)
    read(same_album, generation=2)
    assert len(decoded) == 2 and session.still_is_current()
    other = song('Copper Rain', 'Night Ferry')
    session.set_track(other)
    for _ in range(2):
        read(other, cover=None, generation=2)
    assert not session.still_is_current()
    read(other, cover=None, generation=2)               # the third read without one: no cover
    assert session.still() is None and session.still_is_current()
    read(other, generation=2)                           # it came after all
    assert len(decoded) == 3 and session.still() is not None
