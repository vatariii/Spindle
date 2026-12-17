"""Stage 1, workstream A: reliability fixes (F-02 to F-18 where they apply).

Offscreen, in throwaway data folders, with invented songs. Nothing reaches the network, Apple,
Spotify, Twitch or Windows Credential Manager. Waits are driven by events, not long sleeps.
"""
from __future__ import annotations

import threading

import pytest

from spindle.commands import Reply
from test_stage3_ui import apple_window, pump  # noqa: F401  (fixture)


# A1. F-02 / F-18: the request box -------------------------------------------------------------

def _held_engine(w, reply):
    """Replace the engine's handle with one that waits for release, then answers ``reply``."""
    started, release = threading.Event(), threading.Event()

    def handle(*_args, **_kwargs):
        started.set()
        assert release.wait(5)
        return reply
    w.engine.handle = handle
    return started, release


def _wait_for(qapp, predicate, seconds=5.0):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def test_a_saved_request_clears_the_box(apple_window, qapp):
    w = apple_window
    started, release = _held_engine(w, Reply('♫ Request #1 accepted: Slow Orbit — Invented Band.', 1))
    w.query.setText('slow orbit')
    w.add_local()
    assert started.wait(5)
    release.set()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == '' and 'Request #1 accepted' in w.local_feedback.text()


def test_a_refused_request_keeps_the_text_to_fix(apple_window, qapp):
    w = apple_window
    _started, release = _held_engine(w, 'Song requests are currently closed.')   # text with no request saved
    release.set()
    w.query.setText('slow orbit')
    w.add_local()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'slow orbit'


def test_a_reply_mentioning_pending_does_not_clear_the_box(apple_window, qapp):
    """0.9.0 cleared the box whenever the reply's text contained 'pending'."""
    w = apple_window
    _started, release = _held_engine(w, 'You have too many pending requests.')
    release.set()
    w.query.setText('slow orbit')
    w.add_local()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'slow orbit'


def test_text_typed_while_searching_is_kept_when_the_first_request_is_saved(apple_window, qapp):
    w = apple_window
    started, release = _held_engine(w, Reply('♫ Request #2 accepted: Slow Orbit — Invented Band.', 2))
    w.query.setText('slow orbit')
    w.add_local()
    assert started.wait(5)
    w.query.setText('paper comets')                  # the next one, typed while the first searches
    w.add_local()                                     # Enter while busy: ignored, not a second search
    release.set()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'paper comets'


def test_an_earlier_message_timer_never_hides_a_newer_message(apple_window, qapp):
    w = apple_window
    w.LOCAL_FEEDBACK_MS = 150
    w._show_local_feedback('first')
    pump(qapp, 0.1)
    w._show_local_feedback('second')
    pump(qapp, 0.1)                                   # past the first message's 150 ms
    assert w.local_feedback.isVisible() and w.local_feedback.text() == 'second'
    assert _wait_for(qapp, lambda: not w.local_feedback.isVisible(), 2)


def test_reply_is_plain_text_everywhere_else():
    reply = Reply('♫ Request #7 accepted.', 7)
    assert reply == '♫ Request #7 accepted.' and isinstance(reply, str) and reply.request_id == 7
    assert reply[:3] == '♫ R' and Reply('x').request_id is None


# A2. F-06: a refused switch keeps saying why ------------------------------------------------

from test_v090_spotify import spotify_window  # noqa: E402,F401  (fixture)


def test_a_refused_switch_keeps_its_reason_until_the_state_changes(spotify_window):
    w, made, pump = spotify_window
    music, section = w.music, w.settings_page.music_section
    music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(threading.Event())
    assert music.switch_to('spotify')[0]
    made['api'].fail_next('lost_after_write')
    made['api'].fail_next('read_failed', times=50)            # the add's result cannot be checked yet
    w.engine.handle('ada', 'ada', '!sr copper rain')
    w.auto_queue.run_once()
    w.confirm = lambda *a, **k: True
    section._choose('apple_music')
    reason = section.note.text()
    assert reason and not section.note.isHidden() and w._active_session().is_spotify
    assert reason == music.switch_summary('apple_music')
    w._music_changed()                                         # later refreshes (sign-in state, timers…)
    section.refresh()
    pump()
    assert section.note.text() == reason                       # 0.9.0 replaced it with the state line
    stuck = w.store.active('spotify')[0]
    w.resolve_uncertain(w._view_for(stuck.id), stuck.id)       # the streamer marks it resolved
    section.refresh()
    assert section.note.text() != reason                       # the reason no longer applies
    assert music.switch_to('apple_music')[0]


# A2. F-03: Studio at the minimum window size -------------------------------------------------

from spindle.gui import studio  # noqa: E402


@pytest.mark.parametrize('width', [444, 520, 572, 640, 700, 800, 900, 1200, 1600])
def test_status_always_fits_in_the_table(width):
    cols = {name: (x, w) for name, x, w in studio._columns(width)}
    x, w = cols['Status']
    assert w >= studio.MIN_WIDTH['Status'] and x + w <= width - 12 + 1
    assert cols['Song'][1] >= studio.MIN_WIDTH['Song']
    assert cols['Requested by'][1] >= studio.MIN_WIDTH['Requested by']
    positions = [x for _n, x, _w in studio._columns(width)]
    assert positions == sorted(positions)


def test_length_gives_way_first_and_comes_back_when_wide():
    narrow = {name: w for name, _x, w in studio._columns(572)}
    wide = {name: w for name, _x, w in studio._columns(1200)}
    assert narrow['Length'] == 0 and wide['Length'] == 64
    # unchanged where there is room (Stage 2: Status is at least wide enough for every short status
    # in the font in use, which only the wide offscreen fallback font pushes past 230)
    assert wide['Status'] == max(230, studio._status_floor()) and wide['Requested by'] == 150


def test_two_lines_never_more(qapp):
    from PySide6.QtGui import QFontMetrics
    from spindle.gui import fonts
    fm = QFontMetrics(fonts.font('small'))
    long = 'Spindle checked the queue in Apple Music and found the request waiting behind ' * 6
    fitted = studio.two_lines(fm, long, 220)
    assert fitted.count('\n') == 1 and fitted.endswith('…')
    assert all(fm.horizontalAdvance(line) <= 220 for line in fitted.split('\n'))
    assert studio.two_lines(fm, 'Added.', 220) == 'Added.'


def test_studio_at_1100_by_700_keeps_status_and_delivery_readable(apple_window, qapp):
    w = apple_window
    long = ('Checked Apple Music Up Next: the request is still behind two songs the streamer queued '
            'earlier, so Spindle waits and checks again shortly; nothing was sent twice. ') * 2
    w.delivery_log[:] = [('21:0%d' % i, long, 'attention' if i == 0 else 'info') for i in range(5)]
    w.resize(1100, 700)
    w.rail.select('studio')
    pump(qapp, 0.2)
    page = w.studio_page
    page.refresh()
    pump(qapp, 0.2)
    table = page.table
    cols = {name: (x, wd) for name, x, wd in studio._columns(table.viewport().width())}
    assert cols['Status'][0] + cols['Status'][1] <= table.viewport().width()
    rows = [r for r in page.step_rows if r.isVisibleTo(page)]
    assert len(rows) == 5
    for row in rows:
        assert row.message.text().count('\n') <= 1 and row.message.toolTip() == long
    tops = [r.mapTo(page.delivery_scroll.widget(), r.rect().topLeft()).y() for r in rows]
    bottoms = [t + r.height() for t, r in zip(tops, rows)]
    assert all(b <= t2 for b, t2 in zip(bottoms, tops[1:]))           # stacked, never overlapping
    before = [id(r) for r in page.step_rows]
    w.delivery_log[0] = ('21:09', 'Added to Apple Music Up Next.', 'confirmed')
    page.refresh()
    assert [id(r) for r in page.step_rows] == before                    # reused, not rebuilt
    assert page.step_rows[0].message.full() == 'Added to Apple Music Up Next.'


# --- F-12: a Spotify request opens only its own canonical track page --------------------------------------

from types import SimpleNamespace  # noqa: E402

from spindle.gui import data as views  # noqa: E402

GOOD_ID = '4uLU6hMCjMI75M1A2tKUQC'


def test_only_a_canonical_spotify_track_page_is_built():
    assert views.spotify_track_link(GOOD_ID) == f'https://open.spotify.com/track/{GOOD_ID}'
    for bad in ('', None, 'short', GOOD_ID + 'x', '4uLU6hMCjMI75M1A2tKU/C', '4uLU6hMCjMI75M1A2tKU.C',
                '../../../evil1234567890'):
        assert views.spotify_track_link(bad) == ''
    # A stored URL is never trusted for Spotify: the link is built from the ID alone.
    assert views.safe_link('spotify', GOOD_ID, 'https://evil.example/') == f'https://open.spotify.com/track/{GOOD_ID}'
    assert views.safe_link('spotify', 'nope', 'https://open.spotify.com/track/' + GOOD_ID) == ''
    assert views.safe_link('apple_music', '1', 'https://music.apple.com/us/song/x/1') == \
        'https://music.apple.com/us/song/x/1'
    assert views.safe_link('apple_music', '1', 'https://open.spotify.com/track/' + GOOD_ID) == ''
    assert views.safe_link('youtube', GOOD_ID, '') == ''


def test_the_open_action_names_the_requests_own_player():
    spotify = SimpleNamespace(provider='spotify', phase='')
    apple = SimpleNamespace(provider='apple_music', phase='')
    assert views.action_text(spotify, 'open')[1] == 'Open in Spotify'
    assert views.action_text(apple, 'open')[1] == 'Open in Apple Music'


def test_the_window_opens_nothing_but_the_two_kinds_of_link(apple_window, monkeypatch):
    from spindle import ui
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, 'openUrl', lambda url: opened.append(url.toString()))
    w = apple_window
    for url in ('https://evil.example/', 'file:///C:/Windows/system32/calc.exe', 'spotify:track:' + GOOD_ID,
                'https://open.spotify.com/track/' + GOOD_ID + '?si=x', 'https://open.spotify.com/user/abc',
                'http://music.apple.com/us/song/x/1'):
        w.open_url(url)
    assert opened == []
    w.open_url('https://open.spotify.com/track/' + GOOD_ID)
    w.open_url('https://music.apple.com/us/song/x/1')
    assert opened == ['https://open.spotify.com/track/' + GOOD_ID, 'https://music.apple.com/us/song/x/1']
