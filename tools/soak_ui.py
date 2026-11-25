"""One workload of the RC2 soak (run by tools/soak_run.py). Offscreen, isolated, offline.

    python tools/soak_ui.py --workload A|B --minutes M --warmup W --data DIR --media DIR --videos DIR
                            --out DIR --stop FILE

Workload A holds request history and the artwork set fixed, so growth after
warm-up points to a leak. Workload B lets history grow and rotates animated
covers through a small cache budget, to measure legitimate growth and check
the cache stays within budget.

Safety: LOCALAPPDATA is pointed at --data (the real data folder is never
opened); Apple Music is replaced by a fake delivery bridge and a scripted song
feed; Twitch is never started; catalog and artwork lookups are offline fakes;
outbound network connections are refused inside this process; rendering is
offscreen. The process exits early when --stop exists.

Every 60 s one JSON line goes to OUT/samples.jsonl. CPU is process CPU time
over wall time, as a percentage of one logical core (also given per 32 cores).
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import heapq
import json
import os
import queue
import random
import shutil
import socket
import statistics
import sys
import threading
import time
import tracemalloc
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Messages the offscreen test platform prints that a real window never does.
OFFSCREEN_NOISE = ('This plugin does not support', 'No RHI backend. Using CPU conversion')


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


_k32 = ctypes.windll.kernel32
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
_k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
_psapi = ctypes.windll.psapi
_psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), wintypes.DWORD]


def memory_mb():
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PrivateUsage / 1048576, c.WorkingSetSize / 1048576


def thread_count():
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


def handle_count():
    n = ctypes.c_ulong()
    _k32.GetProcessHandleCount(ctypes.c_void_p(_k32.GetCurrentProcess()), ctypes.byref(n))
    return n.value


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def folder_size(path: Path, skip=()):
    total, entries = 0, 0
    if not path.exists():
        return 0, 0
    for child in path.iterdir():
        if child.name in skip:
            continue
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
        self.qt = {'warning': 0, 'critical': 0, 'fatal': 0}
        self.qt_first = []
        self.status_error = 0
        self.status_could_not = 0
        self.status_first_errors = []

    def exception(self, text):
        with self.lock:
            self.exceptions.append(text[-2000:])


def guard_network(counters):
    """Refuse every outbound connection except loopback; count attempts."""
    original = socket.socket.connect
    original_ex = socket.socket.connect_ex
    local = ('127.0.0.1', '::1', 'localhost')

    def allowed(address):
        return isinstance(address, tuple) and address and address[0] in local

    def note(address):
        import traceback
        with counters.lock:
            counters.network_blocked += 1
            if len(counters.network_stacks) < 5:
                counters.network_stacks.append(repr(address) + ' ' + ''.join(traceback.format_stack(limit=14)))

    def connect(self, address):
        if allowed(address):
            return original(self, address)
        note(address)
        raise OSError('Outbound network is blocked in the soak test.')

    def connect_ex(self, address):
        if allowed(address):
            return original_ex(self, address)
        note(address)
        return 10013     # WSAEACCES

    def create_connection(address, *a, **k):
        note(address)
        raise OSError('Outbound network is blocked in the soak test.')

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.create_connection = create_connection


def guard_exceptions(counters):
    import traceback

    def hook(kind, value, tb):
        counters.exception(''.join(traceback.format_exception(kind, value, tb)))

    def thread_hook(args):
        counters.exception(f'thread {args.thread.name if args.thread else "?"}: ' + ''.join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

    sys.excepthook = hook
    threading.excepthook = thread_hook


# ------------------------------------------------------------------ main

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
    ap.add_argument('--compress', type=float, default=1.0,
                    help='smoke tests only: divide the 7/10/15/20-minute cycles by this factor')
    args = ap.parse_args()
    workload = args.workload
    if workload == 'A':
        tracemalloc.start(1)            # A only: attribution of any growth (adds some overhead)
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

    media = Path(args.media)
    covers = sorted(p for p in (media / 'covers').iterdir() if p.suffix in ('.jpg', '.png'))
    real_videos = sorted((media / 'motioncache' / 'videos').glob('*/artwork.mp4'))
    generated = sorted(Path(args.videos).glob('*.mp4')) if args.videos else []

    from spindle.models import Track
    # ---- catalog and artwork sets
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
    seeded_ids = []
    for n in range(300):
        song = songs[n % n_songs]
        rid = seed.add(Track(song.title, song.artist, song.album, song.duration_ms, str(800000 + n), song.url),
                       f'seed{n}', f'seed{n}', cooldown_seconds=0)[0]
        seed.change(rid, 'played' if n % 5 else 'removed')
        seeded_ids.append((str(800000 + n), song.album))
    seed_max = rid
    seed.close()
    stills = spindle_dir / 'MotionCache' / 'stills'
    stills.mkdir(parents=True, exist_ok=True)
    for song in songs:
        shutil.copyfile(album_cover[song.album], stills / f'{song.track_id}.img')
    for track_id, album in seeded_ids:            # so no thumbnail lookup is ever needed
        shutil.copyfile(album_cover[album], stills / f'{track_id}.img')

    from PySide6.QtCore import QCoreApplication, QElapsedTimer, QEvent, QTimer, QtMsgType, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication

    def qt_messages(kind, context, message):
        name = {QtMsgType.QtWarningMsg: 'warning', QtMsgType.QtCriticalMsg: 'critical',
                QtMsgType.QtFatalMsg: 'fatal'}.get(kind)
        if name:
            known = any(k in message for k in OFFSCREEN_NOISE)
            with counters.lock:
                counters.qt[name] += 1
                if known:
                    counters.qt['offscreen_known'] = counters.qt.get('offscreen_known', 0) + 1
                elif len(counters.qt_first) < 20:
                    counters.qt_first.append(f'{name}: {message[:300]}')
    qInstallMessageHandler(qt_messages)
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
    window = ui.SpindleWindow(start_services=False)
    window.thumbs.enabled = False           # request thumbnails come from the stills seeded above

    # ---- fake Apple Music bridge (game-safe path; nothing touches the real app)
    class FakeBridge:
        background_alpha = False
        allow_focus_handoff = False
        protect_foreground = True

        def __init__(self):
            self.failing = set()          # track ids that fail as "no exact match" until retried
            self.lock = threading.Lock()
            self.calls = 0

        def enqueue(self, track, first_request=False):
            with self.lock:
                self.calls += 1
                failing = track.track_id in self.failing
            if failing:
                return Delivery(False, 'Apple Music search did not show an exact match for this song, so nothing '
                                'was added (soak test).', permanent=True)
            return Delivery(True, 'Verified title and artist in Apple Music Playing Next (soak test).')

        def check_present(self, track):
            return Delivery(False, 'Track not yet visible in Apple Music Playing Next (soak test).')

        def shutdown(self):
            pass

    bridge = FakeBridge()
    window.native_queue = bridge
    window.engine.native_queue = bridge
    window.auto_queue.native_queue = bridge

    # ---- offline catalog
    class FakeCatalog:
        def best(self, query, prefer_clean=False):
            q = query.casefold()
            for song in songs:
                if song.title.casefold() in q:
                    return song
            raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
    window.engine.catalog = FakeCatalog()

    # ---- local artwork resolver: copies test videos into Spindle's real motion cache
    cache = MotionCache(spindle_dir / 'MotionCache', budget_mb * 1024 * 1024)
    session = window.session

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
                while not self.tasks.empty():          # serial and coalescing, like the real resolver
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

    # ---- status counting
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

    window.resize(1440, 900)
    window.show()
    window.auto_queue.start()

    # ---- responsiveness probe
    lateness = []
    clock = QElapsedTimer()
    clock.start()
    last_tick = {'t': None}

    def on_tick():
        now = clock.elapsed()
        if last_tick['t'] is not None:
            lateness.append(max(0, now - last_tick['t'] - 50))
        last_tick['t'] = now
    probe = QTimer()
    probe.setInterval(50)
    probe.timeout.connect(on_tick)
    probe.start()

    # ---- scheduler
    start = time.monotonic()
    end = start + args.minutes * 60
    events = []
    counter = {'seq': 0}

    def at(delay, fn):
        counter['seq'] += 1
        heapq.heappush(events, (time.monotonic() + delay, counter['seq'], fn))

    def pump(seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            time.sleep(0.003)

    stats = {'requests': 0, 'accepted': 0, 'refused': 0, 'not_found': 0, 'removed': 0, 'streamer_played': 0,
             'song_changes': 0, 'set_aside': 0, 'retried': 0, 'listen': 0, 'compact': 0, 'minimize': 0,
             'deleted_history_rows': 0}
    accepted = []          # request ids in arrival order
    designated = {}        # request id -> track id that fails until retried
    filler = {'i': 0}

    def store_rows(sql, params=()):
        with window.store.lock:
            return window.store.conn.execute(sql, params).fetchall()

    def play(track, playing=True):
        current = Track(track.title, track.artist, track.album, track.duration_ms, playing=playing) if track else None
        window.on_media(current)
        if track is None:
            window.bus.details.emit(None)
            return
        window.bus.details.emit({'key': (track.title, track.artist, track.album),
                                 'thumbnail': album_cover[track.album].read_bytes(), 'album_artist': '',
                                 'position_ms': 15000, 'duration_ms': track.duration_ms, 'updated': time.time(),
                                 'playing': playing})

    def song_change():
        stats['song_changes'] += 1
        n = stats['song_changes']
        at(20, song_change)
        if n % 11 == 0:                                   # a moment with no song
            play(None)
            at(3, lambda: play(next_song()))
            return
        song = next_song()
        play(song)
        if n % 7 == 0:                                    # pause, then resume
            at(5, lambda: play(song, playing=False))
            at(10, lambda: play(song, playing=True))
        if n % 5 == 0:
            pages = ['now', 'studio', 'activity', 'stats', 'settings']
            window.show_page(pages[(n // 5) % len(pages)])

    def next_song():
        queued = window.store.queued()
        if queued and stats['song_changes'] % 2 == 0:     # a requested song starts playing
            r = queued[0]
            return next((s for s in songs if s.track_id == r.track_id), songs[0])
        filler['i'] += 1
        return songs[filler['i'] % n_songs]

    def new_request():
        at(4, new_request)
        stats['requests'] += 1
        n = stats['requests']
        viewer = f'soakviewer{n}'
        song = None
        if n % 13 == 0:
            query = f'nothing like this exists {n}'
        else:
            song = songs[rng.randrange(n_songs)]
            query = f'{song.title} {song.artist}'
        marked = bool(song and designate['next'] and song.track_id not in bridge.failing)
        if marked:                                    # this request will fail as "no exact match"
            with bridge.lock:
                bridge.failing.add(song.track_id)
        reply = window.engine.handle(viewer, viewer, f'!sr {query}') or ''
        if marked and 'accepted' not in reply:
            with bridge.lock:
                bridge.failing.discard(song.track_id)
        if 'accepted' in reply:
            stats['accepted'] += 1
            rid = int(reply.split('#', 1)[1].split()[0])
            accepted.append(rid)
            if marked:
                designate['next'] = False
                designated[rid] = song.track_id
                stats['designated'] = stats.get('designated', 0) + 1
                return                                # never also removed by the every-5th rule
            if stats['accepted'] % 5 == 0:
                at(10, lambda rid=rid: (window._request_action(rid, 'remove'), stats.__setitem__(
                    'removed', stats['removed'] + 1)))
        elif 'could not find' in reply:
            stats['not_found'] += 1
        else:
            stats['refused'] += 1

    def streamer_marks():
        at(4, streamer_marks)
        queued = window.store.queued()
        while len(queued) > 3:                            # the streamer ticks off older placed requests
            r = queued.pop(0)
            window._request_action(r.id, 'played')
            stats['streamer_played'] += 1

    cycle = lambda minutes: minutes * 60 / args.compress     # noqa: E731

    designate = {'next': False}

    def designate_set_aside():
        at(cycle(15), designate_set_aside)
        designate['next'] = True

    def watch_set_aside():
        at(5, watch_set_aside)
        for rid, track_id in list(designated.items()):
            state = window.store.delivery_state(rid) or {}
            if state.get('status') != 'pending':
                designated.pop(rid, None)
                with bridge.lock:
                    bridge.failing.discard(track_id)
                continue
            if state.get('delivery_phase') == 'set_aside' and rid not in retry_due:
                stats['set_aside'] += 1
                retry_due.add(rid)

                def retry(rid=rid, track_id=track_id):
                    with bridge.lock:
                        bridge.failing.discard(track_id)
                    window.send_to_apple_music(rid)        # the Retry control
                    stats['retried'] += 1
                    designated.pop(rid, None)
                at(60, retry)
    retry_due = set()

    def hold_history():
        at(4, hold_history)
        if workload != 'A':
            return
        with window.store.lock:
            cur = window.store.conn.execute(
                "DELETE FROM song_requests WHERE id>? AND status IN ('played','removed')", (seed_max,))
            window.store.conn.commit()
        stats['deleted_history_rows'] += cur.rowcount

    def listen_cycle():
        at(cycle(15), listen_cycle)
        happened.append('listen open')
        at(120, lambda: happened.append('listen close'))
        stats['listen'] += 1
        window.open_listen()
        if window.listen_window is not None:
            window.listen_window.setGeometry(0, 0, 1920, 1080)
        at(120, lambda: window.listen_window.close() if window.listen_window is not None else None)

    def compact_cycle():
        at(cycle(20), compact_cycle)
        happened.append('mini open')
        at(60, lambda: happened.append('micro open'))
        at(120, lambda: happened.append('dashboard back'))
        stats['compact'] += 1
        window.open_mini()
        at(60, window.open_micro)
        at(120, window.show_dashboard)

    def minimize_cycle():
        at(cycle(10), minimize_cycle)
        happened.append('minimize')
        at(60, lambda: happened.append('restore'))
        stats['minimize'] += 1
        window.showMinimized()
        at(60, window.showNormal)

    happened = []           # view events since the last sample (to explain lateness spikes)
    at(0, song_change)
    at(2, new_request)
    at(4, streamer_marks)
    at(cycle(7), designate_set_aside)
    at(5, watch_set_aside)
    at(4, hold_history)
    at(cycle(5), listen_cycle)
    at(cycle(8), compact_cycle)
    at(cycle(10), minimize_cycle)

    # ---- sampling
    samples_path = out / 'samples.jsonl'
    samples = samples_path.open('w', encoding='utf-8')
    snapshots = []
    warm_snapshot = {'snap': None}
    objects = {'count': None}
    cpu_mark = {'c': time.process_time(), 'w': time.perf_counter()}
    db = spindle_dir / 'requests.db'
    next_sample = start + 60
    next_objects = start
    next_trace = start + args.warmup * 60
    stopped_early = False

    def sample():
        c, w = time.process_time(), time.perf_counter()
        cpu = 100 * (c - cpu_mark['c']) / max(1e-6, w - cpu_mark['w'])
        cpu_mark.update(c=c, w=w)
        private, working = memory_mb()
        late = list(lateness)
        lateness.clear()
        cache_bytes, cache_entries = folder_size(spindle_dir / 'MotionCache' / 'videos')
        covers_live = list(window.findChildren(CoverView))
        for extra in (window.listen_window, window.mini_window, window.micro_window):
            if extra is not None:
                covers_live += [cv for cv in extra.findChildren(CoverView) if cv not in covers_live]
        counts = dict(store_rows('SELECT status, COUNT(*) FROM song_requests GROUP BY status'))
        wal = db.with_name(db.name + '-wal')
        with counters.lock:
            errors = {'exceptions': len(counters.exceptions), 'qt_warning': counters.qt['warning'],
                      'qt_critical': counters.qt['critical'], 'status_error': counters.status_error,
                      'status_could_not': counters.status_could_not, 'network_blocked': counters.network_blocked}
        row = {
            'minute': round((time.monotonic() - start) / 60, 2), 'workload': workload,
            'private_mb': round(private, 1), 'working_set_mb': round(working, 1),
            'cpu_one_core_pct': round(cpu, 2), 'cpu_all_cores_pct': round(cpu / 32, 3),
            'handles': handle_count(), 'threads': thread_count(),
            'late_p50_ms': pct(late, 50), 'late_p95_ms': pct(late, 95), 'late_max_ms': max(late) if late else 0,
            'motion_cache_mb': round(cache_bytes / 1048576, 1), 'motion_cache_entries': cache_entries,
            'cover_cache_entries': sum(len(getattr(cv, '_cache', {})) for cv in covers_live),
            'thumb_cache_entries': len(window.thumbs._memory),
            'history_rows': sum(counts.values()), 'status_counts': counts,
            'db_kb': round(db.stat().st_size / 1024, 1) if db.exists() else 0,
            'wal_kb': round(wal.stat().st_size / 1024, 1) if wal.exists() else 0,
            'python_objects': objects['count'], 'errors': errors, 'stats': dict(stats),
            'resolver_copies': resolver.copies, 'bridge_calls': bridge.calls,
            'view_events': list(happened),
        }
        happened.clear()
        samples.write(json.dumps(row) + '\n')
        samples.flush()

    while time.monotonic() < end:
        if stop_file.exists():
            stopped_early = True
            break
        now = time.monotonic()
        while events and events[0][0] <= now:
            _, _, fn = heapq.heappop(events)
            try:
                fn()
            except Exception:
                import traceback
                counters.exception('harness event: ' + traceback.format_exc())
        if now >= next_objects:
            gc.collect()
            objects['count'] = len(gc.get_objects())
            next_objects += 600
            last_tick['t'] = None                   # the harness's own pause is not UI lateness
        if workload == 'A' and now >= next_trace:
            snap = tracemalloc.take_snapshot().filter_traces((tracemalloc.Filter(False, tracemalloc.__file__),))
            if warm_snapshot['snap'] is None:
                warm_snapshot['snap'] = snap
            else:
                top = snap.compare_to(warm_snapshot['snap'], 'lineno')[:15]
                snapshots.append({'minute': round((now - start) / 60, 1),
                                  'top_growth': [{'where': str(s.traceback), 'size_kb': round(s.size_diff / 1024, 1),
                                                  'count': s.count_diff} for s in top]})
                (out / 'tracemalloc.json').write_text(json.dumps(snapshots, indent=1), encoding='utf-8')
            next_trace += 30 * 60
            last_tick['t'] = None
        if now >= next_sample:
            sample()
            next_sample += 60
            last_tick['t'] = None
        pump(0.05)

    samples.close()
    with counters.lock:
        summary = {'workload': workload, 'minutes_planned': args.minutes, 'warmup_minutes': args.warmup,
                   'minutes_run': round((time.monotonic() - start) / 60, 2), 'stopped_early': stopped_early,
                   'stats': stats, 'exceptions': counters.exceptions[:20], 'exception_count': len(counters.exceptions),
                   'qt': counters.qt, 'qt_first': counters.qt_first, 'status_error': counters.status_error,
                   'status_first_errors': counters.status_first_errors, 'status_could_not': counters.status_could_not,
                   'network_blocked': counters.network_blocked, 'network_stacks': counters.network_stacks,
                   'songs': n_songs, 'animated_covers': len(videos),
                   'cache_budget_mb': budget_mb, 'seed_history_rows': 300}
    (out / 'summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    os._exit(0)


if __name__ == '__main__':
    main()
