"""The four-hour run's tool after the trial run: what it measures is Spindle's and not its own, every step
of the plan is judged by itself, and no figure changes because of how the values are kept."""
import json
import random
import subprocess
import sys
import threading
import weakref
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.append(str(TOOLS))

import stage3_soak  # noqa: E402


# ------------------------------------------------------------------------ ticks: on disk, not in memory

@pytest.fixture
def record(tmp_path):
    record = stage3_soak.Record(tmp_path, {}, room=10)
    yield record
    record.close()


def test_the_figures_come_out_the_same_from_a_few_ticks_in_memory(record):
    r = random.Random(5)
    ticks, phases, now = [], [], 0
    for n in range(247):
        now += int(r.choice((20, 20, 20, 31.25, 140)) * 1e6)
        ticks.append(now)
        phases.append(r.randrange(1, 10))
        record.tick(ticks[-1], phases[-1])
        if n % 10 == 9 or r.random() < 0.3:         # blocks of every length, the whole room included
            record.flush()
    read, read_phases = record.read_back()
    assert list(read) == ticks and list(read_phases) == phases and record.lost == 0
    assert stage3_soak.lateness(read) == stage3_soak.lateness(ticks)
    assert len(record.ticks) == len(record.phases) == 10


def test_ticks_the_disk_did_not_take_in_time_are_counted(record):
    for n in range(13):
        record.tick(n, 1)
    record.flush()
    for n in range(20, 25):
        record.tick(n, 2)
    ticks, phases = record.read_back()
    assert list(ticks) == [*range(10), *range(20, 25)] and list(phases) == [1] * 10 + [2] * 5
    assert record.lost == 3


def test_a_block_that_failed_half_way_is_written_again_at_its_place(record):
    class Once:
        def __init__(self, file):
            self.file, self.refuse = file, True

        def __getattr__(self, name):
            return getattr(self.file, name)

        def write(self, block):
            if self.refuse:
                self.refuse = False
                raise OSError('invented')
            return self.file.write(block)
    record.files[1] = Once(record.files[1])
    record.tick(7, 1)
    with pytest.raises(OSError, match='invented'):              # the tick is on disk, its phase is not
        record.flush()
    record.tick(8, 2)
    ticks, phases = record.read_back()
    assert list(ticks) == [7, 8] and list(phases) == [1, 2]


# ------------------------------------------------------------------------------------------- the plan

def walk(minutes):
    """(minute, service) every half second of the plan, when no switch is refused."""
    active, trip, out = 'apple_music', (-1, 0.0), []
    for n in range(int(minutes * 120)):
        now = n / 120
        between = n % 40 >= 20                                  # a page changes every 20 s
        want = stage3_soak.wanted_service(now, minutes, trip, active, between)
        if want != active and want == 'apple_music' and int(now // 30) % 2:
            assert between
            trip = (int(now // 30), now + stage3_soak.TRIP_MINUTES)
        active = want
        out.append((now, active))
    return out


def test_each_spotify_period_has_one_plain_switch_away_and_back():
    away = {}
    for now, service in walk(240):
        period, inside = divmod(now, 30)
        if period % 2 == 0:
            assert service == 'apple_music'
        elif service == 'apple_music':
            away.setdefault(period, []).append(inside)
        else:
            assert service == 'spotify'
    assert sorted(away) == [1, 3, 5, 7]
    for inside in away.values():
        assert 2 <= inside[0] and inside[-1] < 5 and 0.9 <= inside[-1] - inside[0] <= 1.6
        assert len(inside) == round((inside[-1] - inside[0]) * 120) + 1             # once, in one piece
        assert {stage3_soak.spell_at(x) for x in inside} == {'shown'}


def test_a_switch_away_that_stays_refused_is_given_up():
    want = stage3_soak.wanted_service
    assert want(32.5, 240, (-1, 0.0), 'spotify', True) == 'apple_music'
    assert want(34.0, 240, (-1, 0.0), 'spotify', True) == 'spotify'
    assert want(34.9, 240, (1, 34.8), 'apple_music', False) == 'apple_music'         # not beside a page change
    assert want(34.9, 240, (1, 34.8), 'apple_music', True) == 'spotify'
    assert want(62.0, 62, (1, 33.0), 'spotify', True) == 'apple_music'


def test_the_bursts_meet_the_window_shown_and_no_quiet_spell():
    assert len(stage3_soak.BURSTS) == 3 and stage3_soak.BURST_SECONDS == 60 and stage3_soak.BURST_RATE == 5
    for start in stage3_soak.BURSTS:
        for minute in (start, start + 0.5, start + 1):
            assert stage3_soak.spell_at(minute % stage3_soak.PERIOD) == 'shown'
            assert not any(abs(minute - point) < 1 for point in stage3_soak.CHECKPOINTS)


@pytest.mark.parametrize('inside, name', [
    (0, 'shown'), (5, 'mini'), (7, 'micro'), (9, 'listen'), (11, 'shown'), (13, 'quiet shown'),
    (14.99, 'quiet shown'), (15, 'quiet hidden'), (17, 'minimised'), (20, 'hidden'), (23, 'shown'), (29.9, 'shown')])
def test_the_spells_of_a_period_are_where_they_were(inside, name):
    assert stage3_soak.spell_at(inside) == name


@pytest.mark.parametrize('fast', [1, 4])
def test_songs_play_at_normal_speed_while_idle_cpu_is_measured(fast):
    assert stage3_soak.play_speed(True, fast) == 1 and stage3_soak.play_speed(False, fast) == 3 * fast


# -------------------------------------------------------------------------------------- the blocklist

def test_the_blocklist_is_saved_once_and_loads_as_the_same_rules(monkeypatch, tmp_path):
    from spindle import policy
    saves, write = [], policy.write_atomically
    monkeypatch.setattr(policy, 'write_atomically', lambda *a: (saves.append(1), write(*a)))
    stage3_soak.write_blocklist(6)
    assert len(saves) == 1
    loaded = policy.Blocklist()
    added = policy.Blocklist(tmp_path)
    for i in range(6):                              # as the tool did before
        if i % 2:
            added.add('viewer', f'blocked_viewer_{i}', key=f'bv-{i}', added_by='soak')
        else:
            added.add('song', f'Unrequested {i} by Nobody {i}', title=f'Unrequested {i}', artist=f'Nobody {i}',
                      added_by='soak')

    def plain(book):
        rules = book.rules()
        assert all(rule.added_at for rule in rules)
        return [(r.kind, r.key, r.label, r.provider, r.track_id, r.reason, r.added_by) for r in rules]
    assert loaded.load_problem == '' and plain(loaded) == plain(added) and len(plain(loaded)) == 6


# --------------------------------------------------------------------------------- figures of Windows

@pytest.mark.skipif(sys.platform != 'win32', reason='Windows figures')
def test_the_step_of_the_windows_timer_is_only_told_when_windows_tells_it(monkeypatch):
    import types
    import soak_ui
    assert 0.1 < soak_ui.timer_resolution_ms() < 20
    monkeypatch.setattr(soak_ui, '_ntdll', types.SimpleNamespace(NtQueryTimerResolution=lambda *a: -1))
    assert soak_ui.timer_resolution_ms() is None


# ------------------------------------------------------------- what the tool keeps, and the hourly table

def test_an_account_is_looked_at_as_long_as_it_exists_and_not_kept_for_it():
    sim = stage3_soak.spotify_sim
    kept, dropped = sim.account()[0], sim.account()[0]
    accounts = [weakref.ref(kept), weakref.ref(dropped)]
    assert not stage3_soak.still_connected(accounts)
    kept._sign_in(threading.Event())
    assert stage3_soak.still_connected(accounts)            # whatever its place in the list
    assert stage3_soak.still_connected(accounts[::-1])
    kept.disconnect()
    assert not stage3_soak.still_connected(accounts)
    del dropped
    assert accounts[1]() is None and not stage3_soak.still_connected(accounts)


def counted(value, hours=4):
    return [{'minute': n / 2, 'handles': value(n / 2)} for n in range(hours * 120)]


def test_a_steady_trend_shows_in_every_part_of_the_plan():
    table = stage3_soak.by_plan_phase(counted(lambda minute: 450 + 9 * int(minute // 60)), 'handles')
    names = {f'{service} {stage3_soak.spell_at(inside)}' for service in ('apple', 'spotify') for inside in range(30)}
    assert set(table) == names
    for entry in table.values():
        assert [entry[f'change to hour {hour}'] for hour in (2, 3, 4)] == [9, 9, 9]
        assert entry['hour 1'] == [450] * 3 and entry['hour 4'] == [477] * 3
        assert 'change to hour 1' not in entry


def test_a_burst_or_one_odd_sample_is_told_but_is_no_trend():
    def value(minute):
        return 450 + 40 * (205 <= minute < 206) + 3 * (minute % 60 < 1)
    table = stage3_soak.by_plan_phase(counted(value), 'handles')
    assert all(entry[f'change to hour {hour}'] == 0 for entry in table.values() for hour in (2, 3, 4))
    assert table['apple shown']['hour 4'] == [450, 450, 490]


# ---------------------------------------------------------------------------------------- a short run

WATCHED = """
import json, sys
import stage3_soak
passes = []

def watch(owner, name, told):
    was = getattr(owner, name)
    def call(self, *a, **k):
        answer = was(self, *a, **k)
        frame = sys._getframe(1)
        while frame is not None and not (frame.f_code.co_name == 'step' and 'stage3_soak' in frame.f_code.co_filename):
            frame = frame.f_back
        if frame is not None:
            passes.append((frame.f_locals['now_m'], told(answer, *a)))
        return answer
    setattr(owner, name, call)

guard = stage3_soak.soak_ui.guard_exceptions
def ready(counters):
    guard(counters)
    from spindle.music_service import MusicService
    from spindle.providers.spotify.account import SpotifyAccount
    from spindle.ui import SpindleWindow
    watch(SpotifyAccount, '_sign_in', lambda answer, *a: 'sign-in')
    watch(MusicService, 'switch_to', lambda answer, name: 'to ' + name if answer[0] else 'refused')
    watch(SpindleWindow, 'show_page', lambda answer, key: 'page')
stage3_soak.soak_ui.guard_exceptions = ready

finish = stage3_soak.Record.finish
def finish_too(self, summary):
    (self.out / 'passes.json').write_text(json.dumps(passes), encoding='utf-8')
    finish(self, summary)
stage3_soak.Record.finish = finish_too

# At this speed a refusal lasts minutes of the plan: no unclear Apple Music requests (they rightly hold a
# switch back), no Spotify faults, and more time to leave.
stage3_soak.APPLE_VERIFIED = 1.0
stage3_soak.spotify_sim.FakeSpotifyAPI.fail_next = lambda *a, **k: None
stage3_soak.TRIP_START = (2.0, 22.0)
stage3_soak.main([sys.argv[2], '--minutes', '60', '--fast', '100', '--rules', '10'])
"""


def test_a_sign_in_a_switch_and_a_page_change_never_share_a_pass(tmp_path):
    out = tmp_path / 'soak'
    done = subprocess.run([sys.executable, '-c', 'import sys; sys.path[:0] = [sys.argv[1]]\n' + WATCHED, str(TOOLS),
                           str(out)], cwd=ROOT, capture_output=True, text=True, timeout=240)
    assert not (out / 'crash.txt').exists(), done.stdout
    passes = json.loads((out / 'passes.json').read_text(encoding='utf-8'))
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    samples = [json.loads(line) for line in (out / 'samples.jsonl').read_text(encoding='utf-8').splitlines()]
    assert not summary['exceptions'], done.stdout

    steps = [what for _, what in passes if what not in ('page', 'refused')]
    assert steps == ['sign-in', 'to spotify', 'to apple_music', 'to spotify'], summary['events']
    assert len({at for at, _ in passes}) == len(passes), passes            # one of them a pass, never two
    assert sum(what == 'page' for _, what in passes) > 3
    assert summary['workload']['round_trips'] == summary['workload']['sign_ins'] == 1
    assert not any('switch' in name for name in summary['not_exercised'])

    assert set(summary['threads_and_handles_by_phase']) == {'method', 'threads', 'handles'}
    assert summary['threads_and_handles_by_phase']['handles']['spotify shown']['hour 1'][0] > 0

    # What is kept beside the figures, and how little of it is in memory.
    assert summary['recording']['ticks_in_memory'] == 15_000 and summary['recording']['ticks_not_kept'] == 0
    assert summary['idle_spells'] and all(spell['song_changes'] >= 0 for spell in summary['idle_spells'])
    assert summary['blocklist']['loaded'] == 10
    assert summary['heap'] and summary['heap_as_in_spindle_exe'] is (summary['heap'] == 'segment heap')
    assert summary['private_mb']['median'] <= summary['private_mb']['peak'] \
        == summary['targets']['private_mb_offscreen_max_120']['value']
    for sample in samples:
        assert sample['heap_allocated_mb'] > 0 and sample['heap_committed_mb'] > 0 and sample['heap_read_ms'] >= 0
        assert sample['timer_ms'] > 0
