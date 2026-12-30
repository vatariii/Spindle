"""Stage 2, B3 / B6 / D2: the Studio as the request-management surface, Activity and Stats, and
redraws coalesced under chat load.

Offscreen, in a throwaway profile; background services are not started. Invented songs and viewers.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QFontMetrics

from spindle.gui import data as views
from spindle.gui import fonts, studio
from spindle.models import Track
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)


def track(i, title=None):
    return Track(title or f'Invented Song {i}', f'Invented Artist {i}', 'Invented Album', 180_000 + i * 1000,
                 str(5000 + i), url=f'https://music.apple.com/us/song/x/{5000 + i}')


def add(window, i, viewer=None, title=None):
    viewer = viewer or f'viewer{i}'
    request_id, _ = window.store.add(track(i, title), viewer, viewer, cooldown_seconds=0, max_per_viewer=50,
                                     max_queue=500)
    return request_id


def studio_with(window, qapp, n, size=(1440, 900)):
    ids = [add(window, i) for i in range(n)]
    window.resize(*size)
    window.show_page('studio')
    window.refresh_queue()
    pump(qapp, 0.15)
    return ids, window.studio_page


# ------------------------------------------------------------------ pure helpers

def test_diff_rows_removes_and_inserts_without_reordering():
    assert views.diff_rows([1, 2, 3], [1, 2, 3]) == ([], [])
    assert views.diff_rows([1, 2, 3, 4], [1, 3, 5]) == ([3, 1], [2])
    assert views.diff_rows([], [7, 8]) == ([], [0, 1])
    assert views.diff_rows([1, 2], [2, 1]) is None                 # a reorder: the caller resets
    assert views.diff_rows([1, 1], [1]) is None                    # keys must be unique
    assert views.runs([5, 1, 2, 3, 7]) == [(1, 3), (5, 5), (7, 7)]


@pytest.mark.parametrize('width', [444, 520, 562, 640, 760, 900, 1200, 1600])
def test_every_short_status_fits_the_status_column(qapp, width):
    cols = {name: (x, w) for name, x, w in studio._columns(width)}
    x, w = cols['Status']
    assert x + w <= width - 12 + 1 and w >= studio.MIN_WIDTH['Status']
    fm = QFontMetrics(fonts.font('small'))
    room = w - 20 - 8                                               # beside the status icon
    floor = studio._status_floor()
    # Wherever the table has room for the measured floor (every width from the 1100 px window's
    # table up, in Windows' fonts; the wider offscreen fallback font needs a little more).
    if width - 24 - 34 - studio.MIN_WIDTH['Song'] - studio.MIN_WIDTH['Requested by'] < floor:
        return
    for short in studio.SHORT_STATUSES:
        assert fm.horizontalAdvance(short) <= room, (width, short)
    v = SimpleNamespace(key='look', label='Needs a look: check Playing Next, then mark it played or resolved',
                        short='Needs a look')
    shown = studio.status_text(fm, v, room)
    assert shown in (v.label, v.short) and fm.horizontalAdvance(shown) <= room


def test_filters_follow_source_and_status():
    def view(i, who, key):
        return SimpleNamespace(id=i, who=who, key=key)
    rows = [view(1, '@a', 'next'), view(2, 'you', 'line'), view(3, '@b', 'placing'), view(4, '@c', 'line')]
    assert [v.id for v in views.filter_requests(rows, 'chat')] == [1, 3, 4]
    assert [v.id for v in views.filter_requests(rows, 'local')] == [2]
    assert [v.id for v in views.filter_requests(rows, 'points', points_ids=frozenset({4}))] == [4]
    assert views.filter_requests(rows, 'points', points_ids=None) == []    # unreadable ledger: no guessing
    assert [v.id for v in views.filter_requests(rows, 'chat', 'waiting', frozenset({4}))] == []
    assert [v.id for v in views.filter_requests(rows, 'all', 'sending')] == [3]
    assert [v.id for v in views.filter_requests(rows, 'all', 'in_player')] == [1]


def test_empty_states_say_why():
    assert 'requests are paused' in views.studio_empty_text('next', intake_open=False)
    assert 'Sending is paused' in views.studio_empty_text('next', sending_on=False)
    assert views.studio_empty_text('next', query='zz', tab_has_rows=True) == 'No requests match “zz”.'
    text = views.studio_empty_text('next', source='points', tab_has_rows=True, filtered_has_rows=False)
    assert 'from Channel Points' in text and 'Show everything' in text
    assert 'Nothing needs a look' in views.studio_empty_text('look')


def test_activity_tells_decisions_from_what_spindle_saw():
    assert views.activity_kind('Request #4 marked played.', 'info') == 'owner'
    assert views.activity_kind('Cleared 2 waiting requests.', 'info') == 'owner'
    assert views.activity_kind('Request #2 is next in Apple Music. Play Next was confirmed.', 'confirmed') == 'confirmed'
    assert views.activity_matches('owner', 'owner') and not views.activity_matches('owner', 'confirmed')
    assert views.activity_matches('delivery', 'accepted') and views.activity_matches('delivery', 'playing')


def test_stats_groups_never_show_unknown_as_zero():
    unread = views.Stats('This session', available=False)
    groups = dict((title, cells) for title, cells in views.stats_groups(unread, 'Apple Music', 'apple_music'))
    assert all(value is None for cells in groups.values() for _k, value, _c in cells)
    zero = views.Stats('This session')
    groups = dict(views.stats_groups(zero, 'Apple Music', 'apple_music'))
    assert [v for _k, v, _c in groups['Delivery']] == [0]
    spotify = dict(views.stats_groups(zero, 'Spotify', 'spotify'))
    confirmed = [c for c in spotify['Delivery'] if c[0] == 'confirmed'][0]
    assert confirmed[1] is None and 'not available' in confirmed[2]     # cannot be known: not zero
    assert views.number_text(None) == '—' and views.number_text(0) == '0'


def test_provider_health_names_stale_and_recent_problems():
    from spindle.gui.provider_health import describe
    session = SimpleNamespace(profile=SimpleNamespace(display_name='Synthetic', placement='append'))
    now = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)
    old = (now - timedelta(minutes=15)).isoformat()
    report = describe(session, {'device': 'active', 'last_success': {'queue_read': old, 'playback_read': old}},
                      connection='connected', now=now)
    assert report.tone == 'wait' and 'last answer 15 min ago' in report.headline
    assert 'reconnect Synthetic' in report.remedy
    fresh = now.isoformat()
    report = describe(session, {'device': 'active', 'last_success': {'playback_read': fresh},
                                'last_problem': 'uncertain', 'last_problem_at': fresh},
                      connection='connected', now=now)
    assert report.can_deliver and 'Needs a look' in report.remedy
    report = describe(session, {'device': 'active', 'last_success': {'playback_read': fresh}},
                      connection='connected', now=now)
    assert report.remedy == 'Nothing to do. Requests go in one at a time.'


def test_provider_health_labels_keep_their_width(qapp, window):
    from spindle.gui.provider_health import ProviderHealthPanel, describe
    panel = ProviderHealthPanel(window.tokens)
    session = SimpleNamespace(profile=SimpleNamespace(display_name='Synthetic', placement='append'))
    panel.show_report(describe(session, {'device': 'none'}, connection='connected'))
    panel.resize(260, 400)
    panel.show()
    pump(qapp)
    grid = panel.layout().itemAt(1).layout()
    for row in range(grid.rowCount()):
        label = grid.itemAtPosition(row, 0).widget()
        assert label.width() >= ProviderHealthPanel.LABEL_WIDTH, label.text()
    panel.close()


# ------------------------------------------------------------------ Studio in the window

@pytest.mark.parametrize('size', [(1100, 700), (1440, 900), (1920, 1080)])
def test_status_is_never_clipped(qapp, window, size):
    ids, page = studio_with(window, qapp, 6, size)
    window.store.mark_queued(ids[0])
    token = window.store.claim(ids[1], 'uia2')
    window.store.mark_add_in_flight(ids[1], token, {})
    window.store.quarantine(ids[1], 'Playing Next could not be read after Play Next was sent.')
    window.refresh_queue()
    pump(qapp, 0.1)
    table = page.table
    width = table.viewport().width()
    cols = {name: (x, w) for name, x, w in studio._columns(width)}
    x, w = cols['Status']
    assert x + w <= width, size
    fm = QFontMetrics(fonts.font('small'))
    for v in page.table.model_.views:
        shown = studio.status_text(fm, v, w - 20 - 8)
        assert shown in (v.short, v.label) or shown.startswith('Waits for'), (size, shown)   # whole, never cut
        assert fm.horizontalAdvance(shown) <= w - 28, (size, shown)
    # The page never runs past the window, and the inspector keeps the length the table may drop.
    assert page.inspector.mapTo(page, page.inspector.rect().topRight()).x() <= page.width()
    assert page.select_request(ids[2])
    pump(qapp)
    assert '3:02' in page.inspector.album.text()


def test_a_status_change_updates_rows_in_place_and_keeps_selection_focus_and_scroll(qapp, window):
    ids, page = studio_with(window, qapp, 24, (1100, 700))
    table = page.table
    model = table.model_
    resets = []
    model.modelReset.connect(lambda: resets.append(1))
    assert page.select_request(ids[15])
    table.setFocus()
    pump(qapp)
    bar = table.verticalScrollBar()
    assert bar.value() > 0
    before = bar.value()
    from PySide6.QtCore import QPoint
    top_id = table.indexAt(QPoint(4, 2)).data(studio.VIEW_ROLE).id
    shown_before = page.inspector.view
    # Another request changes state: drawn in place.
    window.store.mark_queued(ids[0])
    window.refresh_queue()
    pump(qapp)
    assert resets == [] and model.resets == 0
    assert page.inspector.view.id == ids[15] and page.inspector.view == shown_before
    assert table.hasFocus() and bar.value() == before
    # A request above the screen leaves the list: the rows on screen stay where they were.
    window.store.owner_remove(ids[1])
    window.refresh_queue()
    pump(qapp)
    assert resets == []
    assert table.currentIndex().data(studio.VIEW_ROLE).id == ids[15]
    assert table.indexAt(QPoint(4, 2)).data(studio.VIEW_ROLE).id == top_id
    # A new request arrives: inserted, not reset.
    add(window, 99)
    window.refresh_queue()
    pump(qapp)
    assert resets == [] and model.rowCount() == 24
    assert table.currentIndex().data(studio.VIEW_ROLE).id == ids[15]


def test_when_the_selected_request_leaves_the_next_one_is_selected(qapp, window):
    ids, page = studio_with(window, qapp, 5)
    assert page.select_request(ids[2])
    pump(qapp)
    window.store.owner_remove(ids[2])
    window.refresh_queue()
    pump(qapp)
    assert page.inspector.view.id == ids[3]
    assert page.table.model_.resets == 0


def test_source_and_status_filters_in_the_studio(qapp, window):
    ids, page = studio_with(window, qapp, 4)
    local, _ = window.store.add(track(50), 'local', 'you', cooldown_seconds=0)
    window.store.mark_queued(ids[0])
    # One request linked to a Channel Points redemption in the ledger (invented ids).
    now = datetime.now(timezone.utc).isoformat()
    window.store.conn.execute(
        'INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, request_id, created_at, '
        'updated_at) VALUES (?,?,?,?,?,?)', ('b-test', 'r-test', 'x-test', ids[3], now, now))
    window.store.conn.commit()
    window.refresh_queue()
    pump(qapp)
    shown = lambda: [v.id for v in page.table.model_.views]  # noqa: E731
    page.set_filters(source='local')
    assert shown() == [local] and page.filter_button.text() == 'Filter: Added by you'
    page.set_filters(source='points')
    assert shown() == [ids[3]]
    page.set_filters(source='chat')
    assert shown() == ids[:3]
    page.set_filters(source='all', status='in_player')
    assert shown() == [ids[0]]
    page.set_filters(status='waiting', source='points')
    assert shown() == [ids[3]]
    page.set_filters(source='local', status='in_player')
    assert shown() == [] and 'Show everything' in page.empty.text() and page.empty.isVisible()
    page._fill_filter_menu()
    labels = [a.text() for a in page.filter_menu.actions() if not a.isSeparator()]
    assert 'Channel Points' in labels and 'In Apple Music' in labels and 'Show everything' in labels
    page.set_filters(source='all', status='all')
    assert len(shown()) == 5 and page.filter_button.text() == 'Filter'


def test_channel_points_is_offered_only_when_the_ledger_can_be_read(qapp, window, monkeypatch):
    ids, page = studio_with(window, qapp, 2)
    monkeypatch.setattr(window.history, 'points_request_ids', lambda request_ids=None: None)
    page._fill_filter_menu()
    assert 'Channel Points' not in [a.text() for a in page.filter_menu.actions()]


def test_empty_studio_says_why(qapp, window):
    window.show_page('studio')
    window.set_intake_open(False)
    pump(qapp)
    page = window.studio_page
    assert page.empty.isVisible() and 'requests are paused' in page.empty.text()
    window.set_intake_open(True)
    pump(qapp)
    assert 'Viewers can type !sr' in page.empty.text()


def test_controls_are_grouped_by_purpose_and_blocklist_opens_settings(qapp, window):
    window.show_page('studio')
    window._update_signals()
    page = window.studio_page
    assert page.sending_state.text() == 'Sending on' and page.sending_state.property('tone') == 'ok'
    page.sending_button.click()
    pump(qapp)
    assert page.sending_state.text() == 'Sending paused' and page.sending_state.property('tone') == 'wait'
    page.sending_button.click()
    assert page.blocklist_button.accessibleName() == 'Open the blocklist in Settings'
    page.blocklist_button.click()
    pump(qapp, 0.1)
    assert window.stack.currentWidget() is window.settings_page
    # No light without words in the Studio's strip: Twitch and delivery only, each with a label.
    assert set(page.signals.items) == {'twitch', 'delivery'}



@pytest.mark.parametrize('size', [(1100, 700), (1920, 1080), (2560, 1440)])
def test_controls_and_delivery_buttons_give_way_instead_of_clipping(qapp, window, size):
    _ids, page = studio_with(window, qapp, 6, size)
    pump(qapp, 0.1)
    # Every control and both Delivery buttons stay inside the page, whatever the font measures.
    for w in (page.intake_button, page.sending_button, page.clear_button, page.blocklist_button,
              page.records_button):
        bottom = w.mapTo(page, w.rect().bottomLeft()).y()
        assert w.isVisible() and bottom <= page.height(), (size, w.accessibleName(), bottom)
    # A control that shows only its icon keeps its spoken name and tooltip; a hidden state word is
    # still said by the button it belongs to.
    assert page.blocklist_button.accessibleName() == 'Open the blocklist in Settings'
    assert page.blocklist_button.toolTip()
    assert page.records_button.accessibleName() == 'Open attempt records' and page.records_button.toolTip()
    assert page.intake_button.accessibleDescription() == page.intake_state.text()
    assert page.intake_button.toolTip().startswith(page.intake_state.text())
    assert page.sending_button.toolTip().startswith(page.sending_state.text())
    # The words step aside only when the row would wrap (the offscreen test font runs wide).
    assert page.intake_state.isVisible() is not page._controls_compact
    assert ('Blocklist' in page.blocklist_button.text()) is not page._controls_compact
    if size == (2560, 1440):    # a wide window shows every word
        assert page.intake_state.isVisible() and page.sending_state.isVisible()
        assert 'Blocklist' in page.blocklist_button.text()
        assert 'attempt records' in page.records_button.text()


def test_clear_waiting_counts_a_partial_race_honestly(qapp, window, monkeypatch):
    ids = [add(window, i) for i in range(4)]

    def confirm_while_things_move(title, body, confirm, detail=''):
        assert 'uncertain' in detail and 'never touched' in detail
        window.store.claim(ids[0], 'uia2')          # the worker starts sending one meanwhile
        window.store.owner_remove(ids[1])           # and another is removed elsewhere
        return True
    monkeypatch.setattr(window, 'confirm', confirm_while_things_move)
    assert window.clear_waiting() == ids[2:]
    message = window.entries[0][1]
    assert message.startswith('Cleared 2 waiting requests.')
    assert '1 had started sending meanwhile and was kept.' in message
    assert '1 had already left the list meanwhile' in message
    assert window.store.delivery_state(ids[0])['status'] == 'verifying'


def test_inspector_gives_the_full_reason(qapp, window):
    ids, page = studio_with(window, qapp, 2)
    window.store.set_aside(ids[0], 'Apple Music search did not show an exact match for this song.')
    window.refresh_queue()
    window.show_studio_tab('look')
    pump(qapp)
    assert page.select_request(ids[0])
    pump(qapp)
    assert page.inspector.reason.isVisible()
    assert 'exact match' in page.inspector.reason.text()
    assert page.inspector.actions_title.isVisible()


# ------------------------------------------------------------------ redraws under chat load

def test_chat_bursts_redraw_the_studio_once_per_pass(qapp, window):
    window.show_page('studio')
    pump(qapp)
    page_before = window.redraw_counts['page']
    status_before = window.redraw_counts['status']
    chat_resets = window.studio_page.chat.model_.resets
    for i in range(60):
        window.log(f'Received from @viewer{i}: !sr invented song {i}')
    for i in range(30):
        window.on_status(f'Automatic queue request #{i} pending; will retry without interrupting the active game.')
    assert window.redraw_counts['page'] == page_before          # nothing drawn while the burst comes in
    pump(qapp)
    assert window.redraw_counts['page'] == page_before + 1
    assert window.redraw_counts['status'] - status_before <= 2  # the status pass, plus one queue redraw at most
    assert window.studio_page.chat.model_.rowCount() == 20
    assert window.studio_page.chat.model_.resets == chat_resets  # rows inserted, never reset


def test_hidden_pages_are_not_redrawn_by_chat(qapp, window, monkeypatch):
    window.show_page('now')
    pump(qapp)
    calls = []
    monkeypatch.setattr(window.studio_page, 'refresh', lambda: calls.append('studio'))
    monkeypatch.setattr(window.activity_page, 'refresh', lambda: calls.append('activity'))
    for i in range(20):
        window.log(f'Received from @viewer{i}: !sr invented {i}')
    pump(qapp)
    assert calls == []


def test_status_strip_never_shows_a_light_without_words(qapp, window):
    signals = window.now_page.signals
    window.resize(1100, 700)
    window.show_page('now')
    for key, msg in (('twitch', 'Twitch chat connected'), ('apple', 'Apple Music ready'),
                     ('delivery', 'Background delivery on')):
        signals.set(key, 'ok', msg)
    pump(qapp)
    for width in (60, 140, 260, 420, 900):
        signals.resize(width, signals.height())
        signals._fit()
        for item in signals.items.values():
            if item.isVisibleTo(signals):
                assert item.label.text().strip() and item.label.isVisibleTo(item), width
        assert all(m in signals.accessibleName() for m in ('Twitch chat connected', 'Background delivery on'))


# ------------------------------------------------------------------ Activity and Stats in the window

def test_activity_labels_each_line_and_filters_decisions(qapp, window):
    window.show_page('activity')
    window.log('Received from @viewer1: !sr invented song')
    window.log('Request #4 marked played.')
    pump(qapp)
    page = window.activity_page
    texts = [page.model.data(page.model.index(r)) for r in range(page.model.rowCount())]
    assert any('Your decision: Request #4 marked played.' in t for t in texts)
    page.filter.buttons['owner'].click()
    pump(qapp)
    assert page.model.rowCount() == 1
    page.filter.buttons['attention'].click()
    pump(qapp)
    assert page.model.rowCount() == 0 and 'Nothing has needed you' in page.empty.text()
    name, value = page.recap_rows['received']
    assert name.text() == "Taken into Spindle's line" and value.text() == '0'


def test_stats_show_zero_and_unavailable_differently(qapp, window, monkeypatch):
    window.show_page('stats')
    pump(qapp)
    page = window.stats_page
    assert page.values['received'].text() == '0' and not page.state_note.isVisible()
    assert page.values['confirmed'].text() == '0'
    assert page.cells['accepted'].isHidden()                       # Apple Music confirms; it never "accepts"
    monkeypatch.setattr(window.history, 'stats',
                        lambda w, since, provider=None: views.Stats(w, provider=provider or '', available=False))
    page.refresh()
    pump(qapp)
    assert page.values['received'].text() == '—' and page.values['confirmed'].text() == '—'
    assert page.state_note.isVisible() and 'not zero' in page.state_note.text()


def test_stats_never_add_providers_together(qapp, window):
    apple_id = add(window, 1)
    window.store.mark_queued(apple_id)
    other, _ = window.store.add(track(2), 'viewer2', 'viewer2', cooldown_seconds=0)
    window.store.conn.execute("UPDATE song_requests SET provider='spotify' WHERE id=?", (other,))
    window.store.conn.commit()
    apple = window.history.stats('All time', None, provider='apple_music')
    spotify = window.history.stats('All time', None, provider='spotify')
    assert (apple.received, spotify.received) == (1, 1)
    assert apple.confirmed == 1 and spotify.confirmed == 0
    assert window.history.providers_with_history() == ['apple_music', 'spotify']
    window.show_page('stats')
    page = window.stats_page
    page.window_choice.buttons['All time'].setChecked(True)
    pump(qapp)
    assert page.provider_holder.isVisible()                        # two providers: a choice, not a sum
    assert page.values['received'].text() == '1' and page.provider == 'apple_music'
