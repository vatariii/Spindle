"""Run the soak: workload A, then workload B, each in its own process (and an optional tracing run).

    python tools/soak_run.py --root DIR --media DIR --videos DIR [--a 240 --b 120] [--trace 45]
                             [--python SEGMENT_HEAP_PYTHON] [--compress 1]

Each workload gets a fresh data folder under ROOT/run-*/<workload>/data, deleted
afterwards; samples.jsonl and summary.json (and tracemalloc.json for the tracing
run) are kept. A hard limit of the workload's length plus 10 minutes ends a stuck
process. Creating ROOT/STOP stops the running workload at its next step and skips
the rest.

--python runs the workloads with a segment-heap interpreter copy made by
tools/segment_heap_python.py, so memory behaves as in the shipped Spindle.exe.
--trace N adds a separate N-minute run of workload A with memory tracing; the
main runs never trace, so tracing cannot distort their responsiveness figures.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True)
    ap.add_argument('--media', required=True)
    ap.add_argument('--videos', required=True)
    ap.add_argument('--a', type=float, default=240)
    ap.add_argument('--b', type=float, default=120)
    ap.add_argument('--trace', type=float, default=0)
    ap.add_argument('--a-warmup', type=float, default=15)
    ap.add_argument('--b-warmup', type=float, default=10)
    ap.add_argument('--idle-every', type=float, default=30)
    ap.add_argument('--idle-minutes', type=float, default=3)
    ap.add_argument('--compress', type=float, default=1.0)
    ap.add_argument('--only', default='ABT')
    ap.add_argument('--python', default='')
    args = ap.parse_args()
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    stop = root / 'STOP'
    run = root / ('run-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    run.mkdir()
    env = dict(os.environ)
    python = sys.executable
    if args.python:
        python = args.python
        env['PYTHONHOME'] = str(Path(sys._base_executable).parent)
        env['SOAK_SITE'] = str(Path(sys.prefix) / 'Lib' / 'site-packages')
    log = {'started': datetime.now().isoformat(timespec='seconds'), 'python': python, 'workloads': []}
    plan = [('A', 'A', args.a, args.a_warmup, False), ('B', 'B', args.b, args.b_warmup, False)]
    if args.trace:
        plan.append(('T', 'A', args.trace, args.a_warmup, True))
    for name, workload, minutes, warmup, trace in plan:
        if name not in args.only or not minutes:
            continue
        if stop.exists():
            log['workloads'].append({'workload': name, 'skipped': 'stop file present'})
            break
        out = run / name
        data = out / 'data'
        out.mkdir()
        cmd = [python, '-u', str(HERE / 'soak_ui.py'), '--workload', workload, '--minutes', str(minutes),
               '--warmup', str(warmup), '--data', str(data), '--media', args.media, '--videos', args.videos,
               '--out', str(out), '--stop', str(stop), '--compress', str(args.compress),
               '--idle-every', str(args.idle_every), '--idle-minutes', str(args.idle_minutes)]
        if trace:
            cmd.append('--trace')
        began = time.monotonic()
        entry = {'workload': name, 'config': workload, 'trace': trace, 'minutes': minutes, 'warmup': warmup,
                 'started': datetime.now().isoformat(timespec='seconds')}
        print(f'workload {name}: {minutes} min starting', flush=True)
        with (out / 'process.log').open('w', encoding='utf-8') as handle:
            try:
                result = subprocess.run(cmd, stdout=handle, stderr=subprocess.STDOUT, env=env,
                                        timeout=(minutes + 10) * 60)
                entry['exit_code'] = result.returncode
            except subprocess.TimeoutExpired:
                entry['exit_code'] = 'killed at the hard limit'
        entry['minutes_elapsed'] = round((time.monotonic() - began) / 60, 1)
        shutil.rmtree(data, ignore_errors=True)
        entry['data_folder_removed'] = not data.exists()
        log['workloads'].append(entry)
        print(f'workload {name}: finished ({entry["exit_code"]}, {entry["minutes_elapsed"]} min)', flush=True)
        (run / 'run.json').write_text(json.dumps(log, indent=1), encoding='utf-8')
    log['finished'] = datetime.now().isoformat(timespec='seconds')
    (run / 'run.json').write_text(json.dumps(log, indent=1), encoding='utf-8')
    print('run folder:', run, flush=True)


if __name__ == '__main__':
    main()
