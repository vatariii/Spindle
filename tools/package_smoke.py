"""Run the packaged Spindle and see that it really works: start, single instance, close, start again.

    python tools/package_smoke.py PACKAGE.zip OUT_DIR [--starts 7] [--profile FOLDER ...]

Everything happens on a Windows desktop of its own (CreateDesktop), so no window appears on the
desktop in use and nothing there loses the keyboard. Each start gets a throwaway LOCALAPPDATA. The
package is unpacked to a path with spaces and letters outside ASCII. ``--profile`` also opens a COPY of
an existing test profile (a folder holding ``Spindle``), as an upgrade would; never give it a real one.
One that names an account, or holds a request still to be sent or checked, is refused.

What it does not isolate: the packaged program can read the Windows media session and Credential
Manager of this account. A new profile names no account, so it has nothing to look up there. No request
is made, so nothing is sent to Apple Music. Every Spindle of a signed-in user also shares one pipe, on
which a second start asks the first to come forward: with another Spindle open, that could be the wrong
one. So the smoke refuses to start while one is open (any version, packaged or from source), and looks
again before its own second start. Do not open Spindle while it runs.

What counts as a problem:
- any window besides the one titled "Spindle": the crash dialog, a message box, Windows' error box;
- anything Spindle logs. The program has no log file and no console, so its error output is caught
  here; a start with a blocklist that cannot be read proves that a logged line does arrive.
- a second start after which the first copy's window, minimised before, does not come back.

"Start" is from the process being created to its main window being visible and answering messages.
The first start after unpacking includes what a virus scanner does with new files, and is reported apart.
Writes smoke.json: the zip's SHA-256, the commit its program names, every check and the verdict. Exit
code 0 (PASS) only when the smoke finished and every check held.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import msvcrt
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
psapi = ctypes.WinDLL('psapi', use_last_error=True)
WM_CLOSE, WM_NULL = 0x0010, 0
SW_SHOWMINNOACTIVE = 7
ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.CreateDesktopW.restype = wt.HANDLE
user32.CreateDesktopW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
user32.EnumDesktopWindows.argtypes = [wt.HANDLE, ENUM, wt.LPARAM]
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.c_void_p]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.ShowWindowAsync.argtypes = [wt.HWND, ctypes.c_int]
for _call in (user32.IsWindowVisible, user32.IsIconic):
    _call.argtypes = [wt.HWND]
kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.OpenMutexW.restype = wt.HANDLE
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
DESKTOP = f'spindle-smoke-{os.getpid()}'            # its own even when two of these run
TITLE = 'Spindle'                                   # of the main window, exactly
MUTEX, PIPE = 'Vatari.Spindle.running', r'\\.\pipe\Vatari.Spindle.instance'     # running_mutex.py, ui.py


class PMC(ctypes.Structure):
    _fields_ = [('cb', wt.DWORD), ('faults', wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        'peak_ws', 'ws', 'qpp', 'qp', 'qpnp', 'qnp', 'pagefile', 'peak_pagefile', 'private')]


class _PE32(ctypes.Structure):
    _fields_ = [('size', wt.DWORD), ('usage', wt.DWORD), ('pid', wt.DWORD), ('heap', ctypes.c_size_t),
                ('module', wt.DWORD), ('threads', wt.DWORD), ('parent', wt.DWORD), ('priority', wt.LONG),
                ('flags', wt.DWORD), ('name', wt.WCHAR * 260)]


# ---------------------------------------------------------------------------- is a Spindle open already

def pipe_exists(name=PIPE) -> bool:
    """Whether a program listens on the pipe. Asks Windows only: nothing connects, so nobody is called."""
    if kernel32.WaitNamedPipeW(wt.LPCWSTR(name), 1):
        return True
    return ctypes.get_last_error() != 2             # ERROR_FILE_NOT_FOUND; a busy pipe exists too


def mutex_exists(name=MUTEX) -> bool:
    handle = kernel32.OpenMutexW(0x00100000, False, name)       # SYNCHRONIZE
    if handle:
        kernel32.CloseHandle(wt.HANDLE(handle))
    return bool(handle) or ctypes.get_last_error() != 2


def spindle_processes() -> set[int]:
    snapshot = wt.HANDLE(kernel32.CreateToolhelp32Snapshot(0x2, 0))
    entry, found = _PE32(), set()
    entry.size = ctypes.sizeof(entry)
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    if not more:
        raise ctypes.WinError(ctypes.get_last_error())
    while more:
        if entry.name.lower() == 'spindle.exe':
            found.add(entry.pid)
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return found


def spindle_open() -> str:
    """How another Spindle was noticed, or ''. 0.9.0 and earlier have no mutex, only the pipe."""
    seen = [text for text, there in (('its program is running', spindle_processes()),
                                     ('it holds the running mutex', mutex_exists()),
                                     ('it listens on the instance pipe', pipe_exists())) if there]
    return ', '.join(seen)


# ---------------------------------------------------------------------------- windows and processes

class Window(NamedTuple):
    hwnd: int
    pid: int
    title: str
    kind: str


def windows(desktop) -> list[Window]:
    """Every visible top-level window on our own desktop, with a title or without."""
    found = []

    def one(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            owner, box = wt.DWORD(), wt.RECT()
            user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(owner))
            user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(box))
            text, kind = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(wt.HWND(hwnd), text, 256)
            user32.GetClassNameW(wt.HWND(hwnd), kind, 256)
            if text.value or box.right > box.left and box.bottom > box.top:
                found.append(Window(hwnd, owner.value, text.value, kind.value))
        return True
    user32.EnumDesktopWindows(desktop, ENUM(one), 0)
    return found


def answers(hwnd) -> bool:
    return bool(user32.SendMessageTimeoutW(hwnd, WM_NULL, 0, 0, 2, 5000, None))


def minimise(hwnd):
    user32.ShowWindowAsync(hwnd, SW_SHOWMINNOACTIVE)


def on_screen(hwnd) -> bool:
    return bool(user32.IsWindowVisible(hwnd)) and not user32.IsIconic(hwnd)


def ask_to_close(hwnd):
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def private_mb(process) -> float:
    c = PMC()
    c.cb = ctypes.sizeof(c)
    if not psapi.GetProcessMemoryInfo(wt.HANDLE(int(process._handle)), ctypes.byref(c), c.cb):
        raise ctypes.WinError(ctypes.get_last_error())          # 0 MB would meet the limit
    return round(c.private / 2**20, 1)


def cpu_seconds(process) -> float:
    t = [wt.FILETIME() for _ in range(4)]
    if not kernel32.GetProcessTimes(wt.HANDLE(int(process._handle)), *[ctypes.byref(x) for x in t]):
        raise ctypes.WinError(ctypes.get_last_error())
    return sum((x.dwHighDateTime << 32 | x.dwLowDateTime) / 1e7 for x in t[2:])


def start(exe: Path, local: Path, errors: Path):
    """The program on our desktop, its error output going to the file ``errors``."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('QT_', 'PYTHON', 'SPINDLE'))}
    env['LOCALAPPDATA'] = str(local)
    with errors.open('ab') as file:
        handle = msvcrt.get_osfhandle(file.fileno())
        os.set_handle_inheritable(handle, True)
        return _create(exe, env, handle)            # subprocess cannot name a desktop


class _SI(ctypes.Structure):
    _fields_ = [('cb', wt.DWORD), ('lpReserved', wt.LPWSTR), ('lpDesktop', wt.LPWSTR), ('lpTitle', wt.LPWSTR)] + [
        (n, wt.DWORD) for n in ('x', 'y', 'w', 'h', 'cx', 'cy', 'fill', 'flags')] + [
        ('show', wt.WORD), ('cb2', wt.WORD), ('r2', ctypes.c_void_p), ('i', wt.HANDLE), ('o', wt.HANDLE),
        ('e', wt.HANDLE)]


class _PI(ctypes.Structure):
    _fields_ = [('process', wt.HANDLE), ('thread', wt.HANDLE), ('pid', wt.DWORD), ('tid', wt.DWORD)]


class Process:
    def __init__(self, info):
        self._handle, self.pid = info.process, info.pid
        kernel32.CloseHandle(wt.HANDLE(info.thread))

    def wait(self, seconds) -> int | None:
        if kernel32.WaitForSingleObject(wt.HANDLE(self._handle), int(seconds * 1000)) != 0:
            return None
        code = wt.DWORD()
        kernel32.GetExitCodeProcess(wt.HANDLE(self._handle), ctypes.byref(code))
        return code.value

    def kill(self):
        kernel32.TerminateProcess(wt.HANDLE(self._handle), 99)


def _create(exe, env, errors):
    block = ctypes.create_unicode_buffer('\0'.join(f'{k}={v}' for k, v in sorted(env.items())) + '\0\0')
    si, pi = _SI(), _PI()
    si.cb, si.lpDesktop = ctypes.sizeof(si), DESKTOP
    si.flags, si.o, si.e = 0x100, errors, errors                # STARTF_USESTDHANDLES
    line = ctypes.create_unicode_buffer(f'"{exe}"')
    if not kernel32.CreateProcessW(str(exe), line, None, None, True, 0x400, block, str(exe.parent),
                                   ctypes.byref(si), ctypes.byref(pi)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Process(pi)


# ---------------------------------------------------------------------------- what is being tried

def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def named_build(exe: Path) -> dict:
    """The version and commit in the program file's own version information."""
    import package_check
    strings = package_check.program_facts(exe)['strings']
    commit = re.fullmatch(r'Build ([0-9a-f]{40})', strings.get('Comments', '').strip())
    return {'version': strings.get('FileVersion', '').strip(), 'commit': commit.group(1) if commit else ''}


def still_to_send(source: Path) -> int:
    """Requests in a profile that the packaged program would act on, in this account's own Apple Music."""
    db = source / 'Spindle' / 'requests.db'
    if not db.is_file():
        return 0
    with closing(sqlite3.connect(f'{db.resolve().as_uri()}?mode=ro', uri=True)) as conn:
        if 'status' not in {row[1] for row in conn.execute('PRAGMA table_info(song_requests)')}:
            return 0                                                # no database of a Spindle that sends
        return conn.execute("SELECT COUNT(*) FROM song_requests WHERE status IN ('pending', 'verifying')").fetchone()[0]


class Smoke:
    """The checks on one unpacked program. ``checks`` fills as they are made."""

    def __init__(self, exe: Path, work: Path, desktop, checks: dict):
        self.exe, self.work, self.desktop, self.checks = exe, work, desktop, checks
        self.live, self.starts, self.strays, self.forced = [], [], [], []

    def check(self, name, ok, note=''):
        self.checks[name] = {'ok': bool(ok), 'note': str(note)}
        print(('ok    ' if ok else 'FAILED'), name, note, flush=True)

    def errors(self, local: Path) -> Path:
        return self.work / f'{local.name}.errors.txt'

    def look(self, stage: str, window=None):
        """Notes every window that is not the one expected."""
        for seen in windows(self.desktop):
            if window is None or seen.hwnd != window.hwnd:
                line = f'{stage}: {seen.title or "(no title)"} [{seen.kind}]'
                if line not in self.strays:
                    self.strays.append(line)

    def watch(self, stage: str, window, seconds: float):
        until = time.perf_counter() + seconds
        while time.perf_counter() < until:
            self.look(stage, window)
            time.sleep(0.25)
        self.look(stage, window)

    def launch(self, local: Path):
        process = start(self.exe, local, self.errors(local))
        self.live.append(process)
        return process

    def open_one(self, local: Path):
        """(process, its main window or None, seconds)"""
        began = time.perf_counter()
        p = self.launch(local)
        while time.perf_counter() - began < 60:
            there = windows(self.desktop)
            main = [w for w in there if w.pid == p.pid and w.title == TITLE]
            if main and answers(main[0].hwnd):
                return p, main[0], time.perf_counter() - began
            if p.wait(0) is not None or there and not main:         # a message instead of Spindle
                break
            time.sleep(0.005)
        self.look(local.name)
        return p, None, time.perf_counter() - began

    def close(self, p, window):
        """Its exit code, or None when it had to be ended by force: the next start must not meet it."""
        if window is not None:
            self.look('before closing', window)
            ask_to_close(window.hwnd)
        code = p.wait(20 if window is not None else 1)
        if code is None:
            self.stop(p)
        return code

    def stop(self, p):
        self.forced.append(p.pid)
        p.kill()
        p.wait(10)

    def hand_over(self, p, window, local: Path):
        """A second start must bring the first copy's window back, and end by itself."""
        others = spindle_processes() - {x.pid for x in self.live}
        if others:
            raise RuntimeError('Another Spindle was opened while this ran. Close it, then run this again.')
        minimise(window.hwnd)
        hidden = self.until(lambda: not on_screen(window.hwnd), 5)
        time.sleep(1)
        hidden = hidden and not on_screen(window.hwnd)              # and it does not come back by itself
        code = self.launch(local).wait(20)
        back = self.until(lambda: on_screen(window.hwnd), 5)
        self.check('a second start brings the first window back and ends', hidden and back and code == 0,
                   f'minimised before: {hidden}, on screen after: {back}, exit code {code}')

    @staticmethod
    def until(true, seconds) -> bool:
        end = time.perf_counter() + seconds
        while not true():
            if time.perf_counter() >= end:
                return False
            time.sleep(0.05)
        return True

    def one_start(self, n: int) -> bool:
        local = self.work / f'local {n}'
        local.mkdir()
        p, window, took = self.open_one(local)
        if window is None:
            self.check(f'start {n}', False, f'no main window; exit code {self.close(p, None)}; {self.strays}')
            return False
        self.starts.append(round(took, 3))
        if n == 1:
            self.hand_over(p, window, local)
            self.watch(f'start {n}', window, 8)
            before, t = cpu_seconds(p), time.perf_counter()
            time.sleep(15)
            idle = round(100 * (cpu_seconds(p) - before) / (time.perf_counter() - t), 2)
            self.check('idle CPU, Apple Music, at most 4 % of one core', idle <= 4, f'{idle} %')
            mb = private_mb(p)
            self.check('private memory at most 280 MB', mb <= 280, f'{mb} MB')
        else:
            self.watch(f'start {n}', window, 2)                     # an error soon after the start shows too
        code = self.close(p, window)
        self.check(f'close {n} ends the program', code == 0, f'exit code {code}')
        if n <= 1:
            made = sorted(x.name for x in (local / 'Spindle').iterdir())
            self.check(f'profile {n} is made where it should be', 'requests.db' in made, made)
        return True

    def upgrade(self, source: Path):
        local = self.work / f'upgrade {source.name}'
        shutil.copytree(source, local)
        db = local / 'Spindle' / 'requests.db'

        def count():
            with closing(sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True)) as conn:
                return conn.execute('SELECT COUNT(*) FROM song_requests').fetchone()[0]
        had = count()
        p, window, took = self.open_one(local)
        if window:
            self.watch(local.name, window, 2)
        code = self.close(p, window)
        self.check(f'profile {source.name} opens', window is not None and code == 0, f'{took:.2f} s, exit code {code}')
        has = count()
        self.check(f'profile {source.name} keeps its requests', 0 < had == has, f'{had} before, {has} after')

    def logged(self):
        """What Spindle wrote to its error output, once it is shown that a logged line arrives there."""
        local = self.work / 'unreadable blocklist'
        (local / 'Spindle').mkdir(parents=True)
        (local / 'Spindle' / 'blocklist.json').write_text('not a list', encoding='utf-8')
        p, window, _ = self.open_one(local)
        code = self.close(p, window)
        control = self.errors(local)
        text = control.read_text(encoding='utf-8', errors='replace')
        self.check('a logged line can be read here', code == 0 and 'blocklist unreadable' in text,
                   f'exit code {code}; {text[-300:]!r}')
        others = [x for x in sorted(self.work.glob('*.errors.txt')) if x != control]
        lines = [f'{x.name}: {line}' for x in others
                 for line in x.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip()]
        self.check('nothing else was logged', bool(others) and not lines, lines[:20])

    def run(self, starts: int, profiles):
        for n in range(starts + 1):
            if not self.one_start(n):
                return
        middle = statistics.median(self.starts[1:])
        self.check('start, median of at most 2.5 s', middle <= 2.5,
                   f'{middle:.2f} s of {self.starts[1:]}, first {self.starts[0]} s')
        for source in profiles:
            self.upgrade(source)
        self.logged()

    def end(self):
        for p in self.live:
            if p.wait(0) is None:
                self.stop(p)
        self.check('every started program ended by itself', bool(self.live) and not self.forced,
                   f'ended by force: {len(self.forced)} of {len(self.live)}')
        self.check("no window but Spindle's own was seen", bool(self.live) and not self.strays, self.strays)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('package', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--starts', type=int, default=7)
    ap.add_argument('--profile', type=Path, action='append', default=[])
    a = ap.parse_args(argv)
    if a.starts < 1:
        ap.error('--starts must be at least 1: the first start alone skips most checks')
    for source in a.profile:            # with an account named, the program would look its login up
        kept = source / 'Spindle' / 'settings.json'
        named = json.loads(kept.read_text(encoding='utf-8')) if kept.is_file() else {}
        if any(value for key, value in named.items() if key.endswith('client_id')):
            ap.error(f'{source} names an account; only a made-up profile without one is opened')
        if still_to_send(source):
            ap.error(f'{source} holds a request still to be sent or checked: the program would use the real Apple Music')
    result = a.out / 'smoke.json'
    if result.exists():
        ap.error(f'{result} is the result of an earlier run: choose a new folder')
    there = spindle_open()
    if there:
        ap.error(f'a Spindle is open ({there}). Quit it first: it could be called instead of the packaged one. '
                 'Nothing was started.')
    a.out.mkdir(parents=True, exist_ok=True)
    checks, facts, starts, finished = {}, {}, [], False
    work = Path(tempfile.mkdtemp(prefix='spindle smoke é ')).resolve()
    desktop = user32.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    try:
        if not desktop:
            raise ctypes.WinError(ctypes.get_last_error())
        facts['sha256'] = sha256(a.package)
        with zipfile.ZipFile(a.package) as z:
            z.extractall(work / 'app')
        exe = next(iter((work / 'app').rglob('Spindle.exe')), None)
        if exe is None:
            raise SystemExit(f'{a.package.name} holds no Spindle.exe.')
        facts.update(named_build(exe))
        smoke = Smoke(exe, work, desktop, checks)
        smoke.check('the program names its commit', facts['commit'], facts['commit'])
        starts = smoke.starts
        try:
            smoke.run(a.starts, a.profile)
            finished = True
        finally:
            smoke.end()
    finally:
        passed = finished and bool(checks) and all(c['ok'] for c in checks.values())
        verdict = 'PASS' if passed else 'FAIL' if finished else 'INCOMPLETE'
        if desktop:
            user32.CloseDesktop(wt.HANDLE(desktop))
        result.write_text(json.dumps(
            {'package': a.package.name, **facts, 'verdict': verdict, 'windows': sys.getwindowsversion()[:3],
             'starts_s': starts, 'checks': checks}, indent=2), encoding='utf-8')
        shutil.rmtree(work, ignore_errors=True)
        print(verdict, a.package.name, 'commit', facts.get('commit') or 'unknown', flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
