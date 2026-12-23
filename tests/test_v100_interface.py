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


# ------------------------------------------------------------------------ D-11: long songs in Studio

def studio(qapp, w, track, size, requests=()):
    ids = [add(w, t, who) for t, who in requests]
    w.twitch_state = 'connected'
    show(qapp, w, 'studio', size)
    w.update_track(track)
    w.refresh_queue()
    settle(qapp)
    return w.studio_page, ids


@pytest.mark.parametrize('size', [SMALL, (1180, 740), (1280, 800), MEDIUM, LARGE])
@pytest.mark.parametrize('track', [LONG, UNBROKEN, SHORT], ids=['long', 'unbroken', 'short'])
def test_studio_keeps_the_status_strip_and_its_actions_whatever_plays(window, qapp, size, track):
    page, _ = studio(qapp, window, track, size, [(SHORT, 'viewer1')])
    assert window.width() == size[0]                # the song never makes the window wider
    left = page.inspector_scroll.x() if hasattr(page, 'inspector_scroll') else page.width()
    strip = rect_in(page.signals, page)
    assert page.rect().contains(strip) and strip.right() < left
    shown = [item for item in page.signals.items.values() if item.isVisible()]
    assert len(shown) == 2                          # Twitch and delivery, both in words
    for item in shown:
        assert words_width(item.label) <= item.label.width() + 1
        assert strip.contains(rect_in(item, page))
    for b in page.controls_row.findChildren(QPushButton):
        if b.isVisible():
            assert page.rect().contains(rect_in(b, page)) and rect_in(b, page).right() < left, b.text()
            assert b.width() >= b.minimumSizeHint().width(), b.text()
    for label in (page.song, page.song_sub):
        assert_whole(label, page)
        assert rect_in(label, page).right() < strip.left()
    if track is SHORT:
        assert page.song.text() == track.title      # a short title is never the one to give way
    if page.progress.isVisible():
        assert rect_in(page.song, page).right() <= rect_in(page.progress, page).left()
        assert rect_in(page.progress, page).right() <= strip.left()


@pytest.mark.parametrize('track', [LONG, UNBROKEN], ids=['long', 'unbroken'])
def test_a_shortened_studio_title_ends_with_an_ellipsis_and_can_be_read_whole(window, qapp, track):
    page, _ = studio(qapp, window, track, SMALL)
    assert page.song.text() != track.title and page.song.text().endswith('…')
    assert page.song.toolTip() == track.title and page.song.accessibleName() == track.title
    assert track.artist in page.song_sub.accessibleName() and track.artist in page.song_sub.toolTip()
    window.update_track(SHORT)
    settle(qapp)
    assert page.song.text() == SHORT.title and page.song.toolTip() == ''        # nothing is hidden now
    assert page.song.accessibleName() == SHORT.title


def test_a_long_artist_gives_way_before_the_viewer_who_asked(window, qapp):
    page, _ = studio(qapp, window, SHORT, LARGE)
    page.set_song(UNBROKEN, SimpleNamespace(kind='viewer', who='@lofi_luna', detail=''))
    settle(qapp)
    assert '@lofi_luna' in page.song_sub.text() and '…' in page.song_sub.text()
    assert_whole(page.song_sub, page)
    assert page.song_sub.accessibleName() == f'{UNBROKEN.artist} for @lofi_luna'


@pytest.mark.parametrize('size', [SMALL, (1280, 800), MEDIUM, LARGE])
def test_the_inspector_always_shows_the_length_after_the_album(window, qapp, size):
    asked = [(Track('City Lights at Low Tide', 'Juniper Vale', LONG.album, 214_000, '70'), 'viewer1'),
             (Track('Paper Comets', 'Juniper Vale', 'P' * 90, 198_000, '71'), 'v2'),
             (Track('U' * 90, 'A' * 90, LONG.album, 3_725_000, '72'), 'v' * 25),
             (Track('Glasshouse', 'Ren Aoki', '', 61_000, '73'), 'v4'),
             (Track('Undertow', 'Ren Aoki', 'Tides', 61_000, '74'), 'v5')]
    page, ids = studio(qapp, window, SHORT, size, asked)
    panel = page.inspector
    for rid, (track, who) in zip(ids, asked):
        page.select_request(rid)
        settle(qapp)
        length = views.duration_text(track.duration_ms)
        assert length and panel.album.text().endswith(length), panel.album.text()
        for label in (panel.artist, panel.album):
            assert_whole(label, panel)
        assert track.album in panel.album.accessibleName() and length in panel.album.accessibleName()
        assert panel.title.accessibleName() == track.title and panel.artist.accessibleName() == track.artist
        assert ('…' in panel.album.text()) == (panel.album.toolTip() != '')
        # The title and who asked have every line they need, inside the panel.
        for label in (panel.title, panel.who):
            assert panel.rect().contains(rect_in(label, panel)), label.text()[:40]
            need = QLabel.sizeHint(label) if not label.wordWrap() else None
            if need is not None:
                assert need.width() <= label.width() + 1 and need.height() <= label.height() + 1, label.text()[:40]
            else:
                assert QLabel.heightForWidth(label, label.width()) <= label.height() + 1, label.text()[:40]
        assert '@' + who in panel.who.accessibleName()


def test_a_chat_message_or_reason_without_spaces_stays_in_the_inspector(window, qapp):
    page, ids = studio(qapp, window, SHORT, SMALL, [(SHORT, 'viewer1')])
    page.select_request(ids[0])
    settle(qapp)
    panel, before = page.inspector, page.inspector.width()
    link = 'https://music.example/' + 'x' * 400
    panel.chat.setText(f'Chat message: !sr {link}')
    panel.chat.setVisible(True)
    panel.reason.setText('y' * 300)
    panel.reason.setVisible(True)
    settle(qapp)
    assert panel.width() == before
    for label in (panel.chat, panel.reason):
        assert panel.rect().contains(rect_in(label, panel))
    assert link in panel.chat.accessibleName() and link in panel.chat.toolTip()


# ------------------------------------------------------------------------ D-12: Now at the smallest window

def says_sending_is_paused(page):
    """The controls in Now's top row that say sending is paused."""
    out = [page.sending_pill] if page.sending_pill.isVisible() else []
    return out + [item for item in page.signals.items.values() if item.isVisible() and 'paused' in item.message.lower()]


@pytest.mark.parametrize('size', [SMALL, MEDIUM])
def test_a_sending_pause_is_said_once_and_intake_stays_apart(window, qapp, size):
    page = window.now_page
    window.twitch_state = 'connected'
    window.update_track(SHORT)
    show(qapp, window, 'now', size)
    assert page.signals.items['delivery'].isVisible() and says_sending_is_paused(page) == []
    window.set_sending(False)
    window.refresh_queue()
    settle(qapp)
    assert says_sending_is_paused(page) == [page.sending_pill]
    assert page.requests_pill.text() == 'Requests open' and window.settings.requests_enabled is True
    assert 'paused' not in page.signals.accessibleName().lower()        # nor twice for a screen reader
    window.set_intake_open(False)
    settle(qapp)
    assert page.requests_pill.text() == 'Requests paused'
    assert says_sending_is_paused(page) == [page.sending_pill]
    window.set_sending(True)
    settle(qapp)
    assert says_sending_is_paused(page) == [] and page.requests_pill.text() == 'Requests paused'
    assert page.signals.items['delivery'].isVisible()                   # the light is back with its own news
    assert not window.studio_page.signals.items['delivery'].isHidden()


def lines_of(label):
    fm = QFontMetrics(label.font())
    return round((QLabel.heightForWidth(label, label.width()) if label.wordWrap()
                  else QLabel.sizeHint(label).height()) / fm.lineSpacing())


@pytest.mark.parametrize('size', [SMALL, MEDIUM])
@pytest.mark.parametrize('track', [LONG, UNBROKEN], ids=['long', 'unbroken'])
def test_a_long_artist_takes_two_lines_and_leaves_the_title_two(window, qapp, size, track):
    show(qapp, window, 'now', size)
    window.update_track(replace(track, artist=f'{track.artist}, {track.artist} & {track.artist}'))
    settle(qapp)
    hero = window.now_page.hero
    assert lines_of(hero.artist) == 2
    assert lines_of(hero.title) == 2
    for label in (hero.title, hero.artist):
        assert label.height() + 1 >= QFontMetrics(label.font()).height() + QFontMetrics(label.font()).lineSpacing()
        widest = max(QFontMetrics(label.font()).horizontalAdvance(line) for line in label.text().split('\n'))
        assert label.wordWrap() and ' ' in label.text() or widest <= label.width() + 1
        assert hero.rect().contains(rect_in(label, hero))
    assert hero.artist.text().endswith('…') and track.artist in hero.artist.accessibleName()
    assert track.artist in hero.artist.toolTip()


def test_a_message_in_the_artists_place_is_not_shortened(window, qapp):
    show(qapp, window, 'now', SMALL)
    window.update_track(None)
    settle(qapp)
    window.now_page.set_context(twitch='connected', music_problem='Windows media session unavailable: the '
                                'service did not answer.')
    said = ' '.join(window.now_page.hero.artist.text().split())
    assert said.endswith('the service did not answer.') and '…' not in said
    assert lines_of(window.now_page.hero.artist) > 2    # two lines is an artist's limit, not a reason's


@pytest.fixture
def guide(make_window, qapp):  # noqa: F811
    """The setup guide of a new streamer, in the smallest window, with the keyboard in the window."""
    w = make_window(size=SMALL)
    w.show_page('now')
    w.show_setup_guide()
    w.activateWindow()
    until(lambda: w.now_page.guide.isVisible() and w.isActiveWindow())
    settle(qapp)
    return w


def in_view(area, widget):
    """All of the widget's height is in the scroll area, and nothing is shifted sideways."""
    top = widget.mapTo(area.viewport(), QPoint(0, 0)).y()
    return top >= 0 and top + widget.height() <= area.viewport().height() and area.horizontalScrollBar().value() == 0


def tab_until(qapp, check, key=Qt.Key.Key_Tab, most=40):
    """Press Tab (as many times as a person would put up with) until ``check(focused widget)``."""
    seen = []
    for _ in range(most):
        now = QApplication.focusWidget()
        seen.append(now)
        if check(now):
            return seen
        QTest.keyClick(now, key)
        settle(qapp, 2)
    raise AssertionError([type(x).__name__ + ':' + x.accessibleName() for x in seen])


def test_the_guide_says_there_is_more_below_and_stops_saying_so_at_the_end(guide, qapp):
    area = guide.now_page.guide_scroll
    bar = area.verticalScrollBar()
    assert bar.isVisible() and bar.maximum() > 0

    def margin():
        """The card's own colour in its left margin, just above the lower edge (no words there)."""
        image = area.grab().toImage()
        dpr = image.devicePixelRatio()
        return image.pixelColor(int(8 * dpr), int((area.viewport().height() - 20) * dpr))
    faded = margin()
    bar.setValue(bar.maximum())
    settle(qapp)
    plain = margin()
    apart = abs(faded.lightness() - plain.lightness()) + abs(faded.alpha() - plain.alpha())
    assert apart > 8, (faded.getRgb(), plain.getRgb())  # the edge fades only while there is more below
    assert not area.edge.more_below()
    bar.setValue(0)
    assert area.edge.more_below()
    assert area.property('guide') is True           # its bar is drawn stronger than other lists'
    assert 'QScrollArea[guide="true"]' in QApplication.instance().styleSheet() + guide.styleSheet()


def test_the_guide_scrolls_with_the_keyboard_alone(guide, qapp):
    area = guide.now_page.guide_scroll
    bar = area.verticalScrollBar()
    guide.now_page.command.setFocus(Qt.FocusReason.TabFocusReason)
    tab_until(qapp, lambda w: w is area)
    assert area.accessibleName() == 'Setup guide'
    QTest.keyClick(area, Qt.Key.Key_End)
    assert bar.value() == bar.maximum() > 0
    QTest.keyClick(area, Qt.Key.Key_Home)
    assert bar.value() == 0
    QTest.keyClick(area, Qt.Key.Key_Down)
    assert 0 < bar.value()
    QTest.keyClick(area, Qt.Key.Key_PageDown)
    settle(qapp)
    assert bar.value() == bar.maximum() or bar.value() >= bar.pageStep() // 2


def test_the_last_step_is_reached_and_opened_without_a_mouse(guide, qapp):
    page = guide.now_page
    area, card = page.guide_scroll, page.guide
    page.command.setFocus(Qt.FocusReason.TabFocusReason)
    last = list(card.headers.values())[-1]
    seen = tab_until(qapp, lambda w: w is last)
    assert in_view(area, last)
    inside = [w for w in seen if w is not None and card.isAncestorOf(w)]
    assert all(b in inside for b in card.headers.values())
    # Tab reads the card downwards: the open step's own buttons come before the next step.
    tops = [rect_in(w, card).center().y() for w in inside]
    assert tops == sorted(tops), [(w.accessibleName(), t) for w, t in zip(inside, tops)]
    QTest.keyClick(last, Qt.Key.Key_Space)
    until(lambda: card.opened == last.step.key)
    settle(qapp)
    buttons = [b for b in card.bodies[last.step.key].findChildren(QPushButton) if b.isVisible() and b.isEnabled()]
    for b in buttons:
        tab_until(qapp, lambda w, b=b: w is b)
        assert in_view(area, b), b.accessibleName() or b.text()
    tab_until(qapp, lambda w: w is card.close_button, Qt.Key.Key_Backtab)
    assert in_view(area, card.close_button)


def test_focus_that_arrives_from_elsewhere_is_brought_into_view(guide, qapp):
    area = guide.now_page.guide_scroll
    last = list(guide.now_page.guide.headers.values())[-1]
    assert not in_view(area, last)
    last.setFocus(Qt.FocusReason.OtherFocusReason)
    settle(qapp)
    assert in_view(area, last)


def test_the_guide_keeps_the_keyboard_when_a_step_is_rebuilt(guide, qapp):
    card = guide.now_page.guide

    def why():
        return next(b for b in card.bodies['twitch'].findChildren(QPushButton)
                    if b.accessibleName().startswith('Why Spindle needs') and not b.isHidden())
    first = why()
    first.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(first, Qt.Key.Key_Space)
    settle(qapp)
    now = QApplication.focusWidget()
    assert now is why()                             # the same button of the new body, not the rail


# ------------------------------------------------------------------------ D-17: Channel Points and role limits

def test_a_redemption_follows_everyones_limits_and_the_help_says_so(world, monkeypatch):  # noqa: F811
    """A redemption carries no badges, so a VIP or subscriber limit cannot apply to it. The help beside
    those limits says it, in one sentence."""
    from spindle.gui import settings_form
    w = world(prefs=points_settings(max_per_viewer=1, subscriber_max_per_viewer=9, vip_max_per_viewer=9))
    asked, original = [], type(w.prefs).limits_for
    monkeypatch.setattr(type(w.prefs), 'limits_for',
                        lambda self, roles=(): asked.append(tuple(roles)) or original(self, roles))
    admit(w, 'redemption-1')
    assert asked and not any(asked)                 # no role ever reaches the limits
    assert "Channel Points redemptions carry no badges, so they follow everyone's limits." in settings_form.ROLE_NOTE
