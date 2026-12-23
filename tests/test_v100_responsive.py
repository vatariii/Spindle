"""1.0.0 Stage 3 (D-02): the interface keeps up with a busy chat, and Now is drawn only when it can be seen.

Offscreen, in a throwaway data folder, with invented songs. What must stay current while Now is on no
screen (the lists, the credit, Mini, the export, a deletion) is checked beside what may wait. No sleeps:
the event loop runs until everything queued for it is handled.
"""
from __future__ import annotations

import pytest

from PySide6.QtCore import QEvent, QObject, Qt
from test_v091_privacy import spotify_window  # noqa: F401  (a fixture)
from test_v100_identity import (apple_request, drain, exported, flush, on_spotify, spotify_request,  # noqa: F401
                                window)

from spindle.gui import data as views
from spindle.models import Track
from spindle.queue_store import QueueStore


def ask(w, n, viewer=None):
    """A viewer's request, announced the way chat announces it, and handled."""
    who = viewer or f'viewer{n}'
    rid, _ = w.store.add(Track(f'Song {n}', 'The Lanterns', 'Night Ferry', 200000, str(9000 + n),
                               f'https://music.apple.com/us/song/x/{9000 + n}'), who, who, cooldown_seconds=0)
    w.bus.queue_changed.emit()
    w.log(f'Received from @{who}: !sr song {n}')
    flush(w)
    return rid


def titles(view):
    return [v.title for v in view.model_.views]


class Layouts:
    """How often the lists of Now were laid out."""

    def __init__(self, monkeypatch):
        from spindle.gui.thread import ThreadView
        self.n = 0
        original = ThreadView.doItemsLayout

        def counted(view):
            self.n += 1
            original(view)
        monkeypatch.setattr(ThreadView, 'doItemsLayout', counted)


class FirstFrame(QObject):
    """What Now shows at the moment it is painted for the first time after ``watch``."""

    def __init__(self, w):
        super().__init__()
        self.w, self.seen = w, None
        w.now_page.thread.viewport().installEventFilter(self)
        w.now_page.installEventFilter(self)

    def watch(self):
        self.seen = None

    def eventFilter(self, _obj, event):
        if event.type() == QEvent.Type.Paint and self.seen is None:
            self.seen = shown(self.w)
        return False


def shown(w):
    """The queue as drawn: the rows that have a place, the line over them and the latest activity."""
    page = w.now_page
    view = page.thread
    placed = [v.title for row, v in enumerate(view.model_.views)
              if view.visualRect(view.model_.index(row)).height() > 0]
    return {'rows': placed if not view.isHidden() else [], 'due': getattr(view, '_layout_due', False),
            'moving': len(view.effects), 'summary': page.summary.text(), 'activity': page._activity_lines[0].message}


# ------------------------------------------------------------------ out of sight, and back

def leave_for_studio(w):
    w.show_page('studio')


def back_to_now(w):
    w.show_page('now')


def minimise(w):
    w.showMinimized()


def restore(w):
    w.setWindowState(Qt.WindowState.WindowNoState)      # the taskbar: only the window's state changes


def show_again(w):
    w.show()


def to_mini(w):
    w.open_mini()


def cover_with_listen(w):
    w.open_listen()
    w.listen_window.setGeometry(w.frameGeometry().adjusted(-20, -20, 20, 20))
    w.listen_window.activateWindow()


def close_listen(w):
    w.listen_window.close()


UNSEEN = {'another page': (leave_for_studio, back_to_now), 'minimised': (minimise, restore),
          'the tray, with Mini open': (to_mini, show_again),
          'under Listen': (cover_with_listen, close_listen)}


@pytest.fixture(params=UNSEEN, ids=lambda name: name.replace(' ', '-').replace(',', ''))
def unseen(request, window, monkeypatch):  # noqa: F811
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(type(MOTION), 'reduced', property(lambda self: False))
    leave, back = UNSEEN[request.param]
    ask(window, 1)
    assert drain(lambda: not window.now_page.thread.effects)
    first = FirstFrame(window)
    leave(window)
    flush(window)
    window.redraw_counts.setdefault('now', 0)
    yield window, back, first
    window.now_page.thread.viewport().removeEventFilter(first)
    window.now_page.removeEventFilter(first)


def test_now_is_drawn_once_on_return_and_its_first_frame_is_current(unseen, monkeypatch):
    w, back, first = unseen
    layouts = Layouts(monkeypatch)
    for n in range(2, 8):
        ask(w, n)
    # Six requests, and nothing drawn for nobody (one layout is a list whose own room changed).
    assert layouts.n <= 1
    w.redraw_counts['now'] = 0
    first.watch()
    back(w)
    assert drain(lambda: first.seen is not None)
    assert first.seen == {'rows': [f'Song {n}' for n in range(1, 8)], 'due': False, 'moving': 0,
                          'summary': "7 in Spindle's line", 'activity': first.seen['activity']}
    assert 'viewer7' in first.seen['activity']
    flush(w)
    assert w.redraw_counts['now'] == 1 and shown(w) == first.seen    # and no row had to fade in first
    ask(w, 8)                                                        # and from now on at once again
    assert w.redraw_counts['now'] == 1 and shown(w)['rows'][-1] == 'Song 8'


def test_everything_but_the_drawing_follows_while_now_is_out_of_sight(unseen):
    w, back, _first = unseen
    w.settings.requests_enabled = False
    w.store.mark_queued(w.request_views()[0].id)
    w.update_track(Track('Song 1', 'The Lanterns', 'Night Ferry', 200000, playing=True))
    second = ask(w, 2)
    w.log('Request #2 could not be added.')
    assert [v.title for v in w.request_views()] == ['Song 1', 'Song 2'] == titles(w.now_page.thread)
    assert w.next_view().title == 'Song 1'
    assert w.attribution_now.who == '@viewer1' == w.now_page.hero.attribution.who
    assert w.now_page.requests_pill.accessibleName() == 'Requests paused'
    assert [r['title'] for r in exported(w, True)['state']['queue']][-1] == 'Song 2'
    if w.mini_window is not None and w.mini_window.isVisible():
        assert '@viewer1' in w.mini_window.sub.text()
    w.store.change(second, 'played')
    w.refresh_queue()
    assert titles(w.now_page.thread) == ['Song 1'] and [v.title for v in w.past_views()] == ['Song 2']
    assert w.now_page._earlier_shown[0].title == 'Song 2'


def test_a_change_that_arrives_with_the_return_is_not_lost(unseen):
    """Announced just before the return, and again while the return is being handled."""
    w, back, first = unseen
    ask(w, 2)
    for n in (3, 4):
        w.store.add(Track(f'Song {n}', 'The Lanterns', 'Night Ferry', 200000, str(9000 + n)), f'v{n}', f'v{n}',
                    cooldown_seconds=0)
        w.bus.queue_changed.emit()
        if n == 3:
            back(w)
    w.log('Something else happened.')
    flush(w)
    assert drain(lambda: not w.now_page.thread.effects)
    assert shown(w) == {'rows': ['Song 1', 'Song 2', 'Song 3', 'Song 4'], 'due': False, 'moving': 0,
                        'summary': "4 in Spindle's line", 'activity': 'Something else happened.'}


def test_coming_back_with_nothing_new_draws_nothing(unseen):
    w, back, _first = unseen
    w.refresh_queue()                       # the same queue again counts as a change nobody saw: once
    back(w)
    flush(w)
    drawn = w.redraw_counts['now']
    w.show_page('studio')
    w.show_page('now')
    flush(w)
    assert w.redraw_counts['now'] == drawn


def test_quick_navigation_draws_now_once_per_visit(window):  # noqa: F811
    w = window
    first = FirstFrame(w)
    ask(w, 1)
    w.redraw_counts['now'] = 0
    for n in range(2, 12):
        w.show_page(('studio', 'activity', 'stats', 'settings')[n % 4])
        w.store.add(Track(f'Song {n}', 'The Lanterns', 'Night Ferry', 200000, str(9000 + n)), f'v{n}', f'v{n}',
                    cooldown_seconds=0)
        w.refresh_queue()
        w.refresh_queue()
        first.watch()
        w.show_page('now')                  # no pass of the event loop between: as fast as a key repeats
        assert w.redraw_counts['now'] == n - 1
        assert shown(w)['summary'] == f"{n} in Spindle's line" and not w.now_page.thread._layout_due
    assert drain(lambda: first.seen is not None)
    assert first.seen['rows'] == [f'Song {n}' for n in range(1, 12)]
    w.now_page.thread.viewport().removeEventFilter(first)
    w.now_page.removeEventFilter(first)


def test_now_is_drawn_when_the_dashboard_is_in_front_of_listen(window):  # noqa: F811
    """Listen open over the same place hides Now only while it is in front, and not minimised."""
    w = window
    ask(w, 1)
    cover_with_listen(w)
    flush(w)
    assert not w._now_seen()
    ask(w, 2)
    assert w.now_page.thread._layout_due
    w.activateWindow()
    flush(w)
    assert w._now_seen() and shown(w)['rows'] == ['Song 1', 'Song 2']
    ask(w, 3)
    assert shown(w)['rows'][-1] == 'Song 3'
    w.listen_window.activateWindow()
    flush(w)
    assert not w._now_seen()
    ask(w, 4)
    w.listen_window.showMinimized()
    flush(w)
    assert w._now_seen() and shown(w)['rows'][-1] == 'Song 4'


def test_a_restore_draws_now_when_the_state_changes_not_only_when_the_window_shows(window, monkeypatch):  # noqa: F811
    """Qt says a window was restored in up to two ways, a state change and a show event; either is enough."""
    w = window
    ask(w, 1)
    minimise(w)
    flush(w)
    ask(w, 2)
    assert w.now_page.thread._layout_due
    monkeypatch.setattr(type(w), 'showEvent', lambda self, event: None)
    restore(w)
    flush(w)
    assert not w.now_page.thread._layout_due and shown(w)['summary'] == "2 in Spindle's line"


def test_now_is_painted_before_a_closing_listen_uncovers_it(window):  # noqa: F811
    w = window
    first = FirstFrame(w)
    ask(w, 1)
    cover_with_listen(w)
    flush(w)
    ask(w, 2)
    first.watch()
    w.redraw_counts['now'] = 0
    w.listen_window.close()                 # no pass of the event loop since: what appears is already right
    assert first.seen is not None and first.seen['rows'] == ['Song 1', 'Song 2'] and not first.seen['due']
    flush(w)
    assert w.redraw_counts['now'] == 1 and w._now_seen()
    w.now_page.thread.viewport().removeEventFilter(first)
    w.now_page.removeEventFilter(first)


def test_now_is_painted_before_the_dashboard_is_raised_over_listen(window, monkeypatch):  # noqa: F811
    """Opened from the tray or a compact player while Listen covers it: it comes up as the queue is now."""
    w = window
    first = FirstFrame(w)
    ask(w, 1)
    cover_with_listen(w)
    flush(w)
    ask(w, 2)
    assert w.now_page.thread._layout_due
    first.watch()
    raised = []
    monkeypatch.setattr(w, 'raise_', lambda: raised.append((shown(w)['rows'], shown(w)['summary'], first.seen)))
    w.show_dashboard()
    assert raised and raised[0][:2] == (['Song 1', 'Song 2'], "2 in Spindle's line")
    assert raised[0][2] is not None and raised[0][2]['rows'] == ['Song 1', 'Song 2']
    w.now_page.thread.viewport().removeEventFilter(first)
    w.now_page.removeEventFilter(first)


# ------------------------------------------------------------------ deletion and a switch, out of sight

@pytest.mark.parametrize('how', ('another page', 'minimised'))
def test_a_deletion_clears_now_at_once_while_nobody_sees_it(on_spotify, how):  # noqa: F811
    w, account, _api, gate = on_spotify
    gate.let_go()
    for window_ in (w.listen_window, w.mini_window, w.micro_window):
        window_.close()
    spotify_request(w, account, 'ivor', n=2, played=True)
    spotify_request(w, account, 'bea')
    page = w.now_page
    assert titles(page.thread) == ['Paper Comets'] and '1 accepted by Spotify' == page.summary.text()
    UNSEEN[how][0](w)
    flush(w)
    spotify_request(w, account, 'cleo', n=3)            # waits to be drawn
    w.music.disconnect_and_delete()
    # Before one pass of the event loop: neither list, nor the words over them, nor a place kept for a row.
    assert titles(page.thread) == [] == titles(page.earlier) and page._earlier_shown == []
    assert page.summary.text() == '' and page.thread.isHidden() and page._requests_unseen is None
    assert not page.thread.delegate._wrapped and not page.thread.effects
    assert not w.history._made
    flush(w)
    UNSEEN[how][1](w)
    flush(w)
    assert shown(w)['rows'] == [] and page.hero.attribution.isHidden()


@pytest.mark.parametrize('how', ('another page', 'minimised'))
def test_a_switch_shows_in_now_at_once_while_nobody_sees_it(on_spotify, how):  # noqa: F811
    w, account, _api, gate = on_spotify
    gate.let_go()
    for window_ in (w.listen_window, w.mini_window, w.micro_window):
        window_.close()
    spotify_request(w, account, 'bea')
    apple_request(w, 'anya')
    page = w.now_page
    UNSEEN[how][0](w)
    flush(w)
    assert w.music.switch_to('apple_music')[0]
    assert [(v.title, v.who) for v in page.thread.model_.views] == [('Paper Comets', '@anya')]
    assert page.summary.text().startswith('1 next in Apple Music') and page._requests_unseen is None
    assert not page.thread._layout_due
    assert page.hero.title.text() == 'Nothing playing' and 'Apple Music' in page.hero.artist.full


# ------------------------------------------------------------------ one snapshot of the history

def test_a_redraw_reads_the_history_once_and_credits_no_further_back_than_twenty(window):  # noqa: F811
    w = window
    rids = []
    for n in range(1, 22):
        rid, _ = w.store.add(Track(f'Song {n}', 'The Lanterns', '', 1, str(9000 + n)), f'v{n}', f'v{n}',
                             cooldown_seconds=0)
        w.store.change(rid, 'played')
        rids.append(rid)
    w.update_track(Track('Song 2', 'The Lanterns', '', 1, playing=True))        # the 20th back
    reads = []
    w.history._current().set_trace_callback(lambda sql: reads.append(sql) if 'LIMIT 50' in sql or 'LIMIT 20' in sql
                                            else None)
    w.refresh_queue()
    assert w.attribution_now.who == '@v2' == w.now_page.hero.attribution.who
    w.store.add(Track('Another', 'The Lanterns', '', 1, '9100'), 'x', 'x', cooldown_seconds=0)
    reads.clear()
    w.refresh_queue()
    assert len(reads) == 1 and w.attribution_now.who == '@v2'
    w.update_track(Track('Song 1', 'The Lanterns', '', 1, playing=True))        # the 21st back: too long ago
    assert w.attribution_now.kind == 'none'
    w.refresh_queue()
    assert w.attribution_now.kind == 'none' and w.now_page.hero.attribution.isHidden()


def test_active_requests_are_converted_again_only_when_their_row_changed(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    rids = [store.add(Track(f'S{n}', 'A', '', 1, str(100 + n)), f'v{n}', f'v{n}', cooldown_seconds=0)[0]
            for n in range(6)]
    history = views.History(tmp_path / 'requests.db')
    first = history.active()
    store.mark_queued(rids[1])
    store.change(rids[4], 'removed')
    again = history.active()
    assert again == store.active() and [r.id for r in again] == [r for r in rids if r != rids[4]]
    kept = {r.id: r for r in first}
    assert [r.id for r in again if r is not kept[r.id]] == [rids[1]]
    assert set(history._made) == {r.id for r in again}              # one that left is not remembered
    assert [type(r.clean_requested) for r in again] == [bool] * 5
    assert history.recent() == store._select("status='removed'")
    history.close()
    assert not history._made
    store.close()


# ------------------------------------------------------------------ the thread's rows

def lines_of(n, titles_='Song'):
    return [views.RequestView(i, f'{titles_} {i}', 'The Lanterns', '', f'@v{i}', 'line', "In Spindle's line", 'In line')
            for i in range(n)]


@pytest.fixture
def thread(qapp):
    from spindle.gui.atmosphere import Atmosphere
    from spindle.gui.thread import ThreadView
    atmosphere = Atmosphere('fluid', 'fluid')
    view = ThreadView(lambda: atmosphere.tokens)
    view.resize(380, 400)
    view.show()
    qapp.processEvents()
    yield view
    view.close()
    view.deleteLater()


def test_the_thread_is_laid_out_only_when_a_row_moves(thread, qapp, monkeypatch):
    from dataclasses import replace
    layouts = Layouts(monkeypatch)
    rows = lines_of(200)
    thread.set_views(rows)
    laid_out = layouts.n
    assert laid_out
    thread.set_views(lines_of(200))                         # the queue was read again: the same requests
    assert layouts.n == laid_out
    changed = []
    thread.model_.dataChanged.connect(lambda a, b, *_: changed.append((a.row(), b.row())))
    rows[3] = replace(rows[3], label='Waiting')
    thread.set_views(rows)                                  # other words of the same height: redrawn, not moved
    assert layouts.n == laid_out and changed == [(3, 3)]
    before = thread.visualRect(thread.model_.index(4)).top()
    rows[3] = replace(rows[3], label='In line, goes in when ' + 'a song with a long name ' * 4 + 'starts playing')
    thread.set_views(rows)
    assert layouts.n == laid_out + 1 and thread.visualRect(thread.model_.index(4)).top() > before


def test_a_kept_row_height_is_the_one_measured_afresh(thread, qapp):
    from dataclasses import replace
    from PySide6.QtGui import QFontMetrics
    from spindle.gui import fonts
    from spindle.gui.thread import now_status, status_lines
    words = ("In Spindle's line", 'In line, goes in when Paper Comets starts playing',
             'In line, goes in when ' + 'a very long title ' * 6 + 'starts playing')
    small, song = QFontMetrics(fonts.font('small')), QFontMetrics(fonts.font('song'))
    for width in (300, 380, 520, 380):
        thread.resize(width, 400)
        for shift in range(3):
            rows = [replace(v, label=words[(v.id + shift) % 3]) for v in lines_of(9)]
            thread.set_views(rows)
            qapp.processEvents()                            # painted: the other width it measures for
            for n, v in enumerate(rows):
                room = thread.viewport().width() - thread.delegate._text_left() - 14
                lines = len(status_lines(now_status(v)[1], fonts.font('small'), room))
                text = 10 + song.height() + 1 + small.height() + 2 + lines * small.lineSpacing()
                expected = max(12 + 46 + 12, text + 10) + 4
                assert thread.delegate.sizeHint(None, thread.model_.index(n)).height() == expected
    thread.set_views(lines_of(2))
    assert set(thread.delegate._wrapped) == {0, 1}          # the words of a request that left are not kept


def test_a_new_request_below_the_fold_does_not_redraw_the_rows_on_screen(thread, qapp, monkeypatch):
    from spindle.gui.anim import MOTION
    from spindle.gui.thread import ThreadDelegate
    monkeypatch.setattr(type(MOTION), 'reduced', property(lambda self: False))
    thread.set_views(lines_of(40))
    drain(lambda: not thread.effects)
    thread.set_views(lines_of(41))
    assert (40, 'appear') in thread.effects
    painted = []
    original = ThreadDelegate.paint
    monkeypatch.setattr(ThreadDelegate, 'paint', lambda self, p, o, i: painted.append(i.row()) or original(self, p, o, i))
    qapp.processEvents()                                    # the list itself, once
    painted.clear()
    thread._timer.stop()                                    # the frames are stepped here
    for _ in range(3):
        thread._tick()
        qapp.processEvents()
    assert painted == []
    thread.effects[(2, 'confirm')] = thread.effects.get((40, 'appear')) or 0
    thread.effects[(2, 'confirm')] += 60                    # a row in sight that moves is drawn, frame by frame
    thread._tick()
    qapp.processEvents()
    assert 2 in painted and len(painted) <= 3


class RowsPainted(QObject):
    """The rows a list was asked to paint since ``clear``."""

    def __init__(self, view):
        super().__init__()
        self.view, self.rows = view, set()
        view.viewport().installEventFilter(self)

    def eventFilter(self, _obj, event):
        if event.type() == QEvent.Type.Paint:
            self.rows |= {n for n in range(self.view.model_.rowCount())
                          if event.region().intersects(self.view.visualRect(self.view.model_.index(n)))}
        return False


def test_a_row_is_drawn_once_more_when_its_effect_ends_between_two_frames(thread, monkeypatch):
    """A redraw of the queue that finds the effect over must not leave the row as its last frame had it."""
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(type(MOTION), 'reduced', property(lambda self: False))
    thread.set_views(lines_of(2))
    painted = RowsPainted(thread)
    thread.set_views(lines_of(3))
    thread._timer.stop()                                    # the frames are stepped here
    assert drain(lambda: 2 in painted.rows) and (2, 'appear') in thread.effects
    painted.rows.clear()
    thread.effects[(2, 'appear')] -= 60                     # over, and no frame came since
    thread.set_views(lines_of(3))                           # the queue was read again: the same requests
    assert not thread.effects and not thread._timer.isActive()
    assert drain(lambda: 2 in painted.rows, 2)
    assert 0 not in painted.rows
    thread.viewport().removeEventFilter(painted)


def test_a_pulse_leaves_no_ring_behind_when_motion_is_reduced(thread, monkeypatch):
    from dataclasses import replace
    from spindle.gui.anim import MOTION
    reduced = [False]
    monkeypatch.setattr(type(MOTION), 'reduced', property(lambda self: reduced[0]))
    rows = [replace(v, key='placing') if v.id == 1 else v for v in lines_of(3)]
    painted = RowsPainted(thread)
    thread.set_views(rows)
    assert drain(lambda: thread.pulse_phase > 0 and 1 in painted.rows)
    reduced[0] = True
    thread._timer.stop()
    thread.viewport().repaint()                             # the frame already asked for
    painted.rows.clear()
    thread.set_views(list(rows))                            # the queue was read again: the same requests
    assert not thread._timer.isActive() and thread.pulse_phase == 0
    assert drain(lambda: 1 in painted.rows, 2)
    thread.viewport().removeEventFilter(painted)


def test_forgotten_covers_leave_rows_that_read_the_same(qapp, tmp_path):
    """After a new Spotify sign-in the requests read as before, but the earlier sign-in's covers go."""
    from dataclasses import replace
    from PySide6.QtGui import QColor, QImage
    from spindle.gui.atmosphere import Atmosphere
    from spindle.gui.covers import Thumbs
    from spindle.gui.thread import ThreadView
    red = QImage(8, 8, QImage.Format.Format_RGB32)
    red.fill(QColor(255, 0, 0))
    signed_in = [True]
    thumbs = Thumbs(tmp_path, network=False, local=lambda key: red if signed_in[0] else None)
    atmosphere = Atmosphere('fluid', 'fluid')
    view = ThreadView(lambda: atmosphere.tokens, thumbs)
    view.resize(380, 200)
    rows = [replace(v, art_key='spotify:synthetic', provider='spotify') for v in lines_of(1)]
    painted = RowsPainted(view)
    view.show()
    view.set_views(rows)
    assert drain(lambda: 0 in painted.rows and 'spotify:synthetic' in thumbs._memory)
    signed_in[0] = False
    painted.rows.clear()
    assert thumbs.forget_prefix('spotify:') == 1
    view.set_views(list(rows))
    assert drain(lambda: 0 in painted.rows, 2) and not thumbs._memory
    view.close()
    view.deleteLater()


# ------------------------------------------------------------------ the signals and the controls

def test_signals_told_the_same_are_not_measured_again_until_their_look_changes(window, monkeypatch):  # noqa: F811
    from spindle.gui.studio import StudioPage
    from spindle.gui.widgets import SignalLine
    w = window
    fits = []
    line_fit, head_fit = SignalLine._fit, StudioPage._fit_controls
    monkeypatch.setattr(SignalLine, '_fit', lambda self: fits.append(self) or line_fit(self))
    monkeypatch.setattr(StudioPage, '_fit_controls', lambda self: fits.append(self) or head_fit(self))
    w._update_signals()
    fits.clear()
    w._update_signals()
    assert fits == []
    w.settings.native_queue_enabled = False
    w._update_signals()
    assert w.now_page.signals in fits and w.studio_page in fits
    assert w.now_page.signals.items['delivery'].accessibleName() == 'Sending paused'
    for page in (w.now_page, w.studio_page):
        page.setStyleSheet(page.styleSheet() + '\nQLabel { font-size: 19px; }')
    fits.clear()
    w._update_signals()                                     # the same words, in another size
    assert w.now_page.signals in fits and w.studio_page.signals in fits and w.studio_page in fits


def test_a_breathing_light_rests_when_motion_is_reduced_though_it_is_told_the_same(window):  # noqa: F811
    w = window
    w.set_pref('reduce_motion', 'off')
    w.twitch_state = 'reconnecting'
    w._update_signals()
    lights = [page.signals.items['twitch'].dot for page in (w.now_page, w.studio_page)]
    assert all(light.breathing for light in lights)
    w.set_pref('reduce_motion', 'on')
    w.refresh_queue()
    assert not any(light.breathing or light._timer.isActive() for light in lights)
    w.set_pref('reduce_motion', 'off')
    w.refresh_queue()
    assert all(light.breathing for light in lights)
