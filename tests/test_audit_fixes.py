"""Regression tests for the release audit (Nov 24, 2026): interface fixes and the living atmosphere.

Offscreen, in a throwaway data folder; background services are not started.
The GPU test runs in a separate process on the Windows platform, without
showing any window, and is skipped where no GPU OpenGL context exists.
"""
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from spindle.models import Track

from tests.test_gui_shell import add, pump, window  # noqa: F401  (the shared window fixture)

SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '1', url='https://music.apple.com/us/song/x/1')
SECOND = Track('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, '2', url='https://music.apple.com/us/song/x/2')
ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ interface fixes

def test_picking_a_command_with_enter_runs_it_once(qapp, window):
    calls = []
    field = window.now_page.command
    field.actions['Count me'] = lambda: calls.append(1)
    field.setText('Count me')
    field._run_action('Count me')          # the completer's activated signal
    field.returnPressed.emit()             # the Enter key the completer forwards afterwards
    pump(qapp)
    assert calls == [1]


def test_connect_twitch_never_starts_a_second_client(window, monkeypatch):
    started = []
    import spindle.ui as ui_module

    class FakeClient:
        def __init__(self, *a, **k):          # Stage 1 adds the Channel Points keywords
            self.running = False
            started.append(self)

        async def run(self):
            pass
    monkeypatch.setattr(ui_module, 'TwitchClient', FakeClient)
    window.settings.twitch_client_id = 'abc'
    window.connect_twitch()
    window.connect_twitch()                # a second click while the first is still connecting
    assert len(started) == 1


def test_up_next_animations_end_even_for_rows_never_painted(qapp, window):
    for n in range(14):
        add(window, Track(f'Song {n}', 'Artist', 'Album', 200000, str(100 + n),
                          url=f'https://music.apple.com/x/{n}'), viewer=f'v{n}')
    view = window.now_page.thread
    assert view.effects                    # new rows animate in, most of them below the fold
    for key in view.effects:
        view.effects[key] -= 10            # as if ten seconds have passed without those rows being painted
    view._tick()
    assert not view.effects and not view._timer.isActive()


def test_the_inspector_follows_a_state_change_of_the_same_request(qapp, window):
    rid = add(window, SONG)
    window.show_page('studio')
    pump(qapp)
    assert window.studio_page.inspector.view.key == 'line'
    window.store.mark_queued(rid)
    window.refresh_queue()
    assert window.studio_page.inspector.view.key == 'next'
    assert not window.studio_page.inspector.buttons['wake'].isVisible()


def test_previews_never_call_a_blocked_request_next(window):
    a = add(window, SONG)
    add(window, SECOND, viewer='other')
    token = window.store.claim(a, 'uia2')
    window.store.mark_add_in_flight(a, token, {})
    window.store.quarantine(a, 'Could not read Playing Next.')
    window.refresh_queue()
    assert window.next_view().title == 'Paper Comets'


def test_connect_saves_a_client_id_typed_a_moment_ago(qapp, window, monkeypatch):
    seen = []
    monkeypatch.setattr(window, 'connect_twitch', lambda: seen.append(window.settings.twitch_client_id))
    window.show_page('settings')
    page = window.settings_page
    page.form.client.setText('freshclientid0123456789ab')
    page.form.client.textEdited.emit('freshclientid0123456789ab')
    page._connect()
    assert seen == ['freshclientid0123456789ab']


def test_cover_cache_never_confuses_two_images(qapp, window):
    from PySide6.QtGui import QColor, QImage
    cover = window.now_page.hero.cover
    a = QImage(64, 64, QImage.Format.Format_RGB32)
    a.fill(QColor(255, 0, 0))
    b = QImage(64, 64, QImage.Format.Format_RGB32)
    b.fill(QColor(0, 0, 255))
    window.session._still, window.session._still_key = a, window.session.song_key()
    first = cover._current_pixmap().toImage().pixelColor(5, 5)
    window.session._still = b
    second = cover._current_pixmap().toImage().pixelColor(5, 5)
    assert first.red() > 200 and second.blue() > 200


def test_deleted_compact_windows_leave_no_listeners(qapp, window):
    window.open_mini()
    pump(qapp)
    window.show_dashboard()
    window.set_pref('compact_animation', False)
    pump(qapp)
    from shiboken6 import isValid
    assert all(isValid(v) for v in window.session._views)


def test_a_covered_dashboard_cover_stops_drawing(qapp, window):
    window.open_listen()
    lw = window.listen_window
    lw.setGeometry(window.frameGeometry().adjusted(-20, -20, 20, 20))
    pump(qapp, 0.1)
    window._update_occlusion()
    assert window.now_page.hero.cover.suppressed
    assert window.now_page.hero.cover not in [v for v in window.session._views if v.isVisible()]
    lw.close()
    pump(qapp, 0.1)
    window._update_occlusion()
    assert not window.now_page.hero.cover.suppressed


# ------------------------------------------------------------------ the living atmosphere

def _palette():
    from spindle.gui import theme
    pixels = [(220, 60, 150)] * 900 + [(40, 200, 120)] * 700 + [(20, 20, 40)] * 704   # pink and green, like Wicked
    return theme.extract(pixels)


def test_palette_keeps_distinct_hues_instead_of_averaging_them(qapp):
    from spindle.gui import theme
    ex = _palette()
    hues = [s for s in ex.swatches if s.C > 0.08]
    assert len(hues) >= 2
    pink = max(ex.swatches, key=lambda s: s.rgb[0] - s.rgb[1])
    green = max(ex.swatches, key=lambda s: s.rgb[1] - s.rgb[0])
    assert pink.rgb[0] > 150 and green.rgb[1] > 150          # neither collapsed into brown or grey
    grey = theme.extract([(v, v, v) for v in range(30, 230)] * 12)
    assert all(s.C < 0.02 for s in grey.swatches)             # a monochrome cover gets no invented colour


def test_static_never_moves_and_fluid_drifts_slowly(qapp):
    from PySide6.QtCore import QSize
    from spindle.gui import theme
    from spindle.gui.atmosphere import FieldModel
    ex = _palette()
    tokens = theme.tokens_for(ex, 'fluid')
    size = QSize(1600, 900)
    static = FieldModel(ex, tokens, 'static', 'seed')
    assert static.render(0, size) == static.render(30, size)
    fluid = FieldModel(ex, tokens, 'fluid', 'seed')
    a, b, c = fluid.render(0, size), fluid.render(1 / 30, size), fluid.render(20, size)

    def diff(x, y):
        return sum(abs(x.pixelColor(i, j).red() - y.pixelColor(i, j).red())
                   for i in range(0, x.width(), 8) for j in range(0, x.height(), 8))
    assert diff(a, c) > 0                                    # it moves over time
    assert diff(a, b) <= diff(a, c) / 20                     # but one frame is a tiny step: no flashing


def test_local_scrims_keep_text_readable_on_bright_covers(qapp):
    from spindle.gui import theme
    from spindle.gui.atmosphere import scrim_alpha
    from spindle.gui.atmosphere import FieldModel
    bright = theme.extract([(250, 230, 120)] * 1200 + [(255, 245, 250)] * 1100)
    tokens = theme.tokens_for(bright, 'fluid')
    model = FieldModel(bright, tokens, 'fluid', 'seed')
    colors = [b['color'] for b in model.blobs] + [model.base]      # the colours actually rendered
    alpha = scrim_alpha(tokens, colors)
    worst = max(colors, key=theme.luminance)
    bg = theme.over(tokens.base + (alpha,), worst)
    assert theme.contrast(theme.over(tokens.muted, bg), bg) >= 4.5
    assert theme.contrast(theme.TEXT, bg) >= 7.0


def test_motion_runs_only_while_seen(qapp, window, monkeypatch):
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', False)
    monkeypatch.setenv('SPINDLE_SOFTWARE_MOTION', '1')     # offscreen has no GPU layer; exercise the same timer
    window.open_listen()
    lw = window.listen_window
    pump(qapp, 0.3)
    field = lw.field
    assert field.mode == 'fluid' and field.animated() and field._timer.isActive()
    field.set_occluded(True)
    assert not field._timer.isActive()
    field.set_occluded(False)
    assert field._timer.isActive()
    lw.hide()
    assert not field._timer.isActive() and field._overlay is None     # closed: images released too
    lw.show()
    pump(qapp, 0.3)
    monkeypatch.setattr(MOTION, '_reduced', True)
    window.atmosphere.modesChanged.emit()
    pump(qapp, 0.2)
    assert field.mode == 'static' and not field._timer.isActive()


def test_compact_players_and_off_never_animate(qapp, window, monkeypatch):
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', False)
    window.open_mini()
    pump(qapp, 0.3)
    assert window.mini_window.field.mode == 'static' and not window.mini_window.field._timer.isActive()
    window.show_dashboard()
    window.set_pref('atmosphere', 'off')
    assert window.atmosphere.mode('dashboard') == 'off' and window.atmosphere.mode('compact') == 'off'


def test_without_a_gpu_every_atmosphere_stays_still(qapp, window, monkeypatch):
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', False)
    monkeypatch.delenv('SPINDLE_SOFTWARE_MOTION', raising=False)
    window.set_pref('atmosphere', 'fluid')
    window.open_listen()
    pump(qapp, 0.3)
    for field in (window.field, window.listen_window.field):
        assert field._gpu is None                             # offscreen: no GPU context
        assert not field.animated() and not field._timer.isActive()


GPU_SCRIPT = textwrap.dedent('''
    import os, sys
    os.environ['QT_QPA_PLATFORM'] = 'windows'
    sys.path.insert(0, sys.argv[1])
    from PySide6.QtWidgets import QApplication, QLabel, QWidget
    from PySide6.QtGui import QColor
    app = QApplication([])
    from spindle.gui import theme
    from spindle.gui.atmosphere import Atmosphere, Field, gpu_available
    if not gpu_available():
        print('NO_GPU'); sys.exit(0)
    atmosphere = Atmosphere('fluid', 'fluid')
    pixels = [(220, 60, 150)] * 900 + [(40, 200, 120)] * 700 + [(20, 20, 40)] * 704
    atmosphere.set_album(None, theme.extract(pixels))
    atmosphere._done()
    root = QWidget(); root.resize(480, 270)
    field = Field(atmosphere, root, surface='listen'); field.setGeometry(root.rect())
    label = QLabel('readable', field); label.setGeometry(180, 120, 120, 30)
    label.setStyleSheet('color: white; background: transparent;')
    field._rebuild()
    gpu = root.grab().toImage()
    print('GPU_LAYER', field._gpu is not None)
    field._gpu.hide(); field._gpu.deleteLater(); field._gpu = None
    field._static = None
    soft = root.grab().toImage()
    def mean(img):
        r = g = b = n = 0
        for y in range(0, img.height(), 9):
            for x in range(0, img.width(), 9):
                c = QColor(img.pixel(x, y)); r += c.red(); g += c.green(); b += c.blue(); n += 1
        return r / n, g / n, b / n
    print('MEANS', *[round(v) for v in mean(gpu) + mean(soft)])
''')


def test_gpu_layer_renders_the_same_field_as_the_software_path(tmp_path):
    script = tmp_path / 'gpu_check.py'
    script.write_text(GPU_SCRIPT, encoding='utf-8')
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path))
    env.pop('QT_QPA_PLATFORM', None)
    out = subprocess.run([sys.executable, str(script), str(ROOT)], capture_output=True, text=True, timeout=60,
                         env=env).stdout
    if 'NO_GPU' in out or 'GPU_LAYER' not in out:
        pytest.skip('no GPU OpenGL context on this machine')
    assert 'GPU_LAYER True' in out
    means = [int(v) for v in out.split('MEANS')[1].split()]
    gpu, soft = means[:3], means[3:]
    assert max(gpu) > 25                                       # a real, coloured field, not a black layer
    assert all(abs(x - y) <= 12 for x, y in zip(gpu, soft))    # the same picture either way


def test_a_second_launch_defers_to_the_running_spindle(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui as ui_module
    first = type('App', (), {})()
    assert ui_module._already_running(first) is False      # takes the lock
    monkeypatch.setattr(ui_module, 'SECOND_START_SECONDS', 0)     # no window here that could answer it
    second = type('App', (), {})()
    assert ui_module._already_running(second) is True      # another copy is running: this one would exit
    first._spindle_lock.unlock()


def test_compact_bylines_fit_and_keep_the_requester_visible(qapp, window):
    """A long artist line was clipped mid-letter in the mini and micro players, hiding who asked."""
    import re
    from PySide6.QtGui import QFont, QFontMetrics
    from spindle.gui import data as views, fonts
    long = Track('Defying Gravity', 'Cynthia Erivo, Ariana Grande & Wicked Movie Cast & Orchestra',
                 'Wicked: The Soundtrack', 222000, '9')
    window.attribution_now = views.Attribution('viewer', '@night_owl_gg')
    font = fonts.font('body', 14)
    strong = QFont(font)
    strong.setWeight(QFont.Weight.DemiBold)
    plain, bold = QFontMetrics(font), QFontMetrics(strong)
    # Measured, not assumed: a line where the name fits in its share and the artist cannot.
    width = int(bold.horizontalAdvance('@night_owl_gg') / 0.6) + 8
    assert plain.horizontalAdvance(long.artist) > width
    html = window.byline_html(long, width, font)
    parts = re.findall(r'<span[^>]*>([^<]*)</span>', html)
    artist, who = parts[0].replace('&amp;', '&'), parts[1]
    assert who == '@night_owl_gg'
    assert artist.endswith('…') and len(artist) < len(long.artist)
    assert plain.horizontalAdvance(artist + ' for ') + bold.horizontalAdvance(who) <= width
    # A name too long for its share is shortened too, and the artist still gets the rest.
    window.attribution_now = views.Attribution('viewer', 'a_really_long_display_name_' * 4)
    parts = re.findall(r'<span[^>]*>([^<]*)</span>', window.byline_html(long, width, font))
    assert parts[1].endswith('…') and bold.horizontalAdvance(parts[1]) <= width * 0.6
    # Short lines and the no-font form are unchanged.
    short = Track('Song', 'Mira', 'Album', 1000, '8')
    window.attribution_now = views.Attribution('none')
    assert window.byline_html(short, 10 * plain.horizontalAdvance('Mira'), font).count('Mira') == 1
    assert 'Cast &amp; Orchestra' in window.byline_html(long, width)


def test_a_stalled_cover_read_never_holds_up_song_detection(monkeypatch):
    """The cover image is read inside the now-playing loop; a hung Windows call must time out."""
    import asyncio
    from spindle import apple_media

    class Stalled:
        def open_read_async(self):
            return asyncio.get_running_loop().create_future()     # never completes

    class Props:
        thumbnail = Stalled()

    class NoCover:
        thumbnail = None

    monkeypatch.setattr(apple_media, 'THUMBNAIL_TIMEOUT', 0.2)
    start = time.monotonic()
    assert asyncio.run(apple_media.read_thumbnail(Props())) is None
    assert time.monotonic() - start < 2
    assert asyncio.run(apple_media.read_thumbnail(NoCover())) is None


@pytest.mark.parametrize('layout', ['editorial', 'centered'])
def test_listen_titles_fit_their_box_in_smaller_windows(qapp, window, layout):
    """A two-line title overflowed its box in a 1280 x 720 Listen window (first line cut off)."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFontMetrics
    window.prefs.listen_layout = layout
    window.update_track(Track('The Wizard and I', 'Cynthia Erivo', 'Wicked: The Soundtrack', 200000, playing=True))
    window.open_listen()
    lw = window.listen_window
    titles = ('The Wizard and I', "we can't be friends (wait for your love)",
              'Defying Gravity (From Wicked: The Soundtrack, Extended Edition with Orchestra and Choir)')
    for title in titles:
        lw.title.setText(title)
        for size in ((1920, 1080), (1280, 720), (900, 560)):
            lw.resize(*size)
            lw.relayout()
            pump(qapp)
            shown = lw.title.text()
            fm = QFontMetrics(lw.title.font())
            need = fm.boundingRect(QRect(0, 0, lw.title.width(), 4000), int(Qt.TextFlag.TextWordWrap), shown)
            assert need.height() <= lw.title.height(), (layout, title, size, need.height(), lw.title.height())
            assert need.height() <= fm.lineSpacing() * 2 + 2
            if shown != title:      # shortened only as a last resort, and never silently
                assert shown.endswith('…') and lw.title.toolTip() == title
                assert lw.title.font().pixelSize() == lw.title.HEIGHT_FLOOR
    # A short title at full HD keeps the full display size. (The test font is as wide as it is tall: a
    # nine-letter word is wider than the box at that size, and shrinks instead of being cut off.)
    lw.title.setText('LIFE')
    lw.resize(1920, 1080)
    lw.relayout()
    if layout == 'editorial':
        assert lw.title.font().pixelSize() == 104


@pytest.mark.parametrize('layout', ['editorial', 'centered'])
def test_listen_keeps_everything_inside_and_apart_at_every_size(qapp, window, layout):
    """At 1280 x 720 the centered column ran off the bottom; at the minimum size Up next covered
    the progress line and a long artist was clipped mid-letter."""
    window.prefs.listen_layout = layout
    add(window, SONG, viewer='lofi_luna')
    long = Track('Defying Gravity', 'Cynthia Erivo, Ariana Grande & Wicked Movie Cast & Orchestra',
                 'Wicked: The Soundtrack (Deluxe Edition, Expanded Anniversary Box)', 200000, playing=True)
    window.update_track(long)
    window.open_listen()
    lw = window.listen_window
    for size in ((1920, 1080), (1600, 900), (1280, 720), (1024, 640), (900, 560)):
        lw.resize(*size)
        lw.relayout()
        pump(qapp)
        bounds = lw.rect()
        for part in (lw.cover, lw.title, lw.artist, lw.album, lw.attribution, lw.progress):
            assert bounds.contains(part.geometry()), (layout, size, part)
        assert lw.cover.geometry().bottom() <= lw.title.geometry().top() or layout == 'editorial'
        if lw.next_box.isVisible():
            for part in (lw.progress, lw.attribution):
                assert not lw.next_box.geometry().intersects(part.geometry()), (layout, size)
        for label, full in ((lw.artist, long.artist), (lw.album, long.album)):
            if label.text() != full:
                assert label.text().endswith('\u2026') and label.toolTip() == full
            assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width()
    lw.resize(1920, 1080)
    lw.relayout()
    pump(qapp)
    assert lw.next_box.isVisible()      # with room, Up next is shown as before
