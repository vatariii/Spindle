"""Run the packaged Spindle and see that it really works: start, single instance, close, start again.

    python tools/package_smoke.py PACKAGE.zip OUT_DIR [--starts 7] [--profile FOLDER ...]

Everything happens on a Windows desktop of its own (CreateDesktop), so no window appears on the
desktop in use and nothing there loses the keyboard. Each start gets a throwaway LOCALAPPDATA. The
package is unpacked to a path with spaces and letters outside ASCII. ``--profile`` also opens a COPY of
an existing test profile (a folder holding ``Spindle``), as an upgrade would; never give it a real one.

What it does not isolate: the packaged program can read the Windows media session and Credential
Manager of this account. A new profile names no account, so it has nothing to look up there. No request
is made, so nothing is sent to Apple Music.

"Start" is from the process being created to its main window being visible and answering messages.
The first start after unpacking includes what a virus scanner does with new files, and is reported apart.
Writes smoke.json. Exit code 0 when every check held.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import zipfile
from pathlib import Path

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
psapi = ctypes.WinDLL('psapi', use_last_error=True)
WM_CLOSE, WM_NULL = 0x0010, 0
ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.CreateDesktopW.restype = wt.HANDLE
user32.CreateDesktopW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
user32.EnumDesktopWindows.argtypes = [wt.HANDLE, ENUM, wt.LPARAM]
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.c_void_p]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
DESKTOP = 'spindle-smoke'


class PMC(ctypes.Structure):
    _fields_ = [('cb', wt.DWORD), ('faults', wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        'peak_ws', 'ws', 'qpp', 'qp', 'qpnp', 'qnp', 'pagefile', 'peak_pagefile', 'private')]


def windows(desktop, pid=None):
    """[(hwnd, pid, title)] of the visible titled windows on our own desktop."""
    found = []

    def one(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        text = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, text, 256)
        if user32.IsWindowVisible(hwnd) and text.value and (pid is None or owner.value == pid):
            found.append((hwnd, owner.value, text.value))
        return True
    user32.EnumDesktopWindows(desktop, ENUM(one), 0)
    return found


def answers(hwnd) -> bool:
    return bool(user32.SendMessageTimeoutW(hwnd, WM_NULL, 0, 0, 2, 5000, None))


def private_mb(process) -> float:
    c = PMC()
    c.cb = ctypes.sizeof(c)
    psapi.GetProcessMemoryInfo(wt.HANDLE(int(process._handle)), ctypes.byref(c), c.cb)
    return round(c.private / 2**20, 1)


def cpu_seconds(process) -> float:
    t = [wt.FILETIME() for _ in range(4)]
    kernel32.GetProcessTimes(wt.HANDLE(int(process._handle)), *[ctypes.byref(x) for x in t])
    return sum((x.dwHighDateTime << 32 | x.dwLowDateTime) / 1e7 for x in t[2:])


def start(exe: Path, local: Path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('QT_', 'PYTHON', 'SPINDLE'))}
    env['LOCALAPPDATA'] = str(local)
    return _create(exe, env)            # subprocess cannot name a desktop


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


def _create(exe, env):
    block = ctypes.create_unicode_buffer('\0'.join(f'{k}={v}' for k, v in sorted(env.items())) + '\0\0')
    si, pi = _SI(), _PI()
    si.cb, si.lpDesktop = ctypes.sizeof(si), DESKTOP
    line = ctypes.create_unicode_buffer(f'"{exe}"')
    if not kernel32.CreateProcessW(str(exe), line, None, None, False, 0x400, block, str(exe.parent),
                                   ctypes.byref(si), ctypes.byref(pi)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Process(pi)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('package', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--starts', type=int, default=7)
    ap.add_argument('--profile', type=Path, action='append', default=[])
    a = ap.parse_args()
    for source in a.profile:            # with an account named, the program would look its login up
        kept = source / 'Spindle' / 'settings.json'
        named = json.loads(kept.read_text(encoding='utf-8')) if kept.is_file() else {}
        if any(value for key, value in named.items() if key.endswith('client_id')):
            ap.error(f'{source} names an account; only a made-up profile without one is opened')
    a.out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='spindle smoke é ')).resolve()
    with zipfile.ZipFile(a.package) as z:
        z.extractall(work / 'app')
    exe = next((work / 'app').rglob('Spindle.exe'))
    desktop = user32.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    checks, starts, live = {}, [], []

    def check(name, ok, note=''):
        checks[name] = {'ok': bool(ok), 'note': str(note)}
        print(('ok    ' if ok else 'FAILED'), name, note, flush=True)

    def open_one(local):
        began = time.perf_counter()
        p = start(exe, local)
        live.append(p)
        while time.perf_counter() - began < 60:
            mine = windows(desktop, p.pid)
            if mine and answers(mine[0][0]):
                return p, mine[0], time.perf_counter() - began
            if p.wait(0) is not None:
                break
            time.sleep(0.005)
        return p, None, time.perf_counter() - began

    def close(p, window):
        user32.PostMessageW(window[0], WM_CLOSE, 0, 0)
        return p.wait(20)
    try:
        for n in range(a.starts + 1):
            local = work / f'local {n}'
            local.mkdir()
            p, window, took = open_one(local)
            if window is None:
                check(f'start {n}', False, f'no window; exit code {p.wait(0)}; {windows(desktop)}')
                break
            starts.append(round(took, 3))
            if n == 1:
                again = start(exe, local)
                live.append(again)
                code = again.wait(20)
                check('a second start hands over to the first and ends', code == 0, f'exit code {code}')
                check('there is still one window', len(windows(desktop, p.pid)) >= 1 and answers(window[0]))
                time.sleep(8)
                before, t = cpu_seconds(p), time.perf_counter()
                time.sleep(15)
                idle = round(100 * (cpu_seconds(p) - before) / (time.perf_counter() - t), 2)
                check('idle CPU, Apple Music, at most 4 % of one core', idle <= 4, f'{idle} %')
                mb = private_mb(p)
                check('private memory at most 280 MB', mb <= 280, f'{mb} MB')
            code = close(p, window)
            if n <= 1:
                check(f'close {n} ends the program', code == 0, f'exit code {code}')
                made = sorted(x.name for x in (local / 'Spindle').iterdir())
                check(f'profile {n} is made where it should be', 'requests.db' in made, made)
        if len(starts) > 1:
            middle = statistics.median(starts[1:])
            check('start, median of at most 2.5 s', middle <= 2.5, f'{middle:.2f} s of {starts[1:]}, first {starts[0]} s')
        for source in a.profile:
            local = work / f'upgrade {source.name}'
            shutil.copytree(source, local)
            db = local / 'Spindle' / 'requests.db'
            count = lambda: sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True).execute(
                'SELECT COUNT(*) FROM song_requests').fetchone()[0]
            had = count()
            p, window, took = open_one(local)
            code = close(p, window) if window else p.wait(0)
            check(f'profile {source.name} opens', window is not None and code == 0, f'{took:.2f} s, exit code {code}')
            check(f'profile {source.name} keeps its {had} requests', count() == had, count())
        log = [x for x in work.glob('*/Spindle/**/*') if x.suffix in ('.log', '.txt') and x.is_file()]
        bad = [line for x in log for line in x.read_text(encoding='utf-8', errors='replace').splitlines()
               if 'Traceback' in line or ' ERROR ' in line or ' CRITICAL ' in line]
        check('no error was logged', not bad, bad[:5])
    finally:
        for p in live:
            if p.wait(0) is None:
                p.kill()
                check('every started program ended by itself', False)
        user32.CloseDesktop(wt.HANDLE(desktop))
        (a.out / 'smoke.json').write_text(json.dumps(
            {'package': a.package.name, 'windows': sys.getwindowsversion()[:3], 'starts_s': starts,
             'checks': checks}, indent=2), encoding='utf-8')
        shutil.rmtree(work, ignore_errors=True)
    return 0 if checks and all(c['ok'] for c in checks.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
