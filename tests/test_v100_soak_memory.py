"""1.0.0 four-hour run, memory: the large background in fewer bytes, no Channel Points rows nobody can see,
one short set of SQL texts for the points of a list, and no list of looked-up requests that only grows.

Offscreen, in a throwaway profile. Nothing reaches the network, Twitch or Windows Credential Manager.
"""
import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QImage, QRegion
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from spindle import channel_points as cp
from spindle.channel_points import Redemption
from spindle.gui import points_attention, theme
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)
from tests.test_stage2_points import connected

RGB888 = QImage.Format.Format_RGB888


# ------------------------------------------------------------------ the background

def album(n):
    return theme.extract([(255 - 40 * n, 30 * n, 200)] * 500 + [(20 * n, 200 - 50 * n, 60)] * 500)


def drawn(field):
    dpr = field.devicePixelRatioF()
    image = QImage(field.size() * dpr, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(dpr)
    field.render(image, QPoint(), QRegion(), QWidget.RenderFlag(0))
    return image


def test_the_backgrounds_of_a_fade_take_three_bytes_a_pixel(qapp, window):  # noqa: F811
    """Each is as large as its window, and a fade keeps two of them in every window that is open."""
    window.open_listen()
    pump(qapp, 0.3)
    fields = (window.field, window.listen_window.field)
    for n in (1, 2):                                    # the second one fades from the first
        window.atmosphere.set_album(None, album(n))
    for field in fields:
        assert field._gpu is None
        for image in (field._static, field._previous_static):
            assert image.format() == RGB888
            assert image.sizeInBytes() <= (image.width() * 3 + 3) * image.height()


@pytest.mark.parametrize('mode', ['cinematic', 'fluid', 'static', 'subtle', 'off'])
@pytest.mark.parametrize('surface', ['dashboard', 'listen', 'mini', 'micro'])
def test_the_smaller_background_draws_the_same_pixels(qapp, window, monkeypatch, mode, surface):  # noqa: F811
    from spindle.gui.atmosphere import Field
    made, real = [], Field._composite

    def composite(self, frame, overlay):
        image = real(self, frame, overlay)
        made.append((self, QImage(image)))              # as it was kept before: 32 bits a pixel
        return image
    monkeypatch.setattr(Field, '_composite', composite)
    if surface != 'dashboard':
        getattr(window, f'open_{surface}')()
    field = (window if surface == 'dashboard' else getattr(window, f'{surface}_window')).field
    monkeypatch.setattr(window.atmosphere, 'mode', lambda _surface: mode)
    pump(qapp, 0.2)
    for n in (1, 2):
        window.atmosphere.set_album(None, album(n))
    small = field._previous_static, field._static
    large = [image for owner, image in made if owner is field][-2:]
    assert [i.format() for i in small] == [RGB888] * 2 and [i.format() for i in large] != [RGB888] * 2
    assert all(set(bytes(image.constBits())[3::4]) == {255} for image in large)     # nothing shines through it
    assert large[0] != large[1]
    key = field._key
    for progress in (0.0, 0.07, 0.5, 0.93, 1.0):
        monkeypatch.setattr(window.atmosphere, 'progress', progress)
        for stretched in (False, True):                 # a new size is drawn stretched until it is built
            field._key = ((1, 1), *key[1:]) if stretched else key
            shown = []
            for field._previous_static, field._static in (large, small):
                shown.append(drawn(field))
            assert shown[0] == shown[1], (progress, stretched)


# ------------------------------------------------------------------ Channel Points rows

def case(window, n):  # noqa: F811
    """A redemption that needs the streamer: refused, of a reward Spindle does not manage."""
    ledger = window.points.ledger
    item = Redemption('b-1', 'reward-1', f'case-{n:03}', managed=False, user_id=f'v{n}', user_name=f'fan{n}',
                      user_input=f'song {n}', cost=300, points='external')
    ledger.receive(item)
    ledger.refuse(item.key, 'No song matched that request.')
    return item.key


@pytest.fixture
def section(qapp, window):  # noqa: F811
    window.settings.channel_points_enabled = True
    connected(window)
    window.show_page('studio')
    pump(qapp, 0.1)
    window.refresh_queue()
    return window.studio_page.points_attention


def cases(window, numbers):  # noqa: F811
    keys = [case(window, n) for n in numbers]
    window.points_feed.reload()
    return keys


def gone(window, key):  # noqa: F811
    ledger = window.points.ledger
    assert ledger.dismiss(key, expect_version=ledger.get(key).version)


def shown_keys(section):
    laid_out = [section.case_box.itemAt(i).widget() for i in range(section.case_box.count())]
    assert [w for w in laid_out if w is not None] == section.rows
    return [row.row.key for row in section.rows]


def left_over(section):
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    return section.cases.findChildren(points_attention.CaseRow, options=Qt.FindChildOption.FindDirectChildrenOnly)


def test_no_rows_are_made_while_the_section_is_folded(qapp, window, section, monkeypatch):  # noqa: F811
    made, real = [], points_attention.CaseRow
    monkeypatch.setattr(points_attention, 'CaseRow', lambda *a, **k: made.append(1) or real(*a, **k))
    for n in range(4):
        cases(window, [n])
    assert made == [] and section.rows == [] and section.body.isHidden()
    assert section.count.text() == '4 to look at'
    section.toggle_button.click()
    assert len(made) == 4 and shown_keys(section) == [r.key for r, _ in window.points_feed.items]
    assert not section.body.isHidden() and not section.scroll.isHidden()
    section.toggle_button.click()
    monkeypatch.undo()
    assert section.rows == [] and left_over(section) == []
    assert section.count.text() == '4 to look at'       # folded, the line says what it said


def test_unfolding_shows_what_the_ledger_says_now(qapp, window, section):  # noqa: F811
    keys = cases(window, range(2))
    section.expand()
    assert shown_keys(section) == keys
    section.collapse()
    gone(window, keys[0])
    late = cases(window, [5])
    section.expand()
    assert shown_keys(section) == [keys[1], *late]


def test_the_rows_go_too_when_the_section_does(qapp, window, section):  # noqa: F811
    (key,) = cases(window, [1])
    section.expand()
    window.settings.channel_points_enabled = False
    gone(window, key)
    window.points_feed.reload()
    assert section.isHidden() and not section.expanded and section.rows == [] and left_over(section) == []


def test_folding_takes_the_keyboard_out_of_a_row_before_the_row_goes(qapp, window, section):  # noqa: F811
    """The table folds it when a request is selected. A row that went with the keyboard in it would hand it to
    the next row, and so on down the list, each read out by a screen reader."""
    window.show()
    window.activateWindow()
    cases(window, range(3))
    section.expand()
    pump(qapp)
    button = section.rows[1].buttons['twitch']
    button.setFocus()
    assert QApplication.focusWidget() is button
    moves = []

    def note(_old, new):
        moves.append(new)
    qapp.focusChanged.connect(note)
    try:
        section.collapse()
    finally:
        qapp.focusChanged.disconnect(note)
    assert len(moves) == 1 and moves[0] is QApplication.focusWidget()
    assert moves[0].isVisible() and moves[0].window() is window


def test_an_unchanged_row_stays_and_keeps_the_keyboard(qapp, window, section):  # noqa: F811
    window.show()
    window.activateWindow()
    keys = cases(window, range(3))
    section.expand()
    pump(qapp)
    first, second, third = section.rows
    first.buttons['twitch'].setFocus()
    assert first.buttons['twitch'].hasFocus()
    window.points.ledger.note(keys[1], 'Something new about it.')
    late = cases(window, [9])
    assert shown_keys(section) == [*keys, *late]
    assert section.rows[0] is first and first.buttons['twitch'].hasFocus()
    assert section.rows[1] is not second and section.rows[1].row.version > second.row.version
    assert len(left_over(section)) == 4
    gone(window, keys[0])
    kept = list(section.rows[1:])
    window.points_feed.reload()
    assert section.rows == kept                         # only the one that is done went


def test_tab_and_a_screen_reader_go_down_the_list_after_a_change_in_the_middle(qapp, window, section):  # noqa: F811
    keys = cases(window, range(4))
    section.expand()
    window.points.ledger.note(keys[1], 'Something new about it.')
    cases(window, [7])
    left_over(section)
    children = [w for w in section.cases.children() if isinstance(w, points_attention.CaseRow)]
    assert children == section.rows
    order, at = [], section.toggle_button
    while (at := at.nextInFocusChain()) is not section.toggle_button:
        if isinstance(at, QPushButton) and section.cases.isAncestorOf(at):
            order.append(at)
    assert order == [b for row in section.rows for b in row.buttons.values()]


@pytest.mark.parametrize('saved', [True, False])
def test_a_choice_made_with_the_keyboard_keeps_it_in_the_section(qapp, window, section, monkeypatch, saved):  # noqa: F811
    """The row is made again while its choice is saved. The keyboard went to the first control of the window
    ('go to Now'), where the next Enter would have left the page."""
    window.show()
    window.activateWindow()
    keys = cases(window, range(3))
    section.expand()
    pump(qapp)
    work = []
    monkeypatch.setattr(points_attention, 'start_worker', lambda _ctx, body, _name: work.append(body))
    section.rows[1].buttons['dismiss'].setFocus()
    section.rows[1].buttons['dismiss'].click()
    assert section.toggle_button.hasFocus()             # its own buttons are off while it is saved
    if saved:
        work[0]()
        pump(qapp)
        window.points_feed.reload()
        assert shown_keys(section) == [keys[0], keys[2]]
    assert section.toggle_button.hasFocus()


def test_a_row_made_again_gives_the_keyboard_back_to_the_same_button(qapp, window, section):  # noqa: F811
    window.show()
    window.activateWindow()
    keys = cases(window, range(3))
    section.expand()
    pump(qapp)
    old = section.rows[1]
    old.buttons['twitch'].setFocus()
    window.points.ledger.note(keys[1], 'Something new about it.')
    window.points_feed.reload()
    assert section.rows[1] is not old and section.rows[1].buttons['twitch'].hasFocus()
    window.request_edit.setFocus() if hasattr(window, 'request_edit') else section.toggle_button.setFocus()
    before = QApplication.focusWidget()
    window.points.ledger.note(keys[1], 'And more.')
    window.points_feed.reload()
    assert QApplication.focusWidget() is before         # and never takes it from elsewhere


def test_a_choice_being_saved_closes_only_its_own_row(qapp, window, section, monkeypatch):  # noqa: F811
    keys = cases(window, range(3))
    section.expand()
    first = section.rows[0]
    monkeypatch.setattr(points_attention, 'start_worker', lambda *a: None)      # the save takes its time
    section.dismiss(section.rows[1].row)
    assert shown_keys(section) == keys and section.rows[0] is first
    assert [row.buttons['dismiss'].isEnabled() for row in section.rows] == [True, False, True]


# ------------------------------------------------------------------ the points of a list of requests

class Texts:
    """Stands in for the store's connection and notes the SQL texts it is given."""

    def __init__(self, conn):
        self.conn, self.seen = conn, []

    def execute(self, sql, params=()):
        self.seen.append(sql)
        assert len(params) <= 500
        return self.conn.execute(sql, params)


def test_the_points_of_any_list_are_read_with_a_few_sql_texts(window, monkeypatch):  # noqa: F811
    """Python keeps every text it is given, with what SQLite made of it, up to 128 of them."""
    store, ledger = window.store, window.points.ledger
    for n in range(1, 701):
        store.conn.execute('INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, request_id, '
                           "intake, points, created_at, updated_at) VALUES ('b','r',?,?,'admitted','awaiting','','')",
                           (f'red-{n}', n * 2))
    store.conn.commit()
    texts = Texts(store.conn)
    with monkeypatch.context() as patch:
        patch.setattr(store, 'conn', texts)
        for count in (*range(1, 140), 498, 499, 500, 501, 640, 1000, 1200):
            found = ledger.for_requests(range(1, count + 1))
            assert sorted(found) == [n for n in range(1, count + 1) if n % 2 == 0]
            assert all(item.request_id == n and item.redemption_id == f'red-{n // 2}' for n, item in found.items())
        assert len(set(texts.seen)) <= 3
        texts.seen.clear()
        assert ledger.for_requests([]) == {} and ledger.for_requests([None]) == {} and texts.seen == []
        ledger.for_requests(range(cp.BATCH))
        assert len(texts.seen) == 1                         # still one read for a whole list


# ------------------------------------------------------------------ the requests an inspector asked for

def test_the_requests_looked_up_for_the_inspector_do_not_pile_up(window):  # noqa: F811
    feed = window.points_feed
    feed.reload()
    for n in range(10_000, 10_500):
        assert feed.status_for_request(n) is None
        feed.reload()
    assert len(feed._extra) <= 100
    assert 10_499 in feed._extra and 10_499 in feed._asked


def test_the_request_on_show_is_never_the_one_let_go(window):  # noqa: F811
    feed = window.points_feed
    ledger = window.points.ledger
    item = Redemption('b-1', 'reward-1', 'old', managed=True, client_id='client-id', user_name='fan', cost=500,
                      points='awaiting')
    ledger.receive(item)
    window.store.conn.execute('UPDATE reward_redemptions SET request_id=77')
    window.store.conn.commit()
    feed.status_for_request(77)
    feed.reload()
    for n in range(10_000, 10_200):
        assert feed.status_for_request(77) is not None      # the Inspector draws it at every change
        feed.status_for_request(n)
        feed.reload()
    feed._timer.stop()
    assert feed.status_for_request(77) is not None and not feed._timer.isActive()
