"""The Spotify soak: Spindle's real window, request engine, delivery worker and playback monitor,
with Spotify replaced by the local simulator (tools/spotify_sim.py). Offscreen, isolated, offline.
Developers only.

    python tools/spotify_soak.py --minutes 150 --out DIR [--warmup 15] [--seed 7] [--stop FILE]

What runs, for the whole time:
- chat: invented viewers send !sr (names and Spotify links), !queue, !song and !unrequest from a
  background thread, as the Twitch connection does;
- the simulated player plays at three times normal speed, so requests keep draining;
- the real delivery worker adds requests to the simulated Spotify queue, and the real playback
  monitor reads playback every few seconds;
- faults, about every two minutes: a rate limit, a lost answer after an add, a server error, no
  active device for a minute, an expired sign-in, a failed read, now and then the quota;
- every 30 minutes the streamer switches to Apple Music (a fake Apple Music, nothing reaches the
  real app) for five minutes and back; every 60 minutes "Disconnect and delete", then sign in again.

What it checks:
- nothing is ever added twice: for every song, the adds that landed in the simulator never exceed
  the requests for it that Spindle recorded as sent;
- no Web API call arrives while Spotify has asked Spindle to wait;
- no outbound network connection, no unhandled exception;
- every Spotify request is gone after each Disconnect and delete;
- memory, threads, handles and interface responsiveness over time (samples.jsonl, summary.json). The
  interface tick is timed with time.perf_counter; until 23 December 2026 it was time.monotonic, which
  steps by about 15.6 ms on Windows, so older lateness figures are only that exact.

Verdict and exit code: PASS 0 (every check ran and holds, and app.py and spindle/ were those of the
commit named in summary.json), FAIL 1 (a check failed, even if the run was then stopped), INCOMPLETE 3
(stopped early, or a check had nothing to look at: "not_exercised"), CHANGED TREE 4 (as PASS, but the
app's files were not those of the commit).

Safety: LOCALAPPDATA points at a fresh folder under --out (the real data folder is never opened);
Twitch is never started; Apple Music is a fake bridge and a fake catalog; outbound connections are
refused; rendering is offscreen. Creating the --stop file ends the run at its next step.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import statistics
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

import soak_ui  # noqa: E402  (process metrics and the network and exception guards)
import spotify_sim  # noqa: E402
from source_state import judge, source_state, still  # noqa: E402

PLAY_SPEED = 3                  # simulated playback runs this many times faster than real time
CHAT_SECONDS = (25, 70)         # a chat line every 25 to 70 s
FAULT_SECONDS = (90, 150)
SWITCH_EVERY = 30 * 60
APPLE_FOR = 5 * 60
DELETE_EVERY = 60 * 60
SAMPLE_SECONDS = 30
TICK_MS = 100
VIEWERS = [f'viewer{n:02d}' for n in range(1, 41)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--minutes', type=float, required=True)
    ap.add_argument('--warmup', type=float, default=15)
    ap.add_argument('--out', required=True)
    ap.add_argument('--stop', default='')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--fast', type=float, default=1.0,
                    help='divide the chat, fault, switch and delete intervals by this (short checks only)')
    args = ap.parse_args()
    global CHAT_SECONDS, FAULT_SECONDS, SWITCH_EVERY, APPLE_FOR, DELETE_EVERY
    if args.fast != 1.0:
        CHAT_SECONDS = tuple(x / args.fast for x in CHAT_SECONDS)
        FAULT_SECONDS = tuple(x / args.fast for x in FAULT_SECONDS)
        SWITCH_EVERY, APPLE_FOR, DELETE_EVERY = (x / args.fast for x in (SWITCH_EVERY, APPLE_FOR, DELETE_EVERY))
    spotify_sim.refuse_if_frozen()
    out = Path(args.out)
    if (out / 'summary.json').exists():     # if this run broke, that one would read as its result
        raise SystemExit(f'{out} holds the result of an earlier run: choose a new folder.')
    out.mkdir(parents=True, exist_ok=True)
    source = source_state(ROOT)
    data = out / 'data'
    if data.exists():
        shutil.rmtree(data)
    data.mkdir()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['LOCALAPPDATA'] = str(data)
    counters = soak_ui.Counters()
    soak_ui.guard_network(counters)
    soak_ui.guard_exceptions(counters)
    rng = random.Random(args.seed)
    stop_file = Path(args.stop) if args.stop else out / 'STOP'
    began = time.monotonic()
    end = began + args.minutes * 60
    warm = began + args.warmup * 60
    events = []

    def note(what):
        events.append((round((time.monotonic() - began) / 60, 2), what))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle import ui
    from spindle.catalog import CatalogError
    from spindle.gui import fonts
    from spindle.gui.prefs import UiPrefs
    from spindle.media_monitor import PlaybackMonitor
    from spindle.models import Track
    from spindle.native_queue import Delivery
    from spindle.providers.session import ProviderSession
    from spindle.queue_store import QueueStore
    from spindle.settings import data_dir
    UiPrefs(artwork_notice_seen=True, reduce_motion='off').save()
    fonts.load_fonts()
    app.setFont(fonts.font('body'))

    api = spotify_sim.FakeSpotifyAPI()
    accounts = []

    def make_account(client_id, on_change):
        acct, _ = spotify_sim.account(api=api, client_id=client_id, on_change=on_change)
        acct.client.sleep = time.sleep            # real waits, as in the app
        accounts.append(acct)
        return acct

    apple_songs = [Track(f'Apple Soak {n}', 'Soak Artist', 'Soak Album', 200000, str(920000 + n),
                         f'https://music.apple.com/us/song/soak/{920000 + n}') for n in range(1, 13)]

    class AppleCatalog:
        def best(self, query, prefer_clean=False):
            q = query.casefold()
            for song in sorted(apple_songs, key=lambda s: -len(s.title)):
                if q.startswith(song.title.casefold()):
                    return song
            raise CatalogError('I could not find that song.')

        def is_link(self, text):
            return False

    class AppleBridge:
        background_alpha = False
        allow_focus_handoff = False
        protect_foreground = True
        calls = 0

        def enqueue(self, track, first_request=False):
            AppleBridge.calls += 1
            return Delivery(True, 'Verified in Apple Music Playing Next (soak test).')

        def check_present(self, track):
            return Delivery(False, 'Not visible (soak test).')

        def shutdown(self):
            pass

    class SilentApple:
        async def run(self):
            pass

        def stop(self):
            pass

    bridge = AppleBridge()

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
    window.thumbs.enabled = False
    window.resize(1280, 800)
    window.show()
    window.settings.native_queue_enabled = True
    window.settings.cooldown_seconds = 0
    window.settings.max_per_viewer = 3
    music = window.music
    statuses = []
    window.bus.status.connect(lambda text: statuses.append(text) if len(statuses) < 50000 else None)

    def set_up_spotify():
        sentence = music.set_client_id('0123456789abcdef0123456789abcdef')
        accounts[-1]._sign_in(threading.Event())
        ok, why = music.switch_to('spotify')
        note(f'set up: {sentence} / {why}')
        return ok

    if not set_up_spotify():
        raise SystemExit('Spotify could not be set up on the simulator.')
    window.auto_queue.start()

    # ---- invariants ------------------------------------------------------------------------
    problems = []
    checks = {'double_add_checks': 0, 'deletes': 0, 'deletes_refused': 0, 'switches': 0, 'switches_refused': 0,
              'faults': {}, 'chat': {}, 'replies': {}}

    def sent_per_track():
        rows = window.store.conn.execute(
            "SELECT track_id, COUNT(*) AS n FROM song_requests WHERE provider='spotify' "
            "AND delivery_outcome IN ('accepted','uncertain') GROUP BY track_id").fetchall()
        return {r['track_id']: r['n'] for r in rows}

    baseline = {}           # landed adds before the last deletion, by track

    def check_no_double_add():
        with window.store.lock:
            sent = sent_per_track()
        with api.lock:
            landed = {k: v - baseline.get(k, 0) for k, v in api.landed.items()}
        checks['double_add_checks'] += 1
        for tid, n in landed.items():
            if n > sent.get(tid, 0):
                problems.append(f'{tid}: {n} adds landed for {sent.get(tid, 0)} requests recorded as sent')

    # ---- feeds (background threads, like Twitch and the player) ------------------------------
    stop = threading.Event()

    waiting_first = [False]

    def chat_feed():
        r = random.Random(args.seed + 1)
        titles = [t['name'] for t in api.tracks.values()]
        while not stop.wait(r.uniform(*CHAT_SECONDS)):
            viewer = r.choice(VIEWERS)
            roll = r.random()
            apple = window._active_session().is_apple
            if roll < 0.55:
                text = '!sr ' + (r.choice(apple_songs).title if apple else r.choice(titles))
            elif roll < 0.7 and not apple:
                text = '!sr https://open.spotify.com/track/' + r.choice(list(api.tracks)) + '?si=soak'
            elif roll < 0.8:
                text = '!queue'
            elif roll < 0.9:
                text = '!song'
            else:
                text = '!unrequest'
            try:
                reply = window.engine.handle(viewer, viewer, text)
            except Exception as exc:                # the Twitch thread would log it and carry on
                counters.exception(f'chat {text!r}: {type(exc).__name__}: {exc}')
                continue
            kind = text.split()[0] + (' link' if 'open.spotify.com' in text else '')
            checks['chat'][kind] = checks['chat'].get(kind, 0) + 1
            if reply and ('accepted' in reply or 'received' in reply):
                checks['chat']['accepted'] = checks['chat'].get('accepted', 0) + 1
                if waiting_first[0] and not apple:
                    waiting_first[0] = False
                    note('first Spotify request accepted after Disconnect and delete')
            if text.startswith('!sr'):
                # What viewers were told, without request numbers or song names, to see refusals.
                shape = re.sub(r'#\d+|:.*?(?=\. )', '', reply or '(no reply)')[:70]
                phase = 'apple' if apple else 'spotify'
                key = f'{phase}: {shape}'
                checks['replies'][key] = checks['replies'].get(key, 0) + 1

    def player_feed():
        last = time.monotonic()
        while not stop.wait(1.0):
            now = time.monotonic()
            api.advance(int((now - last) * 1000 * PLAY_SPEED))
            last = now

    device_back = [0.0]

    def fault_feed():
        r = random.Random(args.seed + 2)
        kinds = (['rate_limited'] * 4 + ['lost_after_write'] * 2 + ['server_error'] * 2 + ['no_device'] * 2
                 + ['expired'] * 2 + ['read_failed'] * 2 + ['quota'])
        while not stop.wait(r.uniform(*FAULT_SECONDS)):
            kind = r.choice(kinds)
            if kind == 'no_device':
                api.device = False
                device_back[0] = time.monotonic() + 60
            else:
                api.fail_next(kind)
            checks['faults'][kind] = checks['faults'].get(kind, 0) + 1

    threads = [threading.Thread(target=f, name=n, daemon=True)
               for f, n in ((chat_feed, 'soak-chat'), (player_feed, 'soak-player'), (fault_feed, 'soak-faults'))]
    for t in threads:
        t.start()

    # ---- the streamer's actions, on the interface thread -------------------------------------
    plan = {'switch_at': began + SWITCH_EVERY, 'back_at': None, 'delete_at': began + DELETE_EVERY}
    held_since = {}
    checks['resolved_by_streamer'] = 0

    def streamer():
        now = time.monotonic()
        # A request whose add went unanswered is held for the streamer (Spotify's queue cannot prove
        # it); the streamer looks in Spotify a few minutes later and marks it resolved, as in the app.
        for request in window.store.verifying('spotify'):
            first = held_since.setdefault(request.id, now)
            if now - first >= 180 / args.fast:
                window.resolve_uncertain(window._view_for(request.id), request.id)
                held_since.pop(request.id, None)
                checks['resolved_by_streamer'] += 1
        if device_back[0] and now >= device_back[0]:
            api.device, device_back[0] = True, 0.0
        if plan['back_at'] is None and now >= plan['switch_at']:
            ok, why = music.switch_to('apple_music')
            checks['switches' if ok else 'switches_refused'] += 1
            note(f'to Apple Music: {why}')
            if ok:
                plan['back_at'] = now + APPLE_FOR
            else:
                plan['switch_at'] = now + 60 / args.fast       # something unresolved: try again in a minute
        elif plan['back_at'] is not None and now >= plan['back_at']:
            ok, why = music.switch_to('spotify')
            checks['switches' if ok else 'switches_refused'] += 1
            note(f'to Spotify: {why}')
            if ok:
                plan['back_at'], plan['switch_at'] = None, now + SWITCH_EVERY
            else:
                plan['back_at'] = now + 60 / args.fast
        if now >= plan['delete_at'] and plan['back_at'] is None:
            check_no_double_add()
            result = music.disconnect_and_delete()
            left = window.store.conn.execute(
                "SELECT COUNT(*) FROM song_requests WHERE provider='spotify'").fetchone()[0]
            if result.startswith('Signed out'):
                checks['deletes'] += 1
                if left:
                    problems.append(f'{left} Spotify requests left after Disconnect and delete')
                with api.lock:
                    baseline.clear()
                    baseline.update(api.landed)
                note(f'deleted: {result[:120]}')
                set_up_spotify()
                waiting_first[0] = True
                plan['delete_at'] = now + DELETE_EVERY
            else:
                checks['deletes_refused'] += 1
                note(f'delete refused: {result[:120]}')
                plan['delete_at'] = now + 30 / args.fast

    # ---- measurements ----------------------------------------------------------------------
    samples = []
    lateness = []           # (minute, ms late) of the interface tick
    # Not time.monotonic: on Windows it steps by about 15.6 ms.
    tick_began = time.perf_counter() - (time.monotonic() - began)
    expected = [time.perf_counter() + TICK_MS / 1000]

    def tick():
        now = time.perf_counter()
        late = (now - expected[0]) * 1000
        lateness.append((round((now - tick_began) / 60, 3), round(max(late, 0.0), 1)))
        expected[0] = now + TICK_MS / 1000

    def sample():
        private, working = soak_ui.memory_mb()
        counts = window.store.conn.execute(
            "SELECT COUNT(*) AS n, SUM(provider='spotify') AS s, SUM(status IN ('pending','verifying','queued')) AS live "
            "FROM song_requests").fetchone()
        samples.append({'minute': round((time.monotonic() - began) / 60, 2), 'private_mb': round(private, 1),
                        'working_mb': round(working, 1), 'threads': soak_ui.thread_count(),
                        'handles': soak_ui.handle_count(), 'rows': counts['n'], 'spotify_rows': counts['s'] or 0,
                        'live': counts['live'] or 0, 'adds': api.adds, 'calls': sum(api.calls.values()),
                        'early_calls': api.early_calls, 'active': window._active_session().name})
        check_no_double_add()

    def finish():
        if time.monotonic() < end and not stop_file.exists():
            return
        stop.set()
        timer.stop()
        app.quit()

    timer = QTimer(interval=TICK_MS)
    timer.timeout.connect(tick)
    timer.timeout.connect(finish)
    timer.start()
    acts = QTimer(interval=1000)
    acts.timeout.connect(streamer)
    acts.start()
    sampler = QTimer(interval=SAMPLE_SECONDS * 1000)
    sampler.timeout.connect(sample)
    sampler.start()
    sample()
    app.exec()

    # ---- results ---------------------------------------------------------------------------
    window.auto_queue.stop()
    check_no_double_add()
    statuses_text = ' '.join(statuses)
    rows = window.store.conn.execute(
        "SELECT provider, status, delivery_outcome, COUNT(*) AS n FROM song_requests GROUP BY 1, 2, 3").fetchall()
    after = [s for s in samples if s['minute'] * 60 >= (warm - began)]

    def spread(key):
        if len(after) < 4:
            return None
        quarter = max(1, len(after) // 4)
        first, last = after[:quarter], after[-quarter:]
        return {'first_quarter_median': statistics.median(s[key] for s in first),
                'last_quarter_median': statistics.median(s[key] for s in last),
                'max': max(s[key] for s in after)}

    hourly = {}
    for minute, late in lateness:
        hourly.setdefault(int(minute // 60), []).append(late)
    responsiveness = {f'hour {h + 1}': {'ticks': len(v), 'p50_ms': soak_ui.pct(v, 50), 'p99_ms': soak_ui.pct(v, 99),
                                        'max_ms': max(v), 'over_100ms': sum(x > 100 for x in v)}
                      for h, v in sorted(hourly.items())}
    planned = args.minutes * 60
    exercised = {'Spotify requests from chat': checks['chat'].get('!sr', 0) + checks['chat'].get('!sr link', 0),
                 'adds to Spotify': api.adds, 'looks for a double add': checks['double_add_checks'],
                 'interface ticks': len(lateness)}
    if planned >= 1.5 * SWITCH_EVERY:
        exercised['switches'] = checks['switches']
    if planned >= 1.5 * DELETE_EVERY:
        exercised['Disconnect and delete'] = checks['deletes']
    not_exercised = [name for name, times in exercised.items() if not times]
    stopped_early = stop_file.exists()
    complete = not stopped_early and time.monotonic() >= end and not not_exercised
    correct = not problems and not api.early_calls and not counters.network_blocked and not counters.exceptions
    source = still(ROOT, source)
    word, code = judge(complete, correct, source)
    verdict = {'CORRECT': 'PASS', 'FAILED': 'FAIL'}.get(word, word)
    clock = time.get_clock_info('perf_counter')
    summary = {
        'verdict': verdict, 'source': source, 'not_exercised': not_exercised,
        'tick_clock': {'name': 'time.perf_counter', 'implementation': clock.implementation,
                       'resolution_s': clock.resolution},
        'started': datetime.fromtimestamp(time.time() - (time.monotonic() - began)).isoformat(timespec='seconds'),
        'minutes': round((time.monotonic() - began) / 60, 1), 'planned_minutes': args.minutes, 'fast': args.fast,
        'warmup_minutes': args.warmup, 'stopped_early': stopped_early,
        'problems': problems[:50], 'problem_count': len(problems),
        'early_calls_during_a_wait': api.early_calls,
        'network_blocked': counters.network_blocked, 'network_stacks': counters.network_stacks,
        'exceptions': counters.exceptions[:20], 'exception_count': len(counters.exceptions),
        'qt': counters.qt, 'qt_first': counters.qt_first,
        'checks': checks, 'apple_bridge_adds': AppleBridge.calls,
        'spotify': {'adds_landed': api.adds, 'calls': api.calls},
        'requests_by_state': [dict(r) for r in rows],
        'statuses': len(statuses), 'said_will_not_send_again': statuses_text.count('will not send it again'),
        'memory_private_mb': spread('private_mb'), 'threads': spread('threads'), 'handles': spread('handles'),
        'responsiveness': responsiveness, 'events': events[-200:],
    }
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, default=str), encoding='utf-8')
    with (out / 'samples.jsonl').open('w', encoding='utf-8') as f:
        for s in samples:
            f.write(json.dumps(s) + '\n')
    window.music.close()
    window.session.shutdown()
    window.store.close()
    shutil.rmtree(data, ignore_errors=True)
    print(verdict, json.dumps({k: summary[k] for k in ('minutes', 'problem_count', 'early_calls_during_a_wait',
                                                       'network_blocked', 'exception_count', 'not_exercised',
                                                       'source')}), flush=True)
    os._exit(code)


if __name__ == '__main__':
    main()
