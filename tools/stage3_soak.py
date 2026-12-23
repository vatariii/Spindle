"""The Stage 3 qualification run (Q6): four hours, one process, both services, offscreen and offline.
Developers only; never part of a packaged build.

    python tools/stage3_soak.py OUT_DIR [--minutes 240] [--seed 20261223] [--rules 5000]
                                        [--fast 1] [--trace] [--stop FILE]

Runs Spindle's real window, request engine, delivery worker, Spotify playback monitor, Channel
Points ledger and local export from this source tree. Apple Music is a fake bridge and a scripted
song feed; Spotify is tools/spotify_sim.py; Twitch is a fake client. LOCALAPPDATA points at a new
folder under OUT_DIR, sign-ins live in memory, and every outbound connection is refused and counted.

The plan, in minutes (``--fast N`` divides every interval by N, for short checks of the harness only):
- 0-30 Apple Music, 30-60 Spotify, and so on. Spotify ends each hour with "Disconnect and delete"
  (the last one at the end of the run) and is signed in again, with a new synthetic login, before
  its next period.
- one chat message every 12 s, except in two quiet spells of two minutes per period (13-15 with the
  window shown, 15-17 with it hidden), where idle CPU is measured. Three bursts of 60 s at 5 commands
  a second start at minutes 45, 105 and 195.
- pages change every 20 s; Mini, Micro, Listen, minimised and hidden each get a spell per period.
- moderators block and unblock while 5,000 rules are loaded; local export runs in Apple periods.
- faults: 401, 429 with Retry-After, 503, no device, a lost answer after a write, failed reads, late
  covers; for Channel Points 429, an unclear answer after the change landed, and a lost connection.

What is recorded:
- ticks.bin: the monotonic time (ns) of every 20 ms interface tick, raw, with the plan phase beside
  it (phases.bin). How late a tick is: the gap since the previous tick minus 20 ms, as in the Stage 2
  report. A stall also swallows the ticks that should have fired during it, so the "corrected"
  percentiles add those back (a 100 ms stall counts as ticks 80, 60, 40 and 20 ms late).
  Percentiles are nearest-rank over all values.
- samples.jsonl: every 30 s from a separate thread: private bytes, working set, threads, handles,
  write-ahead log size, queue depth, CPU seconds.
- summary.json: checkpoints at 0, 30, 60, 120, 180 and 240 minutes (60 to 240 fall at the same point
  of the plan: the end of a Spotify period, before the deletion), counts, checks and the verdicts.

``--trace`` runs the same plan with tracemalloc and Qt object counts. Both change memory use and
timing, so its figures are never used for the targets: run it as a second process.

Exit code: 0 when the run is complete and every correctness check holds (the targets are reported
separately), 1 for a failed check, 3 for a run that stopped early or did not finish its plan.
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
import sqlite3
import sys
import threading
import time
import traceback
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

import soak_ui  # noqa: E402  (process metrics and the network and exception guards)
import spotify_sim  # noqa: E402

TICK_MS = 20
PERIOD = 30.0                       # minutes on one service
MESSAGE_EVERY = 12.0                # seconds
BURSTS = (45.0, 105.0, 195.0)       # minutes
BURST_SECONDS, BURST_RATE = 60.0, 5.0
QUIET_SHOWN, QUIET_HIDDEN = (13.0, 15.0), (15.0, 17.0)          # minutes into a period
SPELLS = ((5.0, 7.0, 'mini'), (7.0, 9.0, 'micro'), (9.0, 11.0, 'listen'), (17.0, 20.0, 'minimised'),
          (20.0, 23.0, 'hidden'))
CHECKPOINTS = (0.0, 30.0, 60.0, 120.0, 180.0, 240.0)
SAMPLE_SECONDS = 30.0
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
    try:
        code = run(args, out, data)
    except BaseException:
        text = traceback.format_exc()
        (out / 'crash.txt').write_text(text, encoding='utf-8')
        print(text, flush=True)
        os._exit(3)
    finally:
        sys.stdout.flush()
    os._exit(code)                  # daemon threads of the app are still alive, as when it closes


def run(args, out: Path, data: Path) -> int:
    counters = soak_ui.Counters()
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
    total_s = args.minutes * 60 / fast
    # Raw ticks go into memory reserved now, so recording them can never look like growth.
    room = int(total_s * 1000 / TICK_MS * 1.2) + 2000
    ticks = array.array('q', bytes(8 * room))
    phases = array.array('B', bytes(room))
    used = [0]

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

    problems, problem_lock = [], threading.Lock()
    events = []

    def minute():
        return (time.monotonic() - began) / 60 * fast

    def problem(text):
        with problem_lock:
            if len(problems) < 200:
                problems.append(f'{minute():.2f}: {text}')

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
    accounts = []

    def make_account(client_id, on_change):
        account, _ = spotify_sim.account(api=api, client_id=client_id, on_change=on_change)
        account.client.sleep = time.sleep                   # real waits, as in the app
        accounts.append(account)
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
                if roll < 0.92:
                    self.verified += 1
                    self.may_have_landed[track.track_id] = self.may_have_landed.get(track.track_id, 0) + 1
                    return Delivery(True, 'Verified title and artist in Apple Music Playing Next (soak).')
                if roll < 0.96:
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

    # ---- the blocklist -------------------------------------------------------------------------
    t0 = time.perf_counter()
    for i in range(args.rules):
        if i % 2:
            window.blocklist.add('viewer', f'blocked_viewer_{i}', key=f'bv-{i}', added_by='soak')
        else:
            window.blocklist.add('song', f'Unrequested {i} by Nobody {i}', title=f'Unrequested {i}',
                                 artist=f'Nobody {i}', added_by='soak')
    rules_seconds = time.perf_counter() - t0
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
             'redemptions_replayed': 0, 'songs_played': 0, 'resolved_by_streamer': 0, 'switches': 0,
             'switches_refused': 0, 'deletes': 0, 'deletes_refused': 0, 'double_add_checks': 0,
             'export_checks': 0, 'pages': 0, 'spells': {}, 'faults': {}}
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
            # A send that is still under way may have landed before its outcome is recorded: it counts.
            tried = {}
            for provider, tid, n in store.conn.execute(
                    "SELECT provider, track_id, COUNT(*) FROM song_requests WHERE delivery_outcome IN ('confirmed','accepted',"
                    "'uncertain') OR status='verifying' GROUP BY 1, 2").fetchall():
                tried[provider, tid] = n
            with api.lock:
                landed = {k: v - baseline.get(k, 0) for k, v in api.landed.items()}
            with bridge.lock:
                apple = dict(bridge.may_have_landed)
        count('double_add_checks')
        for tid, n in landed.items():
            if n > tried.get(('spotify', tid), 0):
                problem(f'Spotify {tid}: {n} adds landed for {tried.get(("spotify", tid), 0)} requests that were sent')
        for tid, n in apple.items():
            if n > tried.get(('apple_music', tid), 0):
                problem(f'Apple Music {tid}: {n} adds for {tried.get(("apple_music", tid), 0)} requests that were sent')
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
            api.advance(int((now - last) * 1000 * 3 * fast))        # three times normal speed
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
                    text = (folder / name).read_text(encoding='utf-8')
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
        wal = Path(str(db_path) + '-wal')
        entry = {'minute': round(minute(), 3), 'mono_ns': time.monotonic_ns(), 'label': label,
                 'private_mb': round(private, 2), 'working_mb': round(working, 2), 'threads': soak_ui.thread_count(),
                 'handles': soak_ui.handle_count(), 'cpu_s': round(cpu_seconds(), 3),
                 'wal_kb': round(wal.stat().st_size / 1024) if wal.exists() else 0,
                 'rows': rows[0], 'active': rows[1], 'waiting': rows[2], 'checking': rows[3],
                 'service': 'apple' if apple_now.is_set() else 'spotify'}
        samples_file.write(json.dumps(entry) + '\n')
        samples_file.flush()
        return entry

    samples = []

    def sampler():
        while not stop.wait(SAMPLE_SECONDS / fast):
            samples.append(measure())
            check_no_double_add()

    idle = []               # CPU over the quiet spells, after their first 20 s

    def idle_watch():
        while not stop.is_set():
            if not quiet.wait(0.5):
                continue
            hidden = not window.isVisible()
            if stop.wait(20.0 / fast):
                return
            c0, t0 = cpu_seconds(), time.monotonic()
            while quiet.is_set() and (not window.isVisible()) == hidden and not stop.wait(0.25):
                pass
            wall = time.monotonic() - t0
            if wall > 5 / fast:
                idle.append({'minute': round(minute(), 2), 'service': 'apple' if apple_now.is_set() else 'spotify',
                             'hidden': hidden, 'wall_s': round(wall, 1),
                             'cpu_percent_of_one_core': round((cpu_seconds() - c0) / wall * 100, 2)})

    hitches = []
    last_tick = [time.monotonic_ns()]
    main_id = threading.main_thread().ident

    def watchdog():
        """Where the interface thread was when it stalled for more than 100 ms."""
        seen = 0
        while not stop.wait(0.025):
            stamp = last_tick[0]
            if time.monotonic_ns() - stamp > 120e6 and stamp != seen:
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

    def sign_in_spotify():
        """A new synthetic login before each Spotify period (each Disconnect and delete removed the last)."""
        account = music.account
        if account is None or account.connection() != 'connected':
            music.set_client_id(client_ids[stats['deletes'] % len(client_ids)])
            accounts[-1]._sign_in(threading.Event())
        return music.account is not None and music.account.connection() == 'connected'

    plan = {'target': 'apple_music', 'period': 0, 'deleting': False, 'delete_due': 0, 'finishing': False,
            'spell': '', 'page_at': 0.0, 'done_checkpoints': set(), 'retry_at': 0.0}
    held = {}
    pages = ('now', 'studio', 'activity', 'stats', 'settings')
    PHASES = {'shown': 1, 'mini': 2, 'micro': 3, 'listen': 4, 'minimised': 5, 'hidden': 6, 'quiet shown': 7,
              'quiet hidden': 8, 'burst': 9}
    phase_now = [1]

    def deleted(sentence):
        plan['deleting'] = False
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
        if any(account.client is not None and account.connection() == 'connected' for account in accounts):
            problem('an account is still connected after Disconnect and delete')
        if window.track is not None and getattr(window.track, 'provider', '') == 'spotify':
            problem('a Spotify song is still shown after Disconnect and delete')
        if window.details and window.details.get('provider') == 'spotify':
            problem('Spotify details are still held after Disconnect and delete')

    def start_delete():
        check_no_double_add()
        with counting:
            said = music.disconnect_and_delete(on_done=deleted)
            going = said.startswith('Signed out') or 'account' in said and music.active == 'apple_music'
            if going:
                with api.lock:
                    baseline.clear()
                    baseline.update(api.landed)
        if going:
            plan['deleting'] = True
            plan['delete_due'] -= 1
            apple_now.set()
        else:
            count('deletes_refused')
            note('delete refused: ' + said[:120])
            plan['retry_at'] = time.monotonic() + 3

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

    def step():
        now_m = minute()
        now = time.monotonic()
        if device_back[0] and now >= device_back[0]:
            api.device, device_back[0] = True, 0.0
        for point in CHECKPOINTS:
            if now_m >= point and point not in plan['done_checkpoints'] and point <= args.minutes:
                plan['done_checkpoints'].add(point)
                threading.Thread(target=take_checkpoint, args=(point,), daemon=True).start()
        if plan['deleting']:
            return
        period = int(now_m // PERIOD)
        if period != plan['period'] and period % 2 == 0:
            plan['period'] = period
            plan['delete_due'] += 1                      # a Spotify period just ended
        elif period != plan['period']:
            plan['period'] = period
        over = now_m >= args.minutes
        want = 'apple_music' if over or period % 2 == 0 else 'spotify'
        if now >= plan['retry_at']:
            if plan['delete_due']:
                start_delete()
                return
            if over:
                plan['finishing'] = True
                app.quit()
                return
            if music.active != want:
                ok, why = (False, 'Spotify could not be signed in') if want == 'spotify' and not sign_in_spotify() \
                    else music.switch_to(want)
                count('switches' if ok else 'switches_refused')
                note(f'to {want}: {why}')
                if ok:
                    (apple_now.set if want == 'apple_music' else apple_now.clear)()
                else:
                    plan['retry_at'] = now + 3
        inside = now_m - period * PERIOD
        name = 'shown'
        if QUIET_SHOWN[0] <= inside < QUIET_SHOWN[1]:
            name = 'quiet shown'
        elif QUIET_HIDDEN[0] <= inside < QUIET_HIDDEN[1]:
            name = 'quiet hidden'
        else:
            for start, finish, spell in SPELLS:
                if start <= inside < finish:
                    name = spell
        (quiet.set if name.startswith('quiet') else quiet.clear)()
        show_spell(name)
        phase_now[0] = PHASES[name]
        if any(b <= now_m < b + BURST_SECONDS / 60 for b in BURSTS):
            phase_now[0] = PHASES['burst']
        if not quiet.is_set():
            if name == 'shown' and now >= plan['page_at']:
                plan['page_at'] = now + 20 / fast
                window.show_page(pages[stats['pages'] % len(pages)])
                count('pages')
            tidy()

    trace_state = {'first': None, 'last': None}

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
        except Exception:
            counters.exception('checkpoint: ' + traceback.format_exc())

    def tick():
        now = time.monotonic_ns()
        last_tick[0] = now
        n = used[0]
        if n < room:
            ticks[n] = now
            phases[n] = phase_now[0]
            used[0] = n + 1

    stop_file = Path(args.stop) if args.stop else out / 'STOP'
    stopped_early = [False]

    def watch_stop():
        if stop_file.exists():
            stopped_early[0] = True
            app.quit()

    window.auto_queue.start()
    began = time.monotonic()
    baseline_entry = measure('start')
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
        ('soak-metrics', sampler), ('soak-idle', idle_watch), ('soak-watchdog', watchdog))]
    for thread in feeds:
        thread.start()
    app.exec()

    # ---- the end ---------------------------------------------------------------------------------
    ran_minutes = minute()
    stop.set()
    for timer in timers:
        timer.stop()
    for thread in feeds:
        thread.join(15)
    gc.callbacks.remove(gc_watch)
    check_no_double_add()
    final = measure('end')
    window.close()
    app.processEvents()
    folder = export_dir / 'Spindle export'
    for name in ('now_playing.txt', 'queue.txt'):
        path = folder / name
        if path.exists() and path.read_text(encoding='utf-8').strip():
            problem(f'{name} was not blanked when Spindle closed')
    n = used[0]
    (out / 'ticks.bin').write_bytes(ticks[:n].tobytes())
    (out / 'phases.bin').write_bytes(phases[:n].tobytes())
    samples_file.close()

    stamps = ticks[:n]
    late, corrected, missed = lateness(stamps)
    by_phase = {}
    names = {v: k for k, v in PHASES.items()}
    for value, phase in zip(late, phases[1:n]):
        by_phase.setdefault(names.get(phase, '?'), []).append(value)
    by_hour = {}
    for value, stamp in zip(late, stamps[1:]):
        by_hour.setdefault(f'hour {int((stamp / 1e9 - began) / 3600 * fast) + 1}', []).append(value)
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

    complete = not stopped_early[0] and plan['finishing'] and ran_minutes >= args.minutes
    after_hour = [x for x in samples if x['minute'] >= 60]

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
        'private_mb_offscreen_max_120': {'value': max((x['private_mb'] for x in samples), default=None)},
        'private_growth_hour1_to_4_max_3_mb': {'value': change('private_mb')},
        'private_slope_after_hour_1_mb_per_h': {'value': slope_per_hour([(x['minute'], x['private_mb'])
                                                                         for x in after_hour])},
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
    summary = {
        'kind': 'trace run: not for the targets' if args.trace else 'measured run',
        'source_only': 'Runs this source tree, not the packaged Spindle.exe.',
        'spindle_version': __version__, 'python': platform.python_version(), 'windows': platform.version(),
        'cpu': platform.processor(), 'logical_processors': os.cpu_count(), 'heap': soak_ui.heap_kind(),
        'seed': args.seed, 'fast': fast, 'planned_minutes': args.minutes, 'ran_minutes': round(ran_minutes, 2),
        'started_utc': datetime.fromtimestamp(time.time() - (time.monotonic() - began), timezone.utc)
        .isoformat(timespec='seconds'),
        'complete': complete, 'stopped_early': stopped_early[0],
        'correctness': correctness, 'targets': targets, 'gpu': 'not measured: offscreen rendering uses no GPU',
        'problems': problems, 'exceptions': counters.exceptions[:20], 'network_stacks': counters.network_stacks,
        'qt_messages': counters.qt,
        'workload': stats, 'refusals': dict(sorted(refusals.items(), key=lambda kv: -kv[1])),
        'apple_bridge': {'calls': bridge.calls, 'verified': bridge.verified, 'uncertain': bridge.unclear,
                         'refused': bridge.refused},
        'spotify': {'adds_landed': api.adds, 'calls': api.calls},
        'twitch_rewards': {'writes': twitch.writes, 'reads': twitch.reads, 'changed': len(twitch.applied),
                           'changed_twice': sum(len(v) > 1 for v in twitch.applied.values())},
        'requests_by_state': states, 'redemptions_by_state': ledger, 'status_lines': statuses,
        'blocklist': {'rules': args.rules, 'load_seconds': round(rules_seconds, 2),
                      'miss_lookup_us': round(match_us, 2)},
        'chat_command_ms': {k: spread(v) for k, v in chat_ms.items()},
        'interface_late_ms': {
            'method': 'gap between ticks minus 20 ms; corrected adds back the ticks a stall swallowed',
            'all': late_all, 'corrected': spread(corrected), 'missed_intervals': missed,
            'over_50_ms': sum(v > 50 for v in late), 'over_100_ms': sum(v > 100 for v in late),
            'by_phase': {k: spread(v) for k, v in sorted(by_phase.items())},
            'by_hour': {k: spread(v) for k, v in sorted(by_hour.items())}},
        'stalls': hitches, 'garbage_collection': {f'gen{k}': {'runs': v[0], 'longest_ms': round(v[1], 1)}
                                                  for k, v in collections.items()},
        'idle_cpu_percent_of_one_core': {k: spread(v) for k, v in idle_by.items()}, 'idle_spells': idle,
        'start': baseline_entry, 'checkpoints': checkpoints, 'end': final, 'events': events}
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, default=str), encoding='utf-8')
    shutil.rmtree(data, ignore_errors=True)
    correct = not any(correctness.values())
    verdict = ('INCOMPLETE' if not complete else 'CORRECT' if correct else 'FAILED')
    print(verdict, json.dumps({'correctness': correctness, 'targets': targets}, indent=1), flush=True)
    return 3 if not complete else 0 if correct else 1


if __name__ == '__main__':
    main()
