"""Read a soak run (tools/soak_run.py) and print the acceptance table; draw charts.

    python tools/soak_report.py RUN_FOLDER [--charts OUT_DIR] [--compare EARLIER_RUN_FOLDER]

Warm-up minutes are dropped before any trend is fitted. Slopes are least-squares
lines against time. Workload B's memory cost per request is the slope of
private memory against stored request rows. --compare draws each workload of
RUN_FOLDER over the same workload of an earlier run (compare-A.png, compare-B.png).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
from pathlib import Path


def load(folder: Path):
    rows = [json.loads(line) for line in (folder / 'samples.jsonl').read_text(encoding='utf-8').splitlines() if line]
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
    trace = folder / 'tracemalloc.json'
    return rows, summary, (json.loads(trace.read_text(encoding='utf-8')) if trace.exists() else [])


def slope(xs, ys):
    if len(xs) < 3:
        return 0.0
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def analyse(rows, summary, warmup):
    warm = [r for r in rows if r['minute'] < warmup]
    after = [r for r in rows if r['minute'] >= warmup]
    active = [r for r in after if r.get('phase', 'active') == 'active']
    idle = [r for r in after if r.get('phase') == 'idle']
    hours = [r['minute'] / 60 for r in after]
    private = [r['private_mb'] for r in after]
    working = [r['working_set_mb'] for r in after]
    handles = [r['handles'] for r in after]
    threads = [r.get('threads_app', r['threads']) for r in after]
    threads_raw = [r['threads'] for r in after]
    quiet = [r for r in active if not r.get('view_events')]
    events = [r for r in active if r.get('view_events')]
    warm_handles = statistics.fmean(r['handles'] for r in warm) if warm else statistics.fmean(handles[:5])
    objects = [(r['minute'] / 60, r['python_objects']) for r in after if r.get('python_objects')]
    stats = rows[-1]['stats']
    result = {
        'heap': summary.get('heap'), 'trace_run': summary.get('trace_run'),
        'samples_after_warmup': len(after), 'idle_samples': len(idle),
        'private_start_mb': private[0] if private else None, 'private_end_mb': private[-1] if private else None,
        'private_min_mb': min(private) if private else None, 'private_max_mb': max(private) if private else None,
        'private_slope_mb_per_h': round(slope(hours, private), 2),
        'working_set_slope_mb_per_h': round(slope(hours, working), 2),
        'private_rise_mb': round(private[-1] - private[0], 1) if private else None,
        'handles_min': min(handles), 'handles_max': max(handles), 'handles_warm_avg': round(warm_handles, 1),
        # The band is a leak check: active minutes against the (active) warm-up. Idle minutes are
        # reported apart, because a paused cover stops its decoder threads and their handles.
        'handles_max_dev': round(max(abs(r['handles'] - warm_handles) for r in active), 1),
        'handles_max_dev_all_minutes': round(max(abs(h - warm_handles) for h in handles), 1),
        'handles_idle_min': min((r['handles'] for r in idle), default=None),
        'handles_slope_per_h': round(slope(hours, handles), 2),
        'handles_active_slope_per_h': round(slope([r['minute'] / 60 for r in active], [r['handles'] for r in active]), 2),
        'threads_min': min(threads), 'threads_max': max(threads),
        'threads_raw_max': max(threads_raw),
        'threads_instrumentation': max((r.get('threads_instrumentation', 0) for r in after), default=0),
        'late_p95_median_ms': statistics.median(r['late_p95_ms'] for r in active),
        'late_p95_worst_ms': max(r['late_p95_ms'] for r in active),
        'late_max_worst_ms': max(r['late_max_ms'] for r in after),
        'late_max_quiet_ms': max((r['late_max_ms'] for r in quiet), default=0),
        'late_max_with_view_events_ms': max((r['late_max_ms'] for r in events), default=0),
        'late_max_idle_ms': max((r['late_max_ms'] for r in idle), default=0),
        'minutes_over_60ms': sum(1 for r in after if r['late_max_ms'] > 60),
        'late_max_median_ms': statistics.median(r['late_max_ms'] for r in after),
        'cpu_avg_active_one_core': round(statistics.fmean(r['cpu_one_core_pct'] for r in active), 2),
        'cpu_p95_active_one_core': round(sorted(r['cpu_one_core_pct'] for r in active)[int(0.95 * (len(active) - 1))], 2),
        'cpu_max_active_one_core': round(max(r['cpu_one_core_pct'] for r in active), 2),
        'cpu_avg_idle_one_core': round(statistics.fmean(r['cpu_one_core_pct'] for r in idle), 2) if idle else None,
        'cpu_max_idle_one_core': round(max(r['cpu_one_core_pct'] for r in idle), 2) if idle else None,
        'motion_cache_max_mb': max(r['motion_cache_mb'] for r in rows),
        'motion_cache_end_mb': rows[-1]['motion_cache_mb'], 'motion_cache_entries_end': rows[-1]['motion_cache_entries'],
        'history_start': after[0]['history_rows'] if after else None, 'history_end': rows[-1]['history_rows'],
        'objects_slope_per_h': round(slope([o[0] for o in objects], [o[1] for o in objects]), 1) if objects else None,
        'objects_first': objects[0][1] if objects else None, 'objects_last': objects[-1][1] if objects else None,
        'errors_end': rows[-1]['errors'], 'stats_end': stats,
        'set_aside_check': {k: stats.get(k) for k in ('designated', 'set_aside', 'retried', 'retry_delivered',
                                                      'designated_lost')} | {'open_at_end': summary.get('designated_open')},
        'exceptions': summary.get('exception_count'), 'qt_unexpected': summary.get('qt_first'),
        'player_errors': summary.get('player_errors'),
        'qt': summary.get('qt'), 'network_blocked': summary.get('network_blocked'),
        'minutes_run': summary.get('minutes_run'), 'stopped_early': summary.get('stopped_early'),
    }
    if after and 'private_mean_mb' in after[0]:
        # Each minute's mean of 12 samples (every 5 s). The once-a-minute point sample swings by
        # 100 MB or more depending on whether a cover video is decoding at that instant.
        means = [r['private_mean_mb'] for r in after]
        span_h = hours[-1] - hours[0] if len(hours) > 1 else 0
        mean_slope = slope(hours, means)
        result['private_mean_slope_mb_per_h'] = round(mean_slope, 2)
        result['private_mean_fitted_rise_mb'] = round(mean_slope * span_h, 1)
        result['private_low_slope_mb_per_h'] = round(slope(hours, [r['private_low_mb'] for r in after]), 2)
        result['private_high_slope_mb_per_h'] = round(slope(hours, [r['private_high_mb'] for r in after]), 2)
        first = [r['private_mean_mb'] for r in after if r['minute'] < after[0]['minute'] + 30]
        last = [r['private_mean_mb'] for r in after if r['minute'] > after[-1]['minute'] - 30]
        result['private_mean_first_30_min_mb'] = round(statistics.fmean(first), 1)
        result['private_mean_last_30_min_mb'] = round(statistics.fmean(last), 1)
        result['private_mean_window_rise_mb'] = round(statistics.fmean(last) - statistics.fmean(first), 1)
        result['private_idle_levels_mb'] = [(round(r['minute']), r['private_mean_mb']) for r in idle]
        if len(idle) >= 3:
            result['private_idle_slope_mb_per_h'] = round(slope([r['minute'] / 60 for r in idle],
                                                                [r['private_mean_mb'] for r in idle]), 2)
        added_rows = [r['history_rows'] for r in after]
        if added_rows and added_rows[-1] > added_rows[0]:
            result['private_mean_kb_per_request'] = round(slope(added_rows, means) * 1024, 1)
    if after and 'heap_alloc_mb' in after[0]:
        result['heap_alloc_slope_mb_per_h'] = round(slope(hours, [r['heap_alloc_mb'] for r in after]), 2)
        result['heap_commit_slope_mb_per_h'] = round(slope(hours, [r['heap_commit_mb'] for r in after]), 2)
        result['heap_commit_start_end_mb'] = (after[0]['heap_commit_mb'], after[-1]['heap_commit_mb'])
    added = [r['history_rows'] for r in after]
    if added and added[-1] > added[0]:
        result['private_kb_per_request'] = round(slope(added, private) * 1024, 1)
        result['requests_added_after_warmup'] = added[-1] - added[0]
    return result


def chart(rows, warmup, title, path: Path, budget_mb=None):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen
    app = QGuiApplication.instance() or QGuiApplication([])
    memory = ('Private memory, MB: mean of each minute (dark red) and the once-a-minute sample (orange)',
              [('private_mb', '#fdba74'), ('private_mean_mb', '#991b1b')]) if 'private_mean_mb' in rows[0] else         ('Private memory (orange) and working set (grey), MB', [('private_mb', '#c2410c'), ('working_set_mb', '#64748b')])
    panels = [memory,
              ('Handles', [('handles', '#1d4ed8')]), ('Threads', [('threads', '#047857')]),
              ('UI timer lateness per minute (ms): 95th percentile (violet) and maximum (pink)',
               [('late_p95_ms', '#7c3aed'), ('late_max_ms', '#db2777')])]
    if 'heap_commit_mb' in rows[0]:
        panels.insert(1, ('Heap committed (orange) and allocated (grey), MB', [('heap_commit_mb', '#c2410c'),
                                                                              ('heap_alloc_mb', '#64748b')]))
    if budget_mb:
        panels.append(('Motion cache on disk (MB); dashed line is the budget', [('motion_cache_mb', '#b45309')]))
        panels.append(('Stored request rows', [('history_rows', '#0f766e')]))
    w, ph, pad = 1100, 210, 56
    image = QImage(w, 60 + ph * len(panels), QImage.Format.Format_ARGB32)
    image.fill(QColor('#ffffff'))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(QFont('Segoe UI', 13, QFont.Weight.DemiBold))
    p.setPen(QColor('#111827'))
    p.drawText(QRectF(pad, 12, w - 2 * pad, 30), Qt.AlignmentFlag.AlignLeft, title)
    xmax = max(r['minute'] for r in rows) or 1
    for i, (label, series) in enumerate(panels):
        top = 60 + i * ph
        box = QRectF(pad, top + 24, w - 2 * pad, ph - 60)
        values = [r[k] for r in rows for k, _ in series]
        if budget_mb and series[0][0] == 'motion_cache_mb':
            values.append(budget_mb)
        lo, hi = min(values), max(values)
        if hi - lo < 1e-9:
            hi = lo + 1
        span = hi - lo
        lo, hi = lo - span * 0.08, hi + span * 0.08
        p.setFont(QFont('Segoe UI', 10))
        p.setPen(QColor('#374151'))
        p.drawText(QRectF(pad, top, w, 20), Qt.AlignmentFlag.AlignLeft, label)
        warm = QRectF(box.left(), box.top(), box.width() * warmup / xmax, box.height())
        p.fillRect(warm, QColor('#f3f4f6'))
        for r in rows:
            if r.get('phase') == 'idle':
                x0 = box.left() + box.width() * (r['minute'] - 1) / xmax
                p.fillRect(QRectF(x0, box.top(), box.width() / xmax, box.height()), QColor('#e0f2fe'))
        p.setPen(QPen(QColor('#d1d5db'), 1))
        p.drawRect(box)
        p.setPen(QColor('#6b7280'))
        p.setFont(QFont('Segoe UI', 8))
        p.drawText(QRectF(0, box.top() - 6, pad - 6, 14), Qt.AlignmentFlag.AlignRight, f'{hi:.0f}')
        p.drawText(QRectF(0, box.bottom() - 8, pad - 6, 14), Qt.AlignmentFlag.AlignRight, f'{lo:.0f}')
        for minute in range(0, int(xmax) + 1, 30):
            x = box.left() + box.width() * minute / xmax
            p.drawText(QRectF(x - 20, box.bottom() + 2, 40, 14), Qt.AlignmentFlag.AlignHCenter, f'{minute}m')

        def point(r, key):
            return QPointF(box.left() + box.width() * r['minute'] / xmax,
                           box.bottom() - box.height() * (r[key] - lo) / (hi - lo))
        if budget_mb and series[0][0] == 'motion_cache_mb':
            y = box.bottom() - box.height() * (budget_mb - lo) / (hi - lo)
            p.setPen(QPen(QColor('#9ca3af'), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        for key, colour in series:
            p.setPen(QPen(QColor(colour), 1.6))
            pts = [point(r, key) for r in rows]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
    p.setPen(QColor('#6b7280'))
    p.setFont(QFont('Segoe UI', 8))
    p.drawText(QRectF(pad, image.height() - 18, w, 14), Qt.AlignmentFlag.AlignLeft,
               'Grey band: warm-up, excluded from the trends. Blue bands: idle periods (song paused, nothing happening).')
    p.end()
    image.save(str(path))


def compare_chart(old_rows, new_rows, old_name, new_name, title, path: Path):
    """The earlier run (grey) and this run (colour) on the same axes, minute by minute."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen
    app = QGuiApplication.instance() or QGuiApplication([])
    panels = [('Private memory, MB', 'private_mb', '#c2410c'),
              ('UI timer lateness, worst in each minute (ms); dashed line is the 60 ms limit', 'late_max_ms', '#db2777'),
              ('UI timer lateness, 95th percentile in each minute (ms); dashed line is the 35 ms limit', 'late_p95_ms', '#7c3aed'),
              ('CPU, percent of one core', 'cpu_one_core_pct', '#047857'),
              ('Handles', 'handles', '#1d4ed8')]
    limits = {'late_max_ms': 60, 'late_p95_ms': 35}
    w, ph, pad = 1100, 200, 56
    image = QImage(w, 84 + ph * len(panels), QImage.Format.Format_ARGB32)
    image.fill(QColor('#ffffff'))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(QFont('Segoe UI', 13, QFont.Weight.DemiBold))
    p.setPen(QColor('#111827'))
    p.drawText(QRectF(pad, 12, w - 2 * pad, 30), Qt.AlignmentFlag.AlignLeft, title)
    p.setFont(QFont('Segoe UI', 9))
    p.setPen(QColor('#6b7280'))
    p.drawText(QRectF(pad, 40, w - 2 * pad, 18), Qt.AlignmentFlag.AlignLeft,
               f'Grey: {old_name}. Colour: {new_name}. Minutes from the start of each run.')
    xmax = max(r['minute'] for r in old_rows + new_rows) or 1
    for i, (label, key, colour) in enumerate(panels):
        top = 84 + i * ph
        box = QRectF(pad, top + 24, w - 2 * pad, ph - 60)
        values = [r[key] for r in old_rows + new_rows]
        if key in limits:
            values.append(limits[key])
        lo, hi = min(values), max(values)
        if hi - lo < 1e-9:
            hi = lo + 1
        span = hi - lo
        lo, hi = max(0.0, lo - span * 0.08) if key != 'private_mb' else lo - span * 0.08, hi + span * 0.08
        p.setFont(QFont('Segoe UI', 10))
        p.setPen(QColor('#374151'))
        p.drawText(QRectF(pad, top, w, 20), Qt.AlignmentFlag.AlignLeft, label)
        for r in new_rows:
            if r.get('phase') == 'idle':
                x0 = box.left() + box.width() * (r['minute'] - 1) / xmax
                p.fillRect(QRectF(x0, box.top(), box.width() / xmax, box.height()), QColor('#e0f2fe'))
        p.setPen(QPen(QColor('#d1d5db'), 1))
        p.drawRect(box)
        p.setPen(QColor('#6b7280'))
        p.setFont(QFont('Segoe UI', 8))
        p.drawText(QRectF(0, box.top() - 6, pad - 6, 14), Qt.AlignmentFlag.AlignRight, f'{hi:.0f}')
        p.drawText(QRectF(0, box.bottom() - 8, pad - 6, 14), Qt.AlignmentFlag.AlignRight, f'{lo:.0f}')
        for minute in range(0, int(xmax) + 1, 30):
            x = box.left() + box.width() * minute / xmax
            p.drawText(QRectF(x - 20, box.bottom() + 2, 40, 14), Qt.AlignmentFlag.AlignHCenter, f'{minute}m')

        def y_of(v):
            return box.bottom() - box.height() * (min(max(v, lo), hi) - lo) / (hi - lo)
        if key in limits:
            p.setPen(QPen(QColor('#9ca3af'), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(box.left(), y_of(limits[key])), QPointF(box.right(), y_of(limits[key])))
        for rows, pen in ((old_rows, QPen(QColor('#9ca3af'), 1.4)), (new_rows, QPen(QColor(colour), 1.7))):
            p.setPen(pen)
            pts = [QPointF(box.left() + box.width() * r['minute'] / xmax, y_of(r[key])) for r in rows]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
    p.setPen(QColor('#6b7280'))
    p.setFont(QFont('Segoe UI', 8))
    p.drawText(QRectF(pad, image.height() - 18, w, 14), Qt.AlignmentFlag.AlignLeft,
               'Blue bands: idle periods in this run (song paused, nothing happening).')
    p.end()
    image.save(str(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('run')
    ap.add_argument('--charts', default='')
    ap.add_argument('--compare', default='', help='an earlier run folder to draw under this one')
    ap.add_argument('--names', default='earlier run,this run')
    args = ap.parse_args()
    run = Path(args.run)
    report = {}
    for workload, warmup in (('A', None), ('B', None), ('T', None)):
        folder = run / workload
        if not (folder / 'summary.json').exists():
            continue
        rows, summary, trace = load(folder)
        warmup = summary['warmup_minutes']
        report[workload] = analyse(rows, summary, warmup)
        report[workload]['tracemalloc_last'] = trace[-1] if trace else None
        if args.charts:
            out = Path(args.charts)
            out.mkdir(parents=True, exist_ok=True)
            label = {'A': 'fixed history and artwork', 'B': 'growing history, rotating covers',
                     'T': 'memory-tracing run of workload A'}[workload]
            chart(rows, warmup, f'Workload {workload} ({label})',
                  out / f'soak-{workload}.png', budget_mb=summary.get('cache_budget_mb') if workload == 'B' else None)
            earlier = Path(args.compare) / workload if args.compare else None
            if earlier is not None and (earlier / 'samples.jsonl').exists():
                old_name, new_name = args.names.split(',', 1)
                compare_chart(load(earlier)[0], rows, old_name, new_name,
                              f'Workload {workload}: {old_name} and {new_name}', out / f'compare-{workload}.png')
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
