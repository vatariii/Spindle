"""The qualification tools themselves: a check that did not run, a changed source tree, an interrupted
run or a window nobody expected must never read as a pass.

Nothing here opens a window on the desktop in use, starts a packaged Spindle or runs an installer.
"""
import array
import hashlib
import json
import subprocess
import sys
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.append(str(TOOLS))
CLEAN = {'commit': 'c' * 40, 'tree': 'clean', 'changed': [], 'tools_changed': []}
CHANGED = {**CLEAN, 'tree': 'changed', 'changed': ['spindle/ui.py']}


# ------------------------------------------------------------------- which source was tested (BQ-6)

@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    for name in ('spindle/__init__.py', 'app.py', 'tools/a_tool.py', 'docs/note.md', '.gitignore'):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b'spindle/_build.py\n__pycache__/\n' if name == '.gitignore' else b'x = 1\n')
    for words in (['init', '-q'], ['add', '.'], ['commit', '-q', '-m', 'first']):
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c',
                        'commit.gpgsign=false', '-c', 'core.autocrlf=false', *words], cwd=root, check=True,
                       capture_output=True)
    return root


def test_a_result_names_its_commit_and_any_change_to_the_app(repo):
    from source_state import source_state
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True, text=True).stdout.strip()
    (repo / 'docs' / 'note.md').write_bytes(b'not the app\n')
    (repo / 'spindle' / '__pycache__').mkdir()
    (repo / 'spindle' / '__pycache__' / 'x.pyc').write_bytes(b'0')
    assert source_state(repo) == {'commit': head, 'tree': 'clean', 'changed': [], 'tools_changed': []}
    (repo / 'tools' / 'a_tool.py').write_bytes(b'x = 2\n')
    state = source_state(repo)
    assert state['tree'] == 'clean' and state['tools_changed'] == ['tools/a_tool.py']


@pytest.mark.parametrize('name', ['app.py', 'spindle/__init__.py', 'spindle/new module.py', 'spindle/_build.py'])
def test_an_edited_new_or_ignored_file_of_the_app_is_a_changed_tree(repo, name):
    from source_state import source_state
    (repo / name).write_bytes(b'x = 2\n')
    state = source_state(repo)
    assert state['tree'] == 'changed' and state['changed'] == [name]


def test_a_source_that_git_cannot_name_is_never_a_clean_one(tmp_path, monkeypatch):
    import source_state
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))
    (tmp_path / 'spindle').mkdir()
    assert source_state.source_state(tmp_path)['tree'] == 'unknown'
    monkeypatch.setenv('PATH', str(tmp_path))
    assert source_state.source_state(tmp_path)['tree'] == 'unknown'


def test_a_tree_that_changes_while_a_tool_runs_is_a_changed_one(repo):
    from source_state import source_state, still
    began = source_state(repo)
    assert still(repo, began) == began
    (repo / 'app.py').write_bytes(b'x = 3\n')
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c',
                    'commit.gpgsign=false', '-c', 'core.autocrlf=false', 'commit', '-qam', 'second'], cwd=repo,
                   check=True, capture_output=True)
    ended = still(repo, began)              # clean again, but another commit
    assert ended['tree'] == 'changed' and ended['commit'] == began['commit']


# ------------------------------------------------------------------------ the four-hour run (BQ-1, BQ-3)

def test_lateness_is_measured_with_a_clock_fine_enough_for_it():
    """time.monotonic() steps by about 15.6 ms on Windows with Python 3.12."""
    import re
    for name in ('stage3_soak.py', 'spotify_soak.py'):
        text = (TOOLS / name).read_text(encoding='utf-8')
        for function in ('tick', 'watchdog'):
            found = re.search(rf'\n    def {function}\(\):\n((?:        .*\n|\n)+)', text)
            if found:
                assert 'perf_counter' in found.group(1) and 'time.monotonic' not in found.group(1), (name, function)
        assert "time.get_clock_info('perf_counter')" in text


@pytest.mark.parametrize('complete, correct, source, word, code', [
    (True, True, CLEAN, 'CORRECT', 0), (True, False, CLEAN, 'FAILED', 1), (False, True, CLEAN, 'INCOMPLETE', 3),
    (True, True, CHANGED, 'CHANGED TREE', 4), (True, True, {**CLEAN, 'tree': 'unknown'}, 'CHANGED TREE', 4),
    (True, False, CHANGED, 'FAILED', 1), (False, False, CHANGED, 'INCOMPLETE', 3)])
def test_only_a_finished_correct_run_of_a_named_commit_is_clean(complete, correct, source, word, code):
    import stage3_soak
    assert stage3_soak.judge(complete, correct, source) == (word, code)


@pytest.fixture
def record(tmp_path):
    import stage3_soak
    record = stage3_soak.Record(tmp_path, {'source': CLEAN}, room=100)
    yield record
    record.close()


def read(folder):
    ticks, phases = array.array('q'), (folder / 'phases.bin').read_bytes()
    ticks.frombytes((folder / 'ticks.bin').read_bytes())
    return list(ticks), list(phases), json.loads((folder / 'summary.json').read_text(encoding='utf-8'))


def test_a_run_says_it_is_incomplete_from_its_first_moment(record, tmp_path):
    ticks, phases, summary = read(tmp_path)
    assert ticks == phases == [] and summary['source'] == CLEAN
    assert summary['complete'] is False and summary['verdict'] == 'INCOMPLETE'


def test_what_was_collected_is_on_disk_as_the_run_goes(record, tmp_path):
    record.collected = lambda: {'problems': ['added twice']}
    stop = threading.Event()
    thread = threading.Thread(target=record.pump, args=(stop, 0.02))
    thread.start()
    try:
        for n in range(3):
            record.tick(n + 10, n)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and len((tmp_path / 'ticks.bin').read_bytes()) < 24:
            time.sleep(0.01)
        record.soon()
        while time.monotonic() < deadline and 'problems' not in read(tmp_path)[2]:
            time.sleep(0.01)
        ticks, phases, summary = read(tmp_path)         # while it still runs, as after a power cut
        assert ticks == [10, 11, 12] and phases == [0, 1, 2]
        assert summary['problems'] == ['added twice'] and summary['verdict'] == 'INCOMPLETE'
    finally:
        stop.set()
        thread.join(10)
    record.tick(99, 7)
    record.fail('Traceback: invented')
    ticks, phases, summary = read(tmp_path)
    assert ticks == [10, 11, 12, 99] and phases == [0, 1, 2, 7]
    assert summary['complete'] is False and summary['stopped_by'] == 'Traceback: invented'
    assert summary['problems'] == ['added twice']


def test_ticks_that_do_not_fit_are_counted_not_forgotten(record):
    for n in range(103):
        record.tick(n, 1)
    assert record.used == 100 and record.lost == 3


def test_a_finished_run_replaces_the_incomplete_record(record, tmp_path):
    record.tick(5, 1)
    record.finish({'complete': True, 'verdict': 'CORRECT'})
    ticks, _, summary = read(tmp_path)
    assert ticks == [5] and summary == {'complete': True, 'verdict': 'CORRECT'}
    record.save()                                       # a late pass of the thread changes nothing
    assert read(tmp_path)[2]['verdict'] == 'CORRECT'


def test_an_exported_file_held_for_a_moment_does_not_end_the_run(tmp_path, monkeypatch):
    import stage3_soak
    path = tmp_path / 'now_playing.txt'
    path.write_text('song', encoding='utf-8')
    original, refusals = Path.read_text, [2]

    def held(self, *a, **k):
        if refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, 'held by another program')
        return original(self, *a, **k)
    monkeypatch.setattr(Path, 'read_text', held)
    assert stage3_soak.settled_text(path, seconds=5) == 'song'
    refusals[0] = 10 ** 6
    assert stage3_soak.settled_text(path, seconds=0.3) is None      # not read: never taken for blank
    monkeypatch.undo()
    assert stage3_soak.settled_text(tmp_path / 'missing.txt', seconds=0.1) is None


def soak(out, code, fast=600):
    """The real tool on a short plan, in a process of its own."""
    program = ('import sys; sys.path[:0] = [sys.argv[1]]; import stage3_soak\n' + code +
               "\nstage3_soak.main([sys.argv[2], '--minutes', '60', '--fast', sys.argv[3], '--rules', '10'])")
    return subprocess.Popen([sys.executable, '-c', program, str(TOOLS), str(out), str(fast)], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def test_an_error_at_the_very_end_loses_nothing_of_a_run(tmp_path):
    out = tmp_path / 'soak'
    run = soak(out, "def broken(*a, **k): raise RuntimeError('invented')\nstage3_soak.settled_text = broken")
    said, _ = run.communicate(timeout=180)
    assert run.returncode == 3, said
    ticks, phases, summary = read(out)
    assert len(ticks) == len(phases) > 5
    assert 'invented' in (out / 'crash.txt').read_text(encoding='utf-8') and 'invented' in summary['stopped_by']
    assert summary['complete'] is False and summary['verdict'] == 'INCOMPLETE'
    assert summary['workload']['messages'] > 0 and summary['checkpoints'] and len(summary['source']['commit']) == 40


def test_a_killed_run_keeps_its_raw_values(tmp_path):
    out = tmp_path / 'soak'
    run = soak(out, 'stage3_soak.Record.EVERY = 0.1', fast=20)      # three minutes, if it were left alone
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and run.poll() is None:
            # Read, not stat(): Windows may tell the old size of a file another program has open.
            if (out / 'ticks.bin').exists() and len((out / 'ticks.bin').read_bytes()) > 160:
                break
            time.sleep(0.02)
        assert run.poll() is None
    finally:
        run.kill()
        run.communicate(timeout=30)
    ticks = array.array('q')
    ticks.frombytes((out / 'ticks.bin').read_bytes())
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    assert len(ticks) >= 20 and ticks == array.array('q', sorted(ticks))
    assert summary['verdict'] == 'INCOMPLETE' and summary['complete'] is False


# ----------------------------------------------------------------------- upgraded profiles (BQ-7)

def start(**more):
    return {'network_attempts': 0, 'exceptions': [], 'reward_writes': [], 'reward_reads': [], **more}


@pytest.mark.parametrize('name', ['0.9.0', 'stage2'])
@pytest.mark.parametrize('which', [0, 1, 2])
@pytest.mark.parametrize('wrong', [{'exceptions': ['invented']}, {'network_attempts': 1}, {'reward_writes': ['red-0']}])
def test_every_start_of_an_upgraded_profile_is_checked(name, which, wrong):
    import stage3_migration
    good = start(reward_writes=['red-2', 'red-0', 'red-1'], reward_reads=['red-1']) if name == 'stage2' else start()
    starts = [good, start(), start()]
    assert all(stage3_migration.checks_of_starts(name, *starts).values())
    starts[which] = {**starts[which], **wrong}
    assert not all(stage3_migration.checks_of_starts(name, *starts).values())


@pytest.mark.parametrize('passed, source, word, code', [
    (True, CLEAN, 'PASS', 0), (True, CHANGED, 'CHANGED TREE', 4), (False, CLEAN, 'FAIL', 1),
    (False, CHANGED, 'FAIL', 1)])
def test_the_upgrade_check_vouches_only_for_a_commit(tmp_path, monkeypatch, capsys, passed, source, word, code):
    import stage3_migration as tool
    monkeypatch.setattr(sys, 'path', sys.path[:])
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(tool, 'one', lambda name, ref, out: {'ref': ref, 'checks': {'invented': passed},
                                                             'passed': passed})
    monkeypatch.setattr(tool, 'source_state', lambda root: CLEAN)
    monkeypatch.setattr(tool, 'still', lambda root, began: source)
    assert tool.main([str(tmp_path / 'out')]) == code
    written = json.loads((tmp_path / 'out' / 'migration.json').read_text(encoding='utf-8'))
    assert written['verdict'] == word and written['source'] == source and written['candidate'] == source['commit']
    said = capsys.readouterr().out
    assert said.splitlines()[-1].startswith(f'{word} for commit {source["commit"]}')
    assert ('spindle/ui.py' in said) == bool(source['changed'])


def test_an_error_that_spindle_only_logged_counts_as_one(monkeypatch, capsys):
    import logging
    import soak_ui
    monkeypatch.setattr(sys, 'excepthook', sys.excepthook)
    monkeypatch.setattr(threading, 'excepthook', threading.excepthook)
    root, counters = logging.getLogger(), soak_ui.Counters()
    monkeypatch.setattr(root, 'handlers', root.handlers[:])
    soak_ui.guard_exceptions(counters)
    log = logging.getLogger('spindle.ui')
    log.warning('expected during a fault')
    assert counters.exceptions == []
    try:
        raise RuntimeError('invented')
    except RuntimeError:
        log.exception('Closing: %s did not stop cleanly.', 'Twitch')
    assert len(counters.exceptions) == 1 and 'did not stop cleanly' in counters.exceptions[0]
    assert 'invented' in counters.exceptions[0] and 'expected during a fault' in capsys.readouterr().err
