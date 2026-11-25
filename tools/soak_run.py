"""Run the approved RC2 soak: workload A, then workload B, each in its own process.

    python tools/soak_run.py --root DIR --media DIR --videos DIR [--a 150 --b 90] [--compress 1]

Each workload gets a fresh data folder under ROOT/run-*/<workload>/data, which
is deleted afterwards; samples.jsonl, summary.json (and tracemalloc.json for A)
are kept. A hard limit of the workload's length plus 10 minutes ends a stuck
process. Creating ROOT/STOP stops the running workload at its next step and
skips the rest.
"""
from __future__ import annotations

import argparse
import json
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
    ap.add_argument('--a', type=float, default=150)
    ap.add_argument('--b', type=float, default=90)
    ap.add_argument('--a-warmup', type=float, default=15)
    ap.add_argument('--b-warmup', type=float, default=10)
    ap.add_argument('--compress', type=float, default=1.0)
    ap.add_argument('--only', default='AB')
    args = ap.parse_args()
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    stop = root / 'STOP'
    run = root / ('run-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    run.mkdir()
    log = {'started': datetime.now().isoformat(timespec='seconds'), 'workloads': []}
    for workload, minutes, warmup in (('A', args.a, args.a_warmup), ('B', args.b, args.b_warmup)):
        if workload not in args.only:
            continue
        if stop.exists():
            log['workloads'].append({'workload': workload, 'skipped': 'stop file present'})
            break
        out = run / workload
        data = out / 'data'
        out.mkdir()
        cmd = [sys.executable, '-u', str(HERE / 'soak_ui.py'), '--workload', workload, '--minutes', str(minutes),
               '--warmup', str(warmup), '--data', str(data), '--media', args.media, '--videos', args.videos,
               '--out', str(out), '--stop', str(stop), '--compress', str(args.compress)]
        began = time.monotonic()
        entry = {'workload': workload, 'minutes': minutes, 'warmup': warmup,
                 'started': datetime.now().isoformat(timespec='seconds')}
        print(f'workload {workload}: {minutes} min starting', flush=True)
        with (out / 'process.log').open('w', encoding='utf-8') as handle:
            try:
                result = subprocess.run(cmd, stdout=handle, stderr=subprocess.STDOUT, timeout=(minutes + 10) * 60)
                entry['exit_code'] = result.returncode
            except subprocess.TimeoutExpired:
                entry['exit_code'] = 'killed at the hard limit'
        entry['minutes_elapsed'] = round((time.monotonic() - began) / 60, 1)
        shutil.rmtree(data, ignore_errors=True)
        entry['data_folder_removed'] = not data.exists()
        log['workloads'].append(entry)
        print(f'workload {workload}: finished ({entry["exit_code"]}, {entry["minutes_elapsed"]} min)', flush=True)
        (run / 'run.json').write_text(json.dumps(log, indent=1), encoding='utf-8')
    log['finished'] = datetime.now().isoformat(timespec='seconds')
    (run / 'run.json').write_text(json.dumps(log, indent=1), encoding='utf-8')
    print('run folder:', run, flush=True)


if __name__ == '__main__':
    main()
