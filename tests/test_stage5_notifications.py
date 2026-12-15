"""Stage 5: a provider switch's notifications can never leave stale state behind.

Notifications are delivered one at a time; what a listener hands to the window's thread carries the
switch's generation or the session it was read from, and is checked where the window applies it.
Overlaps are made deterministic with events, not sleeps. The synthetic provider exists only in tests
and the developer preview; a normal run never builds a runtime."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest

from spindle.models import Track
from spindle.providers.runtime import ProviderRuntime
from spindle.providers.session import ProviderCatalog, ProviderSession
from test_stage3_findings import FakeBridge, FakeCatalog, demo
from test_stage4_ui import apple_window, pump, scenario, world  # noqa: F401  (fixtures)

WAIT = 10


@pytest.fixture
def runtime(tmp_path):
    env = demo.build(tmp_path)
    apple = ProviderSession.apple(FakeCatalog(), FakeBridge())
    yield env, ProviderRuntime(env.store, env.engine, env.worker, env.session), apple
    env.worker.stop()
    env.store.close()


def _in_thread(fn):
    done = threading.Event()
    box = {}

    def run():
        try:
            box['value'] = fn()
        except BaseException as exc:       # pragma: no cover - surfaced by the assertion
            box['error'] = exc
        finally:
            done.set()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, done, box


# The runtime ----------------------------------------------------------------------------------------

def test_a_listener_still_running_for_an_older_switch_always_finishes_before_the_newer_one_starts(runtime):
    env, rt, apple = runtime
    entered, release = threading.Event(), threading.Event()
    applied = []                    # what each listener ends up showing, in the order calls finish

    def slow(session):
        if session is apple:
            entered.set()
            assert release.wait(WAIT)
        applied.append(('slow', session.name))

    rt.listeners[:] = [slow, lambda s: applied.append(('fast', s.name))]
    first, first_done, first_box = _in_thread(lambda: rt.switch(apple))
    assert entered.wait(WAIT)                       # the first notification is inside `slow`
    second, second_done, second_box = _in_thread(lambda: rt.switch(env.session))
    deadline = time.monotonic() + WAIT
    while rt.generation < 2:                        # the newer switch has committed ...
        assert not second_done.is_set() and time.monotonic() < deadline, second_box
        time.sleep(0.005)
    assert not second_done.wait(0.3)                # ... and waits: no listener hears it yet
    assert applied == []
    release.set()
    assert first_done.wait(WAIT) and second_done.wait(WAIT)
    assert 'error' not in first_box and 'error' not in second_box
    # The older call finished first; the newer switch then told every listener; the older
    # notification stopped before telling `fast` about a session no longer active.
    assert applied == [('slow', 'apple_music'), ('slow', 'synthetic'), ('fast', 'synthetic')]
    assert rt.session is env.session and rt.generation == 2
    assert first_box['value'].generation == 1 and not rt.is_current(first_box['value'].generation)
    assert second_box['value'].generation == 2 and rt.is_current(second_box['value'].generation)


def test_listeners_know_which_switch_they_are_told_about(runtime):
    env, rt, apple = runtime
    seen = []
    rt.listeners[:] = [lambda s: seen.append((s.name, rt.delivering))]
    assert rt.delivering is None
    rt.switch(apple)
    rt.rebind()
    rt.switch(env.session)
    assert seen == [('apple_music', 1), ('apple_music', 1), ('synthetic', 2)] and rt.delivering is None


def test_a_listener_may_rebind_or_switch_from_inside_its_call(runtime):
    env, rt, apple = runtime
    seen = []

    def reentrant(session):
        seen.append((session.name, rt.delivering))
        if session is apple and len(seen) == 1:
            rt.rebind()                 # same thread, same generation: told again, no deadlock
            rt.switch(env.session)      # a newer switch from inside: delivered here and now
            assert rt.delivering == 1   # back in the outer call, its own generation again

    rt.listeners[:] = [reentrant, lambda s: seen.append(('second ' + s.name, rt.delivering))]
    summary = rt.switch(apple)
    assert seen == [('apple_music', 1), ('apple_music', 1), ('second apple_music', 1), ('synthetic', 2),
                    ('second synthetic', 2)]
    assert rt.session is env.session and not rt.is_current(summary.generation)


def test_a_failure_in_an_older_notification_does_not_outlive_a_newer_successful_one(runtime):
    env, rt, apple = runtime
    calls = []

    def fails_once(session):
        calls.append(session.name)
        if len(calls) == 1:
            rt.switch(env.session)       # a newer switch commits and notifies while this one fails
            raise RuntimeError('first call only')

    rt.listeners[:] = [fails_once]
    summary = rt.switch(apple)
    assert [f.error for f in summary.listener_failures] == ['RuntimeError']
    assert not rt.is_current(summary.generation)
    assert rt.listener_failures == ()                # the current generation's outcome: all told
    assert rt.rebind() == ()


# The window: checked where each update is applied --------------------------------------------------

def test_a_queued_switch_update_for_an_older_generation_is_dropped_where_it_is_applied(world, qapp):
    win, rt = world.window, world.runtime
    scenario(world, 'apple')
    thread, done, box = _in_thread(lambda: rt.switch(world.synthetic_session))   # queued for the window
    assert done.wait(WAIT) and 'error' not in box
    older = box['value'].generation
    win.switch_provider(world.apple_session)            # newer, applied at once on the window's thread
    assert rt.generation == older + 1
    entries = len(win.entries)
    pump(qapp)                                          # the queued, older update arrives now
    assert win.provider_session is world.apple_session
    assert len(win.entries) == entries                  # nothing re-applied or re-announced
    assert not win.provider_refresh_needed


def test_a_stale_failure_report_does_not_ask_for_a_refresh_the_newer_switch_made_unnecessary(world, qapp):
    win, rt = world.window, world.runtime
    scenario(world, 'apple')
    calls = []

    def fails_once(session):
        calls.append(session.name)
        if len(calls) == 1:
            rt.switch(world.apple_session)     # superseded while it fails; every listener is told again
            raise RuntimeError('first call only')

    rt.listeners.insert(0, fails_once)
    try:
        summary = win.switch_provider(world.synthetic_session)
    finally:
        rt.listeners.remove(fails_once)
    pump(qapp)
    assert summary.listener_failures and not rt.is_current(summary.generation)
    assert win.provider_session is world.apple_session is rt.session
    assert not win.provider_refresh_needed and 'Refresh provider view' not in win.actions
    assert not any('could not update' in m for _, m, _ in win.entries[:5])


def test_results_read_before_a_same_provider_reconnect_never_replace_the_new_sessions(world, qapp):
    win, rt = world.window, world.runtime
    scenario(world, 'connected')
    old = rt.session
    assert old.name == 'synthetic'
    late = Track('Late Answer', 'Old Session', 'Before Reconnect', 180000, 'late-1', provider='synthetic')
    late_details = {'key': (late.title, late.artist, late.album), 'position_ms': 1000, 'duration_ms': 180000,
                    'updated': 0.0, 'playing': True, 'thumbnail': None}
    # Read from the old session and handed to the window's thread before the reconnect commits ...
    thread, done, box = _in_thread(lambda: (win.on_media(late, session=old),
                                            win.on_media_details(late_details, session=old)))
    assert done.wait(WAIT) and 'error' not in box
    renewed = ProviderSession.synthetic(old.profile, ProviderCatalog(world.provider, 'Synthetic'), world.provider,
                                        allow_synthetic=True)
    summary = win.switch_provider(renewed)
    assert summary.reconnect and rt.session is renewed and win.provider_session is renewed
    pump(qapp)                                          # ... and applied after it: dropped there
    assert win.track != late and (win.details or {}).get('key') != late_details['key']
    # Read from the old session after the reconnect: dropped before anything is touched.
    current_engine = win.engine.get_current()
    win.on_media(replace(late, title='Later Still'), session=old)
    win.on_media_details(late_details, session=old)
    pump(qapp)
    assert win.engine.get_current() == current_engine and win.track != late
    # The new session's own results are shown.
    fresh = Track('Fresh Answer', 'New Session', 'After Reconnect', 200000, 'fresh-1', provider='synthetic')
    win.on_media(fresh, session=renewed)
    pump(qapp)
    assert win.track == fresh


def test_a_normal_window_applies_its_monitor_results_without_any_session(apple_window, qapp):
    from test_stage4_ui import APPLE_SONG
    assert apple_window.runtime is None
    apple_window.on_media(APPLE_SONG)
    pump(qapp)
    assert apple_window.track == APPLE_SONG and apple_window.engine.get_current() == APPLE_SONG
