"""The Stage 3 qualification run (Q6): four hours, one process, both services, offscreen and offline.
Developers only; never part of a packaged build.

    python -m tools.stage3_soak OUT_DIR [--minutes 240] [--seed 20261223] [--rules 5000]
                                        [--fast 1] [--trace] [--stop FILE]

Start it like that, from the folder above tools. Started by its path it runs the same plan, but Python then
keeps the parsed text of this file until the end: 3 MB that are the tool's and not Spindle's, and are counted
as Spindle's. "started_as" in summary.json says which it was. Nothing is ever subtracted from a figure.

Runs Spindle's real window, request engine, delivery worker, Spotify playback monitor, Channel
Points ledger and local export from this source tree. Apple Music is a fake bridge and a scripted
song feed; Spotify is tools/spotify_sim.py; Twitch is a fake client. LOCALAPPDATA points at a new
folder under OUT_DIR, sign-ins live in memory, and every outbound connection is refused and counted.

The plan, in minutes (``--fast N`` divides every interval by N, for short checks of the harness only):
- 0-30 Apple Music, 30-60 Spotify, and so on. Spotify ends each hour with "Disconnect and delete"
  (the last one at the end of the run) and is signed in again, with a new synthetic login, before
  its next period.
- one plain switch to Apple Music and back in each Spotify period. It leaves 2 minutes into the period,
  half-way between two page changes, and comes back a minute later. Refused (a request is being sent or
  looked for), it is tried again after 3 s or more, until minute 4.
- one chat message every 12 s, except in two quiet spells of two minutes per period (13-15 with the
  window shown, 15-17 with it hidden), where idle CPU is measured. Three bursts of 60 s at 5 commands
  a second start at minutes 55, 115 and 205, all with the window shown.
- fake Spotify songs play three times as fast as normal, but at normal speed in the quiet spells,
  whatever --fast says: that is what a listener's PC does. Apple songs do not change in those spells.
- a sign-in, a switch, a "Disconnect and delete" and a page change each get a pass of the interface
  thread of their own, as four clicks of a person would. Each pass is held to the same 100 ms.
- pages change every 20 s; Mini, Micro, Listen, minimised and hidden each get a spell per period.
- moderators block and unblock while 5,000 rules are loaded; local export runs in Apple periods.
- faults: 401, 429 with Retry-After, 503, no device, a lost answer after a write, failed reads, late
  covers; for Channel Points 429, an unclear answer after the change landed, and a lost connection.

What is recorded, on disk while the run goes:
- ticks.bin: the time (ns, time.perf_counter_ns) of every 20 ms interface tick, raw, with the plan phase
  beside it (phases.bin). time.monotonic is not used for this: on Windows it steps by about 15.6 ms.
  How late a tick is: the gap since the previous tick minus 20 ms, as in the Stage 2
  report. A stall also swallows the ticks that should have fired during it, so the "corrected"
  percentiles add those back (a 100 ms stall counts as ticks 80, 60, 40 and 20 ms late).
  Percentiles are nearest-rank over all values. A thread appends both files every 5 s; after a power
  cut one may be a block longer than the other, and only the common length counts. Memory holds the last
  five minutes only. The files are read back after the last memory sample, so the figures cover every tick.
- samples.jsonl: every 30 s from a separate thread: private bytes, working set, threads, handles,
  write-ahead log size, queue depth, CPU seconds, and what the process heaps have allocated and committed
  (allocated flat with committed rising is free space the heap keeps). heap_read_ms is how long that last
  look took: it can hold up the app, and nothing is subtracted for it. timer_ms is the step of the Windows
  timer, for information only: at 15.625 a 20 ms tick is often 11 ms late without any work in its way.
- idle_spells in summary.json: the CPU of each quiet spell after its first 20 s, with the number of times
  the song shown changed in that stretch. The verdict uses the worst spell with the window shown, song
  changes and this tool's own work included.
- threads_and_handles_by_phase in summary.json: the lowest, middle and highest count of each hour in each part
  of the plan, and the middle change against the same minutes of the hour before. The target compares two
  checkpoints; a steady trend, or a count that is only high in one spell, shows here. For information only.
- the heap the interpreter uses. Spindle.exe asks Windows for the segment heap; a plain python.exe does
  not. To measure on that heap, run this tool with the copy made by tools/segment_heap_python.py, which
  says what to set first.
- summary.json: the commit and any change to the app's files, checkpoints at 0, 30, 60, 120, 180 and 240
  minutes (60 to 240 fall at the same point of the plan: the end of a Spotify period, before the
  deletion), counts, checks and the verdicts. It exists from the start, is saved again every minute and
  after each problem or exception, and says INCOMPLETE until the finished run replaces it. So a run that crashed or
  was killed keeps what it had. Ctrl+C ends the run in order, as the --stop file does.

``--trace`` runs the same plan with tracemalloc and Qt object counts. Both change memory use and
timing, so its figures are never used for the targets: run it as a second process.

The verdict and exit code (the targets are reported separately and do not change them):
- CORRECT, 0: the run is complete, every correctness check ran and holds, and app.py and spindle/ were
  those of the named commit from start to end;
- FAILED, 1: a correctness check failed, in a finished run or a stopped one ("complete" says which);
- INCOMPLETE, 3: it broke, stopped early, did not finish its plan, or a check had nothing to look at
  ("not_exercised" says which). --fast above about 20 is too short for some of them;
- CHANGED TREE, 4: as CORRECT, but the app's files were not those of the commit, so it proves nothing
  about one.

Changed on 23 December 2026, after a trial run. No limit was relaxed, and the messages, bursts, pages, spells
and faults of the plan are as many as before. One check counts differently, the first below:
- a Spotify call of another thread within 50 ms of a 429 was already under way when the answer came. It used to
  fail the run and is now reported apart ("calls_already_under_way_at_a_429"). A call sent later in the wait, or
  sent again by the thread that was told to wait, still fails it;
- a sign-in, the switch after it, a page change and the look at open requests used to share one pass;
- the plain switch to Apple Music and back is new, and a run without one does not count as finished;
- the bursts were at minutes 45, 105 and 195, inside the quiet spell with the window hidden;
- Spotify songs played three times as fast in the quiet spells too, and --fast multiplied that;
- the 5,000 rules are written to blocklist.json once, by the app's own code, and loaded by the window as at
  any start. They used to be 5,000 saves of the whole file, which no start of the app does;
- all ticks used to stay in memory: about 7 MB in a run of four hours, counted as Spindle's;
- it used to be started by its path (see the top). That is the tool's memory;
- the text of every imported source file (11 MB) used to stay in memory. That was neither the tool's nor
  Spindle's: it comes from running the source tree, and Spindle.exe has no such files. spindle/ui.py drops
  it after its imports, so this tool measures without it and does nothing about it itself.

Changed again on 23 December 2026, after the first four-hour run. No limit, no check and no step of the plan is
different, and nothing is subtracted:
- every Spotify account that was signed out used to stay in a list of this tool, with 7 Windows handles each, and
  every finished checkpoint thread with 2: 9 handles an hour that were the tool's and not Spindle's. The list now
  refers to the accounts weakly, so it no longer keeps one that Spindle has let go. The look for an account that is
  still connected after "Disconnect and delete" sees every account that still exists, as before. A checkpoint
  thread is let go once it has ended; one still running at the end is waited for and reported, as before;
- threads_and_handles_by_phase is new: that trend was within the limit from checkpoint to checkpoint;
- the look for a double add is as it was. At 20 times speed it once found an add too many: Spindle had lost the
  outcome of a request that was marked resolved while it was being sent. That was corrected in Spindle, also for a
  song that starts to play before its add is answered.

Changed on 24 December 2026, with Spindle's "Disconnect and delete", which now waits for a request that is being
sent without holding the interface thread. No limit, no check and no step of the plan is different:
- the adds that landed before a deletion are set apart at the moment the rows go, inside Spindle's exclusive step,
  and no longer around the whole call. If the deletion had to wait, the look for a double add runs once more there;
- a deletion Spindle gives up on after its wait counts as refused and is tried again, as one refused at once was;
- deletes_waited is new: how many had to wait. Report only.
"""
from __future__ import annotations

import argparse
import array
import ctypes
import gc
import json
import math
import os
import platform
import random
import shutil
import signal
import sqlite3
import sys
import threading
import time
import traceback
import weakref
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

import soak_ui  # noqa: E402  (process metrics and the network and exception guards)
import spotify_sim  # noqa: E402
from source_state import judge, source_state, still  # noqa: E402

TICK_MS = 20
PERIOD = 30.0                       # minutes on one service
MESSAGE_EVERY = 12.0                # seconds
BURSTS = (55.0, 115.0, 205.0)       # minutes; the window is shown at each of them
BURST_SECONDS, BURST_RATE = 60.0, 5.0
QUIET_SHOWN, QUIET_HIDDEN = (13.0, 15.0), (15.0, 17.0)          # minutes into a period
SPELLS = ((5.0, 7.0, 'mini'), (7.0, 9.0, 'micro'), (9.0, 11.0, 'listen'), (17.0, 20.0, 'minimised'),
          (20.0, 23.0, 'hidden'))
APPLE_VERIFIED = 0.92          # of the sends to the fake Apple Music; half of the rest end unclear, half are refused
TRIP_START, TRIP_MINUTES = (2.0, 4.0), 1.0      # the plain switch away: minutes into a Spotify period
CHECKPOINTS = (0.0, 30.0, 60.0, 120.0, 180.0, 240.0)
SAMPLE_SECONDS = 30.0
TICKS_IN_MEMORY = 5 * 60 * 1000 // TICK_MS      # five minutes; written away every five seconds
SPOTIFY_WORDS = tuple(song[0] for song in spotify_sim._SONGS) + ('synth0',)     # never in an exported file


def percentile(ordered, p):
    """Nearest-rank percentile of an already sorted sequence."""
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, max(0, math.ceil(p / 100 * len(ordered)) - 1))]


def spread(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {'n': len(ordered), 'p50': round(percentile(ordered, 50), 2), 'p95': round(percentile(ordered, 95), 2),
            'p99': round(percentile(ordered, 99), 2), 'max': round(ordered[-1], 2)}


def lateness(ticks_ns):
    """(late ms per tick, corrected ms, intervals missed) from raw tick times."""
    late, corrected, missed = [], [], 0
    for before, after in zip(ticks_ns, ticks_ns[1:]):
        value = max(0.0, (after - before) / 1e6 - TICK_MS)
        late.append(value)
        corrected.append(value)
        behind = value - TICK_MS
        while behind > 0:
            corrected.append(behind)
            missed += 1
            behind -= TICK_MS
    return late, corrected, missed


def spell_at(inside):
    """What the plan shows this many minutes into a period."""
    for start, finish, name in ((*QUIET_SHOWN, 'quiet shown'), (*QUIET_HIDDEN, 'quiet hidden'), *SPELLS):
        if start <= inside < finish:
            return name
    return 'shown'


def wanted_service(now_m, minutes, trip, active, between):
    """The service the plan wants at this minute. ``trip`` is the last plain switch away from Spotify: (the
    period it was made in, the minute it ends). ``between`` says that no page change is near."""
    period = int(now_m // PERIOD)
    if now_m >= minutes or period % 2 == 0:
        return 'apple_music'
    if trip[0] == period:                               # made: over when its minute is
        return 'spotify' if active == 'spotify' or between and now_m >= trip[1] else 'apple_music'
    leaves = active == 'spotify' and between and TRIP_START[0] <= now_m - period * PERIOD < TRIP_START[1]
    return 'apple_music' if leaves else 'spotify'


def play_speed(quiet, fast):
    """How many times faster than normal the fake Spotify songs play."""
    return 1 if quiet else 3 * fast


def write_blocklist(count):
    """blocklist.json with ``count`` rules, songs and viewers in turn, in one save of the app's own code.
    The rules are what Blocklist.add() makes of the same names. The window loads the file, as at any start."""
    from spindle.policy import Blocklist, Rule, song_key
    more = {'added_by': 'soak', 'added_at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    book = Blocklist()
    book._rules = [Rule('viewer', f'bv-{i}', f'blocked_viewer_{i}', **more) if i % 2 else
                   Rule('song', song_key(f'Unrequested {i}', f'Nobody {i}'), f'Unrequested {i} by Nobody {i}', **more)
                   for i in range(count)]
    book._save()


def adds_recorded(conn):
    """(service, song) -> how many of Spindle's own requests may have added it, from the request database.
    A send still under way may have landed before its outcome is recorded: it counts."""
    return {(provider, tid): n for provider, tid, n in conn.execute(
        "SELECT provider, track_id, COUNT(*) FROM song_requests WHERE delivery_outcome IN ('confirmed','accepted',"
        "'uncertain') OR status='verifying' GROUP BY 1, 2").fetchall()}


def adds_too_many(service, landed, recorded):
    """(song, adds that landed, requests that may have made them) where the service got more adds than that:
    something was sent twice, or Spindle's record of a send is missing."""
    return [(tid, n, recorded.get((service, tid), 0)) for tid, n in landed.items()
            if n > recorded.get((service, tid), 0)]


def still_connected(accounts):
    """Is one of these accounts (weak references) signed in? One that no longer exists cannot be, and one that
    anything still uses is still looked at."""
    return any(account is not None and account.client is not None and account.connection() == 'connected'
               for account in (ref() for ref in accounts))


def by_plan_phase(samples, key):
    """How samples[key] moved from hour to hour in each part of the plan, which is the same every hour. An
    hour's figure is [lowest, middle, highest]. The change compares each minute with the same minute of the hour
    before and tells the middle one, so neither a burst nor one odd sample decides it."""
    parts = {}
    for sample in samples:
        hour, inside = divmod(sample['minute'], 2 * PERIOD)
        service = 'apple' if inside < PERIOD else 'spotify'
        hours = parts.setdefault(f'{service} {spell_at(inside % PERIOD)}', {})
        hours.setdefault(int(hour) + 1, {}).setdefault(int(inside), []).append(sample[key])

    def middle(values):
        return percentile(sorted(values), 50)
    out = {}
    for part, hours in sorted(parts.items()):
        entry = out[part] = {}
        for hour, minutes in sorted(hours.items()):
            values = [value for each in minutes.values() for value in each]
            entry[f'hour {hour}'] = [min(values), middle(values), max(values)]
            before = hours.get(hour - 1, {})
            moved = [middle(minutes[m]) - middle(before[m]) for m in minutes if m in before]
            if moved:
                entry[f'change to hour {hour}'] = middle(moved)
    return out


def cpu_seconds():
    t = time.process_time()         # user + kernel, all threads
    return t


def slope_per_hour(points):
    """Least-squares slope of (minute, value) points, per hour."""
    if len(points) < 3:
        return None
    mx = sum(p[0] for p in points) / len(points)
    my = sum(p[1] for p in points) / len(points)
    below = sum((p[0] - mx) ** 2 for p in points)
    return round(sum((p[0] - mx) * (p[1] - my) for p in points) / below * 60, 3) if below else None


def settled_text(path: Path, seconds=10.0):
    """A finished file's text. Another program (a virus scanner) may hold it for a moment. None when it
    is not there or could not be read: that is not the same as blank."""
    until = time.monotonic() + seconds
    while True:
        try:
            return path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return None
        except OSError:
            if time.monotonic() >= until:
                return None
            time.sleep(0.1)


class Record:
    """The run on disk while it goes. The interface thread only stores two numbers a tick; ``pump`` does
    the rest on a thread of its own. Until ``finish``, summary.json says INCOMPLETE.

    Memory holds the last ``room`` ticks: a place is used again once its tick is on disk."""
    EVERY, SUMMARY_EVERY = 5.0, 60.0            # seconds

    def __init__(self, out: Path, about: dict, room: int):
        self.out, self.about = out, about
        # Memory reserved now, so recording a tick can never look like growth.
        self.ticks, self.phases = array.array('q', bytes(8 * room)), array.array('B', bytes(room))
        self.room, self.used, self.kept, self.lost = room, 0, 0, 0
        self.collected = dict                   # what the run knows so far; set once there is something
        self.lock, self.wake = threading.RLock(), threading.Event()
        self.finished, self.longest_pass_ms = False, 0.0
        self.files = [(out / name).open('w+b', buffering=0) for name in ('ticks.bin', 'phases.bin')]
        self.save()

    def tick(self, now: int, phase: int):
        n = self.used
        if n - self.kept < self.room:
            place = n % self.room
            self.ticks[place], self.phases[place] = now, phase
            self.used = n + 1
        else:
            self.lost += 1

    def soon(self):
        """Something worth keeping happened: save it at once, not at the next minute."""
        self.wake.set()

    def flush(self):
        with self.lock:
            n = self.used
            if n > self.kept:
                first, last = self.kept % self.room, n % self.room
                for file, values in zip(self.files, (self.ticks, self.phases)):
                    block = (values[first:last] if first < last else values[first:] + values[:last]).tobytes()
                    file.seek(self.kept * values.itemsize)      # a block that failed is written there again
                    if file.write(block) != len(block):
                        raise OSError('Windows wrote only part of a block of ticks.')
                self.kept = n

    def read_back(self):
        """(every tick, every phase) of the run, from the files. After the last memory sample only: this
        takes the memory that the run did without."""
        with self.lock:
            self.flush()
            back = []
            for file, values in zip(self.files, (self.ticks, self.phases)):
                whole = array.array(values.typecode)
                file.seek(0)
                whole.frombytes(file.readall())
                if len(whole) != self.kept:
                    raise OSError(f'{len(whole)} of {self.kept} ticks could be read back.')
                back.append(whole)
            return back

    def _write(self, summary: dict, seconds: float, **layout):
        text = json.dumps(summary, default=str, **layout)
        fresh = self.out / 'summary.tmp'
        with fresh.open('w', encoding='utf-8') as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())             # on the disk itself, for a power cut
        until = time.monotonic() + seconds
        while True:                             # a reader may hold the old one for a moment
            try:
                return os.replace(fresh, self.out / 'summary.json')
            except PermissionError:
                if time.monotonic() >= until:
                    raise
                time.sleep(0.05)

    def save(self, **more):
        with self.lock:
            if self.finished:
                return
            self.flush()
            for file in self.files:
                os.fsync(file.fileno())
            self._write({**self.about, 'complete': False, 'verdict': 'INCOMPLETE', **self.collected(),
                         'ticks_on_disk': self.kept, 'saved_utc': datetime.now(timezone.utc)
                         .isoformat(timespec='seconds'), **more}, 2.0)

    def try_save(self) -> bool:
        """False when a reader held the file, or something changed while it was copied: no reason to end
        a run. The next save, or ``finish``, writes it."""
        try:
            self.save()
            return True
        except (PermissionError, RuntimeError):
            return False

    def pump(self, stop: threading.Event, every=None):
        every = every or self.EVERY
        saved, owed = time.monotonic(), False
        while not stop.is_set():
            owed = self.wake.wait(every) or owed
            self.wake.clear()
            began = time.perf_counter()
            self.flush()
            if owed or time.monotonic() - saved >= self.SUMMARY_EVERY:
                owed = not self.try_save()
                saved = time.monotonic()
            self.longest_pass_ms = max(self.longest_pass_ms, (time.perf_counter() - began) * 1000)

    def finish(self, summary: dict):
        with self.lock:
            self.flush()
            self._write(summary, 15.0, indent=2)
            self.finished = True

    def fail(self, text: str):
        """The run broke: everything collected so far, marked incomplete. Never raises."""
        for keep in (self.flush, lambda: self.save(stopped_by=text[-4000:])):
            try:
                keep()
            except Exception:
                traceback.print_exc()

    def close(self):
        for file in self.files:
            file.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--minutes', type=float, default=240.0)
    ap.add_argument('--seed', type=int, default=20261223)
    ap.add_argument('--rules', type=int, default=5000)
    ap.add_argument('--fast', type=float, default=1.0)
    ap.add_argument('--trace', action='store_true')
    ap.add_argument('--stop', default='')
    args = ap.parse_args(argv)
    spotify_sim.refuse_if_frozen()
    out = Path(args.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit('Choose an output folder outside the repository.')
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'{out} is not empty: choose a new folder, so an earlier run is kept.')
    out.mkdir(parents=True, exist_ok=True)
    data = out / 'profile'
    data.mkdir()
    os.environ['LOCALAPPDATA'] = str(data)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    clock, heap = time.get_clock_info('perf_counter'), soak_ui.heap_kind()
    record = Record(out, {
        'kind': 'trace run: not for the targets' if args.trace else 'measured run',
        'source_only': 'Runs this source tree, not the packaged Spindle.exe.', 'source': source_state(ROOT),
        'python': platform.python_version(), 'windows': platform.version(), 'cpu': platform.processor(),
        'logical_processors': os.cpu_count(), 'heap': heap, 'heap_as_in_spindle_exe': heap == 'segment heap',
        'started_as': 'module' if __spec__ else 'script: 3 MB of its own parsed text are counted',
        'seed': args.seed, 'fast': args.fast, 'planned_minutes': args.minutes,
        'tick_clock': {'name': 'time.perf_counter_ns', 'implementation': clock.implementation,
                       'resolution_s': clock.resolution, 'monotonic': clock.monotonic, 'adjustable': clock.adjustable}},
        room=TICKS_IN_MEMORY)
    try:
        code = run(args, out, data, record)
    except BaseException:
        text = traceback.format_exc()
        record.fail(text)
        (out / 'crash.txt').write_text(text, encoding='utf-8')
        print(text, 'INCOMPLETE: what was collected is in', out, flush=True)
        os._exit(3)
    finally:
        sys.stdout.flush()
    os._exit(code)                  # daemon threads of the app are still alive, as when it closes


def run(args, out: Path, data: Path, record: Record) -> int:
    counters = soak_ui.Counters()
    count_exception = counters.exception

    def exception(text):                # on disk at once: a crash may follow
        count_exception(text)
        record.soon()
    counters.exception = exception
    soak_ui.guard_network(counters)
    soak_ui.guard_exceptions(counters)
    import keyring
    from keyring.backend import KeyringBackend

    class MemoryKeyring(KeyringBackend):            # Windows Credential Manager is never opened
        priority = 1
        saved = {}

        def get_password(self, service, user):
            return self.saved.get((service, user))

        def set_password(self, service, user, value):
            self.saved[(service, user)] = value

        def delete_password(self, service, user):
            self.saved.pop((service, user), None)
    keyring.set_keyring(MemoryKeyring())
    if args.trace:
        import tracemalloc
        tracemalloc.start(12)

    fast = args.fast

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QTimer
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    app = QApplication(['spindle-stage3-soak'])
    from spindle import __version__, ui
    from spindle.catalog import CatalogError
    from spindle.gui import fonts
    from spindle.gui.prefs import UiPrefs
    from spindle.media_monitor import PlaybackMonitor
    from spindle.models import Track
    from spindle.native_queue import Delivery
    from spindle.providers.session import ProviderSession
    from spindle.queue_store import QueueStore
    from spindle.settings import data_dir
    export_dir = out / 'obs'
    export_dir.mkdir()
    UiPrefs(artwork_notice_seen=True, reduce_motion='off', export_enabled=True, export_folder=str(export_dir),
            export_rights_confirmed=True, export_album=True, export_progress=True, export_requesters=True).save()
    fonts.load_fonts()
    app.setStyle('Fusion')
    app.setFont(fonts.font('body'))
    app.setQuitOnLastWindowClosed(False)
    from spindle.gui.collector import install as collect_here
    collect_here(app)               # as launch() does

    problems, problem_lock = [], threading.Lock()
    events = []

    def minute():
        return (time.monotonic() - began) / 60 * fast

    def problem(text):
        with problem_lock:
            if len(problems) < 200:
                problems.append(f'{minute():.2f}: {text}')
        record.soon()

    def note(text):
        if len(events) < 2000:
            events.append((round(minute(), 2), text))

    began = time.monotonic()        # set again when the plan starts

    # ---- Spotify, simulated --------------------------------------------------------------------
    api = spotify_sim.FakeSpotifyAPI()
    answer = api.handler
    late_cover = threading.Event()

    def handler(method, url, headers, data=None, params=None):
        if 'i.scdn.co' in url and late_cover.is_set():
            late_cover.clear()
            time.sleep(4.0)                                 # a cover that arrives long after its song
        return answer(method, url, headers, data, params)
    api.handler = handler
    accounts = []                                           # weak references: they are Spindle's to keep or not

    def make_account(client_id, on_change):
        account, _ = spotify_sim.account(api=api, client_id=client_id, on_change=on_change)
        account.client.sleep = time.sleep                   # real waits, as in the app
        accounts.append(weakref.ref(account))
        return account

    # ---- Apple Music, simulated ----------------------------------------------------------------
    songs = [Track(f'Apple Soak {n}', f'Soak Artist {n % 40}', f'Soak Album {n % 12}', 180_000 + n * 100,
                   str(920000 + n), f'https://music.apple.com/us/song/soak/{920000 + n}') for n in range(1, 241)]
    by_words = {song.title.casefold(): song for song in songs}

    def cover(n):
        image = QImage(300, 300, QImage.Format.Format_RGB32)
        image.fill(QColor.fromHsv(n * 30 % 360, 150, 170))
        raw = QByteArray()
        buffer = QBuffer(raw)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, 'PNG')
        return bytes(raw)
    covers = {f'Soak Album {n}': cover(n) for n in range(12)}

    class AppleCatalog:
        def best(self, query, prefer_clean=False):
            words = query.casefold().split()
            song = by_words.get(' '.join(words[:3]))
            if song is None:
                raise CatalogError('I could not find that song.')
            return song

        def lookup(self, track_id):
            song = next((s for s in songs if s.track_id == track_id), None)
            if song is None:
                raise CatalogError('Not found.')
            return song

        def is_link(self, text):
            return False

    class AppleBridge:
        background_alpha = False
        allow_focus_handoff = False
        protect_foreground = True

        def __init__(self):
            self.lock = threading.Lock()
            self.random = random.Random(args.seed + 9)
            self.calls = self.verified = self.unclear = self.refused = 0
            self.may_have_landed = {}               # track id -> calls that did or may have added it

        def enqueue(self, track, first_request=False):
            with self.lock:
                self.calls += 1
                roll = self.random.random()
                if roll < APPLE_VERIFIED:
                    self.verified += 1
                    self.may_have_landed[track.track_id] = self.may_have_landed.get(track.track_id, 0) + 1
                    return Delivery(True, 'Verified title and artist in Apple Music Playing Next (soak).')
                if roll < (1 + APPLE_VERIFIED) / 2:
                    self.unclear += 1
                    self.may_have_landed[track.track_id] = self.may_have_landed.get(track.track_id, 0) + 1
                    return Delivery(False, 'Sent, but Playing Next could not be read (soak).', uncertain=True)
                self.refused += 1
                return Delivery(False, 'Apple Music was busy; nothing was added (soak).')

        def check_present(self, track):
            return Delivery(False, 'Track not yet visible (soak).')

        def shutdown(self):
            pass
    bridge = AppleBridge()

    class SilentApple:
        async def run(self):
            pass

        def stop(self):
            pass

    class Services:
        spotify_account_factory = staticmethod(make_account)
        native_queue = bridge
        apple_session = ProviderSession.apple(AppleCatalog(), bridge)
        make_monitor = staticmethod(lambda on_track, on_status, on_details=None: PlaybackMonitor(
            on_track, on_status, on_details, apple=SilentApple()))
        network = False
        twitch = False
        # This tool's own, so it can still be read once the window has closed: Qt closes the window on quit().
        store = QueueStore(data_dir() / 'requests.db')

    # ---- the blocklist: on disk before the window opens, which loads it --------------------------
    t0 = time.perf_counter()
    write_blocklist(args.rules)
    rules_seconds = time.perf_counter() - t0

    window = ui.SpindleWindow(start_services=False, services=Services())
    window.confirm = lambda *a, **k: True
    window.resize(1280, 800)
    window.show()
    s = window.settings
    s.native_queue_enabled, s.cooldown_seconds, s.max_per_viewer, s.max_queue = True, 0, 3, 60
    store, engine, music = window.store, window.engine, window.music
    statuses = {'count': 0, 'will not send again': 0}

    def on_status(text):
        statuses['count'] += 1
        statuses['will not send again'] += 'will not send it again' in text
    window.bus.status.connect(on_status)

    loaded = sum(window.blocklist.counts().values())
    if loaded != args.rules:
        problem(f'{loaded} of {args.rules} blocklist rules were loaded')
    t0 = time.perf_counter()
    for song in songs:
        window.blocklist.track_match('apple_music', song.track_id, song.title, song.artist)
    match_us = (time.perf_counter() - t0) * 1e6 / len(songs)

    # ---- Twitch Channel Points, simulated ------------------------------------------------------
    class Answer:
        def __init__(self, code, payload=None, headers=None):
            self.status_code, self._payload, self.headers = code, payload or {}, headers or {}

        def json(self):
            return self._payload

    class FakeTwitch:
        """Just what the reward sync uses. Remembers every change that took effect."""
        running, user_id = True, 'b-1'

        def __init__(self):
            self.lock = threading.Lock()
            self.state, self.applied, self.fault = {}, {}, ''
            self.wait_until = 0.0
            self.early = self.writes = self.reads = 0

        def _headers(self):
            return {'Authorization': 'Bearer soak'}

        def _refresh_after_401(self, headers):
            pass

        def _http(self):
            return self

        def request(self, method, url, timeout=0, headers=None, params=None, json=None):
            with self.lock:
                rid = params.get('id')
                if time.time() < self.wait_until:
                    self.early += 1
                fault, self.fault = self.fault, ''
                if fault == '429':
                    self.wait_until = time.time() + 5
                    return Answer(429, headers={'Ratelimit-Reset': str(math.ceil(self.wait_until))})
                if fault == '401':
                    return Answer(401)
                if method == 'GET':
                    self.reads += 1
                    return Answer(200, {'data': [{'id': rid, 'status': self.state.get(rid, 'UNFULFILLED')}]})
                self.writes += 1
                if self.state.get(rid, 'UNFULFILLED') != 'UNFULFILLED':
                    return Answer(404, {'message': 'not found'})
                self.state[rid] = json['status']
                self.applied.setdefault(rid, []).append(json['status'])
                if fault == 'lost':
                    raise TimeoutError('the answer was lost (soak)')
                return Answer(200, {'data': [{'id': rid, 'status': json['status']}]})
    twitch = FakeTwitch()
    s.channel_points_enabled = s.channel_points_reward_managed = True
    s.channel_points_reward_id, s.channel_points_reward_title = 'soak-reward', 'Request a song'
    points = window.points

    def start_points():
        points.granted_scopes, points.broadcaster_type = {'channel:manage:redemptions'}, 'affiliate'
        points.session_started('b-1')

    def stop_points():
        if not points.session_ended():
            problem('the Twitch session was already over when it was ended')
    start_points()

    # ---- counts and checks ---------------------------------------------------------------------
    stats_lock = threading.Lock()
    stats = {'messages': 0, 'burst_messages': 0, 'song_requests': 0, 'accepted': 0, 'refused_blocked': 0,
             'refused_other': 0, 'other_commands': 0, 'moderation': 0, 'no_reply': 0, 'redemptions': 0,
             'redemptions_replayed': 0, 'songs_played': 0, 'resolved_by_streamer': 0, 'sign_ins': 0,
             'switches': 0, 'round_trips': 0, 'switches_refused': 0, 'deletes': 0, 'deletes_refused': 0,
             'deletes_waited': 0, 'double_add_checks': 0, 'export_checks': 0, 'pages': 0, 'spells': {}, 'faults': {}}
    chat_ms = {'normal': [], 'burst': []}
    refusals = {}

    def count(name, by=1):
        with stats_lock:
            stats[name] += by

    stop = threading.Event()
    apple_now = threading.Event()           # which service the plan is on, for the background feeds
    apple_now.set()
    quiet = threading.Event()
    baseline = {}                           # adds that landed before the last deletion
    counting = threading.RLock()            # the rows go and the baseline moves as one, for the check below

    def check_no_double_add():
        with counting, store.lock:
            tried = adds_recorded(store.conn)
            with api.lock:
                landed = {k: v - baseline.get(k, 0) for k, v in api.landed.items()}
            with bridge.lock:
                apple = dict(bridge.may_have_landed)
        count('double_add_checks')
        for tid, n, sent in adds_too_many('spotify', landed, tried):
            problem(f'Spotify {tid}: {n} adds landed for {sent} requests that were sent')
        for tid, n, sent in adds_too_many('apple_music', apple, tried):
            problem(f'Apple Music {tid}: {n} adds for {sent} requests that were sent')
        with twitch.lock:
            for rid, changes in twitch.applied.items():
                if len(changes) > 1:
                    problem(f'redemption {rid} changed {len(changes)} times: {changes}')

    # ---- background feeds (threads, as in the app) ----------------------------------------------
    def guarded(name, work):
        def loop():
            try:
                work()
            except Exception:
                counters.exception(f'{name}: {traceback.format_exc()}')
        return threading.Thread(target=loop, name=name, daemon=True)

    spotify_titles = [song[0] for song in spotify_sim._SONGS]
    blocked = []

    def one_message(r, burst):
        apple = apple_now.is_set()
        roll = r.random()
        viewer = f'viewer{r.randrange(200):03d}'
        moderator = False
        if burst or roll < 0.72:
            title = r.choice(songs).title if apple else r.choice(spotify_titles)
            text = f'!sr {title}'
            if roll < 0.04:
                viewer = f'bv-{r.randrange(1, max(2, args.rules), 2)}'      # a blocked viewer
        elif roll < 0.77:
            text = '!sr ' + ('nothing by that name' if apple else
                             'https://open.spotify.com/track/' + r.choice(list(api.tracks)) + '?si=soak')
        elif roll < 0.83:
            text = '!queue'
        elif roll < 0.89:
            text = '!song'
        elif roll < 0.95:
            text = '!unrequest'
        else:
            moderator, viewer = True, 'mod_luna'
            if len(blocked) < 5:
                artist = f'Soak Artist {r.randrange(40)}'
                blocked.append(artist)
                text = f'!block artist {artist} confirm'
            else:
                text = f'!unblock artist {blocked.pop(0)}'
        t = time.perf_counter()
        reply = engine.handle(viewer, viewer, text, moderator, False)
        chat_ms['burst' if burst else 'normal'].append((time.perf_counter() - t) * 1000)
        count('messages')
        if burst:
            count('burst_messages')
        if moderator:
            count('moderation')
        elif not text.startswith('!sr'):
            count('other_commands')
        else:
            count('song_requests')
            told = str(reply or '')
            lower = told.casefold()
            if not told:
                count('no_reply')
            elif 'accepted' in lower or 'received' in lower or told.startswith(('\u266b Request', '\u266b Added')):
                count('accepted')
            else:
                count('refused_blocked' if 'block' in lower else 'refused_other')
                shape = ' '.join(told.split()[:6])
                with stats_lock:
                    if shape in refusals or len(refusals) < 40:
                        refusals[shape] = refusals.get(shape, 0) + 1

    def chat_feed():
        r = random.Random(args.seed + 1)
        bursts = [b for b in BURSTS if b < args.minutes]
        while not stop.is_set():
            now = minute()
            if bursts and now >= bursts[0]:
                bursts.pop(0)
                note('burst')
                until = time.monotonic() + BURST_SECONDS / fast
                nxt = time.monotonic()
                while time.monotonic() < until and not stop.is_set():
                    one_message(r, True)
                    nxt += 1 / BURST_RATE
                    if stop.wait(max(0.0, nxt - time.monotonic())):
                        return
                note('burst over')
                continue
            if not quiet.is_set():
                one_message(r, False)
            if stop.wait(MESSAGE_EVERY / fast):
                return

    def spotify_player():
        last = time.monotonic()
        while not stop.wait(1.0):
            now = time.monotonic()
            api.advance(int((now - last) * 1000 * play_speed(quiet.is_set(), fast)))
            last = now

    def apple_player():
        r = random.Random(args.seed + 3)
        while not stop.wait(20.0 / fast):
            if not apple_now.is_set() or quiet.is_set():
                continue
            waiting = [q for q in store.active('apple_music') if q.status == 'queued']
            chosen = waiting[0] if waiting and r.random() < 0.7 else r.choice(songs)
            song = next(x for x in songs if x.track_id == chosen.track_id)
            playing = Track(song.title, song.artist, song.album, song.duration_ms, playing=True)
            window.on_media(playing)
            window.on_media_details({'key': (song.title, song.artist, song.album), 'thumbnail': covers[song.album],
                                     'album_artist': '', 'position_ms': 15000, 'duration_ms': song.duration_ms,
                                     'updated': time.time(), 'playing': True})
            count('songs_played')

    device_back = [0.0]

    def fault_feed():
        r = random.Random(args.seed + 2)
        kinds = (['rate_limited'] * 3 + ['lost_after_write'] * 2 + ['server_error', 'no_device', 'expired',
                                                                    'read_failed', 'late_cover'] * 2)
        while not stop.wait(r.uniform(45, 75) / fast):
            if quiet.is_set():
                continue
            if apple_now.is_set():
                kind = r.choice(('429', 'lost', '401', 'points_lost'))
                if kind == 'points_lost':
                    stop_points()
                    stop.wait(3)
                    start_points()
                else:
                    twitch.fault = kind
                kind = 'twitch ' + kind
            else:
                kind = r.choice(kinds)
                if kind == 'no_device':
                    api.device = False
                    device_back[0] = time.monotonic() + 45 / fast
                elif kind == 'late_cover':
                    late_cover.set()
                else:
                    api.fail_next(kind)
            with stats_lock:
                stats['faults'][kind] = stats['faults'].get(kind, 0) + 1

    def points_feed():
        r = random.Random(args.seed + 4)
        n = 0
        last_event = None
        while not stop.wait(30.0 / fast):
            if apple_now.is_set() and not quiet.is_set():
                n += 1
                song = r.choice(songs)
                event = {'id': f'red-{n}', 'broadcaster_user_id': 'b-1', 'user_id': f'pv-{n % 50}',
                         'user_login': f'payer_{n % 50}', 'user_name': f'payer_{n % 50}', 'user_input': song.title,
                         'status': 'unfulfilled', 'redeemed_at': datetime.now(timezone.utc).isoformat(),
                         'reward': {'id': 'soak-reward', 'title': 'Request a song', 'cost': 500}}
                points.process(event, f'msg-{n}', broadcaster_user_id='b-1')
                count('redemptions')
                if last_event is not None and n % 3 == 0:           # Twitch delivers one again
                    points.process(last_event, f'msg-{n - 1}', broadcaster_user_id='b-1')
                    count('redemptions_replayed')
                last_event = event
            points.sync_once(twitch)

    def export_watch():
        """What an OBS text source would read. Nothing from Spotify, ever; blank while Spotify is on."""
        folder = export_dir / 'Spindle export'
        spotify_since = None
        while not stop.wait(2.0):
            if window._active_session().is_apple:
                spotify_since = None
            elif spotify_since is None:
                spotify_since = time.monotonic()
            for name in ('state.json', 'now_playing.txt', 'queue.txt'):
                try:
                    with open(os.path.join(folder, name), encoding='utf-8') as file:
                        text = file.read()
                except (FileNotFoundError, PermissionError):
                    continue
                count('export_checks')
                if any(word in text for word in SPOTIFY_WORDS):
                    problem(f'{name} held Spotify data')
                if spotify_since is not None and time.monotonic() - spotify_since > 5 and 'Apple Soak' in text:
                    problem(f'{name} was not blanked for Spotify')

    # ---- measurements, off the interface thread --------------------------------------------------
    samples_file = (out / 'samples.jsonl').open('w', encoding='utf-8')
    reader_lock = threading.Lock()
    db_path = Path(store.path)
    reader = sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True, timeout=5, check_same_thread=False)
    checkpoints = {}

    wal = Path(str(db_path) + '-wal')

    def measure(label=''):
        private, working = soak_ui.memory_mb()
        with reader_lock:
            try:
                rows = reader.execute("SELECT COUNT(*), SUM(status IN ('pending','verifying','queued')), "
                                      "SUM(status='pending'), SUM(status='verifying') FROM song_requests").fetchone()
            except sqlite3.Error as exc:            # the file is being compacted
                rows = (None, None, None, None)
                if 'locked' not in str(exc) and 'busy' not in str(exc):
                    note(f'sample read failed: {exc}')
        looked = time.perf_counter()
        allocated, committed = soak_ui.heap_mb()
        looked = time.perf_counter() - looked
        entry = {'minute': round(minute(), 3), 'tick_clock_ns': time.perf_counter_ns(), 'label': label,
                 'private_mb': round(private, 2), 'working_mb': round(working, 2),
                 'heap_allocated_mb': round(allocated, 2), 'heap_committed_mb': round(committed, 2),
                 'heap_read_ms': round(looked * 1000, 1), 'timer_ms': soak_ui.timer_resolution_ms(),
                 'threads': soak_ui.thread_count(), 'handles': soak_ui.handle_count(), 'cpu_s': round(cpu_seconds(), 3),
                 'wal_kb': round(wal.stat().st_size / 1024) if wal.exists() else 0,
                 'rows': rows[0], 'active': rows[1], 'waiting': rows[2], 'checking': rows[3],
                 'service': 'apple' if apple_now.is_set() else 'spotify'}
        samples_file.write(json.dumps(entry) + '\n')
        samples_file.flush()
        return entry

    samples = []            # (minute, private MB); the rest of each sample is only on disk

    def sampler():
        while not stop.wait(SAMPLE_SECONDS / fast):
            entry = measure()
            samples.append((entry['minute'], entry['private_mb']))
            check_no_double_add()

    idle = []               # CPU over the quiet spells, after their first 20 s

    def shown_song():
        track = window.track
        return None if track is None else (track.provider, track.title, track.artist)

    def idle_watch():
        while not stop.is_set():
            if not quiet.wait(0.5):
                continue
            hidden = not window.isVisible()
            if stop.wait(20.0 / fast):
                return
            c0, t0 = cpu_seconds(), time.monotonic()
            song, changes = shown_song(), 0
            while quiet.is_set() and (not window.isVisible()) == hidden and not stop.wait(0.25):
                before, song = song, shown_song()
                changes += song != before
            wall = time.monotonic() - t0
            if wall > 5 / fast:
                idle.append({'minute': round(minute(), 2), 'service': 'apple' if apple_now.is_set() else 'spotify',
                             'hidden': hidden, 'wall_s': round(wall, 1),
                             'cpu_percent_of_one_core': round((cpu_seconds() - c0) / wall * 100, 2),
                             'song_changes': changes})

    hitches = []
    last_tick = [time.perf_counter_ns()]
    main_id = threading.main_thread().ident

    def watchdog():
        """Where the interface thread was when it stalled for more than 100 ms."""
        seen = 0
        while not stop.wait(0.025):
            stamp = last_tick[0]
            if time.perf_counter_ns() - stamp > 120e6 and stamp != seen:
                seen = stamp
                if len(hitches) < 60:
                    frame = sys._current_frames().get(main_id)
                    stack = [line.replace(str(ROOT) + os.sep, '') for line in traceback.format_stack(frame, limit=10)]
                    hitches.append({'minute': round(minute(), 3), 'stack': stack})
                    del frame
    collections = {0: [0, 0.0], 1: [0, 0.0], 2: [0, 0.0]}
    gc_at = [0]

    def gc_watch(phase, info):
        if phase == 'start':
            gc_at[0] = time.perf_counter_ns()
        else:
            took = (time.perf_counter_ns() - gc_at[0]) / 1e6
            entry = collections[info['generation']]
            entry[0] += 1
            entry[1] = max(entry[1], took)
    gc.callbacks.append(gc_watch)

    # ---- the plan, on the interface thread -------------------------------------------------------
    client_ids = [f'{n:032x}' for n in range(0xa1, 0xa1 + 40)]

    def signed_in():
        return music.account is not None and music.account.connection() == 'connected'

    def sign_in_spotify():
        """A new synthetic login before each Spotify period (each Disconnect and delete removed the last)."""
        music.set_client_id(client_ids[stats['deletes'] % len(client_ids)])
        music.account._sign_in(threading.Event())
        return signed_in()

    plan = {'target': 'apple_music', 'period': 0, 'deleting': False, 'rows_gone': False, 'delete_due': 0,
            'finishing': False, 'spell': '', 'page_at': 0.0, 'done_checkpoints': set(), 'retry_at': 0.0,
            'trip': (-1, 0.0)}
    held = {}
    pages = ('now', 'studio', 'activity', 'stats', 'settings')
    PHASES = {'shown': 1, 'mini': 2, 'micro': 3, 'listen': 4, 'minimised': 5, 'hidden': 6, 'quiet shown': 7,
              'quiet hidden': 8, 'burst': 9}
    phase_now = [1]

    def nothing_of_spotify(after):
        if window.track is not None and getattr(window.track, 'provider', '') == 'spotify':
            problem(f'a Spotify song is still shown after {after}')
        if window.details and window.details.get('provider') == 'spotify':
            problem(f'Spotify details are still held after {after}')

    delete_rows = store.delete_provider

    def delete_provider(provider, before=None):
        """Disconnect and delete may wait for a send first, so the baseline moves where the rows go: inside
        Spindle's exclusive step, where nothing is being sent and no add can land."""
        with counting:
            if plan['deleting']:            # it waited, and more was sent since start_delete() looked
                check_no_double_add()
            n = delete_rows(provider, before=before)
            with api.lock:
                baseline.clear()
                baseline.update(api.landed)
        plan['rows_gone'] = True
        plan['delete_due'] -= 1
        apple_now.set()
        return n
    store.delete_provider = delete_provider

    def delete_refused(said):
        count('deletes_refused')
        note('delete refused: ' + said[:120])
        plan['retry_at'] = time.monotonic() + 3

    def deleted(sentence):
        plan['deleting'] = False
        if not plan['rows_gone']:           # it waited for a send that took too long
            delete_refused(sentence)
            return
        count('deletes')
        note('deleted: ' + sentence[:140])
        with store.lock:
            left = store.conn.execute("SELECT COUNT(*) FROM song_requests WHERE provider='spotify'").fetchone()[0]
        if left:
            problem(f'{left} Spotify requests left after Disconnect and delete')
        for name in (db_path, Path(str(db_path) + '-wal')):
            if name.exists():
                raw = name.read_bytes()
                found = [word for word in SPOTIFY_WORDS if word.encode() in raw]
                if found:
                    problem(f'{name.name} still holds Spotify text after Disconnect and delete ({len(found)} kinds)')
        if still_connected(accounts):
            problem('an account is still connected after Disconnect and delete')
        nothing_of_spotify('Disconnect and delete')

    def start_delete():
        check_no_double_add()
        plan['rows_gone'] = False
        said = music.disconnect_and_delete(on_done=deleted)
        plan['deleting'] = bool(music.waiting) or plan['rows_gone']
        if music.waiting:
            count('deletes_waited')
            note('delete waits: ' + said[:120])
        elif not plan['rows_gone']:
            delete_refused(said)

    def show_spell(name):
        if name == plan['spell']:
            return
        plan['spell'] = name
        with stats_lock:
            stats['spells'][name] = stats['spells'].get(name, 0) + 1
        if window.listen_window is not None and window.listen_window.isVisible() and name != 'listen':
            window.listen_window.close()
        if name == 'mini':
            window.open_mini()
        elif name == 'micro':
            window.open_micro()
        elif name == 'listen':
            window.show_dashboard()
            window.open_listen()
        elif name == 'minimised':
            window.show_dashboard()
            window.showMinimized()
        elif name in ('hidden', 'quiet hidden'):
            for other in (window.mini_window, window.micro_window):
                if other is not None:
                    other.hide()
            window.hide()
        else:
            window.show_dashboard()
            if name == 'quiet shown':
                window.show_page('now')

    def tidy():
        """The streamer: looks at what needs a look, and marks finished songs played."""
        now = time.monotonic()
        for provider in ('spotify', 'apple_music'):
            for request in store.verifying(provider):
                if now - held.setdefault(request.id, now) >= 60 / fast:
                    view = window._view_for(request.id)
                    if view is not None:
                        window.resolve_uncertain(view, request.id)
                        held.pop(request.id, None)
                        count('resolved_by_streamer')
        active = [q for q in store.active('apple_music') if q.status == 'queued']
        for request in active[:max(0, len(active) - 25)]:
            window.resolve(request.id, 'played')

    def switch(want, period):
        """One change of service. The caller ends its pass after it, as after a deletion."""
        back = want == 'spotify' and plan['trip'][0] == period
        if back:
            nothing_of_spotify('a switch to Apple Music')
        ok, why = music.switch_to(want)
        count('switches' if ok else 'switches_refused')
        note(f'to {want}: {why}')
        if not ok:
            plan['retry_at'] = time.monotonic() + 3
            return
        (apple_now.set if want == 'apple_music' else apple_now.clear)()
        if back:
            count('round_trips')
        elif want == 'apple_music' and minute() < args.minutes and period % 2:
            plan['trip'] = (period, minute() + TRIP_MINUTES)

    def step():
        """One pass. A sign-in, a switch, a deletion and a page change each end it: they never share one."""
        now_m = minute()
        now = time.monotonic()
        if device_back[0] and now >= device_back[0]:
            api.device, device_back[0] = True, 0.0
        for point in CHECKPOINTS:
            if now_m >= point and point not in plan['done_checkpoints'] and point <= args.minutes:
                plan['done_checkpoints'].add(point)
                checkpoint_threads[:] = [thread for thread in checkpoint_threads if thread.is_alive()]
                checkpoint_threads.append(threading.Thread(target=take_checkpoint, args=(point,), daemon=True))
                checkpoint_threads[-1].start()
        if plan['deleting']:
            return
        period = int(now_m // PERIOD)
        if period != plan['period'] and period % 2 == 0:
            plan['period'] = period
            plan['delete_due'] += 1                      # a Spotify period just ended
        elif period != plan['period']:
            plan['period'] = period
        over = now_m >= args.minutes
        want = wanted_service(now_m, args.minutes, plan['trip'], music.active, now >= plan['page_at'] - 10 / fast)
        if now >= plan['retry_at']:
            if plan['delete_due']:
                start_delete()
                return
            if over:
                plan['finishing'] = True
                app.quit()
                return
            if music.active != want:
                if want == 'apple_music' or signed_in():
                    switch(want, period)
                elif sign_in_spotify():
                    count('sign_ins')
                    note('signed in to Spotify')
                else:
                    count('switches_refused')
                    note('to spotify: Spotify could not be signed in')
                    plan['retry_at'] = now + 3
                return
        name = spell_at(now_m - period * PERIOD)
        same = name == plan['spell']
        (quiet.set if name.startswith('quiet') else quiet.clear)()
        show_spell(name)
        phase_now[0] = PHASES[name]
        if any(b <= now_m < b + BURST_SECONDS / 60 for b in BURSTS):
            phase_now[0] = PHASES['burst']
        if not quiet.is_set():
            if name == 'shown' and same and now >= plan['page_at']:
                plan['page_at'] = now + max(1.0, 20 / fast)     # tidy() needs the passes between
                window.show_page(pages[stats['pages'] % len(pages)])
                count('pages')
            else:
                tidy()

    trace_state = {'first': None, 'last': None}
    checkpoint_threads = []

    def take_checkpoint(point):
        try:
            entry = measure(f'checkpoint {point:g}')
            if args.trace:
                import tracemalloc
                snapshot = tracemalloc.take_snapshot().filter_traces(
                    (tracemalloc.Filter(False, tracemalloc.__file__), tracemalloc.Filter(False, __file__)))
                stats_now = snapshot.statistics('lineno')
                entry['python_mb'] = round(sum(x.size for x in stats_now) / 1048576, 2)
                kinds = {}
                for obj in gc.get_objects():
                    if isinstance(obj, QObject):
                        kinds[type(obj).__name__] = kinds.get(type(obj).__name__, 0) + 1
                entry['qobjects_owned_by_python'] = sum(kinds.values())
                entry['qobject_kinds'] = dict(sorted(kinds.items(), key=lambda kv: -kv[1])[:15])
                if point == 60 or (trace_state['first'] is None and point > 0):
                    trace_state['first'] = (point, snapshot)
                elif trace_state['first'] is not None:
                    top = snapshot.compare_to(trace_state['first'][1], 'lineno')[:20]
                    entry['tracemalloc_top20_since'] = trace_state['first'][0]
                    entry['tracemalloc_top20'] = [
                        {'where': str(x.traceback[0]).replace(str(ROOT) + os.sep, '').replace(sys.prefix, '<python>'),
                         'size_diff_kb': round(x.size_diff / 1024, 1), 'count_diff': x.count_diff} for x in top]
            checkpoints[f'{point:g}'] = entry
            record.soon()
        except Exception:
            counters.exception('checkpoint: ' + traceback.format_exc())

    def tick():
        now = time.perf_counter_ns()
        last_tick[0] = now
        record.tick(now, phase_now[0])

    stop_file = Path(args.stop) if args.stop else out / 'STOP'
    stopped_early = [False]

    def interrupted(*_):                # Ctrl+C, Ctrl+Break: end in order, and say so
        stopped_early[0] = True
    for name in ('SIGINT', 'SIGBREAK'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupted)

    def watch_stop():
        if stopped_early[0] or stop_file.exists():
            stopped_early[0] = True
            app.quit()

    def collected():
        """Everything the run knows by itself: saved as it goes, and part of the finished summary."""
        with stats_lock:
            workload = {**stats, 'spells': dict(stats['spells']), 'faults': dict(stats['faults'])}
            told = dict(sorted(refusals.items(), key=lambda kv: -kv[1]))
        return {
            'ran_minutes': round(minute(), 2), 'problems': list(problems), 'exceptions': counters.exceptions[:20],
            'exception_count': len(counters.exceptions), 'network_attempts': counters.network_blocked,
            'network_stacks': counters.network_stacks[:], 'qt_messages': dict(counters.qt),
            'workload': workload, 'refusals': told,
            'apple_bridge': {'calls': bridge.calls, 'verified': bridge.verified, 'uncertain': bridge.unclear,
                             'refused': bridge.refused},
            'spotify': {'adds_landed': api.adds, 'calls': dict(api.calls),
                        'calls_already_under_way_at_a_429': api.crossed_calls},
            'twitch_rewards': {'writes': twitch.writes, 'reads': twitch.reads, 'changed': len(twitch.applied),
                               'changed_twice': sum(len(v) > 1 for v in list(twitch.applied.values()))},
            'status_lines': dict(statuses),
            'blocklist': {'rules': args.rules, 'loaded': loaded, 'write_seconds': round(rules_seconds, 2),
                          'miss_lookup_us': round(match_us, 2)},
            'chat_command_ms': {k: spread(v[:]) for k, v in chat_ms.items()},
            'stalls': hitches[:],
            'garbage_collection': {f'gen{k}': {'runs': v[0], 'longest_ms': round(v[1], 1)}
                                   for k, v in collections.items()},
            'idle_spells': idle[:], 'start': baseline_entry, 'checkpoints': dict(checkpoints), 'events': events[:]}

    window.auto_queue.start()
    began, began_ns = time.monotonic(), time.perf_counter_ns()
    record.about.update(spindle_version=__version__,
                        started_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'))
    baseline_entry = measure('start')
    record.collected = collected
    record.try_save()
    timers = []
    for interval, slot, kind in ((TICK_MS, tick, Qt.TimerType.PreciseTimer), (500, step, Qt.TimerType.CoarseTimer),
                                 (1000, watch_stop, Qt.TimerType.CoarseTimer)):
        timer = QTimer(interval=interval)
        timer.setTimerType(kind)
        timer.timeout.connect(slot)
        timer.start()
        timers.append(timer)
    feeds = [guarded(name, work) for name, work in (
        ('soak-chat', chat_feed), ('soak-spotify-player', spotify_player), ('soak-apple-player', apple_player),
        ('soak-faults', fault_feed), ('soak-points', points_feed), ('soak-export', export_watch),
        ('soak-metrics', sampler), ('soak-idle', idle_watch), ('soak-watchdog', watchdog),
        ('soak-record', lambda: record.pump(stop)))]
    for thread in feeds:
        thread.start()
    app.exec()

    # ---- the end ---------------------------------------------------------------------------------
    ran_minutes = minute()
    stop.set()
    for timer in timers:
        timer.stop()
    record.soon()                       # its thread is waiting for the next pass
    for threads, seconds in ((feeds, 15), (checkpoint_threads, 120)):       # a trace snapshot takes a while
        for thread in threads:
            thread.join(seconds)
            if thread.is_alive():       # it stopped working at some point, so what it checks was not checked
                problem(f'{thread.name} did not end within {seconds} s')
    record.try_save()                   # all of it is on disk before anything below can go wrong
    gc.callbacks.remove(gc_watch)
    check_no_double_add()
    final = measure('end')
    window.close()
    app.processEvents()
    folder = export_dir / 'Spindle export'
    not_exercised = []
    for name in ('now_playing.txt', 'queue.txt', 'requester.txt'):
        text = settled_text(folder / name)
        if text is None:
            not_exercised.append(f'{name} after closing: it could not be read')
        elif text.strip():
            problem(f'{name} was not blanked when Spindle closed')
    samples_file.close()
    with (out / 'samples.jsonl').open(encoding='utf-8') as lines:       # without the start, end and checkpoints
        whole = [sample for sample in map(json.loads, lines) if not sample['label']]

    stamps, phases = record.read_back()
    late, corrected, missed = lateness(stamps)
    by_phase = {}
    names = {v: k for k, v in PHASES.items()}
    for value, phase in zip(late, phases[1:]):
        by_phase.setdefault(names.get(phase, '?'), []).append(value)
    by_hour = {}
    for value, stamp in zip(late, stamps[1:]):
        by_hour.setdefault(f'hour {int((stamp - began_ns) / 3600e9 * fast) + 1}', []).append(value)
    with store.lock:
        states = [dict(zip(('provider', 'status', 'outcome', 'count'), row)) for row in store.conn.execute(
            'SELECT provider, status, delivery_outcome, COUNT(*) FROM song_requests GROUP BY 1, 2, 3')]
        ledger = [dict(zip(('intake', 'points', 'count'), row)) for row in store.conn.execute(
            'SELECT intake, points, COUNT(*) FROM reward_redemptions GROUP BY 1, 2')]
        twice = store.conn.execute(
            'SELECT COUNT(*) FROM (SELECT request_id FROM reward_redemptions WHERE request_id IS NOT NULL '
            'GROUP BY request_id HAVING COUNT(*) > 1)').fetchone()[0]
    if twice:
        problem(f'{twice} requests are tied to more than one redemption')

    # A check that had nothing to look at proves nothing, so the run does not count as finished.
    exercised = {'chat requests': stats['song_requests'], 'redemptions': stats['redemptions'],
                 'reward decisions': twitch.writes, 'adds to Apple Music': bridge.calls,
                 'looks for a double add': stats['double_add_checks'], 'reads of the exported files':
                 stats['export_checks'], 'interface ticks': len(late), 'samples': len(samples)}
    if args.minutes > PERIOD:
        exercised.update({'adds to Spotify': api.adds, 'Disconnect and delete': stats['deletes']})
    if args.minutes > PERIOD + TRIP_START[1] + TRIP_MINUTES:
        exercised['a plain switch to Apple Music and back'] = stats['round_trips']
    not_exercised += [name for name, times in exercised.items() if not times]
    not_exercised += [f'checkpoint {point:g}' for point in CHECKPOINTS
                      if point <= args.minutes and f'{point:g}' not in checkpoints]
    if record.lost:
        not_exercised.append(f'{record.lost} interface ticks: there was no room left for them')
    complete = not stopped_early[0] and plan['finishing'] and ran_minutes >= args.minutes and not not_exercised
    private = sorted(mb for _, mb in samples)

    def at(point, key):
        return checkpoints.get(f'{point:g}', {}).get(key)

    def change(key):
        a, b = at(60, key), at(240, key)
        return None if a is None or b is None else round(b - a, 2)
    idle_by = {}
    for spell in idle:
        idle_by.setdefault(f"{spell['service']} {'hidden' if spell['hidden'] else 'shown'}", []).append(
            spell['cpu_percent_of_one_core'])
    late_all = spread(late) or {}
    targets = {
        'private_mb_offscreen_max_120': {'value': private[-1] if private else None},
        'private_growth_hour1_to_4_max_3_mb': {'value': change('private_mb')},
        'private_slope_after_hour_1_mb_per_h': {'value': slope_per_hour([x for x in samples if x[0] >= 60])},
        'late_p99_max_30_ms': {'value': late_all.get('p99')},
        'late_max_100_ms': {'value': late_all.get('max')},
        'threads_change_hour1_to_4_within_2': {'value': change('threads')},
        'handles_change_hour1_to_4_within_30': {'value': change('handles')},
        'idle_cpu_apple_max_4_percent': {'value': max(idle_by.get('apple shown', []), default=None)},
        'idle_cpu_spotify_max_2_percent': {'value': max(idle_by.get('spotify shown', []), default=None)},
    }
    limits = {'private_mb_offscreen_max_120': 120, 'private_growth_hour1_to_4_max_3_mb': 3, 'late_p99_max_30_ms': 30,
              'late_max_100_ms': 100, 'idle_cpu_apple_max_4_percent': 4, 'idle_cpu_spotify_max_2_percent': 2}
    for name, entry in targets.items():
        value = entry['value']
        if value is None:
            entry['result'] = 'not measured'
        elif name in limits:
            entry['result'] = 'met' if value <= limits[name] else 'MISSED'
        elif name.startswith('threads'):
            entry['result'] = 'met' if abs(value) <= 2 else 'MISSED'
        elif name.startswith('handles'):
            entry['result'] = 'met' if abs(value) <= 30 else 'MISSED'
        else:
            entry['result'] = 'report only (investigate above 1.5)'
    correctness = {
        'problems': len(problems), 'exceptions': len(counters.exceptions), 'network_attempts': counters.network_blocked,
        'spotify_calls_during_retry_after': api.early_calls, 'twitch_calls_during_rate_limit': twitch.early,
        'requests_tied_to_two_redemptions': twice}
    correct = not any(correctness.values())
    source = still(ROOT, record.about['source'])
    verdict, code = judge(complete, correct, source)
    summary = {
        **record.about, 'source': source, 'verdict': verdict, **collected(), 'ran_minutes': round(ran_minutes, 2),
        'complete': complete, 'stopped_early': stopped_early[0], 'not_exercised': not_exercised,
        'correctness': correctness, 'targets': targets, 'gpu': 'not measured: offscreen rendering uses no GPU',
        'private_mb': {'samples': len(private), 'median': percentile(private, 50),
                       'peak': private[-1] if private else None},
        'threads_and_handles_by_phase': {'method': 'for each hour [lowest, middle, highest]; the change is the middle '
                                                   'one against the same minutes of the hour before; report only',
                                         **{key: by_plan_phase(whole, key) for key in ('threads', 'handles')}},
        'requests_by_state': states, 'redemptions_by_state': ledger,
        'interface_late_ms': {
            'method': 'gap between ticks minus 20 ms; corrected adds back the ticks a stall swallowed',
            'all': late_all, 'corrected': spread(corrected), 'missed_intervals': missed,
            'over_50_ms': sum(v > 50 for v in late), 'over_100_ms': sum(v > 100 for v in late),
            'by_phase': {k: spread(v) for k, v in sorted(by_phase.items())},
            'by_hour': {k: spread(v) for k, v in sorted(by_hour.items())}},
        'idle_cpu_percent_of_one_core': {k: spread(v) for k, v in idle_by.items()}, 'end': final,
        'recording': {'ticks_not_kept': record.lost, 'ticks_in_memory': record.room,
                      'longest_pass_ms': round(record.longest_pass_ms, 1)}}
    record.finish(summary)
    record.close()
    shutil.rmtree(data, ignore_errors=True)
    print(verdict, json.dumps({'source': source, 'heap': record.about['heap'], 'not_exercised': not_exercised,
                               'correctness': correctness,
                               'targets': targets}, indent=1), flush=True)
    return code


if __name__ == '__main__':
    main()
