"""Read a soak run (tools/soak_run.py) and print the acceptance table; draw charts.

    python tools/soak_report.py RUN_FOLDER [--charts OUT_DIR]

Warm-up minutes are dropped before any trend is fitted. Slopes are least-squares
lines against time. Workload B's memory cost per request is the slope of
private memory against stored request rows.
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
    after = [r for r in rows if r['minute'] >= warmup]
    hours = [r['minute'] / 60 for r in after]
    private = [r['private_mb'] for r in after]
    working = [r['working_set_mb'] for r in after]
    handles = [r['handles'] for r in after]
    threads = [r['threads'] for r in after]
    quiet = [r for r in after if not r.get('view_events', [])]
    warm_handles = statistics.fmean(handles[:5]) if handles else 0
    objects = [(r['minute'] / 60, r['python_objects']) for r in after if r['python_objects']]
    result = {
        'samples_after_warmup': len(after),
        'private_start_mb': private[0] if private else None, 'private_end_mb': private[-1] if private else None,
        'private_min_mb': min(private) if private else None, 'private_max_mb': max(private) if private else None,
        'private_slope_mb_per_h': round(slope(hours, private), 2),
        'working_set_slope_mb_per_h': round(slope(hours, working), 2),
        'private_rise_mb': round(private[-1] - private[0], 1) if private else None,
        'handles_min': min(handles), 'handles_max': max(handles), 'handles_warm_avg': round(warm_handles, 1),
        'handles_max_dev': round(max(abs(h - warm_handles) for h in handles), 1),
        'handles_slope_per_h': round(slope(hours, handles), 2),
        'threads_min': min(threads), 'threads_max': max(threads),
        'threads_quiet_first': quiet[0]['threads'] if quiet else None,
        'threads_quiet_last': quiet[-1]['threads'] if quiet else None,
        'threads_quiet_max': max(r['threads'] for r in quiet) if quiet else None,
        'late_p95_median_ms': statistics.median(r['late_p95_ms'] for r in after),
        'late_p95_worst_ms': max(r['late_p95_ms'] for r in after),
        'late_max_quiet_ms': max((r['late_max_ms'] for r in quiet), default=0),
        'late_max_with_view_events_ms': max((r['late_max_ms'] for r in after if r.get('view_events', [])), default=0),
        'cpu_avg_one_core': round(statistics.fmean(r['cpu_one_core_pct'] for r in after), 2),
        'cpu_p95_one_core': round(sorted(r['cpu_one_core_pct'] for r in after)[int(0.95 * (len(after) - 1))], 2),
        'cpu_avg_quiet_one_core': round(statistics.fmean(r['cpu_one_core_pct'] for r in quiet), 2) if quiet else None,
        'motion_cache_max_mb': max(r['motion_cache_mb'] for r in rows),
        'motion_cache_end_mb': rows[-1]['motion_cache_mb'], 'motion_cache_entries_end': rows[-1]['motion_cache_entries'],
        'history_start': after[0]['history_rows'] if after else None, 'history_end': rows[-1]['history_rows'],
        'objects_slope_per_h': round(slope([o[0] for o in objects], [o[1] for o in objects]), 1) if objects else None,
        'objects_first': objects[0][1] if objects else None, 'objects_last': objects[-1][1] if objects else None,
        'errors_end': rows[-1]['errors'], 'stats_end': rows[-1]['stats'],
        'exceptions': summary.get('exception_count'), 'qt_unexpected': summary.get('qt_first'),
        'qt': summary.get('qt'), 'network_blocked': summary.get('network_blocked'),
        'minutes_run': summary.get('minutes_run'), 'stopped_early': summary.get('stopped_early'),
    }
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
    panels = [('Private memory (orange) and working set (grey), MB', [('private_mb', '#c2410c'), ('working_set_mb', '#64748b')]),
              ('Handles', [('handles', '#1d4ed8')]), ('Threads', [('threads', '#047857')]),
              ('UI timer lateness per minute (ms): 95th percentile', [('late_p95_ms', '#7c3aed')])]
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
               'Grey band: warm-up, excluded from the trends.')
    p.end()
    image.save(str(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('run')
    ap.add_argument('--charts', default='')
    args = ap.parse_args()
    run = Path(args.run)
    report = {}
    for workload, warmup in (('A', None), ('B', None)):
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
            chart(rows, warmup, f'Workload {workload} ({"fixed history and artwork" if workload == "A" else "growing history, rotating covers"})',
                  out / f'soak-{workload}.png', budget_mb=summary.get('cache_budget_mb') if workload == 'B' else None)
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
