"""The redesigned window: same handlers, one decoder, compact windows that never take focus.

Runs offscreen in a throwaway data folder. Background services are not
started: the delivery worker stays idle, and the real Apple Music bridge is refused.
"""
import gc
import json
import time
from pathlib import Path

import pytest

from spindle.models import Track

GUI = Path(__file__).resolve().parents[1] / 'spindle' / 'gui'
SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '1', url='https://music.apple.com/us/song/x/1')
SECOND = Track('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, '2', url='https://music.apple.com/us/song/x/2')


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
    from spindle.gui import prefs as prefs_module
    w = ui.SpindleWindow(start_services=False)

    class NoLookups:
        requests = []

        def request(self, *a):
            self.requests.append(a)

        def forget(self):
            pass

        def stop(self, timeout=0):
            pass
    w.session._ensure_resolver = lambda: NoLookups()
    w.resize(1280, 800)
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


def add(window, track, viewer='fan'):
    rid = window.store.add(track, viewer, viewer, cooldown_seconds=0)[0]
    window.refresh_queue()
    return rid


def test_background_services_stay_off_in_tests(window):
    # Background delivery is on by default (as for a new streamer), but the delivery worker is not
    # started here, and conftest refuses the real Apple Music bridge.
    assert window.settings.background_delivery_alpha is True
    assert window.auto_queue.thread is None


def test_request_actions_reach_the_original_handlers(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window, 'resolve', lambda rid, action, expect=None: calls.append(('resolve', rid, action)))
    monkeypatch.setattr(window, 'send_to_apple_music', lambda rid: calls.append(('send', rid)))
    monkeypatch.setattr(window, 'open_url', lambda url: calls.append(('open', url)))
    rid = add(window, SONG)
    for source in (window.now_page.thread.action, window.studio_page.table.action, window.studio_page.inspector.action):
        for name in ('open', 'wake', 'played', 'remove'):
            source.emit(rid, name, ())    # () = no shown state: the latest drawn state is used
    assert calls == [('open', SONG.url), ('send', rid), ('resolve', rid, 'played'), ('resolve', rid, 'removed')] * 3


def test_removing_or_marking_played_changes_only_the_store_record(qapp, window):
    rid = add(window, SONG)
    window._request_action(rid, 'remove')
    assert window.store.active() == []
    pump(qapp, 0.2)                          # the queue is redrawn in the next pass (RC3: bursts share one)
    assert window.now_page.thread.model_.views == []


def test_waking_without_automatic_requests_says_so_and_sends_nothing(window, monkeypatch):
    window.settings.native_queue_enabled = False
    woken = []
    monkeypatch.setattr(window.auto_queue, 'wake', lambda *a: woken.append(a))
    rid = add(window, SONG)
    window._request_action(rid, 'wake')
    assert woken == [] and 'Enable automatic Apple Music requests' in window.entries[0][1]


def test_settings_page_saves_exactly_like_the_dialog(qapp, window, tmp_path):
    window.show_page('settings')
    pump(qapp)
    form = window.settings_page.form
    form.protect_foreground.setChecked(False)
    form.allow_focus_handoff.setChecked(True)
    form.background_alpha.setChecked(True)
    assert not form.allow_focus_handoff.isChecked()       # the same mutual exclusion
    form.max_queue.setValue(12)
    assert window.settings_page.pending
    window.settings_page.flush()
    saved = json.loads((tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8'))
    assert saved['background_delivery_alpha'] is True and saved['max_queue'] == 12
    assert window.settings.effective_focus_handoff is False
    assert window.native_queue.background_alpha == window.settings.effective_background_alpha


def test_appearance_choices_go_to_ui_json_and_never_touch_settings(window, tmp_path):
    before = (tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8') \
        if (tmp_path / 'Spindle' / 'settings.json').exists() else None
    window.settings_page.atmosphere.buttons['subtle'].setChecked(True)
    window.settings_page.animated.setChecked(False)
    ui_json = json.loads((tmp_path / 'Spindle' / 'ui.json').read_text(encoding='utf-8'))
    assert ui_json['atmosphere'] == 'subtle' and ui_json['animated_artwork'] is False
    after = (tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8') \
        if (tmp_path / 'Spindle' / 'settings.json').exists() else None
    assert before == after


def test_every_window_shares_one_artwork_session_and_one_decoder(qapp, window):
    from PySide6.QtMultimedia import QMediaPlayer
    from spindle.motion.remote import MotionQuery, Outcome
    video = Path(__file__).parent / 'fixtures' / 'motion-96.mp4'
    window.prefs.artwork_notice_seen = True
    window.prefs.reduce_motion = 'off'
    alive_before = sum(isinstance(o, QMediaPlayer) for o in gc.get_objects())
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    window.update_details({'key': (SONG.title, SONG.artist, SONG.album), 'thumbnail': None})
    window.session._resolved.emit(window.session._serial, MotionQuery(SONG.title, SONG.artist, SONG.album),
                                  Outcome(video, 'index'))
    window.open_listen()
    window.open_mini()
    window.show_dashboard()
    window.open_micro()
    pump(qapp, 0.3)
    owned = window.findChildren(QMediaPlayer)
    for other in (window.listen_window, window.mini_window, window.micro_window):
        owned += other.findChildren(QMediaPlayer)
    assert owned == [window.session._player]
    assert sum(isinstance(o, QMediaPlayer) for o in gc.get_objects()) - alive_before == 1
    covers = [window.now_page.hero.cover, window.listen_window.cover, window.mini_window.cover, window.micro_window.cover]
    assert {c.session for c in covers} == {window.session}


def test_mini_and_micro_never_take_focus_and_have_no_text_fields(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLineEdit, QWidget
    for opener, attr in ((window.open_mini, 'mini_window'), (window.open_micro, 'micro_window')):
        opener()
        pump(qapp)
        w = getattr(window, attr)
        assert w.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert w.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert not w.findChildren(QLineEdit)
        assert all(child.focusPolicy() == Qt.FocusPolicy.NoFocus for child in w.findChildren(QWidget))


def test_compact_modes_return_to_the_dashboard_and_remember_geometry(qapp, window, tmp_path):
    window.open_mini()
    pump(qapp)
    assert window.mini_window.isVisible() and not window.isVisible()
    window.mini_window.move(240, 180)
    from spindle.gui.modes import remember_geometry
    remember_geometry(window.mini_window, window.prefs, 'mini', window.save_prefs)
    window.mini_window.expand.emit()
    pump(qapp)
    assert window.isVisible() and not window.mini_window.isVisible()
    saved = json.loads((tmp_path / 'Spindle' / 'ui.json').read_text(encoding='utf-8'))
    assert saved['geometry']['mini'][:2] == [240, 180]


def test_keep_on_top_choice_is_remembered(qapp, window):
    window.open_mini()
    window.mini_window.pin.setChecked(False)
    assert window.prefs.mini_on_top is False
    window.mini_window.pin.setChecked(True)
    assert window.prefs.mini_on_top is True


def test_listen_closes_with_escape_and_the_dashboard_stays(qapp, window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    window.open_listen()
    pump(qapp)
    QTest.keyClick(window.listen_window, Qt.Key.Key_Escape)
    pump(qapp)
    assert not window.listen_window.isVisible() and window.isVisible()


def test_listen_controls_fade_after_idle_and_return_on_movement(qapp, window, monkeypatch):
    from spindle.gui import anim
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', True)          # instant, so the test needs no waiting
    window.open_listen()
    lw = window.listen_window
    lw._hide_controls()
    assert lw.fade.opacity() == 0.0
    lw._show_controls()
    assert lw.fade.opacity() == 1.0 and lw.idle.isActive() and lw.idle.interval() == anim.IDLE_CONTROLS


def test_no_lookups_and_no_row_covers_until_the_notice_is_answered(qapp, window):
    assert window.prefs.artwork_notice_seen is False and window.thumbs.enabled is False
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    window.update_details({'key': (SONG.title, SONG.artist, SONG.album), 'thumbnail': None})
    assert window.now_page.notice.isVisibleTo(window.now_page)
    window._notice_answered(False)
    assert window.prefs.artwork_notice_seen is True and window.prefs.animated_artwork is False
    assert window.thumbs.enabled is True and not window.now_page.notice.isVisibleTo(window.now_page)


def test_states_on_screen_match_the_store(window):
    a = add(window, SONG)
    b = add(window, SECOND)
    window.store.mark_queued(a)
    window.refresh_queue()
    labels = [v.label for v in window.now_page.thread.model_.views]
    # Background delivery is on by default: one at a time with Play Next.
    assert labels[0] == 'Next in Apple Music, confirmed'
    assert 'game-safe' not in labels[1]
    assert window.now_page.summary.text() == "1 next in Apple Music, 1 in Spindle's line"


def test_states_on_screen_match_the_store_in_game_safe_mode(window):
    window.settings.background_delivery_alpha = False             # the streamer turned it off
    a = add(window, SONG)
    b = add(window, SECOND)
    window.store.mark_queued(a)
    window.refresh_queue()
    labels = [v.label for v in window.now_page.thread.model_.views]
    assert labels == ['In Apple Music Up Next, confirmed', 'Waiting for Apple Music to be in front (game-safe mode)']
    assert window.now_page.summary.text() == "1 next in Apple Music, 1 in Spindle's line"


def test_the_interface_only_reads_the_request_database(qapp, window, tmp_path):
    add(window, SONG)
    db = tmp_path / 'Spindle' / 'requests.db'
    window.store.conn.commit()
    before = db.read_bytes()
    for page in ('now', 'studio', 'activity', 'stats', 'settings'):
        window.show_page(page)
        pump(qapp)
    window.update_track(Track(SONG.title, SONG.artist, SONG.album, playing=True))
    window.stats_page.window_choice.buttons['All time'].setChecked(True)
    assert db.read_bytes() == before


PROHIBITED = {
    'SendInput', 'keybd_event', 'mouse_event', 'SetForegroundWindow', 'BringWindowToTop', 'SwitchToThisWindow',
    'AllowSetForegroundWindow', 'ShowWindow', 'ShowWindowAsync', 'SetActiveWindow', 'SetFocus', 'AttachThreadInput',
    'SetWindowPos', 'PostMessageW', 'SendMessageW', 'DoDefaultAction', 'FindWindowW', 'EnumWindows',
}


@pytest.mark.parametrize('path', sorted(GUI.glob('*.py')) + [GUI.parent / 'ui.py'], ids=lambda p: p.name)
def test_interface_never_activates_or_injects_into_other_apps(path):
    import tokenize
    with path.open('rb') as handle:
        names = {tok.string for tok in tokenize.tokenize(handle.readline) if tok.type == tokenize.NAME}
    assert not names & PROHIBITED


def test_artwork_code_never_imports_twitch_or_delivery():
    for path in list((GUI.parent / 'motion').glob('*.py')) + [GUI / 'artwork.py', GUI / 'covers.py']:
        code = path.read_text(encoding='utf-8')
        for module in ('twitch', 'native_queue', 'auto_queue', 'queue_store', 'uia2', 'commands'):
            assert f'import {module}' not in code and f'.{module} import' not in code, (path.name, module)


def test_connect_without_a_client_id_goes_to_the_client_id_field(qapp, window, monkeypatch):
    # F-13: no modal that can be closed with nothing done; the Settings page, at the field, with a note.
    opened = []
    monkeypatch.setattr(window, 'open_settings', lambda: opened.append(True))
    window.settings.twitch_client_id = ''
    window.connect_twitch()
    pump(qapp)
    assert opened == [] and window.twitch is None              # nothing connects without a Client ID
    assert window.stack.currentWidget() is window.settings_page
    assert window.settings_page.nav_buttons['twitch'].isChecked()
    assert 'Client ID' in window.settings_page.twitch_state.text()
    assert 'save' not in window.twitch_summary()[0].lower()   # Settings saves on its own


def test_the_settings_pages_connect_button_without_a_client_id_stays_on_the_page(qapp, window):
    window.settings.twitch_client_id = ''
    window.show_page('settings')
    pump(qapp)
    window.settings_page.form.client.setText('')
    window.settings_page.connect_button.click()
    pump(qapp)
    assert window.twitch is None and window.stack.currentWidget() is window.settings_page
    assert 'Client ID' in window.settings_page.twitch_state.text()


def test_a_settings_change_survives_leaving_and_returning_to_settings(qapp, window, tmp_path):
    window.settings.requests_enabled = False
    window.settings.save()
    window.show_page('settings')
    pump(qapp)
    window.settings_page.form.enabled.setChecked(True)
    window.show_page('now')
    pump(qapp)
    window.show_page('settings')
    pump(qapp)
    assert window.settings_page.form.enabled.isChecked()
    assert window.settings.requests_enabled is True
    saved = json.loads((tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8'))
    assert saved['requests_enabled'] is True


def test_settings_changes_save_on_their_own_shortly_after_editing(qapp, window, tmp_path):
    window.show_page('settings')
    pump(qapp)
    window.settings_page.form.cooldown.setValue(45)
    pump(qapp, 1.2)
    saved = json.loads((tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8'))
    assert saved['cooldown_seconds'] == 45 and window.settings.cooldown_seconds == 45


def test_chat_turning_requests_off_shows_on_an_open_settings_page(qapp, window):
    window.show_page('settings')
    pump(qapp)
    window.settings.requests_enabled = False      # what a moderator's !sr off does
    window.settings.save()
    window.refresh_queue()                        # the engine's on_change signal
    assert not window.settings_page.form.enabled.isChecked()


def test_song_requests_are_on_by_default():
    from spindle.settings import Settings
    assert Settings().requests_enabled is True
