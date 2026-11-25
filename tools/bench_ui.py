"""Like-for-like performance benchmark for Spindle's interface (offscreen; no window is shown).

Runs a fixed list of scenarios against any copy of the source (for example a
baseline snapshot and the current tree) with the same window size, tracks,
covers, videos and sampling, and prints JSON.

    python tools/bench_ui.py --src DIR --media DIR [--seconds 20] [--set key=value ...]
    python tools/bench_ui.py --src DIR --media DIR --soak-minutes 30

--media must contain covers/*.jpg|png and motioncache/videos/*/artwork.mp4
(real covers and Apple motion videos fetched locally for review; never
committed). Background services (Apple Music reading, delivery worker, Twitch)
are not started and the network is never used: lookups are answered from the
local videos. Measurements are of the interface only, rendered offscreen
(raster, no GPU); they are a proxy for a visible window, not a substitute.

Per scenario: process CPU as % of one core sampled every second (avg, p95,
max), private memory (avg, max), threads, handles, UI-thread timer lateness
(how late a 50 ms timer fires: a responsiveness measure) and the spacing of
decoded cover frames (frame pacing).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path


class _PMC(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD), ('PeakWorkingSetSize', ctypes.c_size_t),
                ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                ('PeakPagefileUsage', ctypes.c_size_t), ('PrivateUsage', ctypes.c_size_t)]


class _TE32(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ThreadID', wintypes.DWORD),
                ('th32OwnerProcessID', wintypes.DWORD), ('tpBasePri', wintypes.LONG), ('tpDeltaPri', wintypes.LONG),
                ('dwFlags', wintypes.DWORD)]


_k32 = ctypes.windll.kernel32
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
_psapi = ctypes.windll.psapi
_psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), wintypes.DWORD]


def private_mb() -> float:
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PrivateUsage / 1048576


def thread_count() -> int:
    snap = ctypes.c_void_p(_k32.CreateToolhelp32Snapshot(0x4, 0))
    entry = _TE32()
    entry.dwSize = ctypes.sizeof(entry)
    pid, n = os.getpid(), 0
    ok = _k32.Thread32First(snap, ctypes.byref(entry))
    while ok:
        n += entry.th32OwnerProcessID == pid
        ok = _k32.Thread32Next(snap, ctypes.byref(entry))
    _k32.CloseHandle(snap)
    return n


def handle_count() -> int:
    n = ctypes.c_ulong()
    _k32.GetProcessHandleCount(ctypes.c_void_p(_k32.GetCurrentProcess()), ctypes.byref(n))
    return n.value


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument('--media', required=True)
    ap.add_argument('--seconds', type=float, default=20)
    ap.add_argument('--warmup', type=float, default=4)
    ap.add_argument('--scenarios', default='')
    ap.add_argument('--set', action='append', default=[], help='ui preference override, key=value')
    ap.add_argument('--soak-minutes', type=float, default=0)
    ap.add_argument('--size', default='1440x900')
    args = ap.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['LOCALAPPDATA'] = tempfile.mkdtemp(prefix='spindle-bench-')
    sys.path.insert(0, args.src)
    media = Path(args.media)
    covers = sorted(p for p in (media / 'covers').iterdir() if p.suffix in ('.jpg', '.png'))
    videos = {}
    for video in sorted((media / 'motioncache' / 'videos').glob('*/artwork.mp4')):
        import subprocess
        try:
            side = int(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                       'stream=width', '-of', 'csv=p=0', str(video)], capture_output=True,
                                      text=True, timeout=20).stdout.strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            side = 0
        videos.setdefault(side, video)
    by_tier = {}
    for tier, cap in (('tiny', 360), ('small', 486), ('medium', 768), ('balanced', 1080), ('maximum', 2160)):
        fitting = [s for s in videos if 0 < s <= cap]
        by_tier[tier] = videos[max(fitting)] if fitting else (videos[min(videos)] if videos else None)

    from PySide6.QtCore import QCoreApplication, QElapsedTimer, QEvent, QObject, QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle import ui
    from spindle.gui import fonts
    from spindle.gui.prefs import UiPrefs
    from spindle.models import Track
    from spindle.motion.remote import Outcome
    prefs = UiPrefs(artwork_notice_seen=True, reduce_motion='off')
    overrides = dict(item.split('=', 1) for item in args.set)
    for key, value in overrides.items():
        setattr(prefs, key, {'true': True, 'false': False}.get(value.lower(), value))
    prefs.save()
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    window = ui.SpindleWindow(start_services=False)
    window.thumbs.enabled = False

    class LocalLookups:
        def request(self, serial, query):
            video = by_tier.get(query.quality) or by_tier.get('small')
            window.session._resolved.emit(serial, query, Outcome(video, 'index') if video else Outcome(None, 'none'))

        def forget(self):
            pass

        def stop(self, timeout=0):
            pass
    window.session._ensure_resolver = lambda: LocalLookups()
    width, height = (int(v) for v in args.size.split('x'))
    window.resize(width, height)
    for n in range(10):
        window.store.add(Track(f'Waiting request {n}', 'Someone', 'Record', 200000, str(500 + n),
                               url=f'https://music.apple.com/x/{n}'), f'v{n}', f'viewer{n}', cooldown_seconds=0)
    window.refresh_queue()
    window.show()

    lateness = []
    frames = []
    clock = QElapsedTimer()
    clock.start()
    tick = {'last': None}

    def on_tick():
        now = clock.elapsed()
        if tick['last'] is not None:
            lateness.append(max(0, now - tick['last'] - 50))
        tick['last'] = now
    probe = QTimer()
    probe.setInterval(50)
    probe.timeout.connect(on_tick)
    probe.start()
    window.session.frameChanged.connect(lambda: frames.append(clock.elapsed()))

    def pump(seconds, each=None):
        end = time.monotonic() + seconds
        next_each = time.monotonic() + 2
        while time.monotonic() < end:
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            if each and time.monotonic() >= next_each:
                each()
                next_each += 2
            time.sleep(0.003)

    song = {'n': 0}

    def play(album=0, playing=True, cover_index=0):
        song['n'] += 1
        track = Track(f'Track {song["n"]}', 'Artist', f'Album {album}', 200000, playing=playing)
        window.update_track(track)
        window.update_details({'key': (track.title, track.artist, track.album),
                               'thumbnail': covers[cover_index % len(covers)].read_bytes() if covers else None,
                               'album_artist': '', 'position_ms': 30000, 'duration_ms': 200000,
                               'updated': time.time(), 'playing': playing})
        return track

    churn = {'n': 0, 'ids': []}

    def request_churn():
        churn['n'] += 1
        n = churn['n']
        rid = window.store.add(Track(f'Incoming {n}', 'Someone', 'Record', 200000, str(2000 + n),
                                     url=f'https://music.apple.com/x/i{n}'), f'chat{n}', f'chat{n}',
                               cooldown_seconds=0)[0]
        churn['ids'].append(rid)
        window.log(f'Received from @chat{n}: !sr incoming {n}')
        window.on_status(f'Request #{rid} is waiting to play; Playing Next could not be checked yet.')
        if len(churn['ids']) > 6:
            window._request_action(churn['ids'].pop(0), 'played')
        window.refresh_queue()

    def measure(name, seconds, each=None):
        pump(args.warmup, each)
        lateness.clear()
        frames.clear()
        cpu_samples, mem_samples = [], []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            c0, w0 = time.process_time(), time.perf_counter()
            pump(1.0, each)
            cpu_samples.append(100 * (time.process_time() - c0) / (time.perf_counter() - w0))
            mem_samples.append(private_mb())
        gaps = [b - a for a, b in zip(frames, frames[1:])]
        result = {
            'cpu_avg': round(statistics.mean(cpu_samples), 1), 'cpu_p95': round(pct(cpu_samples, 95), 1),
            'cpu_max': round(max(cpu_samples), 1), 'private_avg_mb': round(statistics.mean(mem_samples), 1),
            'private_max_mb': round(max(mem_samples), 1), 'threads': thread_count(), 'handles': handle_count(),
            'ui_late_avg_ms': round(statistics.mean(lateness), 1) if lateness else 0.0,
            'ui_late_max_ms': round(max(lateness), 1) if lateness else 0.0,
            'cover_fps': round(len(frames) / seconds, 1),
            'frame_gap_p95_ms': round(pct(gaps, 95), 1) if gaps else 0.0,
        }
        print(json.dumps({name: result}), flush=True)
        return result

    def set_pref(name, value):
        if hasattr(window.prefs, name):
            window.set_pref(name, value)

    if args.soak_minutes:
        pages = ['now', 'studio', 'activity', 'stats', 'settings']
        start = time.monotonic()
        series = []
        i = 0
        next_sample = start
        while time.monotonic() - start < args.soak_minutes * 60:
            i += 1
            play(album=i // 2, playing=i % 9 != 0, cover_index=i // 2)
            if i % 2 == 0:
                request_churn()
            if i % 5 == 0:
                window.show_page(pages[(i // 5) % len(pages)])
            if i % 30 == 0:
                window.open_listen()
                pump(2)
                window.listen_window.close()
            if i % 45 == 0:
                window.open_mini()
                pump(2)
                window.open_micro()
                pump(2)
                window.show_dashboard()
            pump(2.5)
            if time.monotonic() >= next_sample:
                sample = {'minute': round((time.monotonic() - start) / 60, 1), 'private_mb': round(private_mb(), 1),
                          'threads': thread_count(), 'handles': handle_count(), 'songs': i}
                series.append(sample)
                print(json.dumps(sample), flush=True)
                next_sample += 60
        os._exit(0)

    wanted = [s for s in args.scenarios.split(',') if s]
    seconds = args.seconds

    def want(name):
        return not wanted or name in wanted

    set_pref('animated_artwork', False)
    play(album=1, cover_index=1)
    window.show_page('now')
    if want('dashboard_still'):
        measure('dashboard_still', seconds)
    if want('settings_idle'):
        window.show_page('settings')
        measure('settings_idle', seconds)
        window.show_page('now')
    if want('fullscreen_still'):
        window.open_listen()
        window.listen_window.setGeometry(0, 0, 1920, 1080)
        measure('fullscreen_still', seconds)
        window.listen_window.close()
    set_pref('animated_artwork', True)
    play(album=2, cover_index=2)
    if want('dashboard_animated'):
        measure('dashboard_animated', seconds)
    if want('studio_animated'):
        window.show_page('studio')
        measure('studio_animated', seconds)
        window.show_page('now')
    if want('requests_active'):
        measure('requests_active', seconds, each=request_churn)
    if want('fullscreen_animated'):
        window.open_listen()
        window.listen_window.setGeometry(0, 0, 1920, 1080)
        measure('fullscreen_animated', seconds)
        window.listen_window.close()
    if want('mini_animated'):
        window.open_mini()
        measure('mini_animated', seconds)
        window.show_dashboard()
    if want('micro_animated'):
        window.open_micro()
        measure('micro_animated', seconds)
        window.show_dashboard()
    if want('minimized'):
        window.showMinimized()
        window.session.views_changed()
        measure('minimized', seconds)
        window.showNormal()
    if want('reduced_motion'):
        set_pref('reduce_motion', 'on')
        play(album=3, cover_index=3)
        measure('reduced_motion', seconds)
        set_pref('reduce_motion', 'off')
    os._exit(0)


if __name__ == '__main__':
    main()
