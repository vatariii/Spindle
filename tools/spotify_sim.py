"""A local stand-in for the Spotify Web API, for tests and the soak. Developers only.

It answers the exact calls Spindle makes (token, search, track, playback, devices, queue, add to
queue, cover images) through Spindle's real transport allow-list, with invented songs, invented
tokens and generated covers. Nothing reaches the network or Spotify, and no Spotify content is
used. Faults can be injected for the next call: rate limits, quota, server errors, an answer lost
after the write landed, no active device, an expired token.

    account, api = spotify_sim.account(clock=...)       # a SpotifyAccount wired to the simulator
    account.sign_in(); ...                              # signs in at once (no browser)
"""
from __future__ import annotations

import json
import struct
import sys
import threading
import time
import zlib
from urllib.parse import parse_qs, urlsplit

from spindle.providers.spotify.callback import CallbackResult
from spindle.providers.spotify.tokens import MemoryTokenStore
from spindle.providers.spotify.transport import Response, ScriptedTransport, TransportError

SCOPE = 'user-read-playback-state user-read-currently-playing user-modify-playback-state'

_SONGS = (
    ('Paper Comets', ['The Lanterns'], 'Night Ferry', 201000, False),
    ('Glass Harbour', ['Mira Vale'], 'Tidelines', 187000, False),
    ('Static Bloom', ['North Arcade'], 'Signals', 243000, True),
    ('Slow Orbit', ['Juniper', 'Ash'], 'Satellites', 228000, False),
    ('Copper Rain', ['The Lanterns'], 'Night Ferry', 195000, False),
    ('Lighthouse Radio', ['Oro Lane'], 'Coastal', 214000, False),
    ('Midnight Ferris', ['Kite Season'], 'Funfair', 199000, True),
    ('Velvet Static', ['Oro Lane'], 'Coastal', 176000, False),
    ('Harbour Lights', ['Mira Vale'], 'Tidelines', 233000, False),
    ('Northern Wire', ['North Arcade'], 'Signals', 207000, False),
    ('Ember Choir', ['Kite Season'], 'Funfair', 189000, False),
    ('Tin Moon', ['Juniper', 'Ash'], 'Satellites', 221000, False),
)


def refuse_if_frozen():
    if getattr(sys, 'frozen', False):
        raise SystemExit('The Spotify simulator is for development only.')


def track_id(n: int) -> str:
    return f'synth{n:017d}'          # 22 characters, like a Spotify ID, but plainly invented


def png(seed: int, side: int = 8) -> bytes:
    """A tiny valid PNG in one flat invented colour."""
    r, g, b = (seed * 53) % 256, (seed * 97) % 256, (seed * 151) % 256
    raw = b''.join(b'\x00' + bytes((r, g, b)) * side for _ in range(side))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


# This service answers at once; the real one is some 20 to 100 ms away. A call that another thread sends within
# this time of a 429 left before Spindle could know of it. One sent again by the thread that was told never does.
CROSSING_SECONDS = 0.05


class FakeSpotifyAPI:
    """The simulated service. Thread-safe; ``handler`` is the ScriptedTransport callable."""

    def __init__(self, clock=time.monotonic):
        refuse_if_frozen()
        self.clock = clock
        self.lock = threading.RLock()
        self.tracks = {}
        for n, (title, artists, album, ms, explicit) in enumerate(_SONGS, start=1):
            tid = track_id(n)
            self.tracks[tid] = {
                'type': 'track', 'id': tid, 'name': title, 'duration_ms': ms, 'explicit': explicit,
                'artists': [{'name': a} for a in artists],
                'album': {'name': album, 'images': [{'url': f'https://i.scdn.co/image/sim{n:04d}', 'width': 640,
                                                     'height': 640}]},
                'external_urls': {'spotify': f'https://open.spotify.com/track/{tid}'}}
        self.current = track_id(1)
        self.queue: list = []
        self.playing = True
        self.position = 0
        self.device = True
        self.restricted = False
        self.faults: list = []          # injected for the next matching calls, in order
        self.access = ''
        self.refresh = 'sim-refresh-1'
        self.issued = 0
        self.adds = 0                   # adds that landed
        self.landed: dict = {}          # track ID -> adds that landed (the soak checks nothing is sent twice)
        self.calls: dict = {}
        self.requests: dict = {}        # 'GET /v1/me/player', 'POST /v1/me/player/queue', ...: calls that arrived
        self.wait_until = 0.0           # the end of the last wait Spotify asked for (429 Retry-After)
        self.told = (0, 0.0)            # the thread that was told to wait, and when
        self.early_calls = 0            # Web API calls sent in spite of that wait
        self.crossed_calls = 0          # calls of another thread already on their way when the answer came

    # Faults and playback ------------------------------------------------------------------
    def fail_next(self, fault: str, times: int = 1) -> None:
        with self.lock:
            self.faults.extend([fault] * times)

    WRITE_FAULTS = ('server_error', 'lost_after_write', 'no_device')     # only an add can meet these

    def _fault(self, method: str):
        """The next fault, if it applies to this call. Faults wait in order: a fault meant for an add is
        not used up by a read made before it, and 'read_failed' is not used up by an add."""
        with self.lock:
            if not self.faults:
                return None
            head = self.faults[0]
            if head in self.WRITE_FAULTS and method != 'POST':
                return None
            if head == 'read_failed' and method != 'GET':
                return None
            return self.faults.pop(0)

    def advance(self, ms: int) -> None:
        """Move playback on; a finished song gives way to the next queued one."""
        with self.lock:
            if not self.playing or self.current is None:
                return
            self.position += ms
            while self.current is not None and self.position >= self.tracks[self.current]['duration_ms']:
                self.position -= self.tracks[self.current]['duration_ms']
                self.current = self.queue.pop(0) if self.queue else None
            if self.current is None:
                self.position, self.playing = 0, False

    def count(self, method: str, path: str) -> int:
        """How many ``method path`` calls arrived (e.g. ``count('GET', '/v1/me/player')``)."""
        with self.lock:
            return self.requests.get(f'{method} {path}', 0)

    def play(self, tid: str) -> None:
        with self.lock:
            self.current, self.position, self.playing = tid, 0, True

    # The transport ------------------------------------------------------------------------
    def handler(self, method, url, headers, data=None, params=None):
        parts = urlsplit(url)
        host, path = parts.hostname, parts.path
        params = params or {}
        with self.lock:
            self.calls[path] = self.calls.get(path, 0) + 1
            key = f'{method} {path}'
            self.requests[key] = self.requests.get(key, 0) + 1
            if host == 'i.scdn.co':
                n = int(path.rsplit('sim', 1)[-1]) if 'sim' in path else 1
                return Response(200, {'content-type': 'image/png'}, png(n))
            if host == 'accounts.spotify.com':
                return self._token(data or {})
            if host == 'api.spotify.com' and self.clock() < self.wait_until:
                thread, since = self.told
                if threading.get_ident() != thread and self.clock() - since <= CROSSING_SECONDS:
                    self.crossed_calls += 1
                else:
                    self.early_calls += 1
            if headers.get('Authorization') != f'Bearer {self.access}' or not self.access:
                return Response(401, {}, b'{"error":{"status":401,"message":"The access token expired"}}')
            fault = self._fault(method)
            if fault == 'rate_limited':
                self.wait_until = max(self.wait_until, self.clock() + 3)
                self.told = (threading.get_ident(), self.clock())
                return Response(429, {'retry-after': '3'}, b'{"error":{"status":429}}')
            if fault == 'quota':
                self.wait_until = max(self.wait_until, self.clock() + 60)
                self.told = (threading.get_ident(), self.clock())
                return Response(429, {'retry-after': '60'}, b'{"error":{"status":429,"reason":"QUOTA_EXCEEDED"}}')
            if fault == 'expired':
                self.access = ''
                return Response(401, {}, b'{"error":{"status":401,"message":"The access token expired"}}')
            if fault == 'read_failed' and method == 'GET':
                return Response(500, {}, b'')
            if path == '/v1/search':
                words = str(params.get('q', '')).casefold().split()
                items = [t for t in self.tracks.values()
                         if all(w in (t['name'] + ' ' + ' '.join(a['name'] for a in t['artists'])).casefold()
                                for w in words)]
                return self._json({'tracks': {'items': items[:int(params.get('limit', 10))]}})
            if path.startswith('/v1/tracks/'):
                t = self.tracks.get(path.rsplit('/', 1)[-1])
                return self._json(t) if t else Response(404, {}, b'{"error":{"status":404}}')
            if path == '/v1/me/player/devices':
                return self._json({'devices': [self._device()] if self.device else []})
            if path == '/v1/me/player':
                if not self.device:
                    return Response(204)
                return self._json({'device': self._device(), 'is_playing': self.playing,
                                   'progress_ms': self.position, 'repeat_state': 'off',
                                   'item': self.tracks.get(self.current)})
            if path == '/v1/me/player/queue' and method == 'GET':
                return self._json({'currently_playing': self.tracks.get(self.current),
                                   'queue': [self.tracks[t] for t in self.queue[:20]]})
            if path == '/v1/me/player/queue' and method == 'POST':
                if fault == 'server_error':
                    return Response(503, {}, b'')
                if fault == 'no_device' or not self.device:
                    return Response(404, {}, b'{"error":{"status":404,"message":"Player command failed: No active '
                                             b'device found","reason":"NO_ACTIVE_DEVICE"}}')
                if self.restricted:
                    return Response(403, {}, b'{"error":{"status":403,"message":"Restricted device"}}')
                tid = str(params.get('uri', '')).rsplit(':', 1)[-1]
                if tid not in self.tracks:
                    return Response(400, {}, b'{"error":{"status":400,"message":"Invalid track uri"}}')
                self.queue.append(tid)
                self.adds += 1
                self.landed[tid] = self.landed.get(tid, 0) + 1
                if self.current is None:
                    self.current, self.playing, self.position = self.queue.pop(0), True, 0
                if fault == 'lost_after_write':
                    raise TransportError('The connection to Spotify broke.', sent=None)
                return Response(200)
            return Response(404, {}, b'{"error":{"status":404}}')

    def _device(self):
        return {'id': 'sim-device', 'name': 'Simulated speaker', 'type': 'Computer', 'is_active': True,
                'is_restricted': self.restricted}

    @staticmethod
    def _json(obj, status=200):
        return Response(status, {'content-type': 'application/json'}, json.dumps(obj).encode('utf-8'))

    def _token(self, form):
        grant = form.get('grant_type')
        if grant == 'authorization_code' and form.get('code') == 'sim-code':
            pass
        elif grant == 'refresh_token' and form.get('refresh_token') == self.refresh:
            pass
        else:
            return self._json({'error': 'invalid_grant'}, 400)
        self.issued += 1
        self.access = f'sim-access-{self.issued}'
        body = {'access_token': self.access, 'token_type': 'Bearer', 'expires_in': 3600, 'scope': SCOPE}
        if grant == 'authorization_code' or self.issued % 3 == 0:
            self.refresh = f'sim-refresh-{self.issued}'     # rotates now and then, like Spotify may
            body['refresh_token'] = self.refresh
        return self._json(body)


def instant_sign_in(port, path, state, timeout=180.0, cancel=None, on_ready=None):
    """Stands in for the browser and the loopback redirect: the user allowed access at once."""
    return CallbackResult(code='sim-code')


def account(api: FakeSpotifyAPI | None = None, client_id: str = '0123456789abcdef0123456789abcdef', **kw):
    """A real SpotifyAccount on the simulator (memory-only sign-in, no browser)."""
    refuse_if_frozen()
    from spindle.providers.spotify.account import SpotifyAccount
    api = api or FakeSpotifyAPI()
    kw.setdefault('store', MemoryTokenStore())
    acct = SpotifyAccount(client_id, transport=ScriptedTransport(api.handler), open_browser=lambda url: True,
                          wait=instant_sign_in, **kw)
    acct.client.sleep = lambda s: None          # never wait for real in tests
    return acct, api
