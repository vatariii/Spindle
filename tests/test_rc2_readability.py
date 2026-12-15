"""0.8.0rc2 owner smoke-test findings on the Now page and the dashboard's readability.

- A song that is not a request has no "from your own Apple Music" line; a request keeps its credit.
- Up next with nothing waiting is one block: the heading, then the empty state, not a repeated summary.
- On the dashboard every field colour keeps muted text at 4.5:1 and faint text at 3.5:1, even on a
  bright cover in Fluid mode (0.7.0 shaded only the song title, so lists sat on bright colour).
- The dashboard reads one step larger; Listen, Mini and Micro keep their compact sizes.
"""
import time

import pytest

from spindle.gui import fonts, theme
from spindle.gui.atmosphere import FieldModel
from spindle.gui.data import Attribution
from spindle.models import Track

SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '1', url='https://music.apple.com/us/song/x/1')


def pump(app, seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.005)


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    w.resize(1600, 1000)
    w.show()
    pump(qapp)
    yield w
    for child in (w.mini_window, w.micro_window, w.listen_window):
        if child is not None:
            child.close()
    w.session.shutdown()
    w.thumbs.stop()
    if w.tray is not None:
        w.tray.hide()
    w.store.close()
    w.hide()
    w.deleteLater()
    pump(qapp)


def test_a_song_that_is_not_a_request_has_no_attribution_line(qapp, window):
    page = window.now_page
    page.set_song(SONG, Attribution('none', '', 'Not a viewer request'))
    pump(qapp)
    assert not page.hero.attribution.isVisible()
    page.set_song(SONG, Attribution('viewer', '@fan', 'Requested in Twitch chat at 01:10'))
    pump(qapp)
    assert page.hero.attribution.isVisible()
    assert 'requested by' in page.hero.attribution.line.text() and '@fan' in page.hero.attribution.line.text()


def test_up_next_with_nothing_waiting_is_one_block(qapp, window):
    page = window.now_page
    page.set_requests([], [])
    pump(qapp)
    assert page.empty.isVisible() and not page.thread.isVisible()
    assert not page.summary.isVisible()                       # no "Nothing waiting" above "No requests waiting"
    assert page.empty_title.text() == 'No requests waiting'
    # Aligned with the heading: no indent of its own.
    assert page.empty.layout().contentsMargins().left() == 0


def test_up_next_with_requests_shows_the_summary(qapp, window):
    rid = window.store.add(SONG, 'fan', 'fan', cooldown_seconds=0)[0]
    window.refresh_queue()
    pump(qapp)
    page = window.now_page
    assert page.thread.isVisible() and not page.empty.isVisible()
    assert page.summary.isVisible() and page.summary.text()
    assert rid


def _bright_cover():
    # A bright pink cover like the one in the owner's screenshot (made up, no real artwork).
    return theme.extract([(232, 150, 170)] * 900 + [(250, 215, 230)] * 700 + [(214, 120, 150)] * 500
                         + [(120, 40, 50)] * 200)


@pytest.mark.parametrize('mode', ['static', 'subtle', 'cinematic', 'fluid'])
def test_dashboard_field_keeps_secondary_text_readable_on_a_bright_cover(qapp, mode):
    ex = _bright_cover()
    tokens = theme.tokens_for(ex, mode)
    model = FieldModel(ex, tokens, mode, 'seed', text_everywhere=True)
    for color in [b['color'] for b in model.blobs] + [model.base]:
        assert theme.contrast(theme.over(tokens.muted, color), color) >= 4.5
        assert theme.contrast(theme.over(tokens.faint, color), color) >= theme.FAINT_CONTRAST
    assert not model.screen                                   # no blending that brightens past the check


def test_listen_may_still_glow_brighter(qapp):
    ex = _bright_cover()
    tokens = theme.tokens_for(ex, 'fluid')
    listen = FieldModel(ex, tokens, 'fluid', 'seed')
    dashboard = FieldModel(ex, tokens, 'fluid', 'seed', text_everywhere=True)
    brightest = lambda m: max(theme.luminance(b['color']) for b in m.blobs)
    assert brightest(listen) > brightest(dashboard)


def test_secondary_text_is_more_solid_than_0_7_0():
    tokens = theme.tokens_for(_bright_cover(), 'cinematic')
    assert tokens.muted[3] >= 0.76 and tokens.faint[3] >= 0.58


def test_dashboard_reads_larger_and_compact_windows_keep_their_sizes(qapp):
    assert fonts.font('body').pixelSize() == 15 and fonts.font('small').pixelSize() == 14
    assert fonts.font('section').pixelSize() == 20 and fonts.font('number').pixelSize() == 32
    assert fonts.compact('body').pixelSize() == 13 and fonts.compact('small').pixelSize() == 12
    assert fonts.compact('song').pixelSize() == 15 and fonts.compact('caption').pixelSize() == 11


def test_earlier_tonight_rows_fit_their_text(qapp, window):
    delegate = window.now_page.earlier.delegate
    from PySide6.QtGui import QFontMetrics
    needed = 10 + QFontMetrics(fonts.font('song_small')).height() + 1 + QFontMetrics(fonts.font('small')).height()
    assert delegate.past_row_height() >= needed
