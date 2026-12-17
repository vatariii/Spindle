"""Stage 2 evidence: defects the offscreen evidence renders showed, kept fixed.

Offscreen, in a throwaway profile; background services are not started. Invented text only.
"""
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)


def test_activity_rows_are_measured_again_when_the_window_narrows(qapp, window):
    """A line that fits on one row at 1440 wraps at 1100: its row grows, so the wrapped words never
    run over the separator and the next row (seen in the 1100x700 Activity render)."""
    window.resize(1440, 900)
    window.show_page('activity')
    pump(qapp, 0.2)
    window.log('Received from @viewer1: !sr invented song')
    window.log('Requests are paused: new requests in chat are refused. Waiting requests still go out.')
    window.log('Received from @viewer2: !sr another invented song')
    pump(qapp, 0.4)
    page = window.activity_page
    model, view = page.model, page.list
    row = next(r for r in range(model.rowCount()) if 'Requests are paused' in model.data(model.index(r)))
    wide = view.visualRect(model.index(row)).height()
    window.resize(1100, 700)
    pump(qapp, 0.4)
    index = model.index(row)
    needed = view.itemDelegate().sizeHint(None, index)
    assert needed.height() > wide, 'the line should need a second row at 1100 wide'
    assert view.visualRect(index).height() >= needed.height()
    below = view.visualRect(model.index(row + 1))
    assert below.top() >= view.visualRect(index).bottom()


def test_a_long_album_name_on_now_ends_with_an_ellipsis_not_cut_mid_letter(qapp, window):
    """The Now hero's album line is one line: too long for the column, it is elided, with the full
    name as the tooltip and accessible name (it was clipped mid-letter in the long-title render)."""
    from spindle.models import Track
    album = 'Songs for the Night Watch: Collected Recordings, Volume Two (Anniversary Edition)'
    song = Track('Invented Long Song', 'Invented Artist', album, 222000, '77', playing=True)
    window.resize(1100, 700)
    window.show_page('now')
    window.update_track(song)
    pump(qapp, 0.3)
    hero = window.now_page.hero
    label = hero.album
    shown = label.text()
    assert shown != album and shown.endswith('…')
    assert label.fontMetrics().horizontalAdvance(shown) <= hero.block.width()
    assert label.toolTip() == album and label.accessibleName() == album
    window.resize(1440, 900)
    pump(qapp, 0.3)
    assert label.fontMetrics().horizontalAdvance(label.text()) <= hero.block.width()
    window.update_track(Track('Short', 'Invented Artist', 'Short Album', 200000, '78', playing=True))
    pump(qapp, 0.2)
    assert label.text() == 'Short Album' and label.toolTip() == ''


def test_the_setup_guide_scrolls_at_the_minimum_size_instead_of_being_cut(qapp, window):
    """At 1100x700 Now's right column cannot give the setup guide all the height its open step
    needs; the card keeps its full height inside its own scroll area, so no button is cut off
    (the first-run render showed "Twitch developer console" cut and "Skip for now" hidden)."""
    window.resize(1100, 700)
    window.show_page('now')
    window.show_setup_guide()
    pump(qapp, 0.4)
    page = window.now_page
    card, scroll = page.guide, page.guide_scroll
    assert card.isVisible() and scroll.isVisible()
    assert card.height() >= card.heightForWidth(card.width())         # never squeezed
    bar = scroll.verticalScrollBar()
    if scroll.viewport().height() < card.height():
        assert bar.maximum() > 0                                      # the rest is a scroll away
    window.resize(1440, 900)
    pump(qapp, 0.4)
    assert scroll.viewport().height() >= card.heightForWidth(card.width()) - 1   # room: no scrolling
    card.close_button.click()
    pump(qapp, 0.2)
    assert not scroll.isVisible()


def test_the_inspector_scrolls_at_the_minimum_size_instead_of_drawing_over_itself(qapp, window):
    """At 1100x700 the request journey, the points line and the actions need more height than the
    Inspector's column has; they keep their own heights and scroll (the Studio render showed the
    journey drawn over the Channel Points line)."""
    from tests.test_stage2_studio import studio_with
    ids, page = studio_with(window, qapp, 4, size=(1100, 700))
    assert page.select_request(ids[1])
    pump(qapp, 0.3)
    ins = page.inspector
    assert ins.height() >= ins.minimumSizeHint().height()
    journey = ins.journey
    assert journey.height() >= journey.minimumHeight()
    widgets = [w for w in (ins.journey, ins.points_line, ins.reason_title, ins.reason, ins.actions_title)
               if w.isVisible()]
    for upper, lower in zip(widgets, widgets[1:]):
        assert upper.geometry().bottom() < lower.geometry().top()
    ins.setVisible(False)                 # Channel Points shows in its place: the scroll area goes too
    pump(qapp, 0.1)
    assert page.inspector_scroll.isHidden()
    ins.setVisible(True)
    pump(qapp, 0.1)
    assert not page.inspector_scroll.isHidden()
