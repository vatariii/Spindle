"""Stage 3: owner recovery controls in the window, and the developer-only desktop preview.

Runs offscreen in a throwaway data folder. The preview's delivery worker is stepped with
run_once(); no background thread is started, and nothing may reach the network.
"""
import importlib
import importlib.util
import socket
import sys
import time
import urllib.request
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


def pump(app, seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if time.monotonic() >= end:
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
    """The developer preview, built the way tools/provider_preview.py builds it."""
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


def view(window, rid):
    window.refresh_queue()
    return next(v for v in window._views if v.id == rid)


def apple_row(window, phase):
    """An Apple Music request in the given delivery state, through the store's own calls."""
    store = window.store
    rid, _ = store.add(APPLE_SONG, 'v1', 'quietfox', cooldown_seconds=0)
    if phase == 'pending':
        return rid
    token = store.claim(rid, 'legacy', owner='test')
    if phase == 'claimed':
        return rid
    if phase == 'queued':
        store.mark_queued(rid)
        return rid
    store.mark_add_in_flight(rid, token, {})
    if phase == 'quarantined':
        store.quarantine(rid, 'Could not confirm it in Playing Next.')
    return rid


# --------------------------------------------------------------------------- recovery actions

def test_apple_rows_offer_the_right_recovery_actions(apple_window):
    w = apple_window
    pending = view(w, apple_row(w, 'pending'))
    assert pending.actions == ('open', 'wake', 'played', 'remove')
    assert 'Nothing has been sent' in views.action_text(pending, 'remove')[2]
    w.store.change(pending.id, 'removed')

    claimed = view(w, apple_row(w, 'claimed'))
    assert claimed.actions == ('open',)
    w.store.release_stale_claim(claimed.id, 'test')
    w.store.change(claimed.id, 'removed')

    checking = view(w, apple_row(w, 'add_in_flight'))
    assert checking.actions == ('open', 'check', 'played', 'resolve')
    assert checking.expect == ('verifying', 'add_in_flight')
    icon, label, tip = views.action_text(checking, 'check')
    assert label == 'Check Playing Next' and 'read only' in tip
    _, label, tip = views.action_text(checking, 'resolve')
    assert label == 'Mark resolved (stop tracking)'
    assert 'Nothing is cancelled' in tip and 'Apple Music' in tip
    w.store.owner_resolve(checking.id)

    look = view(w, apple_row(w, 'quarantined'))
    assert look.actions == ('open', 'check', 'played', 'retry', 'resolve')
    assert views.action_text(look, 'retry')[1] == 'Retry anyway'
    assert 'twice' in views.action_text(look, 'retry')[2]
    w.store.owner_resolve(look.id)

    queued = view(w, apple_row(w, 'queued'))
    assert queued.actions == ('open', 'played', 'remove')
    assert "doesn't remove the song from Apple Music" in views.action_text(queued, 'remove')[2]


def test_append_rows_use_the_providers_own_words(world):
    import preview_sim
    preview_sim.apply_scenario(world, 'unknown')
    look = next(v for v in world.window._views if v.phase == 'quarantined')
    assert look.actions == ('check', 'played', 'retry', 'resolve')       # no Apple link to open
    assert views.action_text(look, 'check')[1] == 'Check queue'
    assert 'Synthetic test provider' in views.action_text(look, 'resolve')[2]
    preview_sim.apply_scenario(world, 'accepted')
    accepted = [v for v in world.window._views if v.status == 'queued']
    assert accepted and all(v.actions == ('played', 'remove') for v in accepted)
    assert all('Synthetic test provider' in views.action_text(v, 'remove')[2] for v in accepted)


def test_check_goes_through_the_original_handlers(apple_window, world, monkeypatch):
    w = apple_window
    rid = apple_row(w, 'add_in_flight')
    view(w, rid)
    woken = []
    monkeypatch.setattr(w.auto_queue, 'wake', lambda request_id=None: woken.append(request_id))
    w._request_action(rid, 'check')
    assert woken == [rid]
    assert w.store.delivery_state(rid)['delivery_phase'] == 'add_in_flight'

    import preview_sim
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    sent = world.provider.submissions
    win._request_action(look.id, 'check')
    world.worker.run_once()
    assert world.provider.submissions == sent                       # read only
    assert any('Nothing was sent' in m for _, m, _ in win.entries[:3])
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('verifying', 'quarantined')


def test_resolve_and_played_record_the_owners_decision(world):
    import preview_sim
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    win._request_action(look.id, 'resolve')
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('removed', 'owner_resolved')
    assert any('nothing was cancelled' in m for _, m, _ in win.entries[:2])

    preview_sim.apply_scenario(world, 'unknown')
    look = next(v for v in win._views if v.phase == 'quarantined')
    win._request_action(look.id, 'played')
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('played', 'owner_played')


def test_remove_is_refused_while_a_request_may_be_in_the_player(world):
    import preview_sim
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    win._request_action(look.id, 'remove')
    assert world.store.delivery_state(look.id)['status'] == 'verifying'
    assert 'Mark resolved' in win.entries[0][1]


def test_retry_needs_confirmation_and_then_wakes_delivery(world, monkeypatch):
    import preview_sim
    from spindle.gui.dialogs import ConfirmDialog
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    asked = []

    def confirm(self):
        asked.append((self.windowTitle(), self.cancel_button.isDefault(), self.confirm_button.isDefault()))
        return 1
    monkeypatch.setattr(ConfirmDialog, 'exec', confirm)
    woken = []
    real_wake = world.worker.wake
    monkeypatch.setattr(world.worker, 'wake', lambda request_id=None: (woken.append(request_id),
                                                                       real_wake(request_id)))
    sent = world.provider.submissions
    win._request_action(look.id, 'retry')
    assert asked == [('Send it again?', True, False)]
    assert world.store.delivery_state(look.id)['status'] == 'pending'
    assert look.id in woken
    world.worker.run_once()
    assert world.provider.submissions == sent + 1


@pytest.mark.parametrize('answer', [0, False])
def test_retry_cancelled_or_dismissed_changes_nothing(world, monkeypatch, answer):
    import preview_sim
    from spindle.gui.dialogs import ConfirmDialog
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    monkeypatch.setattr(ConfirmDialog, 'exec', lambda self: answer)
    win._request_action(look.id, 'retry')
    state = world.store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('verifying', 'quarantined')
    assert 'not sent again' in win.entries[0][1]


def test_retry_dialog_defaults_to_cancel(qapp, apple_window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from spindle.gui.dialogs import ConfirmDialog
    dialog = ConfirmDialog('Send it again?', 'It could play twice.', 'Send again', parent=apple_window)
    dialog.show()
    pump(qapp)
    assert dialog.cancel_button.isDefault() and not dialog.confirm_button.isDefault()
    assert dialog.focusWidget() is dialog.cancel_button
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    assert dialog.result() == 0
    dialog = ConfirmDialog('Send it again?', 'It could play twice.', 'Send again', parent=apple_window)
    dialog.show()
    pump(qapp)
    dialog.close()                               # the window's close button
    assert dialog.result() == 0
    dialog = ConfirmDialog('Send it again?', 'It could play twice.', 'Send again', parent=apple_window)
    dialog.show()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == 0


@pytest.mark.parametrize('action', ['played', 'resolve', 'retry'])
def test_a_request_that_changed_after_it_was_shown_is_left_alone(world, monkeypatch, action):
    import preview_sim
    from spindle.gui.dialogs import ConfirmDialog
    monkeypatch.setattr(ConfirmDialog, 'exec', lambda self: 1)
    preview_sim.apply_scenario(world, 'unknown')
    win = world.window
    look = next(v for v in win._views if v.phase == 'quarantined')
    # Behind the window's back (chat, the worker or another click): sent again and accepted.
    store = world.store
    store.retry_uncertain(look.id, acknowledge_duplicate_risk=True)
    token = store.claim(look.id, 'synthetic', owner='other')
    store.mark_add_in_flight(look.id, token, {})
    store.record_acceptance(look.id, token)
    win._request_action(look.id, action)
    state = store.delivery_state(look.id)
    assert (state['status'], state['delivery_phase']) == ('queued', 'accepted')
    assert win.entries[0][1].startswith(f'Request #{look.id} changed before your action (now ')
    assert win.entries[0][1].endswith('Nothing was done.')


# --------------------------------------------------------------------------- history

def test_history_says_how_a_request_ended_and_never_counts_it_as_proof(world):
    import preview_sim
    preview_sim.apply_scenario(world, 'connected')
    labels = {v.phase: v.label for v in world.window._past}
    assert labels['owner_played'] == 'Marked played by you'
    assert labels['owner_resolved'] == 'Marked resolved. Not cancelled in Synthetic test provider'
    assert labels['observed_retired'] == 'Matching track seen playing (not proof)'
    assert labels['expired_unobserved'] == 'No longer tracked (never seen playing)'
    stats = world.window.history.stats('all', None)
    assert stats.confirmed == 0
    assert stats.played == 1            # only the one you marked played


def test_apple_history_labels(apple_window):
    w = apple_window
    rid = apple_row(w, 'quarantined')
    w.store.owner_resolve(rid, 'Apple Music')
    w.refresh_queue()
    past = next(v for v in w._past if v.id == rid)
    assert past.label == 'Marked resolved. Not cancelled in Apple Music'


# --------------------------------------------------------------------------- the preview

def test_every_scenario_builds_and_runs(world, qapp):
    import preview_panel
    import preview_sim
    panel = preview_panel.PreviewPanel(world, interactive=False)
    expected = {'first_launch': 'apple_music', 'apple': 'apple_music'}
    for key in preview_sim.SCENARIOS:
        panel.apply(key)
        for _ in range(4):
            world.worker.run_once()
        pump(qapp, 0.02)
        assert world.active().name == expected.get(key, 'synthetic'), key
        assert world.window.preview_badge is not None and world.window.preview_badge.isVisible()
    panel.dispose()


def test_scenarios_show_what_they_promise(world):
    import preview_sim
    preview_sim.apply_scenario(world, 'first_launch')
    assert world.store.active() == [] and world.window.track is None
    preview_sim.apply_scenario(world, 'accepted')
    assert any('matching_track_playing' in (r.observation or '') for r in world.store.active())
    preview_sim.apply_scenario(world, 'rate_limited')
    sent = world.provider.submissions
    world.worker.run_once()
    assert world.provider.submissions == sent        # the provider asked Spindle to wait
    preview_sim.apply_scenario(world, 'no_device')
    world.worker.run_once()
    row = world.store.active()[0]
    assert (row.status, row.delivery_outcome) == ('pending', 'rejected')
    preview_sim.apply_scenario(world, 'reconnect')
    world.worker.run_once()
    row = world.store.active()[0]
    assert (row.status, row.delivery_outcome) == ('pending', 'not_sent')
    preview_sim.apply_scenario(world, 'missing_art')
    assert world.window.track is not None and world.window.track.duration_ms == 0
    assert world.art.image('synthetic:syn0009') is None
    preview_sim.apply_scenario(world, 'apple')
    world.worker.run_once()
    assert world.apple_bridge.adds == 1              # Play Next into the simulated Apple Music


def test_the_panel_reports_waits_and_offers_only_safe_retries(world, qapp):
    import preview_panel
    panel = preview_panel.PreviewPanel(world, interactive=False)
    panel.apply('rate_limited')
    assert not panel.wait_line.isHidden() and panel._tick.isActive()
    assert panel.retry_row.isHidden()               # never while the provider asked Spindle to wait
    panel.apply('no_device')
    world.worker.run_once()
    panel.refresh()
    assert not panel.retry_row.isHidden()           # refused: provably nothing was added
    assert panel.wait_line.isHidden() and not panel._tick.isActive()
    panel.apply('unknown')
    assert panel.retry_row.isHidden()               # an uncertain add is never offered here
    panel.dispose()


def test_switching_both_ways_and_the_held_filter(world, qapp):
    import preview_panel
    import preview_sim
    preview_sim.apply_scenario(world, 'held')
    win = world.window
    assert {v.key for v in win._views if v.provider == 'apple_music'} == {'held'}
    assert '3 held for another provider' in win.now_page.summary.text()
    win.show_studio_tab('held')
    pump(qapp)
    studio = win.studio_page
    assert studio.current_tab == 'held'
    assert studio.table.model_.rowCount() == 3

    dialog = preview_panel.SwitchDialog(world, world.apple_session)
    assert not dialog.blocked
    assert dialog.sentence.text() == world.runtime.summary(world.apple_session).sentence()
    world.runtime.switch(world.apple_session)
    pump(qapp)
    assert win.provider_session.is_apple and win.player_name() == 'Apple Music'
    assert {v.key for v in win._views if v.provider == 'synthetic'} == {'held'}
    assert not any(v.key == 'held' for v in win._views if v.provider == 'apple_music')
    world.runtime.switch(world.synthetic_session)
    pump(qapp)
    assert not win.provider_session.is_apple


def test_a_switch_is_blocked_while_a_request_is_unresolved(world):
    import preview_panel
    import preview_sim
    from spindle.providers.runtime import ProviderSwitchBlocked
    preview_sim.apply_scenario(world, 'unknown')
    dialog = preview_panel.SwitchDialog(world, world.apple_session)
    assert dialog.blocked and dialog.confirm_button is None
    assert 'unresolved' in dialog.sentence.text()
    with pytest.raises(ProviderSwitchBlocked):
        world.runtime.switch(world.apple_session)
    panel = preview_panel.PreviewPanel(world, interactive=False)
    assert panel._switch_to(world.apple_session) is False
    assert not world.active().is_apple
    panel.dispose()


def test_onboarding_defaults_to_apple_and_spotify_is_only_a_reference(world):
    import preview_panel
    dialog = preview_panel.ProviderChoiceDialog(world)
    assert dialog.choice == 'apple_music'
    assert not dialog.spotify.isEnabled()
    assert 'design reference only, not available in Spindle' in dialog.spotify.accessibleName()
    assert not dialog.back.isEnabled()
    dialog.select('synthetic')
    dialog.go_on()
    assert dialog.step == 1 and dialog.back.isEnabled() and 'approximate' in dialog.summary.text()
    dialog.go_back()
    assert dialog.step == 0
    dialog.skip_choice()
    assert dialog.choice == 'apple_music'
    from PySide6.QtWidgets import QLineEdit
    for d in (dialog, preview_panel.ConsentDialog('Synthetic test provider')):
        assert not d.findChildren(QLineEdit)      # nothing to type: no credentials, ever


def test_connection_states_follow_the_consent_dialog(world, monkeypatch):
    import preview_panel
    panel = preview_panel.PreviewPanel(world, interactive=True)
    monkeypatch.setattr(preview_panel.ConsentDialog, 'exec', lambda self: 0)
    panel.connect_provider()
    assert world.provider.access == 'refused'
    assert panel.connect_button.text() == 'Reconnect…'
    monkeypatch.setattr(preview_panel.ConsentDialog, 'exec', lambda self: 1)
    panel.connect_provider()
    assert world.provider.access == 'connected'
    panel.set_access('expired', 'Access expired.')
    assert 'Access expired' in panel.access_line.text()
    panel.set_device('restricted')
    assert 'restricted' in panel.access_line.text()
    panel.dispose()


def test_scripted_chat_goes_through_the_command_engine(world):
    import preview_panel
    import preview_sim
    preview_sim.apply_scenario(world, 'connected')
    panel = preview_panel.PreviewPanel(world, interactive=False)
    panel.chat('!sr slow orbit')        # already accepted in this scenario
    panel.chat('!sr lighthouse radio')
    assert 'Request #' in world.replies[0][2] and 'Lighthouse Radio' in world.replies[0][2]
    assert 'already in the request queue' in world.replies[1][2]
    assert panel.replies.count() == 2
    panel.dispose()


def test_compact_windows_handle_missing_art_long_text_and_nothing_playing(world, qapp):
    import preview_panel
    panel = preview_panel.PreviewPanel(world, interactive=False)
    win = world.window
    for opener, name in ((win.open_listen, 'listen_window'), (win.open_mini, 'mini_window'),
                         (win.open_micro, 'micro_window')):
        opener()
        child = getattr(win, name)
        for key in ('missing_art', 'long_titles', 'first_launch', 'no_device'):
            panel.apply(key)
            panel.toggle_pause()
            pump(qapp, 0.03)
            assert child.isVisible(), (name, key)
            assert child.badge is not None and child.badge.isVisible()
            child.grab()            # paints without raising
    panel.dispose()


def test_the_preview_never_touches_the_network(qapp, tmp_path, monkeypatch):
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise OSError('network disabled in this test')
    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket.socket, 'connect_ex', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    monkeypatch.setattr(urllib.request, 'urlopen', refuse)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    import preview_panel
    import preview_sim
    w = preview_sim.build_preview(tmp_path)
    w.window.show()
    panel = preview_panel.PreviewPanel(w, interactive=False)
    w.window.open_listen()
    w.window.open_mini()
    w.window.open_micro()
    for key in preview_sim.SCENARIOS:
        panel.apply(key)
        for _ in range(3):
            w.worker.run_once()
        w.window.refresh_queue()
        w.window.show_studio_tab('look')
        pump(qapp, 0.03)
    panel.chat('!sr static bloom')
    pump(qapp, 0.2)
    assert calls == []
    panel.dispose()
    close_window(w.window)
    w.store.close()


def test_the_preview_refuses_to_run_when_frozen(monkeypatch, tmp_path):
    import provider_preview
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    before = set(Path(provider_preview.tempfile.gettempdir()).glob('spindle-preview-*'))
    with pytest.raises(SystemExit):
        provider_preview.main([])
    assert set(Path(provider_preview.tempfile.gettempdir()).glob('spindle-preview-*')) == before
    for name in ('preview_sim', 'preview_panel'):
        spec = importlib.util.spec_from_file_location(f'{name}_frozen_check', TOOLS / f'{name}.py')
        with pytest.raises(ImportError):
            spec.loader.exec_module(importlib.util.module_from_spec(spec))


def test_the_preview_profile_is_its_own(tmp_path):
    import provider_preview
    with pytest.raises(RuntimeError):       # Spindle is already imported in this process
        provider_preview.point_profile_at(tmp_path)
    kept = tmp_path / 'kept'
    folder, keep = provider_preview.prepare_profile(str(kept))
    assert keep and (kept / provider_preview.MARKER).is_file()
    other = tmp_path / 'not-a-preview'
    other.mkdir()
    (other / 'requests.db').write_text('x')
    with pytest.raises(SystemExit):
        provider_preview.prepare_profile(str(other))
    with pytest.raises(SystemExit):
        provider_preview.clean(other)
    assert (other / 'requests.db').exists()
    provider_preview.clean(kept)
    assert not kept.exists()
    folder, keep = provider_preview.prepare_profile(None)
    assert not keep and folder.is_dir() and folder.name.startswith('spindle-preview-')
    folder.rmdir()


# --------------------------------------------------------------------------- the normal app

def test_a_normal_window_has_no_other_provider(apple_window):
    w = apple_window
    assert w.runtime is None and w.alternate_session is None
    assert w.provider_session.is_apple and w.apple_session is w.provider_session
    assert w.auto_queue.session is None or w.auto_queue.session.is_apple
    assert w.store.providers == frozenset({'apple_music', 'spotify'})    # 0.9.0 keeps both services' requests
    assert w.music is not None and w.music.session is None              # no Client ID saved: Spotify is off
    assert w.preview_badge is None and w.preview_label is None
    assert w.windowTitle() == 'Spindle'
    ui = (ROOT / 'spindle' / 'ui.py').read_text(encoding='utf-8')
    assert 'environ' not in ui and 'argv' not in ui.replace('QApplication(sys.argv)', '')


def test_an_alternate_session_must_pass_the_usual_checks(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    from spindle.providers.contracts import SYNTHETIC
    from spindle.providers.fake import FakeProvider
    from spindle.providers.session import APPLE_PROFILE, ProviderCatalog, ProviderSession
    provider = FakeProvider()
    unchecked = ProviderSession(APPLE_PROFILE.__class__(SYNTHETIC, 'x', frozenset(), synthetic=True),
                                ProviderCatalog(provider, 'x'), provider)

    class Services:
        alternate_session = unchecked
        network = False
    with pytest.raises(Exception):
        ui.SpindleWindow(start_services=False, services=Services())


def test_art_keys_never_collide(world, qapp):
    assert views.art_key('apple_music', '9100000001') == '9100000001'
    assert views.art_key('synthetic', '9100000001') == 'synthetic:9100000001'
    assert views.art_key('synthetic', '') == ''
    thumbs = world.window.thumbs
    assert not thumbs.network
    apple = thumbs.image('9100000001')
    synthetic = thumbs.image('synthetic:9100000001')
    assert apple is not None and synthetic is not None
    assert 'apple_music:9100000001' in thumbs._memory and 'synthetic:9100000001' in thumbs._memory
    assert '9100000001' not in thumbs._memory           # never stored under Apple's own cache key
    assert apple.pixel(40, 40) != synthetic.pixel(40, 40) or apple.pixel(200, 200) != synthetic.pixel(200, 200)
    assert world.art.image('synthetic:syn0009') is None
    assert world.art.image('9100000001') is None         # a bare ID is Apple's, never drawn here
    import preview_sim
    preview_sim.apply_scenario(world, 'held')
    keys = {v.art_key for v in world.window._views}
    assert {'9100000001', 'synthetic:syn0004'} <= keys


def test_preview_code_stays_in_tools():
    """Nothing in the app imports the preview, so no build can carry it."""
    for path in (ROOT / 'spindle').rglob('*.py'):
        source = path.read_text(encoding='utf-8')
        for name in ('preview_sim', 'preview_panel', 'provider_preview', 'synthetic_provider_demo'):
            assert name not in source, (path, name)
    ui = (ROOT / 'spindle' / 'ui.py').read_text(encoding='utf-8').lower()
    assert 'fake' not in ui and 'synthetic' not in ui


def test_the_panel_never_shows_the_account_name():
    from pathlib import Path
    from preview_panel import shown_path
    inside = Path.home() / 'AppData' / 'Local' / 'Temp' / 'spindle-preview-x'
    assert shown_path(inside) == '%USERPROFILE%' + str(inside)[len(str(Path.home())):]
    assert Path.home().name not in shown_path(inside)
