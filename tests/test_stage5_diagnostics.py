"""Stage 5: the provider diagnostics follow pauses, recoveries and the end of a wait as they happen.

The delivery worker says when what the diagnostics show changes (on its own thread); the window
applies it once per pass of its event loop, on its thread. The end of a wait is one timer at the
deadline. No status line, navigation, polling or extra provider call is needed for the panel to be
right. The synthetic provider exists only in tests and the developer preview."""
from __future__ import annotations

import threading

from spindle.providers.contracts import RateLimited
from test_stage4_ui import apple_window, pump, scenario, world  # noqa: F401  (fixtures)


def _ready(world, qapp):
    import preview_sim
    scenario(world, 'connected')
    preview_sim.Seeder(world).accepted('syn0011', 'harbourlight')      # so the worker reads playback
    world.window.refresh_queue()
    pump(qapp)
    win = world.window
    assert win.provider_panels and all(p.report.can_deliver for p in win.provider_panels)
    return win


def _quiet(win):
    said = []
    win.bus.status.connect(said.append)
    return said


def _on_worker_thread(world):
    thread = threading.Thread(target=world.worker.run_once)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()


def test_a_pause_raised_from_a_read_reaches_the_panel_without_a_status_line_or_navigation(world, qapp):
    win = _ready(world, qapp)
    said = _quiet(win)
    world.provider.fail_next('read_rate_limited')        # the next playback read: "too many requests"
    _on_worker_thread(world)
    assert world.synthetic_session.paused_for(world.clock) > 0
    assert all(p.report.can_deliver for p in win.provider_panels)       # queued to the window's thread
    pump(qapp)
    assert said == []                                                   # no status line carried it
    for panel in win.provider_panels:
        assert not panel.report.can_deliver and panel.report.blocker.startswith('waiting')
    timer = win._provider_wait_timer                                    # one wake, at the deadline
    assert timer.isActive() and timer.isSingleShot() and 25_000 < timer.remainingTime() <= 30_250


def test_a_recovery_after_the_wait_reaches_the_panel_the_same_way(world, qapp):
    win = _ready(world, qapp)
    world.provider.fail_next('read_rate_limited')
    _on_worker_thread(world)
    pump(qapp)
    assert not win.provider_panels[0].report.can_deliver
    world.clock.advance(31)                     # the wait is over and the next read works
    world.worker._next_watch = 0.0
    told = []
    win.bus.health.connect(told.append)
    _on_worker_thread(world)
    pump(qapp)
    assert told and all(s is world.runtime.session for s in told)     # the worker reported the recovery
    for panel in win.provider_panels:
        assert panel.report.can_deliver
        assert 'too many requests' in dict(panel.report.rows)['Last problem']


def test_the_end_of_a_wait_is_shown_by_its_single_wake_with_no_provider_call(world, qapp, monkeypatch):
    win = _ready(world, qapp)
    real, calls = world.provider.playback, []

    def limited():
        calls.append(1)
        raise RateLimited('Too many requests.', 0.3)
    monkeypatch.setattr(world.provider, 'playback', limited)
    world.worker.run_once()                     # on the window's thread this time
    monkeypatch.setattr(world.provider, 'playback', real)
    pump(qapp)
    assert all(not p.report.can_deliver for p in win.provider_panels)
    timer = win._provider_wait_timer
    assert timer.isActive() and timer.remainingTime() <= 550
    pump(qapp, 0.9)                             # nothing is done meanwhile: no navigation, no status
    assert all(p.report.can_deliver for p in win.provider_panels)
    assert not timer.isActive() and calls == [1]


def test_diagnostics_about_a_session_no_longer_active_are_dropped(world, qapp):
    win = _ready(world, qapp)
    old = world.runtime.session
    win.switch_provider(world.apple_session)
    pump(qapp)
    redraw = win._panels_redraw
    win._health_changed(old)                    # a late event about the previous session
    assert not redraw.isActive()


def test_a_normal_apple_window_never_redraws_provider_panels(apple_window, qapp):
    w = apple_window
    assert w.provider_panels == []
    w.bus.health.emit(None)
    pump(qapp)
    assert not w._panels_redraw.isActive() and w.provider_panels == []
