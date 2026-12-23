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
    assert ended['changed'] == ['app.py']   # and the result says which file


def test_work_beside_the_app_does_not_spoil_a_long_run(repo):
    """Four hours are not thrown away because a tool was edited, or a note committed, meanwhile."""
    from source_state import judge, source_state, still
    began = source_state(repo)
    (repo / 'tools' / 'a_tool.py').write_bytes(b'x = 2\n')
    ended = still(repo, began)
    assert ended['tree'] == 'clean' and ended['tools_changed'] == ['tools/a_tool.py']
    (repo / 'docs' / 'note.md').write_bytes(b'a result\n')
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c',
                    'commit.gpgsign=false', '-c', 'core.autocrlf=false', 'commit', '-qm', 'a note', 'docs/note.md'], cwd=repo,
                   check=True, capture_output=True)
    ended = still(repo, began)
    assert ended['tree'] == 'clean' and ended['commit'] == began['commit'] != ended['commit_at_the_end']
    assert ended['tools_changed'] == ['tools/a_tool.py'] and judge(True, True, ended) == ('CORRECT', 0)


# ------------------------------------------------------------------------ the four-hour run (BQ-1, BQ-3)

def test_lateness_is_measured_with_a_clock_fine_enough_for_it():
    """time.monotonic() steps by about 15.6 ms on Windows with Python 3.12."""
    import re
    for name in ('stage3_soak.py', 'spotify_soak.py'):
        text = (TOOLS / name).read_text(encoding='utf-8')
        for function in ('tick', 'watchdog'):
            found = re.search(rf'\n    def {function}\(\):\n((?:        .*\n|\n)+)', text)
            assert found or (name, function) == ('spotify_soak.py', 'watchdog')      # it has none
            if found:
                assert 'perf_counter' in found.group(1) and 'time.monotonic' not in found.group(1), (name, function)
        assert "time.get_clock_info('perf_counter')" in text


@pytest.mark.parametrize('complete, correct, source, word, code', [
    (True, True, CLEAN, 'CORRECT', 0), (True, False, CLEAN, 'FAILED', 1), (False, True, CLEAN, 'INCOMPLETE', 3),
    (True, True, CHANGED, 'CHANGED TREE', 4), (True, True, {**CLEAN, 'tree': 'unknown'}, 'CHANGED TREE', 4),
    (True, False, CHANGED, 'FAILED', 1), (False, False, CHANGED, 'FAILED', 1), (False, False, CLEAN, 'FAILED', 1)])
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
    """What is on disk now. Windows refuses to open summary.json in the instant the run replaces it, so again."""
    ticks, phases = array.array('q'), (folder / 'phases.bin').read_bytes()
    ticks.frombytes((folder / 'ticks.bin').read_bytes())
    end = time.monotonic() + 5
    while True:
        try:
            return list(ticks), list(phases), json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.005)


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


def test_a_problem_that_could_not_be_saved_is_saved_by_the_next_pass(record, tmp_path, monkeypatch):
    """Something changed while it was copied, or a reader held the file: not left for a minute."""
    refusals = [1]

    def collected():
        if refusals[0]:
            refusals[0] -= 1
            raise RuntimeError('dictionary changed size during iteration')
        return {'problems': ['added twice']}
    record.collected = collected
    stop = threading.Event()
    thread = threading.Thread(target=record.pump, args=(stop, 0.02))
    thread.start()
    try:
        record.soon()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and 'problems' not in read(tmp_path)[2]:
            time.sleep(0.01)
        assert read(tmp_path)[2]['problems'] == ['added twice']
    finally:
        stop.set()
        thread.join(10)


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
    assert summary['workload']['messages'] > 0 and summary['checkpoints']
    from source_state import source_state
    assert summary['source']['commit'] == source_state(ROOT)['commit']          # '' outside a checkout


def test_a_summary_held_by_a_reader_at_the_end_does_not_break_a_finished_run(tmp_path):
    out = tmp_path / 'soak'
    run = soak(out, """import threading
save = stage3_soak.Record.save
def held(self, **more):
    if self.used and threading.current_thread() is threading.main_thread():
        raise PermissionError(13, 'held by another program')
    save(self, **more)
stage3_soak.Record.save = held""")
    said, _ = run.communicate(timeout=180)
    assert not (out / 'crash.txt').exists(), said
    ticks, _, summary = read(out)
    assert 'correctness' in summary and summary['interface_late_ms']['all']['n'] == len(ticks) - 1
    # And the clock is really a fine one: with time.monotonic every gap is a multiple of 15.625 ms, so one that
    # is not is enough (a busy PC makes many that are).
    gaps = [(b - a) / 1e6 for a, b in zip(ticks, ticks[1:])]
    assert any(min(g % 15.625, 15.625 - g % 15.625) > 1 for g in gaps), gaps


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


# --------------------------------------------------------------- the packaged program (BQ-2, BQ-5, BQ-6)

class World:
    """A stand-in for the packaged program and its desktop. ``fault`` says what goes wrong."""

    def __init__(self, fault=''):
        self.fault, self.running, self.windows, self.started, self.now = fault, {}, [], 0, 0.0

    def start(self, exe, local, errors):
        from package_smoke import Window
        pid = self.started = self.started + 1
        (local / 'Spindle').mkdir(exist_ok=True)
        db = local / 'Spindle' / 'requests.db'
        db.touch()
        if (local / 'Spindle' / 'blocklist.json').exists() and self.fault != 'no error output':
            errors.write_text('blocklist unreadable: JSONDecodeError\n', encoding='utf-8')
        else:
            errors.write_text('Closing: Twitch did not stop cleanly.\n' if self.fault == 'logged' else '',
                              encoding='utf-8')
        world, first = self, self.running.get(local)
        process = types.SimpleNamespace(pid=pid, code=None)
        process.wait = lambda seconds: process.code
        process.kill = lambda: self.gone(process, 99)
        if first is not None:                       # a second start
            process.code = 0
            if world.fault != 'nobody was called':
                first.minimised = False
            return process
        self.running[local] = process
        process.minimised = False
        title = 'Spindle could not start' if self.fault == 'fatal' else 'Spindle'
        self.windows.append(Window(pid * 10, pid, title, 'Qt'))
        if self.fault in ('crash dialog', 'untitled window') and pid == 1:
            title = 'Something in Spindle failed' if self.fault == 'crash dialog' else ''
            self.windows.append(Window(pid * 10 + 1, pid, title, 'Qt'))
        return process

    def process(self, hwnd):
        return next(p for p in self.running.values() if p.pid == hwnd // 10)

    def close(self, hwnd):
        p = self.process(hwnd)
        if self.fault == 'does not end' and p.pid == 4:         # the third start; the second one has two
            return
        self.gone(p, 3 if self.fault == 'late crash code' and p.pid == 4 else 0)

    def gone(self, process, code):
        process.code = code
        self.windows = [w for w in self.windows if w.pid != process.pid]


@pytest.fixture
def smoke(tmp_path, monkeypatch):
    if sys.platform != 'win32':
        pytest.skip('Windows desktops')
    import package_smoke as tool
    package = tmp_path / 'Spindle-v1.0.0-Windows-x64.zip'
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('Spindle.exe', b'MZ')

    def run(fault='', *more, build='d' * 40, there=''):
        world = World(fault)
        monkeypatch.setattr(tool, 'user32', types.SimpleNamespace(CreateDesktopW=lambda *a: 1, CloseDesktop=bool))
        monkeypatch.setattr(tool, 'spindle_open', lambda: there)
        monkeypatch.setattr(tool, 'spindle_processes', lambda: {999} if fault == 'another Spindle' else set())
        monkeypatch.setattr(tool, 'named_build', lambda exe: {'version': '1.0.0', 'commit': build})
        monkeypatch.setattr(tool, 'windows', lambda desktop: list(world.windows))
        monkeypatch.setattr(tool, 'answers', lambda hwnd: True)
        monkeypatch.setattr(tool, 'start', world.start)
        monkeypatch.setattr(tool, 'minimise', lambda hwnd: setattr(world.process(hwnd), 'minimised', True))
        monkeypatch.setattr(tool, 'on_screen', lambda hwnd: not world.process(hwnd).minimised)
        monkeypatch.setattr(tool, 'ask_to_close', world.close)
        monkeypatch.setattr(tool, 'private_mb', lambda p: 100.0)
        monkeypatch.setattr(tool, 'cpu_seconds', lambda p: 0.0)
        monkeypatch.setattr(tool, 'time', types.SimpleNamespace(
            perf_counter=lambda: world.now, sleep=lambda s: setattr(world, 'now', world.now + s)))
        out = tmp_path / f'out {len(list(tmp_path.iterdir()))}'
        try:
            code = tool.main([str(package), str(out), '--starts', '3', *more])
        except Exception as problem:
            code = problem
        path = out / 'smoke.json'
        return code, json.loads(path.read_text(encoding='utf-8')) if path.exists() else None, world
    run.package = package
    return run


def failed(result):
    return [name for name, c in result['checks'].items() if not c['ok']]


def test_a_good_package_passes_and_is_named_exactly(smoke):
    code, result, _ = smoke()
    assert code == 0 and result['verdict'] == 'PASS' and failed(result) == []
    assert result['sha256'] == hashlib.sha256(smoke.package.read_bytes()).hexdigest()
    assert result['commit'] == 'd' * 40 and result['version'] == '1.0.0'


@pytest.mark.parametrize('fault, check', [
    ('crash dialog', "no window but Spindle's own was seen"),
    ('untitled window', "no window but Spindle's own was seen"),
    ('fatal', 'start 0'),
    ('nobody was called', 'a second start brings the first window back and ends'),
    ('logged', 'nothing else was logged'),
    ('no error output', 'a logged line can be read here'),
    ('late crash code', 'close 2 ends the program'),
    ('does not end', 'every started program ended by itself')])
def test_a_package_that_does_not_work_never_passes(smoke, fault, check):
    code, result, _ = smoke(fault)
    assert code == 1 and result['verdict'] == 'FAIL' and check in failed(result)
    if fault == 'does not end':             # and the starts after it are judged on their own
        assert failed(result) == ['close 2 ends the program', check]


def test_a_package_that_names_no_commit_never_passes(smoke):
    code, result, _ = smoke(build='')
    assert code == 1 and failed(result) == ['the program names its commit']


def test_a_smoke_that_broke_off_is_not_a_pass(smoke):
    code, result, _ = smoke('another Spindle')
    assert isinstance(code, RuntimeError) and result['verdict'] == 'INCOMPLETE'


def test_nothing_is_started_while_a_spindle_is_open(smoke):
    with pytest.raises(SystemExit) as refused:
        smoke(there='it listens on the instance pipe')
    assert refused.value.code == 2


def test_the_smoke_needs_a_second_start_and_a_new_folder(smoke, tmp_path):
    with pytest.raises(SystemExit):
        smoke('', '--starts', '0')
    import package_smoke as tool
    (tmp_path / 'earlier').mkdir()
    (tmp_path / 'earlier' / 'smoke.json').write_text('{}', encoding='utf-8')
    with pytest.raises(SystemExit):
        tool.main([str(smoke.package), str(tmp_path / 'earlier')])


@pytest.mark.parametrize('status, refused', [('pending', True), ('verifying', True), ('queued', False), ('played', False)])
def test_a_profile_with_a_song_still_to_be_sent_is_never_opened(smoke, tmp_path, capsys, status, refused):
    """The packaged program would hand it to the real Apple Music of this account."""
    import sqlite3
    source = tmp_path / 'made up' / 'Spindle'
    source.mkdir(parents=True)
    conn = sqlite3.connect(source / 'requests.db')
    conn.execute('CREATE TABLE song_requests (id INTEGER, status TEXT)')
    conn.execute('INSERT INTO song_requests VALUES (1, ?)', (status,))
    conn.commit()
    conn.close()
    if refused:
        with pytest.raises(SystemExit) as stopped:
            smoke('', '--profile', str(source.parent))
        assert stopped.value.code == 2 and 'still to be sent' in capsys.readouterr().err
    else:
        code, result, _ = smoke('', '--profile', str(source.parent))
        assert code == 0 and result['checks']['profile made up keeps its requests']['ok']


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows pipes')
def test_an_open_spindle_is_noticed_by_its_pipe_without_calling_it(qapp):
    """0.9.0 has no running mutex, only the pipe. A connection would bring its window forward."""
    import os
    from PySide6.QtNetwork import QLocalServer
    import package_smoke as tool
    from spindle import running_mutex, ui
    assert tool.PIPE == '\\\\.\\pipe\\' + ui.INSTANCE_NAME and tool.MUTEX == running_mutex.NAME
    name = f'Vatari.Spindle.test.smoke.{os.getpid()}'
    path = '\\\\.\\pipe\\' + name
    assert not tool.pipe_exists(path)
    server, calls = QLocalServer(), []
    server.newConnection.connect(lambda: calls.append(1))
    assert server.listen(name)
    try:
        assert tool.pipe_exists(path)
        for _ in range(20):
            qapp.processEvents()
            time.sleep(0.01)
        assert calls == []
    finally:
        server.close()
    assert not tool.pipe_exists(path)
    assert not tool.mutex_exists(name)
    assert running_mutex.hold(name) and tool.mutex_exists(name)


# -------------------------------------------------------------- an upgrade that was interrupted (BQ-4)

class FakeSetup:
    """What Setup does with files, in the order the script gives: a file in use stops it, and files it
    already replaced stay replaced."""

    def __init__(self, app, package, order):
        self.app, self.package, self.order, self.log = app, package, order, []

    def __call__(self):
        from tools import package_check
        old = self.read_list()
        for name in self.order:
            path = self.app / name
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                return 5
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.package[name])
        new = self.read_list()
        for name in old.keys() - new.keys():
            path = self.app / name
            if path.is_file() and package_check._sha256(path) == old[name]:
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
        return 0

    def read_list(self):
        lines = (self.app / 'packaged-files.txt').read_text(encoding='ascii').splitlines()
        return {line[66:]: line[:64] for line in lines}


@pytest.fixture
def installed(tmp_path):
    from tools import package_check
    app = tmp_path / 'app'
    for name in ('Spindle.exe', 'NOTICE.md', '_internal/a.dll', '_internal/python312.dll', 'licenses/x.txt'):
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_bytes(name.encode())
    package_check.write_file_list(app)
    return app, {name: (app / name).read_bytes() for name in package_check.relative_files(app)}


@pytest.mark.skipif(sys.platform != 'win32', reason='a file in use can be deleted elsewhere')
def test_the_interrupted_upgrade_case_tells_the_two_orders_apart(installed):
    from tools import check_installer, package_check
    app, package = installed
    manifest = {'files': package_check.hash_tree(app)}
    names = [n for n in package if n != 'packaged-files.txt']

    def differences():
        return package_check.compare(package_check.hash_tree(app), manifest)
    check_installer.interrupted_upgrade(app, FakeSetup(app, package, [*names, 'packaged-files.txt']), differences)
    assert differences() == []
    with pytest.raises(SystemExit, match='older version'):
        check_installer.interrupted_upgrade(app, FakeSetup(app, package, ['packaged-files.txt', *names]), differences)


@pytest.mark.skipif(sys.platform != 'win32', reason='a file in use can be deleted elsewhere')
def test_an_upgrade_that_was_not_interrupted_does_not_count_as_one(installed):
    from tools import check_installer
    app, package = installed
    with pytest.raises(SystemExit, match='stops'):
        check_installer.interrupted_upgrade(app, lambda: 0, lambda: [])
    with pytest.raises(SystemExit, match='part of'):           # refused before it copied anything
        check_installer.interrupted_upgrade(app, lambda: 5, lambda: [])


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


def test_a_log_line_that_cannot_be_formatted_does_not_break_the_app_under_test(monkeypatch, capsys):
    """Python's own handlers only complain about one; it must not become an error inside Spindle."""
    import logging
    import soak_ui
    monkeypatch.setattr(sys, 'excepthook', sys.excepthook)
    monkeypatch.setattr(threading, 'excepthook', threading.excepthook)
    root, counters = logging.getLogger(), soak_ui.Counters()
    monkeypatch.setattr(root, 'handlers', [])
    soak_ui.guard_exceptions(counters)
    logging.getLogger('spindle.ui').error('%d songs', 'many')
    assert len(counters.exceptions) == 1 and '%d songs' in counters.exceptions[0]


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows figures')
@pytest.mark.parametrize('library, call, measure', [
    ('_psapi', 'GetProcessMemoryInfo', 'memory_mb'), ('_k32', 'GetProcessHandleCount', 'handle_count')])
def test_a_figure_windows_did_not_give_is_not_a_zero(monkeypatch, library, call, measure):
    import soak_ui
    assert getattr(soak_ui, measure)()
    monkeypatch.setattr(getattr(soak_ui, library), call, lambda *a: 0)
    with pytest.raises(OSError):
        getattr(soak_ui, measure)()


def test_a_manifest_that_lists_nothing_is_not_a_match(tmp_path, capsys):
    from tools import package_check
    (tmp_path / 'empty').mkdir()
    (tmp_path / 'manifest.json').write_text('{"files": []}', encoding='utf-8')
    with pytest.raises(SystemExit) as refused:
        package_check.main([str(tmp_path / 'empty'), '--manifest', str(tmp_path / 'manifest.json')])
    assert refused.value.code == 2 and 'lists no files' in capsys.readouterr().err
