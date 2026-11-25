"""The shared artwork session: truthful covers, one decoder, motion only when it is real.

Runs offscreen against a tiny procedural test video; no network.
"""
import time
from pathlib import Path

import pytest

from spindle.gui.prefs import UiPrefs
from spindle.models import Track
from spindle.motion.remote import Outcome

VIDEO = Path(__file__).parent / 'fixtures' / 'motion-96.mp4'
SOS = Track('Kill Bill', 'SZA', 'SOS', playing=True)
SOS_NEXT = Track('Snooze', 'SZA', 'SOS', playing=True)
HMHAS = Track('LUNCH', 'Billie Eilish', 'HIT ME HARD AND SOFT', playing=True)


def pump(app, until, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


def png(color):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(QColor(*color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


class FakeResolver:
    def __init__(self, session, video=VIDEO, how='service'):
        self.session, self.video, self.how = session, video, how
        self.requests = []
        self.hold = False

    def request(self, serial, query):
        self.requests.append((serial, query))
        if not self.hold:
            self.answer(len(self.requests) - 1)

    def answer(self, n):
        serial, query = self.requests[n]
        self.session._resolved.emit(serial, query, Outcome(self.video, self.how))

    def forget(self):
        pass

    def stop(self, timeout=0):
        pass


@pytest.fixture
def session(qapp):
    from PySide6.QtWidgets import QWidget
    from spindle.gui.artwork import ArtworkSession

    class Cover(QWidget):
        def artwork_pixels(self):
            return 300

    prefs = UiPrefs(artwork_notice_seen=True, reduce_motion='off')
    s = ArtworkSession(prefs)
    s.fake = FakeResolver(s)
    s._ensure_resolver = lambda: s.fake
    s.cover = Cover()
    s.cover.resize(300, 300)
    s.cover.show()
    s.attach(s.cover)
    yield s
    s.shutdown()
    s.cover.close()


def details(track, thumbnail=None, album_artist=''):
    return {'key': (track.title, track.artist, track.album), 'thumbnail': thumbnail, 'album_artist': album_artist,
            'position_ms': 0, 'duration_ms': 0, 'updated': None, 'playing': track.playing}


def test_motion_appears_only_after_its_first_decoded_frame(qapp, session):
    shown = []
    session.motionChanged.connect(shown.append)
    session.set_track(SOS)
    assert session.frame() is None and session.motion_opacity() == 0.0
    session.set_details(details(SOS))
    assert session.frame() is None                     # requested and loaded, but nothing decoded yet
    assert pump(qapp, lambda: shown == [True])
    assert session.frame() is not None and not session.frame().isNull()
    assert pump(qapp, lambda: session.motion_opacity() == 1.0)


def test_a_stale_lookup_never_loads_for_the_new_song(qapp, session):
    session.fake.hold = True
    session.set_track(SOS)
    session.set_details(details(SOS))
    session.set_track(HMHAS)                            # the song changes before the answer
    session.set_details(details(HMHAS))
    session.fake.answer(0)                              # the old album's answer arrives late
    qapp.processEvents()
    assert session._motion_video is None
    session.fake.answer(1)
    assert pump(qapp, lambda: session._motion_video == VIDEO)


def test_songs_of_the_same_album_keep_the_same_loop(qapp, session):
    session.set_track(SOS)
    session.set_details(details(SOS))
    assert pump(qapp, lambda: session.frame() is not None)
    player_source = session._player.source()
    session.set_track(SOS_NEXT)
    session.set_details(details(SOS_NEXT))
    assert len(session.fake.requests) == 1               # no second lookup
    assert session._player.source() == player_source and session.frame() is not None


def test_a_different_album_hides_the_previous_motion_at_once(qapp, session):
    session.fake.hold = True
    session.set_track(SOS)
    session.set_details(details(SOS))
    session.fake.answer(0)
    assert pump(qapp, lambda: session.frame() is not None)
    session.set_track(HMHAS)
    assert session.frame() is None and session.motion_opacity() == 0.0


def test_nothing_is_looked_up_before_the_artwork_notice(qapp, session):
    asked = []
    session.prefs = UiPrefs(artwork_notice_seen=False, reduce_motion='off')
    session.noticeNeeded.connect(lambda: asked.append(True))
    session.set_track(SOS)
    session.set_details(details(SOS))
    assert asked == [True] and session.fake.requests == []
    session.prefs.artwork_notice_seen = True
    session.apply_prefs(session.prefs)
    assert len(session.fake.requests) == 1


def test_reduced_motion_or_animated_covers_off_keep_the_still_cover(qapp, session):
    for prefs in (UiPrefs(artwork_notice_seen=True, reduce_motion='on'),
                  UiPrefs(artwork_notice_seen=True, reduce_motion='off', animated_artwork=False)):
        session.apply_prefs(prefs)
        session.set_track(SOS)
        session.set_details(details(SOS))
        session.set_track(HMHAS)
        session.set_details(details(HMHAS))
    assert session.fake.requests == []


def test_motion_freezes_while_paused_and_sleeps_while_hidden(qapp, session):
    from PySide6.QtMultimedia import QMediaPlayer
    session.set_track(SOS)
    session.set_details(details(SOS))
    assert pump(qapp, lambda: session.frame() is not None)
    session.set_playing(False)
    assert pump(qapp, lambda: session._player.playbackState() == QMediaPlayer.PlaybackState.PausedState)
    session.prefs.motion_when_paused = 'loop'
    session.set_playing(False)
    assert pump(qapp, lambda: session._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
    session.cover.hide()
    session.views_changed()
    assert session._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
    session.cover.show()
    session.views_changed()
    assert pump(qapp, lambda: session._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)


def test_cover_palette_is_extracted_off_the_ui_thread_for_the_current_song(qapp, session):
    palettes = []
    session.paletteChanged.connect(palettes.append)
    session.set_track(SOS)
    session.set_details(details(SOS, thumbnail=png((200, 40, 40))))
    assert session.still() is not None and session.still_is_current()
    assert pump(qapp, lambda: palettes)
    red = palettes[-1].field
    assert red[0] > red[1] and red[0] > red[2] and not palettes[-1].neutral


def test_a_song_without_a_cover_stops_showing_the_previous_one(qapp, session):
    session.set_track(SOS)
    session.set_details(details(SOS, thumbnail=png((40, 40, 200))))
    session.set_track(HMHAS)
    assert not session.still_is_current()                # the previous cover is not passed off as this one
    for _ in range(3):
        session.set_details(details(HMHAS))
    assert session.still() is None and session.still_is_current()


def test_the_session_never_attaches_audio(qapp, session):
    session.set_track(SOS)
    session.set_details(details(SOS))
    assert pump(qapp, lambda: session._player is not None)
    assert session._player.audioOutput() is None


def test_smart_quality_follows_the_largest_visible_cover(qapp, session):
    assert session.quality() == 'tiny'                        # a 300 px cover decodes the 360 px rendition
    session.cover.artwork_pixels = lambda: 450
    assert session.quality() == 'small'
    session.cover.artwork_pixels = lambda: 700
    assert session.quality() == 'medium'
    session.cover.artwork_pixels = lambda: 1000
    assert session.quality() == 'balanced'
    session.cover.artwork_pixels = lambda: 1800
    assert session.quality() == 'maximum'
    session.prefs.motion_quality = 'balanced'
    assert session.quality() == 'balanced'                    # an explicit choice is kept


def test_a_larger_cover_upgrades_the_rendition_but_never_downgrades(qapp, session):
    session.set_track(SOS)
    session.set_details(details(SOS))
    assert pump(qapp, lambda: session.frame() is not None)
    assert session.fake.requests[-1][1].quality == 'tiny'
    session.cover.artwork_pixels = lambda: 1000
    session.views_changed()
    assert session.fake.requests[-1][1].quality == 'balanced'
    count = len(session.fake.requests)
    session.cover.artwork_pixels = lambda: 300
    session.views_changed()
    session.set_track(SOS_NEXT)
    session.set_details(details(SOS_NEXT))
    assert len(session.fake.requests) == count                # the sharper loop keeps playing


def test_covers_decode_in_software_unless_the_environment_says_otherwise(qapp, session, monkeypatch):
    from spindle.gui import artwork
    monkeypatch.delenv(artwork.HW_DECODING_ENV, raising=False)
    session._player = None
    session._ensure_player()
    import os
    assert os.environ[artwork.HW_DECODING_ENV] == artwork.SOFTWARE_DECODING
    monkeypatch.setenv(artwork.HW_DECODING_ENV, 'd3d11va')
    session._player = None
    session._ensure_player()
    assert os.environ[artwork.HW_DECODING_ENV] == 'd3d11va'          # an explicit choice is kept
