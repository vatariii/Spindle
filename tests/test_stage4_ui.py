"""Stage 4: recovery from the compact players, provider-aware diagnostics, coherent switching,
the refined developer preview and the history filters.

Runs offscreen in a throwaway data folder with invented data only. The preview's delivery worker
is stepped with run_once(); no background thread is started, and nothing reaches the network.
"""
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from spindle.gui import data as views
from spindle.models import Track

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

APPLE_SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '101',
                   url='https://music.apple.com/us/song/x/101')
NOT_FOR_APPLE_USERS = ('preview', 'mock', 'spotify', 'synthetic', 'simulated', 'fake')


def pump(app, seconds=0.05, passes=5):
    """Run the event loop for at least `seconds` and at least `passes` passes. A signal queued from
    another thread can start a zero-delay timer that only fires on the next pass. On a slow machine
    one pass can outlast `seconds`, so time alone isn't enough."""
    end = time.monotonic() + seconds
    done = 0
    while True:
        app.processEvents()
        done += 1
        if done >= passes and time.monotonic() >= end:
            return
        time.sleep(0.005)


class NoLookups:
    def request(self, *a):
        pass

    def forget(self):
        pass

    def stop(self, timeout=0):
        pass


def close_window(w):
    for child in (w.mini_window, w.micro_window, w.listen_window):
        if child is not None:
            child.close()
    w.session.shutdown()
    w.thumbs.stop()
    if w.tray is not None:
        w.tray.hide()
    w.hide()


@pytest.fixture
def apple_window(qapp, tmp_path, monkeypatch):
    """The normal window: no services, so Apple Music only."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    w.session._ensure_resolver = lambda: NoLookups()
    w.resize(1280, 800)
    w.show()
    pump(qapp)
    yield w
    close_window(w)
    w.store.close()


@pytest.fixture
def world(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    import preview_sim
    w = preview_sim.build_preview(tmp_path)
    w.window.session._ensure_resolver = lambda: NoLookups()
    w.window.resize(1280, 800)
    w.window.show()
    pump(qapp)
    yield w
    close_window(w.window)
    w.store.close()


def scenario(world, key, steps=0):
    import preview_sim
    preview_sim.apply_scenario(world, key)
    for _ in range(steps):
        world.worker.run_once()
    world.window.refresh_queue()


def walk(menu):
    """{label: action} for a menu and its submenus (labels as shown, '&&' read as '&')."""
    out = {}
    for act in menu.actions():
        if act.menu() is not None:
            out[act.text().replace('&&', '&')] = {a.text().replace('&&', '&'): a for a in act.menu().actions()
                                                  if not a.isSeparator()}
        elif not act.isSeparator():
            out[act.text().replace('&&', '&')] = act
    return out


def shut(menu):
    """Close a recovery menu if it is still there (it deletes itself once closed)."""
    from shiboken6 import isValid
    if isValid(menu):
        menu.close()


def submenus(menu):
    return [a.menu() for a in menu.actions() if a.menu() is not None]


def by_data(menu):
    return {a.data(): a for a in menu.actions() if a.data()}


def visible_texts(widget):
    from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget
    out = []
    for child in [widget] + widget.findChildren(QWidget):
        if not child.isVisibleTo(widget) and child is not widget:
            continue
        if isinstance(child, (QLabel, QAbstractButton)):
            out.append(child.text())
        out += [child.toolTip(), child.accessibleName(), child.windowTitle()]
    return ' '.join(t for t in out if t).lower()


# --------------------------------------------------------------------------- compact recovery

@pytest.mark.parametrize('which', ['mini', 'micro'])
def test_compact_menu_lists_only_unresolved_requests(world, qapp, which):
    scenario(world, 'uncertain')
    win = world.window
    import preview_sim
    preview_sim.Seeder(world).accepted('syn0001', 'marlowe')            # accepted: not unresolved
    preview_sim.Seeder(world).pending('apple_music', '9100000001', 'quietfox')   # held: not unresolved
    win.refresh_queue()
    (win.open_mini if which == 'mini' else win.open_micro)()
    pump(qapp)
    compact = win.mini_window if which == 'mini' else win.micro_window
    assert compact.attention.isVisible()
    assert '2 requests need you' in compact.attention.accessibleName()
    menu = compact.show_menu()
    pump(qapp)
    listed = {v.id for v in menu.listed}
    expected = {v.id for v in win._views if v.key in ('look', 'checking')}
    assert listed == expected and len(listed) == 2
    assert not any(v.key in ('held', 'next', 'line') for v in menu.listed)
    look = next(v for v in menu.listed if v.phase == 'quarantined')
    checking = next(v for v in menu.listed if v.phase == 'add_in_flight')
    subs = submenus(menu)
    assert len(subs) == 2
    actions = {v.id: by_data(sub) for v, sub in zip(menu.listed, subs)}
    # Retry only once Spindle stopped checking (quarantined); check only for the active append provider.
    assert set(actions[look.id]) == {'check', 'played', 'retry', 'resolve', 'studio'}
    assert set(actions[checking.id]) == {'check', 'played', 'resolve', 'studio'}
    assert all(a.isEnabled() for a in actions[look.id].values())
    assert actions[look.id]['check'].text() == 'Check queue'
    assert actions[look.id]['resolve'].text() == 'Mark resolved (stop tracking)'
    assert 'Nothing is cancelled' in actions[look.id]['resolve'].toolTip()
    shut(menu)


def test_compact_actions_call_the_same_handlers(world, qapp, monkeypatch):
    scenario(world, 'uncertain')
    win = world.window
    win.open_mini()
    pump(qapp)
    called = []
    real = win._request_action
    monkeypatch.setattr(win, '_request_action',
                        lambda rid, name, shown=None: (called.append((rid, name)), real(rid, name, shown)))
    menu = win.mini_window.show_menu()
    look = next(v for v in menu.listed if v.phase == 'quarantined')
    acts = by_data(submenus(menu)[menu.listed.index(look)])
    sent = world.provider.submissions
    acts['check'].trigger()
    world.worker.run_once()
    assert called == [(look.id, 'check')]
    assert world.provider.submissions == sent                     # read only
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('verifying', 'quarantined')
    acts['played'].trigger()
    assert called[-1] == (look.id, 'played')
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('played', 'owner_played')
    shut(menu)
    win.refresh_queue()
    menu = win.mini_window.show_menu()
    checking = menu.listed[0]
    by_data(submenus(menu)[0])['resolve'].trigger()
    assert called[-1] == (checking.id, 'resolve')
    state = world.store.delivery_state(checking.id)
    assert (state['status'], state['delivery_phase']) == ('removed', 'owner_resolved')
    assert 'nothing was cancelled' in win.entries[0][1]
    pump(qapp)
    assert not win.mini_window.attention.isVisible()               # nothing needs the owner any more
    shut(menu)


@pytest.mark.parametrize('answer', [0, 1])
def test_compact_retry_goes_through_the_confirmation(world, qapp, monkeypatch, answer):
    from spindle.gui.dialogs import ConfirmDialog
    scenario(world, 'unknown')
    win = world.window
    win.open_micro()
    pump(qapp)
    asked = []

    def confirm(self):
        asked.append((self.windowTitle(), self.cancel_button.isDefault(), self.confirm_button.isDefault()))
        return answer
    monkeypatch.setattr(ConfirmDialog, 'exec', confirm)
    menu = win.micro_window.show_menu()
    look = menu.listed[0]
    by_data(submenus(menu)[0])['retry'].trigger()
    assert asked == [('Send it again?', True, False)]          # Cancel is the default
    state = world.store.delivery_state(look.id)
    if answer:
        assert state['status'] == 'pending'
    else:
        assert (state['status'], state['delivery_phase']) == ('verifying', 'quarantined')
        assert 'not sent again' in win.entries[0][1]
    shut(menu)


def test_check_is_offered_only_where_it_can_run(world, apple_window):
    scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    names = {name: enabled for name, _i, _l, _t, enabled in win.recovery_actions(look)}
    assert names == {'check': True, 'played': True, 'retry': True, 'resolve': True}
    # A request of a provider that is not active can never be checked from here.
    elsewhere = replace(look, provider='apple_music')
    check = next(a for a in win.recovery_actions(elsewhere) if a[0] == 'check')
    assert check[4] is False and 'Only the active provider' in check[3]
    # Retry is only for a quarantined request, even if a stale view claims it.
    stale = replace(look, phase='add_in_flight')
    assert next(a for a in win.recovery_actions(stale) if a[0] == 'retry')[4] is False

    w = apple_window
    rid, _ = w.store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
    token = w.store.claim(rid, 'legacy', owner='test')
    w.store.mark_add_in_flight(rid, token, {})
    w.store.quarantine(rid, 'Could not confirm it in Playing Next.')
    w.refresh_queue()
    apple = next(v for v in w.unresolved_views() if v.id == rid)
    acts = {name: (label, enabled) for name, _i, label, _t, enabled in w.recovery_actions(apple)}
    assert acts['check'] == ('Check Playing Next', True)       # Apple Music's own check path
    assert 'open' not in acts                                  # left to Now and the Studio


def test_compact_menu_keyboard_and_open_in_studio(world, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    scenario(world, 'unknown')
    win = world.window
    win.open_mini()
    pump(qapp)
    menu = win.mini_window.show_menu()
    pump(qapp)
    assert menu.isVisible()
    QTest.keyClick(menu, Qt.Key.Key_Escape)                     # Esc closes it
    pump(qapp)
    from shiboken6 import isValid
    assert not isValid(menu) or not menu.isVisible()
    menu = win.mini_window.show_menu()
    look = menu.listed[0]
    by_data(submenus(menu)[0])['studio'].trigger()
    pump(qapp)
    assert win.isVisible() and not win.mini_window.isVisible()
    assert win.stack.currentWidget() is win.studio_page and win.studio_page.current_tab == 'look'
    assert win.studio_page.inspector.isVisible()
    current = win.studio_page.table.currentIndex()
    assert current.isValid() and win.studio_page.table.model_.views[current.row()].id == look.id


def test_compact_players_still_never_take_focus(world, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLineEdit, QWidget
    scenario(world, 'uncertain')
    win = world.window
    for opener, name in ((win.open_mini, 'mini_window'), (win.open_micro, 'micro_window')):
        opener()
        pump(qapp)
        w = getattr(win, name)
        assert w.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert all(c.focusPolicy() == Qt.FocusPolicy.NoFocus for c in w.findChildren(QWidget))
        assert not w.findChildren(QLineEdit)
        att = w.attention.geometry()
        for other in (w.status, w.badge, w.title, w.sub):
            if other is not None and other.isVisible():
                assert not att.intersects(other.geometry()), (name, other)


def test_the_tray_menu_reaches_the_same_recovery_menu(world):
    from PySide6.QtWidgets import QMenu
    from spindle.gui.modes import fill_recovery_menu
    scenario(world, 'uncertain')
    menu = QMenu()
    listed = fill_recovery_menu(menu, world.window)
    assert {v.id for v in listed} == {v.id for v in world.window.unresolved_views()}
    if world.window.tray is not None:
        world.window._fill_tray_recovery()
        assert len(submenus(world.window._tray_recovery)) == 2


# --------------------------------------------------------------------------- diagnostics

def _inspect_visible(win):
    return [not b.isHidden() for b in win.inspect_buttons]


def test_apple_diagnostics_give_way_to_provider_diagnostics_and_come_back(world, qapp):
    win = world.window
    scenario(world, 'apple')
    assert win.provider_panels == [] and all(_inspect_visible(win))
    assert 'Inspect Apple Music' in win.actions
    scenario(world, 'no_device', steps=1)
    assert not any(_inspect_visible(win))
    assert win.settings_page.inspect_row.isHidden() and win.activity_page.inspect_note.isHidden()
    assert 'Inspect Apple Music' not in win.actions
    assert 'Inspect Apple Music' not in win.now_page.command.completer().model().stringList()
    assert len(win.provider_panels) == 3 and all(not p.isHidden() for p in win.provider_panels)
    win.settings_page.search.setText('inspect')                 # a search does not bring it back
    assert win.settings_page.inspect_row.isHidden()
    win.settings_page.search.setText('')
    report = win.provider_health()
    assert report.connection == 'connected' and not report.can_deliver
    assert report.blocker == 'no active device'
    assert report.remedy == 'Start playback on a device, then Spindle tries again.'
    full = win.provider_panels[1]
    assert full.values['Device'].text() == 'No active device'
    assert 'not proof' in full.values['Placement'].text()
    assert 'Add: not yet' in full.values['Last worked'].text()
    shown = ' '.join(label.text() for label in full.values.values()) + full.headline.text()
    assert 'Desk speakers' not in shown and 'dev-desk' not in shown          # never a device name
    win.save_diagnostics()
    assert 'Apple Music only' in win.entries[0][1]
    scenario(world, 'apple')
    assert all(_inspect_visible(win)) and not win.settings_page.inspect_row.isHidden()
    assert all(p.isHidden() for p in win.provider_panels)
    assert 'Inspect Apple Music' in win.actions
    assert 'Inspect Apple Music' in win.now_page.command.completer().model().stringList()


def test_tonight_and_stats_wording_follow_the_active_provider(world, qapp):
    win = world.window
    scenario(world, 'apple')
    win.show_page('stats')
    pump(qapp)
    assert win.stats_page.captions['confirmed'].text() == 'confirmed in Apple Music'
    scenario(world, 'no_device', steps=1)
    win.show_page('stats')
    pump(qapp)
    # Stage 2: Stats counts one provider at a time (never Apple Music and another added together).
    # With another provider active its own counts show: it cannot confirm, so that number is not
    # available (a dash, never 0); Apple Music's counts stay one choice away.
    assert win.stats_page.captions['confirmed'].text().startswith('confirmed: not available with Synthetic')
    assert win.stats_page.values['confirmed'].text() == '—'
    assert 'never counted as confirmed' in win.stats_page.footnote.text()
    recap = win.recap_text()
    assert 'confirmed in Apple Music,' not in recap
    scenario(world, 'apple')
    win.show_page('stats')
    pump(qapp)
    assert win.stats_page.captions['confirmed'].text() == 'confirmed in Apple Music'


@pytest.mark.parametrize('key, steps, words', [
    ('reconnect', 1, ('Access expired', 'Reconnect')),
    ('signed_out', 0, ('Signed out', 'Connect Synthetic')),
    ('connection_pending', 0, ('Waiting for your approval', 'Approve access')),
    ('restricted_device', 1, ('device does not take remote requests', 'takes remote requests')),
    ('quota_read', 1, ('waiting 30 s', 'Spindle waits 30 s; nothing is sent meanwhile.')),
    ('rate_limited', 0, ('waiting 30 s', 'nothing is sent meanwhile')),
])
def test_provider_diagnostics_say_what_to_do(world, key, steps, words):
    scenario(world, key, steps)
    report = world.window.provider_health()
    assert not report.can_deliver
    assert words[0] in report.headline
    assert words[1] in report.remedy


def test_quota_on_a_read_pauses_and_sends_nothing(world):
    scenario(world, 'quota_read')
    sent = world.provider.submissions
    for _ in range(3):
        world.worker.run_once()
    assert world.synthetic_session.paused_for(world.clock) > 0
    assert world.provider.submissions == sent
    assert world.worker.health()['last_problem'] == 'rate_limited'


# --------------------------------------------------------------------------- switching

def test_a_listener_failure_is_reported_with_a_working_refresh(world, qapp):
    win = world.window
    scenario(world, 'apple')
    calls = []

    def broken(session):
        calls.append(session)
        raise RuntimeError('not today')
    world.runtime.listeners.append(broken)
    summary = win.switch_provider(world.synthetic_session)
    pump(qapp)
    assert summary.listener_failures and summary.listener_failures[0].error == 'RuntimeError'
    assert world.runtime.session is world.synthetic_session         # the switch stands
    assert win.provider_session is world.synthetic_session
    said = ' '.join(m for _, m, _ in win.entries[:3]).lower()
    assert 'could not update' in said and 'the switch stands' in said
    assert 'rolled back' not in said and 'undone' not in said and 'reverted' not in said
    assert win.provider_refresh_needed and 'Refresh provider view' in win.actions
    panel = win.provider_panels[1]
    assert not panel.refresh_row.isHidden()
    panel.refresh_button.click()                 # still broken: it says so, and keeps the action
    assert 'Refresh did not finish' in win.entries[0][1]
    assert win.provider_refresh_needed
    world.runtime.listeners.remove(broken)
    panel.refresh_button.click()
    assert not win.provider_refresh_needed and 'Refresh provider view' not in win.actions
    assert panel.refresh_row.isHidden()
    assert 'up to date' in win.entries[0][1]
    assert world.runtime.session is world.synthetic_session


def test_a_stale_provider_notification_is_ignored(world, qapp):
    win = world.window
    scenario(world, 'connected')
    before = len(win.entries)
    win._provider_listener(world.apple_session)          # late, for a session no longer active
    assert win.provider_session is world.synthetic_session
    assert len(win.entries) == before
    thread = threading.Thread(target=lambda: win._provider_listener(world.apple_session))
    thread.start()
    thread.join()
    pump(qapp)
    assert win.provider_session is world.synthetic_session and len(win.entries) == before
    # A song reported for the previous provider after the switch never replaces this one's view.
    current = win.track
    win.on_media(replace(APPLE_SONG, provider='apple_music'))
    win.update_track(replace(APPLE_SONG, provider='apple_music'))
    assert win.track == current and win.engine.get_current() != APPLE_SONG


def test_reconnect_is_a_new_session_for_the_same_provider(world, qapp, monkeypatch):
    import preview_panel
    scenario(world, 'rate_limited')
    world.provider.set_access('expired')
    panel = preview_panel.PreviewPanel(world, interactive=True)
    assert panel.connect_button.text() == 'Reconnect…'
    old = world.runtime.session
    monkeypatch.setattr(preview_panel.ConsentDialog, 'exec', lambda self: 1)
    panel.connect_provider()
    new = world.runtime.session
    assert new is not old and new.name == old.name and new is world.synthetic_session
    assert world.window.provider_session is new
    assert new.paused_for(world.clock) > 0                     # the wait the provider asked for still applies
    assert any('Reconnected to' in m for _, m, _ in world.window.entries[:4])
    assert world.provider.connection() == 'connected'
    panel.dispose()


# --------------------------------------------------------------------------- the preview

def test_new_scenarios_are_listed_and_recoverable(world, qapp, monkeypatch):
    import preview_panel
    import preview_sim
    for key in ('signed_out', 'connection_pending', 'consent_denied', 'restricted_device', 'quota_read',
                'uncertain', 'reconnect', 'no_device', 'rate_limited', 'missing_art', 'accepted', 'held'):
        assert key in preview_sim.SCENARIOS
    panel = preview_panel.PreviewPanel(world, interactive=True)
    monkeypatch.setattr(preview_panel.ConsentDialog, 'exec', lambda self: 1)
    for key, button in (('signed_out', 'Connect…'), ('connection_pending', 'Approve…'),
                        ('consent_denied', 'Reconnect…'), ('reconnect', 'Reconnect…')):
        panel.apply(key)
        assert panel.connect_button.isEnabled() and panel.connect_button.text() == button, key
        assert 'Can deliver now: no' in panel.deliver_line.text()
        assert not panel.recovery_line.isHidden()
        panel.connect_provider()
        assert world.provider.connection() == 'connected', key
        assert 'Can deliver now: yes' in panel.deliver_line.text(), key
    # Connected is not the same as able to deliver.
    panel.apply('no_device')
    assert panel.access_line.text().startswith('Connected')
    assert panel.deliver_line.text() == 'Can deliver now: no (no active device).'
    panel.set_device('active')
    assert panel.deliver_line.text() == 'Can deliver now: yes.'
    panel.apply('restricted_device')
    world.worker.run_once()
    row = world.store.active()[0]
    assert (row.status, row.delivery_outcome) == ('pending', 'rejected')
    assert 'restricted' in panel.access_line.text()
    panel.dispose()


def test_the_selector_confirms_before_switching(world, qapp, monkeypatch):
    import preview_panel
    scenario(world, 'connected')
    panel = preview_panel.PreviewPanel(world, interactive=True)
    monkeypatch.setattr(preview_panel.SwitchDialog, 'exec', lambda self: 0)
    panel.provider_choice.buttons['apple_music'].click()           # cancelled: nothing changes
    assert not world.active().is_apple and panel.provider_choice.value() == 'synthetic'
    monkeypatch.setattr(preview_panel.SwitchDialog, 'exec', lambda self: 1)
    panel.provider_choice.buttons['apple_music'].click()
    assert world.active().is_apple and panel.provider_choice.value() == 'apple_music'
    # The design reference stays a disabled card.
    dialog = preview_panel.ProviderChoiceDialog(world)
    assert not dialog.spotify.isEnabled() and not dialog.spotify.focusPolicy()
    panel.dispose()


# --------------------------------------------------------------------------- history filters

def test_history_filters(world, qapp):
    scenario(world, 'connected')
    win = world.window
    past = win.past_views()
    groups = {v.phase: views.history_group(v) for v in past}
    assert groups == {'observed_retired': 'seen', 'expired_unobserved': 'expired', 'owner_played': 'yours',
                      'owner_resolved': 'yours'}
    assert [v.phase for v in views.filter_history(past, 'seen')] == ['observed_retired']
    assert len(views.filter_history(past, 'all')) == len(past)
    studio = win.studio_page
    win.show_studio_tab('played')
    pump(qapp)
    assert not studio.history_row.isHidden()
    model = studio.table.model_
    assert {v.phase for v in model.views} == {'observed_retired', 'owner_played'}
    studio.history_filter.buttons['yours'].click()
    assert [v.phase for v in model.views] == ['owner_played']
    studio.history_filter.buttons['played'].click()                 # nothing Spindle saw play here
    assert studio.table.isHidden() and 'seen playing after Spindle placed it' in studio.empty.text()
    studio.history_filter.buttons['seen'].click()
    assert [v.phase for v in model.views] == ['observed_retired']
    assert 'not proof' in model.views[0].label
    studio.history_filter.buttons['expired'].click()
    assert studio.table.isHidden()
    assert 'never confirmed playing' in studio.empty.text()
    win.show_studio_tab('removed')
    assert [v.phase for v in model.views] == ['expired_unobserved']
    assert studio.tab_buttons['removed'].text() == 'Removed   1 + 1 expired'      # resolved; expired beside it
    studio.history_filter.buttons['all'].click()
    assert {v.phase for v in model.views} == {'expired_unobserved', 'owner_resolved'}
    tips = {k: t for k, _l, t in views.HISTORY_FILTERS}
    assert 'Not proof' in tips['seen'] and 'not something Spindle confirmed' in tips['yours']
    win.show_studio_tab('next')
    assert studio.history_row.isHidden()


def test_ambiguous_evidence_is_never_called_played(world):
    import preview_sim
    scenario(world, 'connected')
    win = world.window
    rid = preview_sim.Seeder(world).accepted('syn0011', 'harbourlight')
    world.store.record_observation(rid, {'observation': 'same_track_ambiguous', 'when': 'playback'})
    win.refresh_queue()
    live = next(v for v in win._views if v.id == rid)
    assert 'cannot tell a new play from a replay' in live.label and 'not proof' in live.label
    assert world.store.retire_observed(rid, 'test', phase='expired_unobserved')
    win.refresh_queue()
    gone = next(v for v in win.past_views() if v.id == rid)
    assert views.history_group(gone) == 'expired'
    assert 'not proof' in gone.label
    assert 'played' not in gone.label.lower().replace('playing', '')


# --------------------------------------------------------------------------- the normal app and keyboard

def test_a_normal_window_shows_no_preview_or_other_provider(apple_window, qapp):
    w = apple_window
    assert w.runtime is None and w.provider_panels == []
    assert all(_inspect_visible(w)) and 'Inspect Apple Music' in w.actions
    for key in ('now', 'studio', 'activity', 'stats', 'settings'):
        w.show_page(key)
        pump(qapp)
        texts = visible_texts(w)
        for word in NOT_FOR_APPLE_USERS:
            if key == 'settings' and word == 'spotify':
                continue            # 0.9.0: Settings offers Spotify as an opt-in music service
            assert word not in texts, (key, word)
    w.show_page('settings')
    pump(qapp)
    assert 'music service' in visible_texts(w) and w.settings_page.music_section.state.text().startswith('Not set up')
    w.open_mini()
    pump(qapp)
    assert not w.mini_window.attention.isVisible()
    menu = w.mini_window.show_menu()
    names = walk(menu)
    assert 'Nothing needs you' in names and not names['Nothing needs you'].isEnabled()
    assert not any(word in ' '.join(names).lower() for word in NOT_FOR_APPLE_USERS)
    shut(menu)
    w.open_micro()
    pump(qapp)
    for word in NOT_FOR_APPLE_USERS:
        assert word not in visible_texts(w.micro_window)
        assert word not in visible_texts(w.mini_window)


def test_keyboard_shortcuts_and_tab_order(world, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    scenario(world, 'connected')
    win = world.window
    win.activateWindow()
    QTest.keyClick(win, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
    pump(qapp, 0.2)
    assert win.stack.currentWidget() is win.studio_page
    studio = win.studio_page
    win.show_studio_tab('played')
    pump(qapp)
    # Tab moves from the search field to the history filter (the window's own focus chain).
    def tab_stops(start, steps=400):
        out, w = [], start
        for _ in range(steps):
            w = w.nextInFocusChain()
            if w is start:
                break
            if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus:
                out.append(w)
        return out
    reached = tab_stops(studio.search)
    assert studio.history_filter.buttons['all'] in reached
    assert reached.index(studio.history_filter.buttons['all']) < reached.index(studio.history_filter.buttons['seen'])
    button = studio.history_filter.buttons['all']
    button.setFocus()
    QTest.keyClick(studio.history_filter, Qt.Key.Key_Right)
    pump(qapp)
    assert studio.history_filter.value() == 'played'
    # The provider diagnostics' Refresh is a real, focusable button with a name.
    panel = win.provider_panels[1]
    assert panel.refresh_button.focusPolicy() != Qt.FocusPolicy.NoFocus
    assert panel.refresh_button.accessibleName() == 'Refresh'
    win.activateWindow()                     # a passing line popup may have taken the active window
    pump(qapp)
    QTest.keyClick(win, Qt.Key.Key_5, Qt.KeyboardModifier.ControlModifier)
    pump(qapp, 0.2)
    assert win.stack.currentWidget() is win.settings_page
