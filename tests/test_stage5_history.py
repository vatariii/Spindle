"""Stage 5: the same song starting again is never proof, and history keeps every outcome apart.

A seek back to the start timed near the end of a song reads exactly like the song ending and
beginning again, so both are kept as the same matching evidence ("a replay or a seek"), never as
played. History tells apart Spindle's own outcome (played), the streamer's decisions (marked played,
marked resolved) and evidence (seen playing, expired unobserved); the Played and Removed tabs count
by the same rules as Stats. Offline only: the synthetic provider and fake clocks."""
from __future__ import annotations

import pytest

from spindle.gui import data as views
from spindle.models import Track
from test_stage3_findings import demo, request, state
from test_stage4_engine import _same_track_playing, evidence
from test_stage4_ui import pump, scenario, world  # noqa: F401  (fixture)


@pytest.fixture
def env(tmp_path):
    e = demo.build(tmp_path)
    yield e
    e.worker.stop()
    e.store.close()


def _near_the_end_then_back_to_the_start(env, *, pause_between=False):
    duration = env.provider.track('syn0004').duration_ms
    env.provider.progress_ms = duration - 5_000
    env.clock.advance(16)
    env.step()
    if pause_between:
        env.provider.paused = True
        env.clock.advance(8)
        env.step()
        env.provider.paused = False
    env.provider.progress_ms = 6_000        # a new play, or the listener dragging back to the start
    env.clock.advance(16)
    env.step()


def _live_view(env, rid):
    live = views.view_requests(env.store.active(), native_enabled=False, background_line=False,
                               protect_foreground=False, active_provider='synthetic')
    return next(v for v in live if v.id == rid)


@pytest.mark.parametrize('pause_between', [False, True])
def test_a_seek_back_timed_like_a_restart_is_kept_as_matching_evidence_and_never_as_played(env, pause_between):
    rid = _same_track_playing(env)
    _near_the_end_then_back_to_the_start(env, pause_between=pause_between)
    seen = evidence(env, rid)
    assert seen['observation'] == 'matching_track_playing' and seen['occurrence'] == 'restart_or_seek'
    row = state(env, rid)
    assert (row['status'], row['delivery_phase']) == ('queued', 'accepted')          # nothing promoted
    assert any('a new play, or a seek back to the start' in m and 'cannot tell' in m for m in env.statuses)
    live = _live_view(env, rid)
    assert 'seek back to the start' in live.label and 'not proof' in live.label
    # Playback moves on: the request leaves the live list as "seen", never as played.
    env.provider.current = env.provider.track('syn0001')
    env.provider.progress_ms = 2_000
    env.clock.advance(16)
    env.step()
    row = state(env, rid)
    assert (row['status'], row['delivery_phase']) == ('played', 'observed_retired')
    past = views.past_view(next(r for r in views.History(env.store.path).recent() if r.id == rid))
    assert views.history_group(past) == 'seen'
    assert 'replay or a seek' in past.label and 'not proof' in past.label
    assert views.history_counts([past]) == {'played': 0, 'seen': 1, 'removed': 0, 'expired': 0}
    stats = views.History(env.store.path).stats('All time', None)
    assert stats.played == 0 and stats.confirmed == 0


def test_a_missing_read_in_between_makes_the_same_song_ambiguous_not_a_new_play(env):
    rid = _same_track_playing(env)
    duration = env.provider.track('syn0004').duration_ms
    env.provider.progress_ms = duration - 5_000
    env.clock.advance(16)
    env.step()
    devices = env.provider.devices_list
    env.provider.devices_list = []                   # no snapshot for a long while
    env.clock.advance(duration / 1000 + 30)
    env.step()
    env.provider.devices_list = devices
    env.provider.progress_ms = 6_000
    env.clock.advance(16)
    env.step()
    assert evidence(env, rid)['observation'] == 'same_track_ambiguous'
    assert 'cannot tell a new play from a replay' in _live_view(env, rid).label


def test_the_studio_tabs_count_like_stats_and_name_seen_and_expired_beside_the_number(world, qapp):
    scenario(world, 'connected')
    win, studio = world.window, world.window.studio_page
    # One Apple Music request Spindle saw play after placing it (status played, its own outcome).
    rid, _ = world.store.add(Track('Glass Coast', 'Noor Vale', 'Tidelines', 201000, '5551',
                                   url='https://music.apple.com/us/song/x/5551'), 'v9', 'viewer9', cooldown_seconds=0)
    world.store.change(rid, 'played')
    win.refresh_queue()
    win.show_studio_tab('played')
    pump(qapp)
    # Stage 2: Stats counts per provider; the Studio's history lists every provider's rows (each
    # labelled with its own), so its tab numbers follow the same rules over all providers.
    stats = win.history.stats('All time', None)
    counts = views.history_counts(win.past_views())
    assert counts['played'] == stats.played == 2          # Spindle's outcome + marked played by you
    assert counts['removed'] == stats.removed == 1        # marked resolved
    assert counts['seen'] == 1 and counts['expired'] == 1
    played, removed = studio.tab_buttons['played'], studio.tab_buttons['removed']
    assert played.text() == 'Played   2 + 1 seen' and removed.text() == 'Removed   1 + 1 expired'
    assert 'not proof' in played.accessibleName() and 'expired unobserved' in removed.accessibleName()
    model = studio.table.model_
    studio.history_filter.buttons['played'].click()
    assert [v.id for v in model.views] == [rid] and model.views[0].label == 'Played'
    studio.history_filter.buttons['yours'].click()
    assert [v.phase for v in model.views] == ['owner_played']
    assert played.text() == 'Played   2 + 1 seen'           # the filter never changes the count
    win.show_studio_tab('removed')
    assert [v.phase for v in model.views] == ['owner_resolved']
    assert 'Not cancelled' in model.views[0].label
    studio.history_filter.buttons['played'].click()
    assert studio.table.isHidden() and 'listed under Played' in studio.empty.text()
    studio.history_filter.buttons['all'].click()
    for key, label, tip in views.HISTORY_FILTERS:
        assert studio.history_filter.buttons[key].accessibleName() == f'Show history: {label}'
        assert studio.history_filter.buttons[key].toolTip() == tip


def test_an_apple_only_history_reads_as_before(apple_window, qapp):
    from test_stage4_ui import APPLE_SONG
    w = apple_window
    rid, _ = w.store.add(APPLE_SONG, 'v1', 'viewer1', cooldown_seconds=0)
    w.store.change(rid, 'played')
    removed, _ = w.store.add(Track('Paper Moons', 'Ines Calder', 'Small Hours', 190000, '202',
                                   url='https://music.apple.com/us/song/x/202'), 'v2', 'viewer2', cooldown_seconds=0)
    w.store.change(removed, 'removed')
    w.refresh_queue()
    w.show_studio_tab('played')
    pump(qapp)
    studio = w.studio_page
    assert studio.tab_buttons['played'].text() == 'Played   1'
    assert studio.tab_buttons['removed'].text() == 'Removed   1'
    assert [v.label for v in studio.table.model_.views] == ['Played']
    for word in ('seen', 'expired', 'synthetic', 'spotify'):
        assert word not in studio.tab_buttons['played'].text().lower()


from test_stage4_ui import apple_window  # noqa: E402,F401  (fixture)
