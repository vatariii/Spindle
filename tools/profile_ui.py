"""Where the interface thread's time goes during the Stage 1 stress run. Offscreen, isolated, offline.

    python tools/profile_ui.py OUTPUT_DIR [--tree CHECKOUT] [--page now|studio|activity|stats|settings]
                               [--state shown|minimized|hidden] [--commands 1200] [--rate 20] [--plain]

Runs tools/stage1_stress.py's own workload (same seed, same fakes, same isolation) against this
checkout or another one (--tree, for a before and after with the same instruments), and writes
profile.json beside its stress.json:

- parts: calls and time of each piece of interface work (inclusive, and self: without the parts
  inside it), and the share of it the thread was running (cycles) rather than waiting;
- late: what the interface thread was doing during every tick more than 30 ms late;
- locks: who held the request store's lock, for how long, and what each thread waited for it;
- gc: collections, by generation, and the thread each ran on.

The instruments wrap methods for the length of this process only: nothing here is in the app.
They cost time themselves (--plain leaves them out: compare lateness with that)."""
from __future__ import annotations

import argparse
import collections
import ctypes
import functools
import gc
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
LATE_MS = 30.0

_k32 = ctypes.windll.kernel32
_k32.GetCurrentThread.restype = ctypes.c_void_p
_k32.QueryThreadCycleTime.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong)]


def cycles() -> int:
    n = ctypes.c_ulonglong()
    _k32.QueryThreadCycleTime(_k32.GetCurrentThread(), ctypes.byref(n))
    return n.value


def cycles_per_ms() -> float:
    best = 0.0
    for _ in range(5):
        t, c = time.perf_counter(), cycles()
        while time.perf_counter() - t < 0.02:
            pass
        best = max(best, (cycles() - c) / ((time.perf_counter() - t) * 1000))
    return best


def pct(values, p):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))], 2) if values else None


class TimedLock:
    """The store's re-entrant lock, saying who held it and who waited."""

    def __init__(self, lock, probe):
        self.lock, self.probe, self.depth, self.since = lock, probe, 0, 0.0

    def acquire(self, *args, **kwargs):
        t = time.perf_counter()
        got = self.lock.acquire(*args, **kwargs)
        if got:
            now = time.perf_counter()
            self.depth += 1
            if self.depth == 1:
                self.since = now
                if self.probe.on:
                    self._add(self.probe.waits, (now - t) * 1000)
        return got

    def release(self):
        self.depth -= 1
        if self.depth == 0 and self.probe.on:
            self._add(self.probe.held, (time.perf_counter() - self.since) * 1000)
        self.lock.release()

    @staticmethod
    def _add(table, ms):
        row = table[threading.current_thread().name]
        row[0] += 1
        row[1] += ms
        row[2] = max(row[2], ms)

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_):
        self.release()


class Probe:
    """The instruments, and what they recorded. tools/stage1_stress.py calls window() and tick()."""

    def __init__(self, page='now', state='shown', plain=False):
        self.page, self.state, self.plain = page, state, plain
        self.main = threading.main_thread().ident
        self.stack = []                 # [name, start, cycles, ms in the parts below, their cycles]
        self.parts = collections.defaultdict(lambda: [0, 0.0, 0.0, 0, 0.0])  # calls, incl, self, self cycles, longest
        self.spans = []                 # (start, end, name, self ms) of every part, for the late ticks
        self.ticks, self.collections = [], []
        self.held = collections.defaultdict(lambda: [0, 0.0, 0.0])      # thread -> times, total ms, longest
        self.waits = collections.defaultdict(lambda: [0, 0.0, 0.0])
        self.on = False

    # ---------------------------------------------------------------- instruments

    def wrap(self, owner, name, label=None):
        original = vars(owner).get(name)
        if not callable(original):
            return
        label = label or f'{owner.__name__}.{name}'

        @functools.wraps(original)
        def timed(*args, **kwargs):
            if not self.on or threading.get_ident() != self.main:
                return original(*args, **kwargs)
            frame = [label, time.perf_counter(), cycles(), 0.0, 0]
            self.stack.append(frame)
            try:
                return original(*args, **kwargs)
            finally:
                end, ran = time.perf_counter(), cycles() - frame[2]
                self.stack.pop()
                took = (end - frame[1]) * 1000
                own = took - frame[3]
                if self.stack:
                    self.stack[-1][3] += took
                    self.stack[-1][4] += ran
                row = self.parts[label]
                row[0] += 1
                row[1] += took
                row[2] += own
                row[3] += ran - frame[4]
                row[4] = max(row[4], took)
                self.spans.append((frame[1], end, label, own))
        setattr(owner, name, timed)

    def install(self):
        if self.plain:
            return
        from PySide6.QtWidgets import QWidget
        from spindle import queue_store, ui
        from spindle.gui import (atmosphere, covers, data, export_settings, modes, now, onboarding, pages,
                                 settings_page, studio, thread, widgets)
        wanted = {
            ui.SpindleWindow: ('refresh_queue', 'log', 'on_status', '_refresh_status_now', '_update_signals',
                               '_update_numbers', '_update_provider_panels', '_refresh_compact_now', '_refresh_page_now',
                               '_refresh_page', 'update_track', 'update_details', '_show_credit', 'clear_waiting',
                               'resolve', '_restyle', '_style_next', '_active_requests', '_clearable_count',
                               '_page_selected', '_draw_now'),
            data.History: ('active', 'recent', 'stats', '_current', 'points_request_ids'),
            data: ('view_requests', 'past_view', 'attribution'),
            now.NowPage: ('set_requests', 'set_activity', 'set_song', 'set_numbers', 'set_notes', 'set_context',
                          'show_guide', '_show_earlier', '_sync_intake'),
            onboarding.SetupGuide: ('refresh', 'observe', 'notes'),
            onboarding.GuideCard: ('set_steps',),
            thread.ThreadView: ('set_views', '_tick'),
            thread.ThreadDelegate: ('paint', 'sizeHint'),
            studio.StudioPage: ('refresh', 'set_song', 'set_controls'),
            pages.ActivityPage: ('refresh',), pages.StatsPage: ('refresh',),
            settings_page.SettingsPage: ('refresh', 'sync_from_settings'),
            covers.Thumbs: ('request', 'image'),
            export_settings.ExportFeed: ('changed', 'publish_now'),
            queue_store.QueueStore: ('clearable', 'clear_pending', 'owner_mark_played', 'owner_remove',
                                     'delivery_state', 'active'),
        }
        for owner, names in wanted.items():
            for name in names:
                self.wrap(owner, name)
        for module in (atmosphere, covers, modes, now, onboarding, pages, settings_page, studio, thread, widgets):
            for cls in list(vars(module).values()):
                if isinstance(cls, type) and issubclass(cls, QWidget) and cls.__module__ == module.__name__:
                    self.wrap(cls, 'paintEvent')
        probe, make = self, queue_store.QueueStore.__init__

        def init(store, *args, **kwargs):
            make(store, *args, **kwargs)
            store.lock = TimedLock(store.lock, probe)
        queue_store.QueueStore.__init__ = init
        gc.callbacks.append(self._gc)

    def _gc(self, phase, info):
        now = time.perf_counter()
        if phase == 'start':
            self._gc_from = now
        elif self.on:
            ms = (now - self._gc_from) * 1000
            where = 'interface' if threading.get_ident() == self.main else 'worker'
            self.collections.append((info['generation'], ms, where))
            self.spans.append((self._gc_from, now, f'gc gen{info["generation"]} ({where})', ms))

    # ---------------------------------------------------------------- told by the stress run

    def window(self, window):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        for _ in range(20):
            app.processEvents()
        if self.page != 'now':
            window.show_page(self.page)
        if self.state == 'minimized':
            window.showMinimized()
        elif self.state == 'hidden':
            window.hide()
        for _ in range(20):
            app.processEvents()

    def tick(self, now):
        self.on = not self.plain        # from the first tick: the set-up before it is not measured
        self.ticks.append(now)

    # ---------------------------------------------------------------- the answer

    def report(self) -> dict:
        self.on = False
        gaps = list(zip(self.ticks, self.ticks[1:]))
        late = [(b - a) * 1000 - 20 for a, b in gaps]
        out = {'page': self.page, 'state': self.state,
               'late_ms': {'p50': pct(late, 50), 'p95': pct(late, 95), 'p99': pct(late, 99), 'p99.9': pct(late, 99.9),
                           'max': pct(late, 100), 'ticks': len(late), 'over_30': sum(x > 30 for x in late),
                           'over_100': sum(x > 100 for x in late)}}
        if self.plain:
            return out
        seconds = self.ticks[-1] - self.ticks[0]
        rate = cycles_per_ms()
        out['seconds'] = round(seconds, 1)
        out['parts'] = {
            name: {'calls': n, 'self_ms_per_s': round(own / seconds, 3), 'incl_ms_per_s': round(incl / seconds, 3),
                   'incl_mean_ms': round(incl / n, 3), 'incl_max_ms': round(longest, 1),
                   'running_share_of_self': round(min(1.0, ran / rate / own), 2) if own > 0.5 else None}
            for name, (n, incl, own, ran, longest) in sorted(self.parts.items(), key=lambda kv: -kv[1][2])}
        blame, worst = collections.Counter(), []
        spans = sorted(self.spans)
        for (a, b), ms in zip(gaps, late):
            if ms <= LATE_MS:
                continue
            inside = collections.Counter()
            for start, end, name, own in spans:
                if start >= b:
                    break
                if end > a and start >= a - 1 and not name.endswith('(worker)'):
                    inside[name] += own
            inside['(Qt itself, waiting, or not instrumented)'] = max(0.0, (b - a) * 1000 - sum(inside.values()))
            blame.update(inside)
            worst.append((round(ms, 1), {k: round(v, 1) for k, v in inside.most_common(7)}))
        out['late'] = {'ticks': len(worst), 'ms_by_part': {k: round(v, 1) for k, v in blame.most_common(25)},
                       'worst': sorted(worst, key=lambda x: -x[0])[:12]}
        for key, table in (('store_lock_held_ms', self.held), ('store_lock_waited_ms', self.waits)):
            out[key] = {k: {'n': n, 'mean': round(total / n, 3), 'max': round(longest, 1)}
                        for k, (n, total, longest) in table.items()}
        by = collections.defaultdict(list)
        for generation, ms, where in self.collections:
            by[f'gen{generation} {where}'].append(ms)
        out['gc'] = {k: {'n': len(v), 'total_ms': round(sum(v), 1), 'max_ms': round(max(v), 1)}
                     for k, v in sorted(by.items())}
        return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('out')
    parser.add_argument('--tree', default=str(TOOLS.parent), help='the checkout whose spindle package is measured')
    parser.add_argument('--page', default='now', choices=('now', 'studio', 'activity', 'stats', 'settings'))
    parser.add_argument('--state', default='shown', choices=('shown', 'minimized', 'hidden'))
    parser.add_argument('--commands', type=int, default=1200)
    parser.add_argument('--rate', type=float, default=20.0)
    parser.add_argument('--rules', type=int, default=2000)
    parser.add_argument('--keep', type=int, default=150)
    parser.add_argument('--seed', type=int, default=20261216)
    parser.add_argument('--plain', action='store_true', help='lateness only, no instruments')
    args = parser.parse_args(argv)
    if getattr(sys, 'frozen', False):
        raise SystemExit('The profile never runs in a packaged build.')
    args.redemptions = 60               # the stress run's own later part; not measured here
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix='spindle-profile-'))
    os.environ['LOCALAPPDATA'] = str(data)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    sys.path.insert(0, str(TOOLS))
    sys.path.insert(0, str(Path(args.tree).resolve()))
    import stage1_stress
    probe = Probe(args.page, args.state, args.plain)
    probe.install()
    real = sys.stdout
    try:
        with open(out / 'stress.log', 'w', encoding='utf-8') as sys.stdout:
            code = stage1_stress.run(args, out, probe)
    finally:
        sys.stdout = real
        shutil.rmtree(data, ignore_errors=True)
    report = probe.report()
    (out / 'profile.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    print(json.dumps(report['late_ms']))
    for name, row in list(report.get('parts', {}).items())[:40]:
        print(f"{name:38} n={row['calls']:6} self {row['self_ms_per_s']:8.2f} ms/s  mean {row['incl_mean_ms']:8.3f}  "
              f"max {row['incl_max_ms']:7.1f}  running {row['running_share_of_self']}")
    for key in ('store_lock_held_ms', 'store_lock_waited_ms', 'gc', 'late'):
        if key in report:
            print(key, json.dumps(report[key]))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
