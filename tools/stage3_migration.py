"""Q2: profiles made by the released versions themselves, opened by this source tree. Offline.

    python tools/stage3_migration.py OUT_DIR

Takes the code of Spindle 0.7.0, 0.8.0, 0.9.0 and the Stage 2 preview out of Git, and lets each one
create its own settings and request database (invented songs and viewers) in a new folder under
OUT_DIR. Then this version opens each profile three times, with the real window (offscreen), a fake
Apple Music and a fake Twitch; in the third the streamer settles the uncertain request, so a waiting
one is sent. The pre-upgrade backup is then restored. Writes migration.json, which names the commit.
Exit code 0 only if every check holds and app.py and spindle/ were those of that commit; 1 for a
failed check; 4 when only the files were changed. Developers only: Windows Credential Manager is
never opened, and no network connection is allowed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE)]
from source_state import judge, source_state, still  # noqa: E402
STAGE2 = '1f721c2edd838f3e8b7853d54c86336f7308783a'
VERSIONS = {'0.7.0': 'v0.7.0', '0.8.0': 'v0.8.0', '0.9.0': 'v0.9.0', 'stage2': STAGE2}
CLIENT = '0123456789abcdef0123456789abcdef'

# Runs under the OLD code (its folder is first on sys.path): a database and settings of its own making.
BUILD = r'''
import json, os, sys
from pathlib import Path
name, client = sys.argv[1:3]
from spindle.queue_store import QueueStore
from spindle.models import Track
from spindle.settings import Settings, data_dir
folder = data_dir()
s = Settings()
for key, value in dict(twitch_client_id='synthetic-twitch-id', max_queue=41, max_per_viewer=4, cooldown_seconds=33,
                       allow_explicit=False, native_queue_enabled=True, requests_enabled=False).items():
    setattr(s, key, value)
if hasattr(s, 'spotify_client_id'):
    s.spotify_client_id = client
s.save()
store = QueueStore(folder / 'requests.db')
ids = {}
def add(label, n, **kw):
    track = Track(f'Fixture {label}', 'Caf\u00e9 \u00d8rsted', 'Album', 200000 + n, kw.pop('tid', str(1000000 + n)),
                  'https://music.apple.com/us/song/x/1', explicitness=kw.pop('mark', 'explicit'), **kw.pop('track', {}))
    ids[label] = store.add(track, f'v{n}', f'viewer{n}', cooldown_seconds=0, max_per_viewer=9, max_queue=99, **kw)[0]
    return ids[label]
add('waiting', 1, mark='notExplicit')      # the profile does not allow explicit songs
rid = add('uncertain', 2)
store.mark_add_in_flight(rid, store.claim(rid, 'uia2'), {'playing_next': ['x']})
store.quarantine(rid, 'Sent, but it could not be verified.')
store.mark_queued(add('confirmed', 3))
store.change(add('played', 4), 'played')
store.set_aside(add('held', 5), 'No exact match')
store.change(add('removed', 6), 'removed')
if name in ('0.9.0', 'stage2'):
    for n, label in ((7, 'spotify waiting'), (8, 'spotify uncertain')):
        rid = add(label, n, tid=f'synth{n:017d}', track={'provider': 'spotify'}, sign_in_id='old-sign-in')
    token = store.claim(rid, 'old-sign-in')
    store.mark_add_in_flight(rid, token, {})
    store.quarantine(rid, 'Spotify did not answer.')
if name == 'stage2':
    from spindle.channel_points import RedemptionLedger, Redemption
    ledger = RedemptionLedger(store)
    s.channel_points_enabled = s.channel_points_reward_managed = True
    s.channel_points_reward_id, s.channel_points_reward_title = 'reward-1', 'Request a song'
    s.save()
    cases = {'pending refund': 'refund_pending', 'sending refund': 'refund_sending', 'pending fulfil': 'fulfil_pending',
             'already refunded': 'refunded', 'for the streamer': 'manual_review'}
    for n, (label, points) in enumerate(cases.items()):
        item = Redemption('b-1', 'reward-1', f'red-{n}', event_message_id=f'm-{n}', client_id='synthetic-twitch-id',
                          managed=True, user_id=f'v{n}', user_name=f'viewer{n}', user_input='Fixture', cost=500,
                          reward_title='Request a song', redeemed_at='2026-12-16T12:00:00Z', points='awaiting')
        ledger.receive(item)
        with store.lock:
            store.conn.execute("UPDATE reward_redemptions SET intake='refused', points=?, writes=? WHERE redemption_id=?",
                               (points, int(points.endswith('_sending')), f'red-{n}'))
            store.conn.commit()
store.close()
print(json.dumps(ids))
'''

# Runs under THIS tree: each start of the upgraded profile.
START = r'''
import json, os, sys, threading
tools, root, settle = sys.argv[1], sys.argv[2], int(sys.argv[3])
sys.path[:0] = [root, tools]
import soak_ui
counters = soak_ui.Counters()
soak_ui.guard_network(counters)
soak_ui.guard_exceptions(counters)
import keyring
from keyring.backend import KeyringBackend
class MemoryKeyring(KeyringBackend):
    priority = 1
    saved = {}
    def get_password(self, service, user): return self.saved.get((service, user))
    def set_password(self, service, user, value): self.saved[(service, user)] = value
    def delete_password(self, service, user): self.saved.pop((service, user), None)
keyring.set_keyring(MemoryKeyring())
from PySide6.QtWidgets import QApplication
app = QApplication(['spindle-migration'])
from spindle import ui
from spindle.catalog import CatalogError
from spindle.native_queue import Delivery
from spindle.providers.session import ProviderSession
class Catalog:
    def best(self, query, prefer_clean=False): raise CatalogError('offline')
    def lookup(self, track_id): raise CatalogError('offline')
    def is_link(self, text): return False
class Bridge:
    background_alpha = allow_focus_handoff = False
    protect_foreground = True
    sent = []
    def enqueue(self, track, first_request=False):
        self.sent.append(track.title)
        return Delivery(True, 'Verified (fixture).')
    def check_present(self, track): return Delivery(False, 'Not visible (fixture).')
    def shutdown(self): pass
bridge = Bridge()
class Services:
    native_queue = bridge
    apple_session = ProviderSession.apple(Catalog(), bridge)
    network = twitch = False
class Answer:
    headers = {}
    def __init__(self, code, status): self.status_code, self.status = code, status
    def json(self): return {'data': [{'id': 'x', 'status': self.status}]}
class Twitch:
    running, user_id, writes, reads, state = True, 'b-1', [], [], {}
    def _headers(self): return {}
    def _refresh_after_401(self, headers): pass
    def _http(self): return self
    def request(self, method, url, timeout=0, headers=None, params=None, json=None):
        rid = params['id']
        if method == 'GET':
            self.reads.append(rid)
            return Answer(200, self.state.get(rid, 'UNFULFILLED'))
        self.writes.append(rid)
        self.state[rid] = json['status']
        return Answer(200, json['status'])
window = ui.SpindleWindow(start_services=False, services=Services())
app.processEvents()
for _ in range(12):                     # the delivery worker's own passes, many more than it needs
    window.auto_queue.run_once()
sent_before = list(bridge.sent)
if settle:      # the streamer settles the uncertain request, and the confirmed one has played
    window.confirm = lambda *a, **k: True
    window.resolve_uncertain(window._view_for(settle), settle)
    for request in window.store.queued('apple_music'):
        window.resolve(request.id, 'played')
    app.processEvents()
    for _ in range(12):
        window.auto_queue.run_once()
points, twitch = window.points, Twitch()
points.client_id = 'synthetic-twitch-id'
points.granted_scopes, points.broadcaster_type = {'channel:manage:redemptions'}, 'affiliate'
points.session_started('b-1')
for _ in range(4):
    points.sync_once(twitch)
out = {'sent_while_uncertain': sent_before, 'sent': bridge.sent, 'reward_writes': twitch.writes, 'reward_reads': twitch.reads,
       'exceptions': counters.exceptions, 'network_attempts': counters.network_blocked,
       'settings': {k: getattr(window.settings, k, None) for k in ('twitch_client_id', 'max_queue', 'max_per_viewer',
                    'cooldown_seconds', 'allow_explicit', 'requests_enabled', 'spotify_client_id', 'music_service',
                    'channel_points_enabled')}}
window.close()
window.store.close()
out['network_attempts'] = counters.network_blocked      # closing counts too
print(json.dumps(out), flush=True)
os._exit(0)
'''

KILLED = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
from spindle.restore import restore_backup
seen = []
def step(name):
    seen.append(name)
    print(name, flush=True)
    if len(seen) == 3:
        os._exit(9)
restore_backup(sys.argv[2], sys.argv[3], _step=step)
'''


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(db: Path) -> dict:
    conn = sqlite3.connect(f'{db.as_uri()}?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        out = {'version': conn.execute('PRAGMA user_version').fetchone()[0],
               'integrity': conn.execute('PRAGMA integrity_check').fetchone()[0],
               'indexes': sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' "
                                                            "AND name NOT LIKE 'sqlite_%'")),
               'requests': [dict(r) for r in conn.execute('SELECT * FROM song_requests ORDER BY id')]}
        out['redemptions'] = ([dict(r) for r in conn.execute('SELECT * FROM reward_redemptions ORDER BY redemption_id')]
                              if 'reward_redemptions' in tables else [])
        return out
    finally:
        conn.close()


def child(code: str, *args, code_root: Path, local: Path):
    env = dict(os.environ, LOCALAPPDATA=str(local), QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(code_root),
               QT_QPA_FONTDIR=r'C:\Windows\Fonts', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    done = subprocess.run([sys.executable, '-c', code, *map(str, args)], cwd=code_root, env=env, capture_output=True,
                          text=True, encoding='utf-8', timeout=180)
    if done.returncode:
        raise RuntimeError(f'exit {done.returncode}: {done.stderr[-1500:]}')
    return json.loads(done.stdout.strip().splitlines()[-1])


def checks_of_starts(name: str, first: dict, second: dict, settled: dict) -> dict:
    """What every start must keep to. The third counts most: only there a request is really sent."""
    starts = (first, second, settled)
    checks = {'no network, no exceptions': not any(s['network_attempts'] or s['exceptions'] for s in starts)}
    if name == 'stage2':
        # red-0 and red-2 were pending (one write each); red-1 was being sent (read first, then one
        # write, because Twitch still shows it open); the refunded and the held one are left alone.
        checks['reward decisions sent once each'] = sorted(first['reward_writes']) == ['red-0', 'red-1', 'red-2']
        checks['an unfinished write was read before it was repeated'] = first['reward_reads'] == ['red-1']
        checks['nothing sent again after a restart'] = not second['reward_writes'] and not settled['reward_writes']
    else:
        checks['no reward calls'] = not any(s['reward_writes'] or s['reward_reads'] for s in starts)
    return checks


def one(name: str, ref: str, out: Path) -> dict:
    from spindle.queue_store import StoreMigrationError
    from spindle.restore import RestoreRefused, restore_backup, spindle_closed
    checks, facts = {}, {}
    base = out / name
    code, local = base / 'code', base / 'profile'
    code.mkdir(parents=True)
    local.mkdir()
    archive = subprocess.run(['git', '-C', str(ROOT), 'archive', ref, 'spindle'], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(code, filter='data')
    ids = child(BUILD, name, CLIENT, code_root=code, local=local)
    shutil.rmtree(code)
    db = local / 'Spindle' / 'requests.db'
    before = read(db)
    old_file = digest(db)
    facts['before'] = {'schema': before['version'], 'requests': len(before['requests']),
                       'redemptions': len(before['redemptions']), 'sha256': old_file}

    first = child(START, HERE, ROOT, 0, code_root=ROOT, local=local)
    after = read(db)
    backups = sorted(db.parent.glob('requests.db.pre-v*'))
    second = child(START, HERE, ROOT, 0, code_root=ROOT, local=local)
    again = read(db)
    current_backup_state = sorted(db.parent.glob('requests.db.pre-v*'))
    settled = child(START, HERE, ROOT, ids['uncertain'], code_root=ROOT, local=local)
    end = read(db)
    done = {r['id']: r for r in end['requests']}
    facts['after'] = {'schema': after['version'], 'requests': len(after['requests']), 'indexes': after['indexes'],
                      'backups': [{'name': b.name, 'sha256': digest(b)} for b in backups]}
    facts['first_start'], facts['second_start'], facts['after_settling'] = first, second, settled

    was = {r['id']: r for r in before['requests']}
    now = {r['id']: r for r in after['requests']}
    fixed = ('title', 'artist', 'album', 'duration_ms', 'track_id', 'url', 'viewer_id', 'viewer_name', 'created_at',
             'explicitness')
    checks['every request is still there'] = set(was) == set(now) and len(was) == len(ids)
    checks['song, viewer and id unchanged'] = all(was[i][k] == now[i][k] for i in was for k in fixed)
    checks['every request names a provider'] = all(
        r['provider'] == ('spotify' if r['track_id'].startswith('synth') else 'apple_music') for r in now.values())
    checks['integrity ok'] = after['integrity'] == again['integrity'] == end['integrity'] == 'ok'
    checks['settings kept'] = (first['settings']['max_queue'], first['settings']['max_per_viewer'],
                               first['settings']['cooldown_seconds'], first['settings']['allow_explicit'],
                               first['settings']['requests_enabled'], first['settings']['twitch_client_id']) == (
        41, 4, 33, False, False, 'synthetic-twitch-id')
    if name in ('0.9.0', 'stage2'):
        checks['Spotify client id kept'] = first['settings']['spotify_client_id'] == CLIENT
        spotify = [i for i in was if was[i]['provider'] == 'spotify']
        checks['Spotify requests keep their old sign-in'] = bool(spotify) and all(
            now[i]['delivery_backend'] == 'old-sign-in' for i in spotify)
    checks['nothing is sent past an uncertain request'] = not first['sent'] and not second['sent'] and \
        not settled['sent_while_uncertain']
    checks['once it is settled, only the waiting request is sent, once'] = settled['sent'] == ['Fixture waiting'] and \
        done[ids['waiting']]['status'] == 'queued' and done[ids['uncertain']]['status'] in ('removed', 'played')
    checks['the uncertain request was not retried'] = now[ids['uncertain']]['status'] == 'verifying' and \
        again['requests'][ids['uncertain'] - 1]['attempts'] == now[ids['uncertain']]['attempts']
    checks.update(checks_of_starts(name, first, second, settled))
    checks['a second start changes no request'] = after['requests'] == again['requests']
    needs_backup = before['version'] < after['version']
    checks['one backup, only when the layout changed'] = len(backups) == int(needs_backup) and \
        current_backup_state == backups
    if name == 'stage2':
        kept = {r['redemption_id']: r['points'] for r in end['redemptions']}
        checks['held and finished decisions unchanged'] = (kept['red-3'], kept['red-4']) == ('refunded', 'manual_review')
        checks['no redemption lost'] = len(end['redemptions']) == len(before['redemptions'])

    # ---- going back: the restore, with refusals first
    if needs_backup:
        backup = backups[0]
        backup_was = digest(backup)
        saved = read(backup)
        checks['the backup holds the original data'] = saved['requests'] == before['requests'] and \
            saved['version'] == before['version']
        current = digest(db)

        def refused(work) -> bool:
            try:
                work()
            except (RestoreRefused, StoreMigrationError):
                return digest(db) == current
            return False
        with spindle_closed(db.parent):                 # as a running Spindle holds it
            checks['restore refused while Spindle runs'] = refused(lambda: restore_backup(db, backup))
        bad = base / 'corrupt.bak'
        bad.write_bytes(backup.read_bytes()[:3000])
        checks['corrupt backup refused'] = refused(lambda: restore_backup(db, bad))
        foreign = base / 'foreign.bak'
        conn = sqlite3.connect(foreign)
        conn.execute('CREATE TABLE notes (text TEXT)')
        conn.commit()
        conn.close()
        checks['foreign database refused'] = refused(lambda: restore_backup(db, foreign))

        # The restoring process is killed as it starts swapping files, as a power cut would.
        killed = subprocess.run([sys.executable, '-c', KILLED, str(ROOT), str(db), str(backup)], cwd=ROOT,
                                capture_output=True, text=True, timeout=60,
                                env=dict(os.environ, LOCALAPPDATA=str(local), QT_QPA_PLATFORM='offscreen'))
        steps, interrupted = killed.stdout.split(), killed.returncode == 9
        # The next command finishes or undoes the interrupted one first, then restores.
        result = restore_backup(db, backup)
        restored = read(db)
        facts['restore'] = {'steps_before_interruption': steps, 'kept': Path(result.kept).name if result.kept else ''}
        checks['restore after an interruption gives the original data back'] = interrupted and \
            restored['requests'] == before['requests'] and restored['version'] == before['version']
        checks['the replaced database is kept'] = bool(result.kept) and Path(result.kept).exists()
        checks['the backup itself is untouched'] = digest(backup) == backup_was
        # And the matching old version opens it (its own code, from Git again).
        code.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(code, filter='data')
        opened = child("import json; from spindle.queue_store import QueueStore; from spindle.settings import data_dir; "
                       "s = QueueStore(data_dir()/'requests.db'); print(json.dumps(len(s.pending()))); s.close()",
                       code_root=code, local=local)
        shutil.rmtree(code)
        checks['the old version opens the restored database'] = opened >= 1
    else:
        facts['restore'] = 'Same database layout as this version: no upgrade, so no backup to restore.'
    return {'ref': ref, 'facts': facts, 'checks': checks, 'passed': all(checks.values())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    args = ap.parse_args(argv)
    out = Path(args.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit('Choose an output folder outside the repository.')
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'{out} is not empty: choose a new folder.')
    out.mkdir(parents=True, exist_ok=True)
    os.environ['LOCALAPPDATA'] = str(out)               # nothing here may resolve to the real profile
    sys.path[:0] = [str(ROOT), str(HERE)]
    source = source_state(ROOT)
    results = {}

    def attempt(item):
        name, ref = item
        try:
            return name, one(name, ref, out)
        except Exception as exc:
            return name, {'ref': ref, 'checks': {}, 'passed': False, 'error': f'{type(exc).__name__}: {exc}'}
    with ThreadPoolExecutor(2) as pool:
        for name, result in pool.map(attempt, VERSIONS.items()):
            results[name] = result
    source = still(ROOT, source)
    word, code = judge(True, len(results) == len(VERSIONS) and all(r['passed'] for r in results.values()), source)
    verdict = {'CORRECT': 'PASS', 'FAILED': 'FAIL'}.get(word, word)
    text = json.dumps({'candidate': source['commit'], 'source': source, 'verdict': verdict, 'results': results},
                      indent=2, ensure_ascii=False)
    (out / 'migration.json').write_text(text, encoding='utf-8')
    for name, result in results.items():
        failed = [k for k, ok in result['checks'].items() if not ok]
        print(name, 'PASS' if result['passed'] else 'FAIL', f"{len(result['checks'])} checks", failed or '',
              result.get('error', ''))
    print(verdict, 'for commit', source['commit'] or 'unknown',
          f"with changed files: {', '.join(source['changed'])}" if source['changed'] else '')
    return code


if __name__ == '__main__':
    raise SystemExit(main())
