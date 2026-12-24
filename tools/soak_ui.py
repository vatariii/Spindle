"""One workload of the soak (run by tools/soak_run.py). Offscreen, isolated, offline.

    python tools/soak_ui.py --workload A|B --minutes M --warmup W --data DIR --media DIR --videos DIR
                            --out DIR --stop FILE [--trace] [--idle-every 30 --idle-minutes 3]

Workload A holds request history and the artwork set fixed, so growth after
warm-up points to a leak. Workload B lets history grow and rotates animated
covers through a small cache budget.

How it mirrors the real app (RC3):
- Qt's own event loop runs (app.exec); the harness schedules its actions on timers.
- Song changes arrive from a background thread, as Windows' media monitor
  delivers them; chat requests are handled on another background thread, as
  the Twitch connection does. The interface thread only does interface work.
- Measurements that would themselves stall the interface (thread and handle
  counts, folder sizes, database counts, heap statistics) run on a metrics
  thread. Memory tracing and Python object counts run only with --trace, a
  separate run, so they never distort the responsiveness figures.
- Thread counts are recorded raw and without the harness's own measuring
  threads (metrics, and the watchdog of --stalls). The two background feeds
  stand in for the app's media monitor and Twitch threads and count as app threads.
- --stalls and --dispatch are diagnostics for short runs only, never for
  acceptance runs: they sample the interface thread or time each of its events.

Safety: LOCALAPPDATA points at --data (the real data folder is never opened);
Apple Music is replaced by a fake delivery bridge and a scripted song feed;
Twitch is never started; catalog and artwork lookups are offline fakes;
outbound connections are refused inside this process; rendering is offscreen.
The process exits early when --stop exists.
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import gc
import heapq
import json
import os
import queue
import random
import shutil
import socket
import sys
import threading
import time
import tracemalloc
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get('SOAK_SITE'):              # the segment-heap interpreter copy (tools/segment_heap_python.py)
    import site
    site.addsitedir(os.environ['SOAK_SITE'])
# Messages the offscreen test platform prints that a real window never does.
OFFSCREEN_NOISE = ('This plugin does not support', 'No RHI backend. Using CPU conversion')
# Qt logs this when a newer cover replaces one whose file was still opening. The player raises
# no error for it (player errors are counted separately, from the session's own handler).
SUPERSEDED_OPEN = 'FFmpeg error description: Immediate exit requested'


# ------------------------------------------------------------------ process metrics (Windows)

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


class _HS(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD), ('cbAllocated', ctypes.c_size_t), ('cbCommitted', ctypes.c_size_t),
                ('cbReserved', ctypes.c_size_t), ('cbMaxReserve', ctypes.c_size_t)]


_k32 = ctypes.windll.kernel32
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_k32.GetProcessHeap.restype = ctypes.c_void_p
_k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
_k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
_k32.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
_k32.HeapSummary.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_HS)]
_ntdll = ctypes.windll.ntdll
_psapi = ctypes.windll.psapi
_psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), wintypes.DWORD]


def memory_mb():
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    if not _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise OSError('Windows gave no memory figures.')            # 0 MB would meet every limit
    return c.PrivateUsage / 1048576, c.WorkingSetSize / 1048576


def heap_mb():
    """(allocated, committed) MB over every process heap: allocated flat with committed rising is retention."""
    handles = (ctypes.c_void_p * 256)()
    n = _k32.GetProcessHeaps(256, handles)
    allocated = committed = 0
    for i in range(min(n, 256)):
        s = _HS()
        s.cb = ctypes.sizeof(s)
        if _k32.HeapSummary(handles[i], 0, ctypes.byref(s)):
            allocated += s.cbAllocated
            committed += s.cbCommitted
    return allocated / 1048576, committed / 1048576


def heap_kind():
    signature = ctypes.c_uint32.from_address(_k32.GetProcessHeap() + 0x10).value
    return {0xDDEEDDEE: 'segment heap', 0xFFEEFFEE: 'NT heap'}.get(signature, hex(signature))


def timer_resolution_ms():
    """The step of the Windows timer now, in ms: 15.625 unless something asked for a finer one. For
    information only, so None when Windows does not say."""
    coarsest, finest, now = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
    if _ntdll.NtQueryTimerResolution(ctypes.byref(coarsest), ctypes.byref(finest), ctypes.byref(now)):
        return None
    return now.value / 10_000           # it counts in units of 100 ns


class _PE32(ctypes.Structure):
    _fields_ = [('dwSize', ctypes.c_uint32), ('cntUsage', ctypes.c_uint32), ('th32ProcessID', ctypes.c_uint32),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', ctypes.c_uint32),
                ('cntThreads', ctypes.c_uint32), ('th32ParentProcessID', ctypes.c_uint32),
                ('pcPriClassBase', ctypes.c_long), ('dwFlags', ctypes.c_uint32), ('szExeFile', ctypes.c_wchar * 260)]


def thread_count():
    """This process's threads, as Windows counts them. Read from the list of processes: walking every thread
    on the PC took about 50 ms of Python each time, and that showed up as a late tick of the app."""
    snap = ctypes.c_void_p(_k32.CreateToolhelp32Snapshot(0x2, 0))
    entry = _PE32()
    entry.dwSize = ctypes.sizeof(entry)
    pid, n = os.getpid(), 0
    ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        if entry.th32ProcessID == pid:
            n = entry.cntThreads
            break
        ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    _k32.CloseHandle(snap)
    return n


def thread_names():
    """What the threads are, for the composition of the thread count: Python's names, Qt's thread
    descriptions, otherwise the module each thread started in (FFmpeg's decoder threads, Windows')."""
    import collections
    ids = []
    snap = ctypes.c_void_p(_k32.CreateToolhelp32Snapshot(0x4, 0))
    entry = _TE32()
    entry.dwSize = ctypes.sizeof(entry)
    pid = os.getpid()
    ok = _k32.Thread32First(snap, ctypes.byref(entry))
    while ok:
        if entry.th32OwnerProcessID == pid:
            ids.append(entry.th32ThreadID)
        ok = _k32.Thread32Next(snap, ctypes.byref(entry))
    _k32.CloseHandle(snap)
    python = {t.native_id: t.name for t in threading.enumerate()}
    k32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
    k32.OpenThread.restype = ctypes.c_void_p
    names = collections.Counter()
    for tid in ids:
        name = python.get(tid)
        if name is None:
            handle = k32.OpenThread(0x0800 | 0x0040, False, tid)
            if handle:
                desc = ctypes.c_wchar_p()
                if k32.GetThreadDescription(ctypes.c_void_p(handle), ctypes.byref(desc)) >= 0 and desc.value:
                    name = desc.value
                if desc:
                    k32.LocalFree(desc)
                if not name:
                    start = ctypes.c_void_p()
                    ntdll.NtQueryInformationThread(ctypes.c_void_p(handle), 9, ctypes.byref(start),
                                                   ctypes.sizeof(start), None)
                    module = ctypes.c_void_p()
                    buffer = ctypes.create_unicode_buffer(260)
                    if start.value and k32.GetModuleHandleExW(0x4 | 0x2, ctypes.c_void_p(start.value),
                                                              ctypes.byref(module)):
                        k32.GetModuleFileNameW(module, buffer, 260)
                    name = '[' + (os.path.basename(buffer.value) or 'unknown') + ']'
                k32.CloseHandle(ctypes.c_void_p(handle))
        names[name or '[unknown]'] += 1
    return dict(names.most_common())


def handle_count():
    n = ctypes.c_ulong()
    if not _k32.GetProcessHandleCount(ctypes.c_void_p(_k32.GetCurrentProcess()), ctypes.byref(n)):
        raise OSError('Windows gave no handle count.')
    return n.value


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def folder_size(path: Path):
    total, entries = 0, 0
    if not path.exists():
        return 0, 0
    for child in path.iterdir():
        if child.is_dir():
            entries += 1
            total += sum(f.stat().st_size for f in child.rglob('*') if f.is_file())
        elif child.is_file():
            total += child.stat().st_size
    return total, entries


# ------------------------------------------------------------------ guards

class Counters:
    def __init__(self):
        self.lock = threading.Lock()
        self.network_blocked = 0
        self.network_stacks = []
        self.exceptions = []
        self.qt = {'warning': 0, 'critical': 0, 'fatal': 0, 'offscreen_known': 0, 'superseded_open': 0}
        self.player_errors = 0
        self.qt_first = []
        self.status_error = 0
        self.status_could_not = 0
        self.status_first_errors = []

    def exception(self, text):
        with self.lock:
            self.exceptions.append(text[-2000:])


def guard_network(counters):
    """Refuse every outbound connection except loopback; count attempts and keep their stacks."""
    import traceback
    original, original_ex = socket.socket.connect, socket.socket.connect_ex
    local = ('127.0.0.1', '::1', 'localhost')

    def allowed(address):
        return isinstance(address, tuple) and address and address[0] in local

    def note(address):
        with counters.lock:
            counters.network_blocked += 1
            if len(counters.network_stacks) < 5:
                counters.network_stacks.append(repr(address) + ' ' + ''.join(traceback.format_stack(limit=30)))

    def connect(self, address):
        if allowed(address):
            return original(self, address)
        note(address)
        raise OSError('Outbound network is blocked in the soak test.')

    def connect_ex(self, address):
        if allowed(address):
            return original_ex(self, address)
        note(address)
        return 10013

    def create_connection(address, *a, **k):
        note(address)
        raise OSError('Outbound network is blocked in the soak test.')

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.create_connection = create_connection


def guard_exceptions(counters):
    """Count every unhandled exception, and every error Spindle caught and only logged."""
    import logging
    import traceback

    class Logged(logging.Handler):
        def emit(self, record):
            try:
                text = self.format(record)
            except Exception:                   # Python only complains about one; so must this
                text = f'{record.msg!r} could not be formatted'
            print(text, file=sys.stderr, flush=True)
            if record.levelno >= logging.ERROR:
                counters.exception(f'logged by {record.name}: {text}')
    logging.getLogger().addHandler(Logged(logging.WARNING))

    def hook(kind, value, tb):
        counters.exception(''.join(traceback.format_exception(kind, value, tb)))

    def thread_hook(args):
        counters.exception(f'thread {args.thread.name if args.thread else "?"}: ' + ''.join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

    sys.excepthook = hook
    threading.excepthook = thread_hook


# ------------------------------------------------------------------ main

def late_context(late_ticks, timeline, slow_calls, start_perf):
    """For each tick more than 55 ms late: the harness actions, feed events, full collections and slow
    interface calls in the 400 ms before it (times in ms before the tick)."""
    out = []
    events = list(timeline)
    for t, late in late_ticks:
        if late <= 55:
            continue
        lo = t - 0.4
        seen = [(round((t - et) * 1000), what) for et, what in events if lo <= et <= t]
        calls = [(round((t - ct) * 1000), name, ms) for ct, name, ms in slow_calls if lo <= ct <= t]
        out.append({'minute': round((t - start_perf) / 60, 2), 'late_ms': late, 'events': seen[-12:], 'slow_calls': calls})
    return out[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workload', choices=('A', 'B'), required=True)
    ap.add_argument('--minutes', type=float, required=True)
    ap.add_argument('--warmup', type=float, required=True)
    ap.add_argument('--data', required=True)
    ap.add_argument('--media', required=True)
    ap.add_argument('--videos', default='')
    ap.add_argument('--out', required=True)
    ap.add_argument('--stop', required=True)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--trace', action='store_true', help='memory tracing and object counts (a separate run)')
    ap.add_argument('--stalls', action='store_true', help='diagnostics only: sample the interface thread when late')
    ap.add_argument('--stalls-ms', type=float, default=50, help='--stalls: how late counts as a stall')
    ap.add_argument('--dispatch', action='store_true', help='diagnostics only: time every Qt event dispatch')
    ap.add_argument('--timing', action='store_true', help='diagnostics only: time the main interface methods')
    ap.add_argument('--idle-every', type=float, default=30.0)
    ap.add_argument('--idle-minutes', type=float, default=3.0)
    ap.add_argument('--compress', type=float, default=1.0,
                    help='smoke tests only: divide the 7/10/15/20/30-minute cycles by this factor')
    args = ap.parse_args()
    workload = args.workload
    if args.trace:
        tracemalloc.start(1)
    _k32.SetProcessAffinityMask(_k32.GetCurrentProcess(), 0xFFFF)   # performance cores 0-15
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['LOCALAPPDATA'] = str(data)
    sys.path.insert(0, str(ROOT))
    counters = Counters()
    guard_network(counters)
    guard_exceptions(counters)
    rng = random.Random(args.seed)
    stop_file = Path(args.stop)
    cycle = lambda minutes: minutes * 60 / args.compress     # noqa: E731

    media = Path(args.media)
    covers = sorted(p for p in (media / 'covers').iterdir() if p.suffix in ('.jpg', '.png'))
    real_videos = sorted((media / 'motioncache' / 'videos').glob('*/artwork.mp4'))
    generated = sorted(Path(args.videos).glob('*.mp4')) if args.videos else []

    from spindle.models import Track
    if workload == 'A':
        n_songs, n_animated, budget_mb = 12, 5, 1024
        videos = real_videos[:n_animated]
    else:
        n_songs, n_animated, budget_mb = 40, 20, 128
        videos = (real_videos + generated)[:n_animated]
    n_albums = max(n_animated, min(n_songs, 20 if workload == 'B' else 8))
    albums = [f'Soak Album {i + 1}' for i in range(n_albums)]
    songs = [Track(f'Soak Song {i + 1}', f'Soak Artist {(i % 6) + 1}', albums[i % n_albums], 200000,
                   str(910000 + i), f'https://music.apple.com/us/song/soak/{910000 + i}') for i in range(n_songs)]
    album_cover = {album: covers[i % len(covers)] for i, album in enumerate(albums)}
    album_video = {album: videos[i] for i, album in enumerate(albums) if i < len(videos)}

    # ---- isolated data: seeded history and request thumbnails, before the window opens
    from spindle.queue_store import QueueStore
    spindle_dir = data / 'Spindle'
    spindle_dir.mkdir(parents=True, exist_ok=True)
    seed = QueueStore(spindle_dir / 'requests.db')
    seeded = []
    for n in range(300):
        song = songs[n % n_songs]
        rid = seed.add(Track(song.title, song.artist, song.album, song.duration_ms, str(800000 + n), song.url),
                       f'seed{n}', f'seed{n}', cooldown_seconds=0)[0]
        seed.change(rid, 'played' if n % 5 else 'removed')
        seeded.append((str(800000 + n), song.album))
    seed_max = rid
    seed.close()
    stills = spindle_dir / 'MotionCache' / 'stills'
    stills.mkdir(parents=True, exist_ok=True)
    for song in songs:
        shutil.copyfile(album_cover[song.album], stills / f'{song.track_id}.img')
    for track_id, album in seeded:
        shutil.copyfile(album_cover[album], stills / f'{track_id}.img')

    from PySide6.QtCore import QTimer, QElapsedTimer, QtMsgType, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication

    def qt_messages(kind, context, message):
        name = {QtMsgType.QtWarningMsg: 'warning', QtMsgType.QtCriticalMsg: 'critical',
                QtMsgType.QtFatalMsg: 'fatal'}.get(kind)
        if name:
            known = any(k in message for k in OFFSCREEN_NOISE)
            superseded = name == 'warning' and SUPERSEDED_OPEN in message
            with counters.lock:
                counters.qt[name] += 1
                if known:
                    counters.qt['offscreen_known'] += 1
                elif superseded:
                    counters.qt['superseded_open'] += 1
                elif len(counters.qt_first) < 20:
                    counters.qt_first.append(f'{name}: {message[:300]}')
    qInstallMessageHandler(qt_messages)
    slow_dispatches = []
    dispatch_context = {'events': None, 'start': time.monotonic()}
    app = QApplication([])
    from spindle import ui
    from spindle.catalog import CatalogError
    from spindle.gui import fonts
    from spindle.gui.covers import CoverView
    from spindle.gui.prefs import UiPrefs
    from spindle.motion.hls import MotionCache, USED
    from spindle.motion.remote import Outcome
    from spindle.native_queue import Delivery
    prefs = UiPrefs(artwork_notice_seen=True, reduce_motion='off')
    prefs.motion_cache_mb = budget_mb
    prefs.save()
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    slow_calls = []
    light_targets = [('SpindleWindow', n) for n in ('update_track', 'update_details', 'refresh_queue', '_restyle',
                                                     '_palette_changed', '_refresh_compact_now', 'show_dashboard',
                                                     'open_listen', '_page_selected', 'thumb_pixmap', 'log', 'on_status')]
    if not args.timing:
        # Light attribution, on in acceptance runs: a few interface methods, only calls over 12 ms
        # are kept (a list append), so a failing minute can explain itself without a sampler.
        import functools
        from spindle.gui import atmosphere as _atmosphere, modes as _modes, now as _now

        def light(cls, name, fn):
            @functools.wraps(fn)
            def wrapper(*a, **k):
                began = time.perf_counter()
                try:
                    return fn(*a, **k)
                finally:
                    ms = (time.perf_counter() - began) * 1000
                    if ms > 12 and len(slow_calls) < 20000:
                        slow_calls.append((round(began, 4), f'{cls.__name__}.{name}', round(ms, 1)))
            return wrapper
        for cls, name in ([(ui.SpindleWindow, n) for _, n in light_targets]
                          + [(_atmosphere.Field, '_rebuild'), (_modes.ListenWindow, 'refresh'),
                             (_now.NowPage, 'set_requests')]):
            fn = cls.__dict__.get(name)
            if fn is not None:
                setattr(cls, name, light(cls, name, fn))
    if args.timing:
        # Diagnostics only: wrap interface methods at class level (before the window is built,
        # so signal connections use the wrappers) and keep calls slower than 8 ms.
        import functools
        from spindle.gui import artwork as _artwork, atmosphere as _atmosphere, modes as _modes
        from spindle.gui import now as _now, settings_page as _settings_page, covers as _covers
        targets = [(ui.SpindleWindow, n) for n in ('update_track', 'update_details', 'refresh_queue', '_restyle',
                                                    '_style_container', '_palette_changed', '_update_occlusion',
                                                    'open_listen', 'show_dashboard', 'motion_cache_usage',
                                                    '_update_numbers', 'log', 'on_status', '_page_selected')]
        targets += [(_settings_page.SettingsPage, n) for n in ('refresh', '_update_cache_label')]
        targets += [(_artwork.ArtworkSession, n) for n in ('_on_extracted', '_on_frame', '_load', 'views_changed',
                                                           '_set_still', '_on_resolved', 'set_details')]
        targets += [(_atmosphere.Field, n) for n in ('_rebuild', '_album_changed', 'paintEvent', 'showEvent')]
        targets += [(_modes.ListenWindow, n) for n in ('refresh', 'relayout', 'showEvent')]
        targets += [(_covers.CoverView, n) for n in ('paintEvent',)]
        targets += [(_now.NowPage, n) for n in ('set_requests', 'set_track')]

        def timed(cls, name, fn):
            @functools.wraps(fn)
            def wrapper(*a, **k):
                began = time.perf_counter()
                try:
                    return fn(*a, **k)
                finally:
                    ms = (time.perf_counter() - began) * 1000
                    if ms > 8 and len(slow_calls) < 5000:
                        slow_calls.append((round((time.monotonic() - dispatch_context['start']) / 60, 3),
                                           f'{cls.__name__}.{name}', round(ms, 1)))
            return wrapper
        for cls, name in targets:
            fn = cls.__dict__.get(name)
            if fn is not None:
                setattr(cls, name, timed(cls, name, fn))
    window = ui.SpindleWindow(start_services=False)
    window.thumbs.enabled = False

    # ---- fake Apple Music bridge (game-safe path; nothing touches the real app)
    class FakeBridge:
        background_alpha = False
        allow_focus_handoff = False
        protect_foreground = True

        def __init__(self):
            self.failing = set()          # track ids that fail as "no exact match" until retried
            self.lock = threading.Lock()
            self.calls = 0
            self.permanent_failures = 0

        def enqueue(self, track, first_request=False):
            with self.lock:
                self.calls += 1
                failing = track.track_id in self.failing
                if failing:
                    self.permanent_failures += 1
            if failing:
                return Delivery(False, 'Apple Music search did not show an exact match for this song, so nothing '
                                'was added (soak test).', permanent=True)
            return Delivery(True, 'Verified title and artist in Apple Music Playing Next (soak test).')

        def check_present(self, track):
            return Delivery(False, 'Track not yet visible in Apple Music Playing Next (soak test).')

        def shutdown(self):
            pass

    bridge = FakeBridge()
    window.native_queue = window.engine.native_queue = window.auto_queue.native_queue = bridge

    by_title = sorted(songs, key=lambda song: -len(song.title))     # "Soak Song 12" before "Soak Song 1"

    class FakeCatalog:
        def best(self, query, prefer_clean=False):
            q = query.casefold() + ' '
            for song in by_title:
                if q.startswith(song.title.casefold() + ' '):
                    return song
            raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
    window.engine.catalog = FakeCatalog()

    # ---- local artwork resolver: copies test videos into Spindle's real motion cache
    cache = MotionCache(spindle_dir / 'MotionCache', budget_mb * 1024 * 1024)
    session = window.session
    original_player_error = session._on_player_error

    def counted_player_error(*a):
        with counters.lock:
            counters.player_errors += 1
        return original_player_error(*a)
    session._on_player_error = counted_player_error     # connected when the player is first made

    class LocalResolver:
        def __init__(self):
            self.tasks = queue.Queue()
            self.copies = 0
            threading.Thread(target=self._run, name='soak-resolver', daemon=True).start()

        def request(self, serial, query):
            self.tasks.put((serial, query))

        def forget(self):
            pass

        def forget_release(self, release):
            pass

        def stop(self, timeout=0):
            self.tasks.put(None)

        def _run(self):
            while True:
                item = self.tasks.get()
                if item is None:
                    return
                while not self.tasks.empty():
                    newer = self.tasks.get()
                    if newer is None:
                        return
                    item = newer
                serial, query = item
                video = album_video.get(query.album)
                if video is None:
                    session._resolved.emit(serial, query, Outcome(None, 'none'))
                    continue
                key = f'soak://{query.album}' + (f'|{query.quality}' if workload == 'B' else '')
                entry = cache.entry_for(key)
                ready = cache.video_in(entry)
                if ready:
                    cache.touch(ready)
                    session._resolved.emit(serial, query, Outcome(ready, 'index'))
                    continue
                building = entry.with_name(entry.name + '-building')
                shutil.rmtree(building, ignore_errors=True)
                building.mkdir(parents=True)
                (building / USED).write_text(str(time.time()), encoding='ascii')
                shutil.copyfile(video, building / 'artwork.mp4')
                path = cache._commit(entry, building, 'artwork.mp4')
                shutil.rmtree(building, ignore_errors=True)
                if path:
                    self.copies += 1
                    cache.prune(protect={entry})
                session._resolved.emit(serial, query, Outcome(path, 'service' if path else 'failed'))

    resolver = LocalResolver()
    session._cache = cache
    session._ensure_resolver = lambda: resolver

    original_log = window.log

    def counted_log(message):
        lower = str(message).lower()
        with counters.lock:
            if 'error' in lower:
                counters.status_error += 1
                if len(counters.status_first_errors) < 30:
                    counters.status_first_errors.append(str(message)[:300])
            if 'could not' in lower:
                counters.status_could_not += 1
        return original_log(message)
    window.log = counted_log

    # ---- background feeds, like the real media monitor and Twitch connection
    def worker(name, handler):
        tasks = queue.Queue()

        def run():
            while True:
                item = tasks.get()
                if item is None:
                    return
                try:
                    handler(item)
                except Exception:
                    import traceback
                    counters.exception(f'{name}: ' + traceback.format_exc())
        threading.Thread(target=run, name=name, daemon=True).start()
        return tasks

    def media_event(item):
        track, details = item
        timeline.append((round(time.perf_counter(), 4), 'media: ' + ('no song' if track is None else
                                                                     ('playing' if track.playing else 'paused'))))
        window.on_media(track)
        window.on_media_details(details)

    replies = queue.Queue()
    designate = {'next': False}

    def chat_event(item):
        kind = item[0]
        if kind == 'request':
            _, n, viewer, query, song = item
            marked = False
            if song is not None:
                with bridge.lock:
                    if designate['next'] and song.track_id not in bridge.failing:
                        bridge.failing.add(song.track_id)       # this request will fail as "no exact match"
                        marked = True
                        designate['next'] = False
            reply = window.engine.handle(viewer, viewer, f'!sr {query}') or ''
            if marked and 'accepted' not in reply:
                with bridge.lock:
                    bridge.failing.discard(song.track_id)
                designate['next'] = True                         # try again with the next request
                marked = False
            replies.put((n, reply, song.track_id if marked else None))
        elif kind == 'hold_history':
            with window.store.lock:
                cur = window.store.conn.execute(
                    "DELETE FROM song_requests WHERE id>? AND status IN ('played','removed')", (seed_max,))
                window.store.conn.commit()
            stats['deleted_history_rows'] += cur.rowcount

    media_feed = worker('soak-media-monitor', media_event)
    chat_feed = worker('soak-chat', chat_event)

    window.resize(1440, 900)
    window.show()
    window.auto_queue.start()

    # ---- responsiveness probe (interface thread)
    lateness_lock = threading.Lock()
    lateness = []
    clock = QElapsedTimer()
    clock.start()
    last_tick = {'t': None}

    late_ticks = []      # when each tick more than 50 ms late arrived, to line up with what happened

    def on_tick():
        now = clock.elapsed()
        if last_tick['t'] is not None:
            late = max(0, now - last_tick['t'] - 50)
            with lateness_lock:
                lateness.append(late)
            if late > 50 and len(late_ticks) < 5000:
                late_ticks.append((round(time.perf_counter(), 4), late))
        last_tick['t'] = now
    probe = QTimer()
    probe.setInterval(50)
    probe.timeout.connect(on_tick)
    probe.start()

    # ---- scheduler (interface thread only)
    start = time.monotonic()
    start_perf = time.perf_counter()
    end = start + args.minutes * 60
    events = []
    counter = {'seq': 0}

    def at(delay, fn):
        counter['seq'] += 1
        heapq.heappush(events, (time.monotonic() + delay, counter['seq'], fn))

    stats = {'requests': 0, 'accepted': 0, 'refused': 0, 'not_found': 0, 'removed': 0, 'streamer_played': 0,
             'song_changes': 0, 'set_aside': 0, 'retried': 0, 'retry_delivered': 0, 'designated': 0,
             'designated_lost': 0, 'listen': 0, 'compact': 0, 'minimize': 0, 'idle_periods': 0,
             'deleted_history_rows': 0}
    state = {'idle': False, 'idle_since': None, 'current': None, 'filler': 0}
    designated = {}        # request id -> track id that fails until retried
    retry_due = set()
    timeline = collections.deque(maxlen=200000)     # (perf_counter, what): harness actions and feed events

    class Happened(list):
        def append(self, item):
            timeline.append((round(time.perf_counter(), 4), item))
            super().append(item)
    happened = Happened()
    gc_state = {'t': None}

    def gc_watch(phase, info):
        if phase == 'start':
            gc_state['t'] = time.perf_counter()
        elif gc_state['t'] is not None and info.get('generation') == 2:
            timeline.append((round(gc_state['t'], 4), f"full gc {round((time.perf_counter() - gc_state['t']) * 1000, 1)} ms"))
    gc.callbacks.append(gc_watch)

    def details_for(track, playing):
        return {'key': (track.title, track.artist, track.album), 'thumbnail': album_cover[track.album].read_bytes(),
                'album_artist': '', 'position_ms': 15000, 'duration_ms': track.duration_ms, 'updated': time.time(),
                'playing': playing}

    def play(track, playing=True):
        if track is None:
            media_feed.put((None, None))
            return
        current = Track(track.title, track.artist, track.album, track.duration_ms, playing=playing)
        media_feed.put((current, details_for(track, playing)))

    # The harness's own polling on the interface thread reads through its own read-only connection,
    # so it never waits for the store's lock (the app's writers hold it during each disk flush) and
    # adds no waits the real app does not have.
    import sqlite3 as _sqlite3
    peek = _sqlite3.connect((spindle_dir / 'requests.db').as_uri() + '?mode=ro', uri=True, timeout=2)
    peek.row_factory = _sqlite3.Row

    def peek_queued():
        rows = peek.execute("SELECT * FROM song_requests WHERE status='queued' ORDER BY id ASC").fetchall()
        return [QueueStore._request(row) for row in rows]

    def peek_state(rid):
        row = peek.execute('SELECT status, delivery_phase FROM song_requests WHERE id=?', (rid,)).fetchone()
        return dict(row) if row is not None else None

    def next_song():
        queued = peek_queued()
        if queued and stats['song_changes'] % 2 == 0:
            r = queued[0]
            return next((s for s in songs if s.track_id == r.track_id), songs[0])
        state['filler'] += 1
        return songs[state['filler'] % n_songs]

    def song_change():
        at(20, song_change)
        if state['idle']:
            return
        stats['song_changes'] += 1
        n = stats['song_changes']
        if n % 11 == 0:
            play(None)
            at(3, lambda: None if state['idle'] else play(next_song()))
            return
        song = next_song()
        state['current'] = song
        play(song)
        if n % 7 == 0:
            at(5, lambda: None if state['idle'] else play(song, playing=False))
            at(10, lambda: None if state['idle'] else play(song, playing=True))
        if n % 5 == 0:
            pages = ['now', 'studio', 'activity', 'stats', 'settings']
            window.show_page(pages[(n // 5) % len(pages)])

    def new_request():
        at(4, new_request)
        if state['idle']:
            return
        stats['requests'] += 1
        n = stats['requests']
        song = None if n % 13 == 0 else songs[rng.randrange(n_songs)]
        query = f'nothing like this exists {n}' if song is None else f'{song.title} {song.artist}'
        chat_feed.put(('request', n, f'soakviewer{n}', query, song))

    def handle_replies():
        while True:
            try:
                n, reply, marked = replies.get_nowait()
            except queue.Empty:
                return
            if 'accepted' in reply:
                stats['accepted'] += 1
                rid = int(reply.split('#', 1)[1].split()[0])
                if marked:
                    designated[rid] = marked
                    stats['designated'] += 1
                elif stats['accepted'] % 5 == 0:
                    def remove(rid=rid):
                        if peek_state(rid) and rid not in designated:
                            window._request_action(rid, 'remove')
                            stats['removed'] += 1
                    at(10, remove)
            elif 'could not find' in reply:
                stats['not_found'] += 1
            else:
                stats['refused'] += 1

    def streamer_marks():
        at(4, streamer_marks)
        if state['idle']:
            return
        queued = [r for r in peek_queued() if r.id not in designated]
        while len(queued) > 3:
            r = queued.pop(0)
            window._request_action(r.id, 'played')
            stats['streamer_played'] += 1

    def designate_set_aside():
        at(cycle(15), designate_set_aside)
        designate['next'] = True

    def watch_set_aside():
        """Follow each designated request: set aside after three tries, then retried and delivered."""
        at(5, watch_set_aside)
        for rid, track_id in list(designated.items()):
            st = peek_state(rid) or {}
            status, phase = st.get('status'), st.get('delivery_phase')
            if status == 'pending' and phase == 'set_aside':
                if rid not in retry_due:
                    stats['set_aside'] += 1
                    retry_due.add(rid)

                    def retry(rid=rid, track_id=track_id):
                        with bridge.lock:
                            bridge.failing.discard(track_id)
                        window.send_to_apple_music(rid)          # the Retry control
                        stats['retried'] += 1
                    at(60, retry)
            elif status in ('queued', 'played', 'removed'):
                designated.pop(rid, None)
                with bridge.lock:
                    bridge.failing.discard(track_id)
                if rid in retry_due:
                    stats['retry_delivered'] += 1                # set aside, retried, then delivered
                    retry_due.discard(rid)
                else:
                    stats['designated_lost'] += 1                # resolved without being set aside
            # 'pending' (in line or between tries) and 'verifying' (mid-attempt) are in progress

    def hold_history():
        at(4, hold_history)
        if workload == 'A':
            chat_feed.put(('hold_history',))

    def listen_cycle():
        at(cycle(15), listen_cycle)
        if state['idle']:
            return
        happened.append('listen open')
        stats['listen'] += 1
        window.open_listen()
        if window.listen_window is not None:
            window.listen_window.setGeometry(0, 0, 1920, 1080)

        def close():
            happened.append('listen close')
            if window.listen_window is not None:
                window.listen_window.close()
        at(120, close)

    def compact_cycle():
        at(cycle(20), compact_cycle)
        if state['idle']:
            return
        happened.append('mini open')
        stats['compact'] += 1
        window.open_mini()
        at(60, lambda: (happened.append('micro open'), window.open_micro()))
        at(120, lambda: (happened.append('dashboard back'), window.show_dashboard()))

    def minimize_cycle():
        at(cycle(10), minimize_cycle)
        if state['idle']:
            return
        happened.append('minimize')
        stats['minimize'] += 1
        window.showMinimized()
        at(60, lambda: (happened.append('restore'), window.showNormal()))

    def idle_period():
        """Nothing happens: the song is paused (animated covers freeze), no requests, no window events."""
        at(cycle(args.idle_every), idle_period)
        if window.listen_window is not None and window.listen_window.isVisible():
            window.listen_window.close()
        window.show_dashboard()
        if state['current'] is not None:
            play(state['current'], playing=False)
        state['idle'], state['idle_since'] = True, time.monotonic()
        stats['idle_periods'] += 1
        happened.append('idle start')

        def resume():
            state['idle'], state['idle_since'] = False, None
            happened.append('idle end')
            if state['current'] is not None:
                play(state['current'], playing=True)
        at(args.idle_minutes * 60 / max(1.0, args.compress / 3), resume)

    at(0, song_change)
    at(2, new_request)
    at(4, streamer_marks)
    at(cycle(7), designate_set_aside)
    at(5, watch_set_aside)
    at(4, hold_history)
    at(cycle(5), listen_cycle)
    at(cycle(8), compact_cycle)
    at(cycle(10), minimize_cycle)
    at(max(cycle(20), args.warmup * 60 + 60), idle_period)

    # ---- metrics thread: one JSON line a minute
    samples = (out / 'samples.jsonl').open('w', encoding='utf-8')
    ui_view = {'covers': 0, 'thumbs': 0, 'events': [], 'phase': 'active'}
    dispatch_context['events'] = happened
    db = spindle_dir / 'requests.db'
    trace_state = {'warm': None, 'snaps': [], 'objects': None}
    metrics_stop = threading.Event()

    def ui_snapshot():
        """Interface-only figures, gathered on the interface thread once a minute (well under 1 ms)."""
        live = list(window.findChildren(CoverView))
        for extra in (window.listen_window, window.mini_window, window.micro_window):
            if extra is not None:
                live += [cv for cv in extra.findChildren(CoverView) if cv not in live]
        ui_view['covers'] = sum(len(getattr(cv, '_cache', {})) for cv in live)
        ui_view['thumbs'] = len(window.thumbs._memory)
        ui_view['events'] = list(happened)
        happened.clear()
        idle_full = state['idle'] and state['idle_since'] is not None and time.monotonic() - state['idle_since'] >= 60
        ui_view['phase'] = 'idle' if idle_full else 'active'

    instrumentation_threads = set()      # the harness's own measuring threads, not the app's
    seen_ticks = {'n': 0}

    def metrics():
        instrumentation_threads.add(threading.get_native_id())
        import sqlite3 as _sqlite3
        metrics_db = _sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=2)   # never the store's lock
        cpu_mark = (time.process_time(), time.perf_counter())
        next_sample = start + 60
        next_memory = start + 5
        memory_minute = []      # private MB every 5 s: a point sample per minute is mostly noise
        while not metrics_stop.wait(0.5):
            if time.monotonic() >= next_memory:
                next_memory += 5
                memory_minute.append(memory_mb()[0])
            if time.monotonic() < next_sample:
                continue
            next_sample += 60
            c, w = time.process_time(), time.perf_counter()
            cpu = 100 * (c - cpu_mark[0]) / max(1e-6, w - cpu_mark[1])
            cpu_mark = (c, w)
            private, working = memory_mb()
            minute_memory, memory_minute = memory_minute or [private], []
            allocated, committed = heap_mb()
            threads_now = thread_count()
            instrumentation = len(instrumentation_threads)
            try:
                composition = thread_names() if threads_now >= 38 else None
            except Exception as error:
                composition = {'error': str(error)[:120]}
            with lateness_lock:
                late = list(lateness)
                lateness.clear()
            fresh = [t for t in late_ticks[seen_ticks['n']:] if t[1] > 55]
            seen_ticks['n'] = len(late_ticks)
            context = late_context(fresh, timeline, list(slow_calls), start_perf) if fresh else []
            cache_bytes, cache_entries = folder_size(spindle_dir / 'MotionCache' / 'videos')
            counts = dict(metrics_db.execute('SELECT status, COUNT(*) FROM song_requests GROUP BY status').fetchall())
            wal = db.with_name(db.name + '-wal')
            with counters.lock:
                errors = {'exceptions': len(counters.exceptions), 'qt_warning': counters.qt['warning'],
                          'qt_unexpected': (counters.qt['warning'] - counters.qt['offscreen_known']
                                            - counters.qt['superseded_open']),
                          'qt_superseded_open': counters.qt['superseded_open'],
                          'player_errors': counters.player_errors,
                          'qt_critical': counters.qt['critical'], 'status_error': counters.status_error,
                          'status_could_not': counters.status_could_not, 'network_blocked': counters.network_blocked}
            row = {
                'minute': round((time.monotonic() - start) / 60, 2), 'workload': workload, 'phase': ui_view['phase'],
                'private_mb': round(private, 1), 'working_set_mb': round(working, 1),
                'private_mean_mb': round(sum(minute_memory) / len(minute_memory), 1),
                'private_low_mb': round(min(minute_memory), 1), 'private_high_mb': round(max(minute_memory), 1),
                'private_points': len(minute_memory),
                'heap_alloc_mb': round(allocated, 1), 'heap_commit_mb': round(committed, 1),
                'cpu_one_core_pct': round(cpu, 2), 'cpu_all_cores_pct': round(cpu / 32, 3),
                'handles': handle_count(), 'threads': threads_now,
                'threads_instrumentation': instrumentation,
                'threads_app': threads_now - instrumentation,
                'late_context': context,
                'thread_names': composition,
                'late_p50_ms': pct(late, 50), 'late_p95_ms': pct(late, 95), 'late_max_ms': max(late) if late else 0,
                'late_samples': len(late),
                'motion_cache_mb': round(cache_bytes / 1048576, 1), 'motion_cache_entries': cache_entries,
                'cover_cache_entries': ui_view['covers'], 'thumb_cache_entries': ui_view['thumbs'],
                'history_rows': sum(counts.values()), 'status_counts': counts,
                'db_kb': round(db.stat().st_size / 1024, 1) if db.exists() else 0,
                'wal_kb': round(wal.stat().st_size / 1024, 1) if wal.exists() else 0,
                'python_objects': trace_state['objects'], 'errors': errors, 'stats': dict(stats),
                'resolver_copies': resolver.copies, 'bridge_calls': bridge.calls,
                'bridge_permanent_failures': bridge.permanent_failures, 'view_events': ui_view['events'],
            }
            samples.write(json.dumps(row) + '\n')
            samples.flush()

    def trace_step():
        """--trace runs only: object counts every 10 minutes, tracemalloc snapshots every 30."""
        if not args.trace:
            return
        gc.collect()
        trace_state['objects'] = len(gc.get_objects())
        minutes = (time.monotonic() - start) / 60
        if minutes >= args.warmup and int(minutes) % 30 < 10:
            snap = tracemalloc.take_snapshot().filter_traces((tracemalloc.Filter(False, tracemalloc.__file__),))
            if trace_state['warm'] is None:
                trace_state['warm'] = snap
            else:
                top = snap.compare_to(trace_state['warm'], 'lineno')[:15]
                trace_state['snaps'].append({'minute': round(minutes, 1), 'top_growth': [
                    {'where': str(s.traceback), 'size_kb': round(s.size_diff / 1024, 1), 'count': s.count_diff}
                    for s in top]})
                (out / 'tracemalloc.json').write_text(json.dumps(trace_state['snaps'], indent=1), encoding='utf-8')

    stopped = {'early': False}
    next_ui = {'t': start + 59, 'trace': start}

    def tick():
        now = time.monotonic()
        if now >= end or stop_file.exists():
            stopped['early'] = now < end
            app.quit()
            return
        while events and events[0][0] <= now:
            _, _, fn = heapq.heappop(events)
            timeline.append((round(time.perf_counter(), 4), getattr(fn, '__name__', 'event')))
            try:
                fn()
            except Exception:
                import traceback
                counters.exception('harness event: ' + traceback.format_exc())
        handle_replies()
        if now >= next_ui['t']:
            ui_snapshot()
            next_ui['t'] += 60
        if args.trace and now >= next_ui['trace']:
            trace_step()
            next_ui['trace'] += 600
            last_tick['t'] = None

    stall_stacks = {}
    stall_moments = []
    if args.stalls:
        import traceback
        beat = {'t': time.monotonic()}
        heartbeat = QTimer()
        heartbeat.setInterval(10)
        heartbeat.timeout.connect(lambda: beat.__setitem__('t', time.monotonic()))
        heartbeat.start()
        main_id = threading.main_thread().ident
        stall_stacks = collections.Counter()

        def watchdog():
            instrumentation_threads.add(threading.get_native_id())
            while True:
                time.sleep(0.004)
                if time.monotonic() - beat['t'] > args.stalls_ms / 1000:
                    frames = sys._current_frames()
                    frame = frames.get(main_id)
                    if frame is not None:
                        stack = traceback.extract_stack(frame)[-9:]
                        stall_stacks[' <- '.join(f'{Path(f.filename).name}:{f.lineno} {f.name}'
                                                 for f in reversed(stack))] += 1
                    if len(stall_moments) < 600:
                        names = {t.ident: t.name for t in threading.enumerate()}
                        others = {}
                        for ident, other in frames.items():
                            if ident in (main_id, threading.get_ident()):
                                continue
                            top = traceback.extract_stack(other)[-4:]
                            others[names.get(ident, str(ident))] = ' <- '.join(
                                f'{Path(f.filename).name}:{f.lineno} {f.name}' for f in reversed(top))
                        main_stack = (' <- '.join(f'{Path(f.filename).name}:{f.lineno} {f.name}'
                                                  for f in reversed(traceback.extract_stack(frame)[-7:]))
                                      if frame is not None else '')
                        stall_moments.append((round((time.monotonic() - start) / 60, 3),
                                              round((time.monotonic() - beat['t']) * 1000), others, main_stack))
        threading.Thread(target=watchdog, daemon=True).start()

    if args.dispatch:
        # Diagnostics only. An application event filter sees every event for objects on the
        # interface thread (never other threads, so it cannot deadlock with the media threads).
        # The time from one event to the next, or to the moment the loop goes idle, is the time
        # spent handling that event, including Python slots and painting it led to.
        from PySide6.QtCore import QAbstractEventDispatcher, QObject
        span = {'t': None, 'what': None}

        def close_span(now):
            if span['t'] is not None:
                ms = (now - span['t']) * 1000
                if ms > 3 and len(slow_dispatches) < 60000:
                    slow_dispatches.append((round((time.monotonic() - dispatch_context['start']) / 60, 3),
                                            round(ms, 1), *span['what'], list(dispatch_context['events'] or [])[-3:],
                                            round(span['t'], 4)))

        class Spans(QObject):
            def eventFilter(self, obj, event):
                now = time.perf_counter()
                close_span(now)
                try:
                    name = obj.objectName()
                except Exception:
                    name = ''
                span['t'], span['what'] = now, (type(obj).__name__, name, int(event.type()))
                return False
        spans = Spans()
        app.installEventFilter(spans)
        dispatcher = QAbstractEventDispatcher.instance()

        def idle():
            close_span(time.perf_counter())
            span['t'] = None

        def awake():
            span['t'], span['what'] = time.perf_counter(), ('loop', 'awake', 0)
        dispatcher.aboutToBlock.connect(idle)
        dispatcher.awake.connect(awake)

    scheduler = QTimer()
    scheduler.setInterval(50)
    scheduler.timeout.connect(tick)
    scheduler.start()
    threading.Thread(target=metrics, name='soak-metrics', daemon=True).start()
    app.exec()
    metrics_stop.set()
    time.sleep(0.6)
    samples.close()
    with counters.lock:
        summary = {'workload': workload, 'minutes_planned': args.minutes, 'warmup_minutes': args.warmup,
                   'minutes_run': round((time.monotonic() - start) / 60, 2), 'stopped_early': stopped['early'],
                   'trace_run': args.trace, 'heap': heap_kind(), 'stats': stats,
                   'designated_open': len(designated), 'exceptions': counters.exceptions[:20],
                   'exception_count': len(counters.exceptions), 'qt': counters.qt, 'qt_first': counters.qt_first,
                   'player_errors': counters.player_errors,
                   'status_error': counters.status_error, 'status_first_errors': counters.status_first_errors,
                   'status_could_not': counters.status_could_not, 'network_blocked': counters.network_blocked,
                   'network_stacks': counters.network_stacks, 'songs': n_songs, 'animated_covers': len(videos),
                   'cache_budget_mb': budget_mb, 'seed_history_rows': 300,
                   'idle_every_minutes': args.idle_every, 'idle_minutes': args.idle_minutes,
                   'stall_stacks': dict(stall_stacks.most_common(25)) if stall_stacks else {},
                   'slow_dispatches': slow_dispatches, 'stall_moments': stall_moments, 'slow_calls': slow_calls,
                   'late_ticks': late_ticks, 'late_tick_context': late_context(late_ticks, timeline, slow_calls, start_perf)}
    (out / 'summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    os._exit(0)


if __name__ == '__main__':
    main()
