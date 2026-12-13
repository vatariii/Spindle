"""A pretend Spotify for mock mode and tests. Invented songs, no network.

It answers the same endpoints, with the same shapes and status codes, as the real Web API, so
mock mode runs the harness's real client, parsing and error handling end to end. Faults can be
queued to rehearse each failure, including a lost answer after the song was added.
"""
from __future__ import annotations

import hashlib
import json
from urllib.parse import parse_qs, urlsplit

from .transport import Response, ScriptedTransport, TransportError

_SONGS = (
    ('Paper Comets', 'The Lanterns', 'Night Ferry', 201000, False),
    ('Glass Harbour', 'Mira Vale', 'Tidelines', 187000, False),
    ('Static Bloom', 'North Arcade', 'Signals', 243000, True),
    ('Slow Orbit', 'Juniper & Ash', 'Satellites', 228000, False),
    ('Copper Rain', 'The Lanterns', 'Night Ferry', 195000, False),
    ('Lantern Light', 'The Lanterns', 'Night Ferry', 176000, False),
    ('Harbour Lights', 'Mira Vale', 'Tidelines', 210000, False),
    ('Region Locked', 'North Arcade', 'Signals', 199000, False),
)
QUEUE_VIEW = 20         # the mock, like the real API, shows only the first part of the queue
_B62 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'


def _fake_id(seed: str) -> str:
    n = int.from_bytes(hashlib.sha256(seed.encode()).digest(), 'big')
    out = ''
    for _ in range(22):
        n, r = divmod(n, 62)
        out += _B62[r]
    return out


def _track_json(title, artist, album, ms, explicit, playable=True):
    tid = _fake_id(title)
    return {'type': 'track', 'id': tid, 'uri': f'spotify:track:{tid}', 'name': title,
            'artists': [{'name': artist, 'type': 'artist'}], 'album': {'name': album, 'type': 'album'},
            'duration_ms': ms, 'explicit': explicit, 'is_playable': playable, 'is_local': False,
            'external_urls': {'spotify': f'https://open.spotify.com/track/{tid}'}}


def _json(status, payload, headers=None):
    return Response(status, {'content-type': 'application/json', **(headers or {})},
                    json.dumps(payload).encode('utf-8'))


class MockSpotify:
    def __init__(self):
        self.tracks = {}
        for title, artist, album, ms, explicit in _SONGS:
            t = _track_json(title, artist, album, ms, explicit, playable=(title != 'Region Locked'))
            self.tracks[t['id']] = t
        first = next(iter(self.tracks.values()))
        self.devices = [{'id': 'mockdevice0001', 'name': 'This PC (mock)', 'type': 'Computer',
                         'is_active': True, 'is_restricted': False, 'volume_percent': 60}]
        self.current = first
        self.is_playing = True
        self.queue = []
        self.faults: list[tuple[str, str, str]] = []
        self.adds = 0               # Add to Queue commands that reached the mock
        self.token_calls = 0
        self.issued = 0
        self.rotate_refresh = True
        self.transport = ScriptedTransport(self.handle)

    def fail_next(self, path: str, kind: str, method: str = '') -> None:
        """kind: 'timeout' (no answer, nothing done), 'timeout_after_write' (done, answer lost),
        'connect' (nothing sent), or an HTTP status such as '503', '429', '401', '403', '404',
        'quota', 'no_device', 'premium', 'malformed', 'restricted', '302', 'bad_queue', and for
        /api/token also 'invalid_client' and 'unauthorized_client'. ``method`` limits it to GET or POST."""
        self.faults.append((path, kind, method.upper()))

    def _fault(self, path, method):
        for i, (p, kind, m) in enumerate(self.faults):
            if p == path and m in ('', method.upper()):
                return self.faults.pop(i)[1]
        return ''

    def handle(self, method, url, headers, data, params):
        path = urlsplit(url).path
        params = dict(params or {})
        params.update({k: v[0] for k, v in parse_qs(urlsplit(url).query).items()})
        fault = self._fault(path, method)
        if fault == 'connect':
            raise TransportError('Could not connect to Spotify.', sent=False)
        if fault == 'timeout':
            raise TransportError('Spotify did not answer in time.', sent=None)
        if path == '/api/token':
            if fault == '429':
                return _json(429, {'error': 'rate_limited'}, {'retry-after': '7'})
            if fault in ('invalid_client', 'unauthorized_client'):
                return _json(400, {'error': fault, 'error_description': 'Invalid client'})
            if fault in ('503', '500', '502'):
                return _json(int(fault), {'error': 'server_error'})
            return self._token(data or {})
        if not headers.get('Authorization', '').startswith('Bearer mock-access-'):
            return _json(401, {'error': {'status': 401, 'message': 'Invalid access token'}})
        if fault in ('503', '500', '502'):
            return _json(int(fault), {'error': {'status': int(fault), 'message': 'Service unavailable'}})
        if fault == '429':
            return _json(429, {'error': {'status': 429, 'message': 'Too many requests'}}, {'retry-after': '2'})
        if fault == 'quota':
            return _json(429, {'error': {'status': 429, 'message': 'Too many requests', 'reason': 'QUOTA_EXCEEDED'}},
                         {'retry-after': '3600'})
        if fault == '401':
            return _json(401, {'error': {'status': 401, 'message': 'The access token expired'}})
        if fault == 'premium':
            return _json(403, {'error': {'status': 403, 'message': 'Player command failed: Premium required',
                                         'reason': 'PREMIUM_REQUIRED'}})
        if fault == '403':
            return _json(403, {'error': {'status': 403, 'message': 'Forbidden'}})
        if fault == '302':
            if method == 'POST' and path == '/v1/me/player/queue':
                self.adds += 1                          # a redirect gives no proof either way
            return Response(302, {'location': 'https://example.invalid/elsewhere'}, b'')
        if fault == 'restricted':
            return _json(403, {'error': {'status': 403, 'message': 'Player command failed: Restricted device',
                                         'reason': 'UNKNOWN'}})
        if fault == 'bad_queue':
            return _json(200, {'currently_playing': None, 'queue': 'not a list'})
        if fault == 'malformed':
            return Response(200, {'content-type': 'application/json'}, b'{"tracks": "nope"')
        no_device = fault == 'no_device' or not any(d['is_active'] for d in self.devices)
        if path == '/v1/search':
            if params.get('market') == 'from_token':     # as the live API answered in Stage 4
                return _json(403, {'error': {'status': 403, 'message': 'Insufficient client scope'}})
            words = params.get('q', '').lower().split()
            limit = int(params.get('limit', 5))
            if limit > 10:
                return _json(400, {'error': {'status': 400, 'message': 'Invalid limit'}})
            items = [t for t in self.tracks.values()
                     if words and all(w in f"{t['name']} {t['artists'][0]['name']}".lower() for w in words)]
            return _json(200, {'tracks': {'items': items[:limit], 'total': len(items), 'limit': limit}})
        if path.startswith('/v1/tracks/'):
            t = self.tracks.get(path.rsplit('/', 1)[1])
            return _json(200, t) if t else _json(404, {'error': {'status': 404, 'message': 'Non existing id'}})
        if path == '/v1/me/player/devices':
            return _json(200, {'devices': self.devices})
        if path == '/v1/me/player':
            if no_device or self.current is None:
                return Response(204)
            active = next(d for d in self.devices if d['is_active'])
            return _json(200, {'device': active, 'is_playing': self.is_playing, 'progress_ms': 42000,
                               'currently_playing_type': 'track', 'item': self.current})
        if path == '/v1/me/player/queue' and method == 'GET':
            return _json(200, {'currently_playing': None if no_device else self.current,
                               'queue': [] if no_device else self.queue[:QUEUE_VIEW]})
        if path == '/v1/me/player/queue' and method == 'POST':
            self.adds += 1
            if no_device:
                return _json(404, {'error': {'status': 404, 'message': 'Player command failed: No active device '
                                             'found', 'reason': 'NO_ACTIVE_DEVICE'}})
            uri = params.get('uri', '')
            t = self.tracks.get(uri.rsplit(':', 1)[-1]) if uri.startswith('spotify:track:') else None
            if t is None:
                return _json(400, {'error': {'status': 400, 'message': 'Invalid track uri'}})
            if not t['is_playable']:
                return _json(403, {'error': {'status': 403, 'message': 'Player command failed: Restriction violated',
                                             'reason': 'UNKNOWN'}})
            self.queue.append(t)
            if fault == 'timeout_after_write':
                raise TransportError('Spotify did not answer in time.', sent=None)
            return Response(204)
        return _json(404, {'error': {'status': 404, 'message': 'Service not found'}})

    def _token(self, form):
        self.token_calls += 1
        grant = form.get('grant_type')
        if grant == 'authorization_code' and form.get('code') and form.get('code_verifier'):
            pass
        elif grant == 'refresh_token' and str(form.get('refresh_token', '')).startswith('mock-refresh-'):
            if form['refresh_token'] != f'mock-refresh-{self.issued}':
                return _json(400, {'error': 'invalid_grant', 'error_description': 'Refresh token revoked'})
        else:
            return _json(400, {'error': 'invalid_grant'})
        if grant == 'authorization_code' or self.rotate_refresh:
            self.issued += 1
        body = {'access_token': f'mock-access-{self.token_calls}', 'token_type': 'Bearer', 'expires_in': 3600,
                'scope': 'user-read-playback-state user-read-currently-playing user-modify-playback-state'}
        if grant == 'authorization_code' or self.rotate_refresh:
            body['refresh_token'] = f'mock-refresh-{self.issued}'
        return _json(200, body)

    # Simulated playback
    def advance(self):
        self.current = self.queue.pop(0) if self.queue else None
