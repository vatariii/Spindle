"""1.0.0, stage 3, screen review: pictures and words that stayed after what they showed was gone, viewer
text in tooltips, names a screen reader hears in place of the words, and the support dialog's focus.

Offscreen, in a throwaway profile, with invented songs and viewers and 8x8 covers in one flat colour.
Nothing reaches the network, Spotify, Twitch or Windows Credential Manager.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from PySide6 import QtGui
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtTest import QTest

from spindle.gui import data as views
from spindle.models import Track
from tests.test_gui_shell import window  # noqa: F401  (the shared window fixture)
from tests.test_v100_contrast import stage  # noqa: F401  (a window whose contrast theme can change)
from tests.test_v100_identity import RED, count, flat_image
from tests.test_v100_interface import SMALL, add, settle, show, until
from test_v091_privacy import _spotify_showing_covers, spotify_window  # noqa: F401  (spotify_window is a fixture)

import spotify_sim

SONG = Track('Slow Orbit', 'Mira Okafor', 'Low Tide Choir', 222_000, '9', playing=True)
OTHER = Track('Paper Comets', 'Juniper Vale', 'Night Kites', 198_000, '10', playing=True)
MARKUP = '<b>x</b><img src="file:///nope.png">'
SLOW_ORBIT = 'spotify:' + spotify_sim.track_id(4)


def red_in(label) -> int:
    return count(label.pixmap().toImage(), RED)


def words_in_tip(tip: str) -> str:
    """What a tooltip shows: Qt lays it out as rich text when its first line looks like it."""
    if not QtGui.Qt.mightBeRichText(tip):
        return tip
    page = QTextDocument()
    page.setHtml(tip)
    return page.toPlainText()


# ------------------------------------------------------------------ screen-1: the inspector's cover

def spotify_request_in_inspector(qapp, w, made, pump, tab):
    """Slow Orbit, asked for through Spotify and shown beside the Studio's list with a red cover."""
    _spotify_showing_covers(w, made, pump)
    w.monitor.stop()
    w.show_page('studio')
    settle(qapp)                                    # the window was hidden: the page is chosen a pass later
    v = next(v for v in w.request_views() if v.art_key == SLOW_ORBIT)
    if tab == 'played':
        assert w.store.owner_mark_played(v.id, v.expect)
    w.refresh_queue()
    w.studio_page.show_tab(tab)
    w.thumbs._memory[SLOW_ORBIT] = flat_image(RED)
    w.studio_page.table.selectionModel().clear()
    assert w.studio_page.select_request(v.id)
    settle(qapp)
    inspector = w.studio_page.inspector
    assert inspector.view.id == v.id and red_in(inspector.thumb) > 5000
    return inspector


@pytest.mark.parametrize('leaving', ['switch', 'switch, cover no longer kept for the rows', 'new sign-in'])
def test_the_inspector_lets_go_of_a_spotify_cover(spotify_window, qapp, leaving):  # noqa: F811
    w, made, pump = spotify_window
    inspector = spotify_request_in_inspector(qapp, w, made, pump, 'played')
    if 'no longer' in leaving:
        del w.thumbs._memory[SLOW_ORBIT]
    if leaving == 'new sign-in':
        made['account']._sign_in(threading.Event())
    else:
        assert w.music.switch_to('apple_music')[0]
    pump(0.3)
    assert inspector.view is not None and inspector.view.art_key == SLOW_ORBIT      # the request stays
    assert red_in(inspector.thumb) == 0


def test_a_cover_that_lands_late_reaches_the_inspector(window, qapp):  # noqa: F811
    show(qapp, window, 'studio', (1280, 800))
    add(window, SONG)
    window.refresh_queue()
    settle(qapp)
    inspector = window.studio_page.inspector
    assert inspector.view.title == SONG.title and red_in(inspector.thumb) == 0
    window.thumbs._memory[inspector.view.art_key] = flat_image(RED)
    window.thumbs.ready.emit()
    assert red_in(inspector.thumb) > 5000


def test_an_emptied_inspector_keeps_no_picture(window, qapp):  # noqa: F811
    show(qapp, window, 'studio', (1280, 800))
    rid = add(window, SONG)
    window.refresh_queue()
    inspector = window.studio_page.inspector
    assert not inspector.thumb.pixmap().isNull()
    v = window._view_for(rid)
    assert window.store.owner_remove(rid, v.expect)
    window.refresh_queue()
    assert inspector.view is None and inspector.thumb.pixmap().isNull()
    window.thumbs.ready.emit()                      # nothing is selected: nothing to paint
    assert inspector.thumb.pixmap().isNull()


# ------------------------------------------------------------------ the inspector beside Studio's Chat tab

def test_a_request_deleted_while_chat_is_open_leaves_the_inspector(spotify_window, qapp):  # noqa: F811
    w, made, pump = spotify_window
    inspector = spotify_request_in_inspector(qapp, w, made, pump, 'next')
    w.studio_page.show_tab('chat')
    assert inspector.view is not None                       # opening Chat keeps it beside the chat
    assert 'Signed out of Spotify' in w.music.disconnect_and_delete()
    pump(0.2)
    assert w.studio_page.current_tab == 'chat'
    assert inspector.view is None and inspector.title.isHidden() and inspector.thumb.pixmap().isNull()
    assert not any(b.isVisible() for b in inspector.buttons.values())
    assert w.studio_page.table.model_.views == []           # nor does the list behind the chat keep it


def test_a_request_that_changes_while_chat_is_open_changes_in_the_inspector(window, qapp):  # noqa: F811
    w, page = window, window.studio_page
    show(qapp, w, 'studio', (1280, 800))
    first, second = add(w, SONG, 'viewer1'), add(w, OTHER, 'viewer2')
    w.refresh_queue()
    page.select_request(second)
    page.show_tab('chat')
    assert page.inspector.view.id == second and 'played' in page.inspector.view.actions
    assert w.store.owner_mark_played(second, w._view_for(second).expect)
    w.refresh_queue()
    assert (page.inspector.view.id, page.inspector.view.key) == (second, 'played')
    assert page.inspector.buttons['played'].isHidden()
    w.on_status('Received from @viewer3: hello')            # chat goes on: the request stays as it is
    settle(qapp)
    assert page.inspector.view.id == second
    page.show_tab('next')
    assert page.inspector.view.id == first and [v.id for v in page.table.model_.views] == [first]


# ------------------------------------------------------------------ late covers in the small players

class Painted(QObject):
    def __init__(self, widget):
        super().__init__()
        self.times = 0
        widget.installEventFilter(self)

    def eventFilter(self, _obj, event):
        self.times += event.type() == QEvent.Type.Paint
        return False


def test_a_late_cover_reaches_what_plays_next_in_mini_and_listen(window, qapp):  # noqa: F811
    add(window, SONG)
    window.refresh_queue()
    window.open_mini()
    window.open_listen()
    settle(qapp, 12)
    line, listen = window.mini_window.next_line, window.listen_window
    assert line.view.title == SONG.title and red_in(listen.next_thumb) == 0
    painted = Painted(line)
    window.thumbs._memory[line.view.art_key] = flat_image(RED)
    window.thumbs.ready.emit()
    until(lambda: painted.times)
    assert count(line.grab().toImage(), RED) > 200
    assert red_in(listen.next_thumb) > 1000
    line.removeEventFilter(painted)


# ------------------------------------------------------------------ screen-2: minutes since chat connected

@pytest.mark.parametrize('leave', ['disconnect', 'reconnect', 'client id'])
def test_leaving_chat_stops_its_minutes(window, qapp, monkeypatch, leave):  # noqa: F811
    from spindle import twitch
    w, stopped = window, []
    monkeypatch.setattr(twitch, 'forget_saved_login', lambda _client_id: True)
    monkeypatch.setattr(w, 'connect_twitch', lambda: None)
    w.settings.twitch_client_id = w._twitch_id_seen = 'sample'
    w.twitch = SimpleNamespace(stop=lambda: stopped.append(1), running=True)
    w.on_status('Connected to Twitch chat as @spindle_sample')
    settle(qapp)
    minutes, caption = w.now_page.numbers[2]
    assert minutes.text() == '0' and caption.text() == 'minutes since chat connected'
    if leave == 'disconnect':
        assert w._disconnect_twitch()
    elif leave == 'reconnect':
        w.reconnect_twitch()
    else:
        w.settings.twitch_client_id = 'another'
        w._twitch_client_id_applied()
    settle(qapp)
    assert stopped == [1] and w.twitch is None and w.twitch_state == 'offline'
    assert minutes.text() == '—' and caption.text() == 'Twitch chat not connected'
    assert w.connect_button.text() == 'Connect Twitch' and w.connect_button.isEnabled()


def test_leaving_while_twitch_reconnects_says_nothing_about_reconnecting(window, qapp, monkeypatch):  # noqa: F811
    """The guide and Now's notes kept the left connection's last words: "Reconnecting in 5 s." for good."""
    from spindle import twitch
    w = window
    monkeypatch.setattr(twitch, 'forget_saved_login', lambda _client_id: True)
    w.prefs.setup_guide = 'closed'
    w.settings.twitch_client_id = w._twitch_id_seen = 'sample'
    w.twitch = SimpleNamespace(stop=lambda: None, running=True)
    w.on_status('Twitch disconnected: the network went away. Reconnecting in 5 s.')
    assert w.guide.signals().twitch == 'reconnecting' and 'Reconnecting in 5 s.' in w.guide.twitch_problem
    assert w._disconnect_twitch()
    settle(qapp)
    assert w.guide.signals().twitch_problem == ''
    assert not [n.text for n in w.guide.notes() if 'Reconnecting' in n.text]


# ------------------------------------------------------------------ screen-3: a credit that comes late

def test_a_credit_that_comes_while_the_song_plays_gets_its_room(window, qapp):  # noqa: F811
    show(qapp, window, 'now', SMALL)
    window.update_track(Track('Until the Last Ferry Turns Its Lantern Toward the Harbour', 'Mira Okafor',
                              'Low Tide Choir', 222_000, '9', playing=True))
    settle(qapp)
    hero = window.now_page.hero
    assert hero.attribution.isHidden() and '\n' not in hero.title.text()
    window.attribution_now = views.Attribution('viewer', '@viewer1', 'Requested in Twitch chat at 21:40', 1)
    window._show_credit()
    settle(qapp)
    assert hero.attribution.isVisible()
    shown = (hero.title.room, hero.block.geometry(), hero.title.font().pixelSize())
    assert hero.title.height() >= hero.title.heightForWidth(hero.title.width())     # no line is cut
    hero.fit_text()
    settle(qapp)
    assert shown == (hero.title.room, hero.block.geometry(), hero.title.font().pixelSize())


# ------------------------------------------------------------------ screen-4: Earlier tonight in a contrast theme

def test_earlier_tonight_has_no_scroll_bar_in_a_contrast_theme(stage):  # noqa: F811
    win = stage.win
    stage.show('now')
    earlier = win.now_page.earlier
    rows = earlier.model_.rowCount()
    assert rows and earlier.isVisible()
    for palette in ('dark', 'light', None):                 # the theme comes on, changes and goes, live
        stage.theme(palette)
        bar = earlier.verticalScrollBar()
        assert bar.maximum() == 0 and not bar.isVisible(), palette
        assert earlier.viewport().height() == earlier.delegate.past_row_height() * rows


# ------------------------------------------------------------------ A1: viewer, song and link text in tooltips

@pytest.mark.parametrize('said', [MARKUP, 'Rock & Roll\'s "Own" <3', '&lt;b&gt; as typed'])
def test_a_tooltip_shows_words_as_they_were_written(qapp, said):
    from spindle.gui.widgets import ElidedLabel, plain_tip
    label = ElidedLabel('small', lines=4)
    label.resize(300, 80)
    whole = 'Chat message: !sr ' + 'word ' * 80 + said
    label.setText(whole)
    assert words_in_tip(label.toolTip()) == whole
    assert '<img' not in label.toolTip()
    assert plain_tip('') == '' and plain_tip('Slow Orbit') == 'Slow Orbit'
    assert words_in_tip(plain_tip(f'{said}\nActions: right-click')) == f'{said}\nActions: right-click'
    label.deleteLater()


def test_no_tooltip_reads_a_song_or_a_name_as_markup(window, qapp):  # noqa: F811
    """Every place that puts a song's, a viewer's or a reward's words into a tooltip."""
    from spindle.gui.blocklist_settings import RuleModel, RuleRow
    from spindle.gui.modes import _elide, fill_recovery_menu
    from spindle.gui.now import Attribution, TitleLabel
    from spindle.gui.studio import PlayingLine, TwoLineLabel
    from spindle.gui.widgets import text
    from PySide6.QtWidgets import QMenu
    w, tokens = window, window.tokens
    long = f'{MARKUP} & {"word " * 60}end'
    show(qapp, w, 'studio', (1280, 800))
    rid = add(w, Track(long, 'Mira & <i>Co</i>', long, 222_000, '9'), 'viewer1')
    w.refresh_queue()
    v = w._view_for(rid)
    said = {}

    title = TitleLabel('hero', 56, 32)
    title.resize(300, 60)
    title.room = 60
    title.setText(long)
    said['title'] = title.toolTip()
    line = text('')
    _elide(line, long, 100)
    said['compact line'] = line.toolTip()
    asked = Attribution(tokens)
    asked.resize(200, 40)
    asked.show()
    asked.set('viewer', '@' + long, '')
    said['attribution'] = asked.line.toolTip()
    two = TwoLineLabel()
    two.set_full(long)
    said['delivery step'] = two.toolTip()
    playing = PlayingLine(tokens)
    playing.resize(120, 20)
    playing.show_line(long, '@viewer1')
    said['playing line'] = playing.toolTip()
    w.now_page.hero.set_album(long)
    said['album'] = w.now_page.hero.album.toolTip()
    for name, model in (('list', w.studio_page.table.model_), ('Up next', w.now_page.thread.model_)):
        said[name] = model.index(0).data(Qt.ItemDataRole.ToolTipRole)
        assert long in model.index(0).data(Qt.ItemDataRole.AccessibleTextRole)      # spoken as it is
    rules = RuleModel()
    rules.update([RuleRow(('a',), ('a',), long, None)])
    said['blocklist'] = rules.index(0).data(Qt.ItemDataRole.ToolTipRole)
    assert rules.index(0).data() == long
    menu = QMenu()
    ctx = SimpleNamespace(unresolved_views=lambda: [v], recovery_actions=lambda _v: [])
    fill_recovery_menu(menu, ctx)
    said['recovery menu'] = next(a.toolTip() for a in menu.actions() if a.menu() is not None)
    w.track = Track(long, 'Mira Okafor', 'Low Tide Choir', 222_000, '9')
    w.open_micro()
    w.micro_window.refresh()
    said['micro'] = w.micro_window.title.toolTip()

    for where, tip in said.items():
        assert long in words_in_tip(tip), where
        assert '<img' not in tip and '<i>' not in tip, where
    for widget in (title, line, asked, two, playing, menu):
        widget.deleteLater()


@pytest.mark.parametrize('said', ['I <3 You & Me', 'Harbour <feat. Mira Okafor>', '5 < 6 > 4'])
def test_a_tooltip_qt_takes_for_plain_text_stays_the_words(qapp, said):
    """Qt gives a control's tooltip to a screen reader as its description: "I &lt;3 You" would be read out."""
    from PySide6.QtGui import QAccessible
    from spindle.gui.studio import TwoLineLabel
    label = TwoLineLabel()
    label.set_full(said)
    assert label.toolTip() == said
    assert QAccessible.queryAccessibleInterface(label).text(QAccessible.Text.Description) == said
    label.deleteLater()


def test_a_setup_steps_tooltip_shows_twitchs_answer_as_it_was_written(window):  # noqa: F811
    """What Twitch, or something between, answered is in the step's sentence."""
    from spindle.gui.onboarding import Signals, StepHeader, build_steps
    problem = 'Twitch connection failed: <html><b>502</b><img src="file:///nope.png">.'
    step = build_steps(Signals(twitch='offline', twitch_problem=problem), {})[0]
    header = StepHeader(window.tokens)
    header.set_step(step, opened=False)
    assert problem in step.detail and words_in_tip(header.toolTip()) == step.detail
    header.deleteLater()


def test_a_shortened_name_with_an_ampersand_is_shown_as_it_is(window, qapp):  # noqa: F811
    from spindle.gui.studio import PlayingLine
    line = PlayingLine(window.tokens)
    line.resize(60, 20)
    line.show_line("Salt & Smoke's Harbour Orchestra", '@viewer1')
    assert words_in_tip(line.toolTip()) == "Salt & Smoke's Harbour Orchestra for @viewer1"
    line.deleteLater()


# ------------------------------------------------------------------ A2, A4, Why: the words are in the name

def test_a_setting_says_its_present_effect_in_its_name(qapp):
    from spindle.gui.settings_page import Row
    from spindle.gui.update_notice import NOT_SAVED, NOT_YET
    from spindle.gui.widgets import Switch
    row = Row('Check for updates', 'x', Switch())
    for sentence in (NOT_YET, NOT_SAVED):
        row.set_detail(sentence)
        assert row.detail_label.accessibleName() == f'Check for updates: {sentence}'
        assert 'in effect' not in row.detail_label.accessibleName()
    row.reword('Look for updates', 'y')
    assert row.detail_label.accessibleName() == f'Look for updates: {NOT_SAVED}'
    row.deleteLater()


def test_a_channel_points_outcome_is_in_its_name(window):  # noqa: F811
    from spindle.channel_points import Decision
    panel = window.studio_page.points_attention
    names = []
    for ok, sentence in ((True, 'Dismissed here. Handle the points in Twitch.'),
                         (False, 'Spindle could not save that choice (disk). Nothing was changed.')):
        panel._done('key', 'dismiss', Decision(ok, sentence))
        names.append(panel.result.accessibleName())
        assert sentence in names[-1]
    assert names[0] != names[1]
    window.settings.channel_points_enabled = True
    panel.render()
    assert panel.state.text() and panel.state.text() in panel.state.accessibleName()


def test_why_a_request_waits_is_in_its_name(window, qapp):  # noqa: F811
    from dataclasses import replace
    inspector = window.studio_page.inspector
    add(window, SONG)
    window.refresh_queue()
    v = replace(window.request_views()[0], detail='Apple Music did not answer in time.')
    inspector.show_view(v)
    assert 'Apple Music did not answer in time.' in inspector.reason.text()
    assert inspector.reason.text() in inspector.reason.accessibleName()


# ------------------------------------------------------------------ A3 and the comment while saving

@pytest.fixture
def saving(qapp, tmp_path, monkeypatch):
    """A support dialog whose save waits for ``go``. ``written`` is what each save was given."""
    from spindle import support_bundle as sb
    from spindle.gui.support import SupportBundleDialog
    go, written = threading.Event(), []

    def write(destination, _payload, comment, **_):
        written.append(comment)
        assert go.wait(10)
        return tmp_path / 'mine.zip'
    monkeypatch.setattr(sb, 'write_bundle', write)
    dialog = SupportBundleDialog(sb.collect, choose_path=lambda *_: '')
    dialog.show()
    dialog.activateWindow()
    until(dialog.isActiveWindow)
    dialog.save_button.setFocus()
    assert dialog.save_button.hasFocus()

    def finish():
        go.set()
        until(lambda: not dialog.saving)
    yield SimpleNamespace(dialog=dialog, written=written, finish=finish, path=tmp_path / 'mine.zip')
    go.set()
    until(lambda: not dialog.saving)
    dialog.close()
    dialog.deleteLater()


def test_a_finished_save_does_not_take_the_focus_back(saving):
    dialog = saving.dialog
    assert dialog.save_to(saving.path)
    chosen = dialog.cancel_button if dialog.focusWidget() is not dialog.cancel_button else dialog.preview
    chosen.setFocus()
    saving.finish()
    assert dialog.focusWidget() is chosen


def test_a_finished_save_gives_the_focus_back_when_nobody_moved_it(saving):
    dialog = saving.dialog
    assert dialog.save_to(saving.path)
    assert not dialog.save_button.hasFocus()
    saving.finish()
    assert dialog.save_button.hasFocus()


def test_the_comment_cannot_change_while_it_is_being_saved(saving):
    dialog = saving.dialog
    QTest.keyClicks(dialog.comment, 'before')
    assert dialog.save_to(saving.path)
    dialog.comment.setFocus()
    QTest.keyClicks(dialog.comment, ' and during')
    saving.finish()
    assert saving.written == [dialog.comment_text()] == ['before'] and 'before' in dialog.preview_text()
    QTest.keyClicks(dialog.comment, ' and after')
    assert dialog.comment_text() == 'before and after'      # and it can be changed for the next save


# ------------------------------------------------------------------ A5: an earlier song's requester

def test_added_by_you_never_names_the_viewer_before(window, qapp):  # noqa: F811
    from spindle.gui.now import Attribution
    line = Attribution(window.tokens)
    line.resize(200, 40)
    line.show()
    for kind, who in (('you', 'you'), ('none', '')):
        line.set('viewer', '@' + 'w' * 25, '')
        assert line.line.toolTip() == '@' + 'w' * 25
        line.set(kind, who, '')
        assert line.line.toolTip() == ''
    line.deleteLater()


def test_no_label_is_named_in_place_of_what_it_says(window, qapp):  # noqa: F811
    """Every label of every page, shown or not: a name of its own holds the words on screen too."""
    from PySide6.QtWidgets import QLabel
    add(window, SONG)
    window.refresh_queue()
    v = window.request_views()[0]
    for page in ('now', 'studio', 'activity', 'settings'):
        window.show_page(page)
        settle(qapp)
    window.studio_page.inspector.show_view(v)
    settle(qapp)
    labels = window.findChildren(QLabel)
    named = {label.accessibleName(): label for label in labels if label.accessibleName() and label.text()}
    assert any(name.startswith('Export folder: ') for name in named)        # the settings are among them
    wrong = {name: label.text() for name, label in named.items()
             if getattr(label, 'full', words_in_tip(label.text())).casefold() not in name.casefold()}
    assert not wrong
