"""A modest synthetic stress run of the Stage 1 streamer controls. Offscreen, isolated, offline.

    python tools/stage1_stress.py OUTPUT_DIR [--commands 3000] [--rules 2000] [--redemptions 600]
                                             [--rate 20] [--keep 150]

The real window and request store in a throwaway profile (LOCALAPPDATA points at a new temporary
folder); Apple Music is a fake delivery bridge, the catalog an offline fake, Twitch is never
started, every outbound connection is refused and counted. Writes stress.json to OUTPUT_DIR.

While chat commands arrive on a background thread (as the Twitch worker sends them) and the
interface thread keeps drawing, it exercises: a large blocklist, moderator !block / !unblock,
subscriber and VIP limits, Clear Pending racing the delivery worker, and Channel Points
redemptions (admitted, replayed, cleared, reconciled). Then it checks the invariants that
matter: nothing being sent or sent was ever cleared, no redemption was admitted twice, nothing
blocked was sent, and the interface thread was never held up for long.

This is a stress check of correctness under load, not a soak: it says nothing about memory
growth over hours (tools/soak_run.py measures that).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('out')
    parser.add_argument('--commands', type=int, default=3000)
    parser.add_argument('--rules', type=int, default=2000)
    parser.add_argument('--redemptions', type=int, default=600)
    parser.add_argument('--rate', type=float, default=20.0, help='chat commands per second')
    parser.add_argument('--keep', type=int, default=150, help='requests left in the queue as songs finish')
    parser.add_argument('--seed', type=int, default=20261216)
    args = parser.parse_args(argv)
    if getattr(sys, 'frozen', False):
        raise SystemExit('The stress run never runs in a packaged build.')
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix='spindle-stage1-stress-'))
    os.environ['LOCALAPPDATA'] = str(data)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(TOOLS))
    try:
        return run(args, out)
    except Exception:                       # the guards replace sys.excepthook: say why the run stopped
        import traceback
        traceback.print_exc()
        return 2
    finally:
        shutil.rmtree(data, ignore_errors=True)


def run(args, out: Path, probe=None) -> int:
    """``probe`` (tools/profile_ui.py) is given the window once it is shown, and the time of every tick."""
    import soak_ui
    counters = soak_ui.Counters()
    soak_ui.guard_network(counters)
    soak_ui.guard_exceptions(counters)
    import keyring
    from keyring.backend import KeyringBackend

    class MemoryKeyring(KeyringBackend):            # Credential Manager is never opened
        priority = 1
        saved = {}

        def get_password(self, service, user):
            return self.saved.get((service, user))

        def set_password(self, service, user, value):
            self.saved[(service, user)] = value

        def delete_password(self, service, user):
            self.saved.pop((service, user), None)
    keyring.set_keyring(MemoryKeyring())

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-stress'])
    from spindle import ui
    from spindle.catalog import CatalogError
    from spindle.models import Track
    from spindle.native_queue import Delivery

    rnd = random.Random(args.seed)
    window = ui.SpindleWindow(start_services=False)
    window.resize(1280, 800)
    window.show()
    if probe is not None:
        probe.window(window)
    store, engine = window.store, window.engine
    s = window.settings
    s.max_queue, s.max_per_viewer, s.cooldown_seconds = 10_000, 3, 0
    s.subscriber_max_per_viewer, s.vip_max_per_viewer = 5, 8
    s.native_queue_enabled = True

    artists = [f'Stress Artist {i}' for i in range(120)]
    songs = [Track(f'Stress Song {i}', artists[i % len(artists)], 'Stress Album', 180_000, str(500_000 + i),
                   url=f'https://music.apple.com/us/song/x/{500_000 + i}') for i in range(900)]
    by_title = sorted(songs, key=lambda song: -len(song.title))

    class FakeCatalog:
        def best(self, query, prefer_clean=False):
            q = query.casefold() + ' '
            for song in by_title:
                if q.startswith(song.title.casefold() + ' '):
                    return song
            raise CatalogError('I could not find that song (stress test).')

        def lookup(self, track_id):
            for song in songs:
                if song.track_id == track_id:
                    return song
            raise CatalogError('Not found (stress test).')
    engine.catalog = FakeCatalog()

    sent, sent_lock = [], threading.Lock()

    class FakeBridge:
        background_alpha = False
        allow_focus_handoff = False
        protect_foreground = True

        def enqueue(self, track, first_request=False):
            with sent_lock:
                sent.append((track.title, track.artist))
            return Delivery(True, 'Verified title and artist in Apple Music Playing Next (stress test).')

        def check_present(self, track):
            return Delivery(False, 'Track not yet visible (stress test).')

        def shutdown(self):
            pass
    window.native_queue = engine.native_queue = window.auto_queue.native_queue = FakeBridge()

    result = {'seed': args.seed, 'commands': args.commands, 'rules': args.rules, 'keep': args.keep,
              'redemptions': args.redemptions, 'synthetic': True,
              'note': 'Offscreen, invented data, fake Apple Music and catalog, Twitch never started.'}
    mem0, ws0 = soak_ui.memory_mb()
    threads0, handles0 = soak_ui.thread_count(), soak_ui.handle_count()

    # ---- 1. a large blocklist (artists and viewers), and how long a match takes.
    bl = window.blocklist
    t0 = time.perf_counter()
    for i in range(args.rules):
        if i % 2:
            bl.add('viewer', f'blocked_viewer_{i}', key=f'bv-{i}', added_by='stress')
        else:
            bl.add('song', f'Unrequested {i} — Nobody {i}', title=f'Unrequested {i}', artist=f'Nobody {i}',
                   added_by='stress')
    for artist in artists[:6]:                              # six real artists are blocked
        bl.add('artist', artist, added_by='stress')
    result['blocklist_add_ms_per_rule'] = round((time.perf_counter() - t0) * 1000 / max(1, args.rules), 3)
    t0 = time.perf_counter()
    for song in songs[:300]:
        bl.track_match('apple_music', song.track_id, song.title, song.artist)
    result['blocklist_match_us'] = round((time.perf_counter() - t0) * 1e6 / 300, 1)
    blocked_artists = set(artists[:6])

    # ---- 2. chat on a background thread while the interface draws; delivery worker stepped meanwhile.
    viewers = [(f'v-{i}', f'viewer_{i}', rnd.choice(((), ('subscriber',), ('vip',), ('subscriber', 'vip'))))
               for i in range(300)]
    latencies, replies = [], {'ok': 0, 'refused_block': 0, 'refused_other': 0, 'mod': 0}
    samples = {}                                        # one reply of each kind, for the record
    done = threading.Event()

    gap = 1.0 / max(0.1, args.rate)

    def chat():
        try:
            for n in range(args.commands):
                time.sleep(gap)                                         # paced like a very busy chat
                if n % 25 == 0:                                         # a moderator at work
                    artist = rnd.choice(artists[6:40])
                    verb = '!block' if (n // 25) % 2 == 0 else '!unblock'
                    t = time.perf_counter()
                    engine.handle('mod-1', 'mod_luna', f'{verb} artist {artist}' + (' confirm' if verb == '!block' else ''),
                                  True, False)
                    latencies.append((time.perf_counter() - t) * 1000)
                    replies['mod'] += 1
                    continue
                vid, name, roles = rnd.choice(viewers)
                if n % 97 == 0:
                    vid, name, roles = f'bv-{rnd.randrange(1, args.rules, 2)}', 'blocked', ()
                song = rnd.choice(songs)
                t = time.perf_counter()
                reply = engine.handle(vid, name, f'!sr {song.title} {song.artist}', False, False, roles) or ''
                latencies.append((time.perf_counter() - t) * 1000)
                text = str(reply)
                if 'block' in text.casefold():
                    kind = 'refused_block'
                elif text.startswith('\u266b Request') or text.startswith('\u266b Added'):
                    kind = 'ok'
                else:
                    kind = 'refused_other'
                replies[kind] += 1
                samples.setdefault(kind, text[:140])
        finally:
            done.set()

    def deliver():
        while not done.is_set():
            window.auto_queue.run_once()
            time.sleep(0.02)

    # The interface thread runs the real Qt event loop. A 20 ms timer measures how late it is served
    # (a tick more than 50 ms late is a hitch the streamer would feel); Clear Pending runs every
    # 250 ms against the delivery worker; and a song finishes every so often, so the queue stays
    # the size of a long stream instead of growing without end.
    clears = {'runs': 0, 'removed': 0, 'kept_racing': 0}
    played = [0]
    window.confirm = lambda *a, **k: True
    late, last = [], [time.perf_counter()]
    loop = QEventLoop()

    def tick():
        now = time.perf_counter()
        late.append((now - last[0]) * 1000 - 20)
        last[0] = now
        if probe is not None:
            probe.tick(now)
        if done.is_set():
            loop.quit()

    def clear():
        waiting = len(store.clearable('apple_music'))
        removed = window.clear_waiting()
        clears['runs'] += 1
        clears['removed'] += len(removed)
        clears['kept_racing'] += max(0, waiting - len(removed))

    def finish_one():
        active = store.active('apple_music')
        if len(active) > args.keep:
            oldest = [r for r in active if r.status == 'queued'][:len(active) - args.keep]
            for request in oldest:
                window.resolve(request.id, 'played')
                played[0] += 1
    timers = []
    for interval, slot in ((20, tick), (250, clear), (500, finish_one)):
        timer = QTimer()
        timer.setInterval(interval)
        timer.timeout.connect(slot)
        timer.start()
        timers.append(timer)
    hitches = []                    # where the interface thread was when a tick ran 250 ms late

    def watch():
        import traceback
        main_id = threading.main_thread().ident
        seen = 0.0
        while not done.is_set():
            time.sleep(0.05)
            stamp = last[0]
            if time.perf_counter() - stamp > 0.25 and stamp != seen and len(hitches) < 5:
                seen = stamp
                frame = sys._current_frames().get(main_id)
                stack = traceback.format_stack(frame, limit=14) if frame else []
                hitches.append({'after_s': round(stamp - t_start, 2),       # paths relative to the repository
                                'stack': [line.replace(str(ROOT) + os.sep, '') for line in stack]})
    t_chat = threading.Thread(target=chat, name='stress chat')
    t_deliver = threading.Thread(target=deliver, name='stress delivery')
    t_watch = threading.Thread(target=watch, name='stress watchdog', daemon=True)
    t_start = time.perf_counter()
    t_chat.start()
    t_deliver.start()
    t_watch.start()
    loop.exec()
    for timer in timers:
        timer.stop()
    t_chat.join()
    t_deliver.join()
    app.processEvents()
    result['chat_seconds'] = round(time.perf_counter() - t_start, 2)
    result['chat_rate_per_s'] = args.rate
    result['command_ms'] = {'p50': round(soak_ui.pct(latencies, 50), 2), 'p95': round(soak_ui.pct(latencies, 95), 2),
                            'max': round(max(latencies), 2)} if latencies else None
    result['replies'] = replies
    result['reply_samples'] = samples
    result['clear_pending'] = clears
    result['marked_played'] = played[0]
    result['ui_tick_late_ms'] = {'p50': round(soak_ui.pct(late, 50), 1), 'p95': round(soak_ui.pct(late, 95), 1),
                                 'p99': round(soak_ui.pct(late, 99), 1),
                                 'max': round(max(late), 1) if late else None, 'ticks': len(late),
                                 'over_30ms': sum(x > 30 for x in late), 'over_50ms': sum(x > 50 for x in late),
                                 'over_100ms': sum(x > 100 for x in late)}
    result['ui_hitches'] = hitches

    # ---- 3. Channel Points: redemptions admitted, replayed, cleared, reconciled.
    s.channel_points_enabled, s.channel_points_reward_managed = True, True
    s.channel_points_reward_id, s.channel_points_reward_title = 'stress-reward', 'Request a song'
    points = window.points
    points.granted_scopes, points.broadcaster_type = {'channel:manage:redemptions'}, 'affiliate'
    events = []
    for i in range(args.redemptions):
        song = rnd.choice(songs)
        events.append(({'id': f'red-{i}', 'broadcaster_user_id': 'b-1', 'user_id': f'pv-{i % 200}',
                        'user_login': f'payer_{i % 200}', 'user_name': f'payer_{i % 200}',
                        'user_input': f'{song.title} {song.artist}', 'status': 'unfulfilled',
                        'reward': {'id': 'stress-reward', 'title': 'Request a song', 'cost': 500},
                        'redeemed_at': '2026-12-16T12:00:00Z'}, f'msg-{i}'))
    t0 = time.perf_counter()
    for event, message_id in events:
        points.process(event, message_id, broadcaster_user_id='b-1')
    for event, message_id in events[: len(events) // 3]:        # Twitch delivers a third of them again
        points.process(event, message_id, broadcaster_user_id='b-1')
    result['redemption_ms_each'] = round((time.perf_counter() - t0) * 1000 / (len(events) * 4 / 3), 2)
    removed = window.clear_waiting()
    counts = points.requests_changed()
    with store.lock:
        admitted = store.conn.execute("SELECT COUNT(*) FROM reward_redemptions WHERE intake='admitted'").fetchone()[0]
        rows = store.conn.execute('SELECT COUNT(*) FROM reward_redemptions').fetchone()[0]
        twice = store.conn.execute('SELECT COUNT(*) FROM (SELECT request_id FROM reward_redemptions WHERE request_id '
                                   'IS NOT NULL GROUP BY request_id HAVING COUNT(*) > 1)').fetchone()[0]
        by_points = dict(store.conn.execute('SELECT points, COUNT(*) FROM reward_redemptions GROUP BY points'))
    result['channel_points'] = {'rows': rows, 'admitted': admitted, 'requests_tied_twice': twice,
                                'cleared_after': len(removed), 'decisions': counts, 'by_points': by_points}

    # ---- 4. invariants.
    with store.lock:
        cleared_after_claim = store.conn.execute(
            "SELECT COUNT(*) FROM song_requests WHERE status='removed' AND last_reason LIKE '%Cleared%' "
            "AND (attempts > 0 OR delivery_phase NOT IN ('', 'set_aside'))").fetchone()[0]
        statuses = dict(store.conn.execute('SELECT status, COUNT(*) FROM song_requests GROUP BY status'))
    blocked_sent = sum(1 for _title, artist in sent if artist in blocked_artists)
    result['invariants'] = {
        'cleared_after_a_send_started': cleared_after_claim,
        'blocked_artist_sent': blocked_sent,
        'redemption_tied_to_two_requests': twice,
        'network_attempts_refused': counters.network_blocked,
        'exceptions': len(counters.exceptions),
    }
    result['requests_by_status'] = statuses
    result['sent_to_fake_apple_music'] = len(sent)
    mem1, ws1 = soak_ui.memory_mb()
    import gc
    from PySide6.QtCore import QObject
    result['process'] = {'private_mb': [round(mem0, 1), round(mem1, 1)], 'working_set_mb': [round(ws0, 1), round(ws1, 1)],
                         'threads': [threads0, soak_ui.thread_count()], 'handles': [handles0, soak_ui.handle_count()],
                         'qobjects_python_side': sum(1 for o in gc.get_objects() if isinstance(o, QObject)),
                         'python_threads_alive': threading.active_count()}
    result['exceptions_first'] = counters.exceptions[:3]
    (out / 'stress.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, indent=2))
    ok = (cleared_after_claim == 0 and blocked_sent == 0 and twice == 0 and counters.network_blocked == 0
          and not counters.exceptions)
    window.close()
    app.processEvents()
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
