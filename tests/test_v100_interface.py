"""1.0.0, stage 3, section B: Activity with nothing to list (D-09) and the owner's own decisions
(D-10), long songs in Studio (D-11), one pause indication, the hero and the setup guide at the
smallest window (D-12), and what the Channel Points help says about role limits (D-17).

Offscreen, in a throwaway profile; background services are not started. Invented songs and viewers.
"""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from spindle.gui import data as views
from spindle.models import Track
from tests.test_gui_shell import window  # noqa: F401  (the shared window fixture)
from tests.test_stage1_rewards import admit, settings as points_settings, world  # noqa: F401
from tests.test_stage2_onboarding import make_window  # noqa: F401  (windows on a fresh profile)

SMALL, MEDIUM, LARGE = (1100, 700), (1440, 900), (1920, 1080)
LONG = Track('Until the Last Ferry Turns Its Lantern Toward the Harbour and Every Window on Lantern Street Goes Dark',
             'The Lantern Street Orchestra and the Harbour Lights Community Choir',
             'Songs for the Night Watch: Collected Recordings, Volume Two (Anniversary Edition)', 754_000, '7',
             playing=True)
UNBROKEN = Track('W' * 90, 'M' * 90, 'Q' * 90, 3_725_000, '8', playing=True)
SHORT = Track('Slow Orbit', 'Mira Okafor', 'Low Tide Choir', 222_000, '9', playing=True)


def settle(qapp, passes=6):
    """Let queued layout work finish: a bounded number of event passes, never a wait for time."""
    for _ in range(passes):
        qapp.sendPostedEvents()
        qapp.processEvents()


def until(check, limit=5000):
    """Run the event loop until ``check()`` holds, for at most ``limit`` ms."""
    loop, tick, deadline = QEventLoop(), QTimer(), QTimer()
    tick.timeout.connect(lambda: loop.quit() if check() else None)
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    tick.start(1)
    deadline.start(limit)
    loop.exec()
    tick.stop()
    assert check(), 'the interface did not get there'


def show(qapp, w, page, size):
    w.resize(*size)
    w.show_page(page)
    until(lambda: w.width() == size[0])
    settle(qapp)


def add(w, track, viewer='viewer1'):
    return w.store.add(track, viewer, viewer, cooldown_seconds=0, max_per_viewer=50, max_queue=500)[0]


def rect_in(widget, page):
    return QRect(widget.mapTo(page, QPoint(0, 0)), widget.size())


def words_width(label):
    """How wide the words shown in a one-line label are (QLabel's own answer, not a subclass's)."""
    return QLabel.sizeHint(label).width()


def assert_whole(label, page):
    """The words shown fit the label, and the label is inside the page: nothing ends mid-letter."""
    assert words_width(label) <= label.width() + 1, (label.text()[:40], words_width(label), label.width())
    assert page.rect().contains(rect_in(label, page)), (label.text()[:40], rect_in(label, page), page.rect())


# ------------------------------------------------------------------------ D-09: Activity with nothing to list

@pytest.mark.parametrize('size', [SMALL, MEDIUM, LARGE])
def test_the_activity_filter_keeps_its_height_with_zero_one_or_many_lines(window, qapp, size):
    page = window.activity_page
    window.entries.clear()
    page.refresh()
    show(qapp, window, 'activity', size)
    natural = page.filter.sizeHint().height()
    tops = []
    for lines in (0, 1, 40):
        while len(window.entries) < lines:
            window.log(f'Received from @viewer{len(window.entries)}: !sr invented song')
        page.refresh()
        settle(qapp)
        assert page.filter.height() == natural, lines
        assert page.empty.isVisible() == (lines == 0) and page.list.isVisible() == (lines > 0)
        tops.append(page.filter.mapTo(page, QPoint(0, 0)).y())
    assert len(set(tops)) == 1                      # the filter does not move as the first line arrives


def test_changing_filters_and_resizing_leave_the_activity_filter_alone(window, qapp):
    page = window.activity_page
    window.entries.clear()
    window.log('Received from @viewer1: !sr invented song')
    page.refresh()
    show(qapp, window, 'activity', LARGE)
    natural = page.filter.sizeHint().height()
    for size in (LARGE, SMALL, MEDIUM):
        window.resize(*size)
        until(lambda: window.width() == size[0])
        for key in ('attention', 'requests', 'owner', 'all', 'delivery'):
            page.filter.buttons[key].click()
            settle(qapp)
            assert page.filter.height() == natural, (size, key)
            if not page.model.rowCount():
                # The spare room is the empty state's, and its words start right under the filter.
                bottom = page.empty.geometry().bottom()
                assert page.height() - bottom < 60, (size, key)
                assert page.empty.y() - page.filter.geometry().bottom() < 40
                assert page.empty.alignment() & Qt.AlignmentFlag.AlignTop


def test_an_activity_row_is_as_tall_as_its_wrapped_sentence(window, qapp):
    """The row was sized by the sentence's length, not by where it wraps: one that just missed a line,
    or broke early at a long word, lost its end."""
    page = window.activity_page
    show(qapp, window, 'activity', SMALL)
    delegate = page.list.itemDelegate()
    room = page.list.viewport().width() - delegate._text_left() - 6
    word = 'm' * 5
    while delegate.fm.horizontalAdvance(word + 'm') < room * 0.6:
        word += 'm'
    window.entries.clear()
    window.log(f'{word} {word} {word}')             # 1.8 lines of letters that need three lines
    page.refresh()
    settle(qapp)
    row = page.list.visualRect(page.model.index(0, 0))
    assert row.height() >= 3 * delegate.fm.lineSpacing() + 10


# ------------------------------------------------------------------------ D-10: the owner's own decisions

def kinds(w):
    return [(message, views.activity_kind(message, kind)) for _when, message, kind in w.entries]


def test_pausing_and_resuming_are_the_owners_decisions(window, qapp):
    window.entries.clear()
    window.set_sending(False)
    window.set_sending(True)
    window.set_intake_open(False)
    window.set_intake_open(True)
    logged = kinds(window)
    assert len(logged) == 4 and [k for _m, k in logged] == ['owner'] * 4, logged
    page = window.activity_page
    show(qapp, window, 'activity', SMALL)
    page.filter.buttons['owner'].click()
    settle(qapp)
    assert page.model.rowCount() == 4
    assert all('Your decision' in page.model.data(page.model.index(i)) for i in range(4))


def test_every_other_owner_action_is_still_told_apart(window, monkeypatch):
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    monkeypatch.setattr(window, 'confirm_retry', lambda v: False)
    ids = [add(window, Track(f'Invented Song {i}', 'Mira Okafor', 'Low Tide', 200_000, str(50 + i)), f'v{i}')
           for i in range(6)]
    for rid in ids[2:4]:
        token = window.store.claim(rid, 'uia2')
        window.store.mark_add_in_flight(rid, token, {})
        window.store.quarantine(rid, 'Playing Next could not be read after Play Next was sent.')
    window.refresh_queue()
    window.entries.clear()
    window.resolve(ids[0], 'played')
    window.resolve(ids[1], 'removed')
    view = {v.id: v for v in window._views}
    window.retry_uncertain(view[ids[2]], ids[2])
    monkeypatch.setattr(window, 'confirm_retry', lambda v: True)
    window.retry_uncertain(view[ids[2]], ids[2])
    window.resolve_uncertain(view[ids[3]], ids[3])
    window.clear_waiting()
    logged = kinds(window)
    assert len(logged) == 6 and {k for _m, k in logged} == {'owner'}, logged


@pytest.mark.parametrize('message', [
    # a viewer's own words, whatever they are
    'Received from @viewer1: !sr sending paused: requests are taken and wait until you resume.',
    'Received from @viewer1: !sr Requests are paused',
    'Received from @viewer1: !sr Cleared 3 waiting requests.',
    # songs named like a decision
    '♫ Request #5 accepted: Cleared Out — The Invented Band.',
    '♫ Request #6 accepted: Requests Are Paused — The Invented Band.',
    # a service asking for a wait, and problems that nobody decided
    'Spotify asked Spindle to wait: sending paused for 30 s.',
    'Automatic delivery error: sending paused: the queue could not be read.',
    'Request #7 changed before your action (now removed). Nothing was done.',
    'Animated cover cache cleared.',
    'No waiting requests to clear.',
    'Enable automatic Apple Music requests in Settings first.',
    'After clearing: Requests are paused',
])
def test_lines_that_only_sound_like_a_decision_are_not_one(window, message):
    window.entries.clear()
    window.log(message)
    [(shown, kind)] = kinds(window)
    assert kind != 'owner', shown


def test_a_kind_that_already_says_more_is_never_replaced():
    """The stored kind is the structured reason: only a neutral one can become the owner's."""
    line = 'Sending paused: requests are taken and wait until you resume.'
    assert views.activity_kind(line, 'info') == 'owner'
    for kind in ('attention', 'request', 'playing', 'twitch'):
        assert views.activity_kind(line, kind) == kind
