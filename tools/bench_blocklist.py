"""Time blocklist matching: the lookup itself apart from what a whole request costs.

    python tools/bench_blocklist.py [--rules 0,100,4999] [--repeat 2000] [--json OUT.json]

Invented songs and viewers, a throwaway folder, a stub catalog: no real profile, no network. For
each number of rules it reports the median and 95th percentile, in microseconds, of:

* names:    normalising the title and artist and splitting the credit (the same whatever the rules)
* viewer / link / track:  one viewer_match, link_match or track_match that finds nothing (the usual
            case, and the slowest one for a matcher that reads the rules one by one)
* track_hit:  a track_match caught by the last rule in the list
* request:  a whole "!sr" from chat to the row in SQLite (blocklist checks, limits, admission)
* change:   adding a rule and removing it again (each writes the whole file and flushes it to disk)

It uses only the public Blocklist methods, so it times any version of spindle/policy.py the same way.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def rules_file(folder: Path, count: int):
    """A blocklist.json of ``count`` rules: artists, songs and viewers in turn; the last is an artist."""
    from spindle.policy import normalize, song_key
    rules = []
    for i in range(count):
        kind = ('song', 'viewer', 'artist')[(i - count) % 3]        # -1 % 3 = 2: ends with an artist
        if kind == 'artist':
            label = f'Unwanted Band {i}'
            rules.append({'kind': kind, 'key': normalize(label), 'label': label})
        elif kind == 'viewer':
            rules.append({'kind': kind, 'key': f'blocked-{i}', 'label': f'viewer_{i}'})
        else:
            rules.append({'kind': kind, 'key': song_key(f'Tired Song {i}', f'Nobody {i}'), 'label': f'Tired Song {i}',
                          'provider': 'apple_music', 'track_id': str(700000 + i)})
    (folder / 'blocklist.json').write_text(json.dumps({'version': 1, 'rules': rules}), encoding='utf-8')
    return rules[-1]['label'] if rules else ''


def timed(call, repeat: int) -> dict:
    spent = []
    for i in range(repeat):
        t0 = time.perf_counter_ns()
        call(i)
        spent.append((time.perf_counter_ns() - t0) / 1000)
    spent.sort()
    return {'median_us': round(statistics.median(spent), 2), 'p95_us': round(spent[int(len(spent) * 0.95)], 2)}


def measure(count: int, repeat: int) -> dict:
    from spindle.commands import CommandEngine
    from spindle.models import Track
    from spindle.policy import Blocklist, credited_names, song_key
    from spindle.queue_store import QueueStore
    from spindle.settings import Settings

    title, artist = 'Paper Comets (feat. Ren Aoki)', 'Juniper Vale & Sola Park'
    with tempfile.TemporaryDirectory(prefix='spindle-bench-') as tmp:
        folder = Path(tmp)
        last = rules_file(folder, count)
        blocklist = Blocklist(folder)
        assert len(blocklist.rules()) == count

        def names(_i):
            credited_names(artist, title)
            song_key(title, artist)
        out = {'rules': count, 'names': timed(names, repeat),
               'viewer': timed(lambda i: blocklist.viewer_match('v-fan', 'fan'), repeat),
               'link': timed(lambda i: blocklist.link_match('apple_music', '100001'), repeat),
               'track': timed(lambda i: blocklist.track_match('apple_music', '100001', title, artist), repeat)}
        if last:
            assert blocklist.track_match('apple_music', '100001', title, last)
            out['track_hit'] = timed(lambda i: blocklist.track_match('apple_music', '100001', title, last), repeat)

        class Catalog:
            made = 0

            def best(self, query, prefer_clean=False):
                self.made += 1
                return Track(f'{title} {self.made}', artist, 'Album', 180_000, str(100000 + self.made),
                             f'https://music.apple.com/us/song/x/{100000 + self.made}')
        store = QueueStore(folder / 'requests.db')
        try:
            requests = min(repeat, 300)
            settings = Settings(native_queue_enabled=False, cooldown_seconds=0, max_per_viewer=5,
                                max_queue=requests + 100)
            engine = CommandEngine(store, Catalog(), settings)
            engine.policy = blocklist
            replies = []
            out['request'] = timed(lambda i: replies.append(engine.handle(f'v{i}', f'fan{i}', f'!sr paper {i}')), requests)
            assert all('Request saved' in r for r in replies), replies[:3]
        finally:
            store.close()

        def add_and_remove(_i):
            blocklist.add('artist', 'Added Band')
            blocklist.remove('artist', 'added band')
        out['change'] = timed(add_and_remove, 20)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--rules', default='0,100,4999')
    ap.add_argument('--repeat', type=int, default=2000)
    ap.add_argument('--json', default='')
    args = ap.parse_args()
    results = [measure(int(n), args.repeat) for n in args.rules.split(',')]
    columns = ('names', 'viewer', 'link', 'track', 'track_hit', 'request', 'change')
    print('median / p95, microseconds')
    print('rules'.rjust(6) + ''.join(c.rjust(20) for c in columns))
    for r in results:
        print(str(r['rules']).rjust(6) + ''.join(
            (f'{r[c]["median_us"]} / {r[c]["p95_us"]}' if c in r else '-').rjust(20) for c in columns))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
