"""The Spotify Web API calls the harness uses, and nothing else.

Reads (search, track, playback, devices, queue) are safe to repeat, so a failed read may be
tried again a couple of times with backoff. The one write, Add Item to Playback Queue, is not:
it is sent at most once per explicit request. If its outcome is unknown (a timeout, a broken
connection, a 5xx), the client says so and never resends it.

A 429 pauses every call until Retry-After has passed. A 429 whose reason is QUOTA_EXCEEDED is a
separate, longer pause that the harness does not try to work around.
"""
from __future__ import annotations

import json
import time
from typing import Callable, Optional
from urllib.parse import quote

from spindle.providers.contracts import CallMeter

from .errors import (AuthRequired, Forbidden, Malformed, NoActiveDevice, NotFound, QuotaExceeded, RateLimited,
                     ServiceError, SpotifyError, Uncertain, Unreachable)
from .transport import Transport, TransportError

API = 'https://api.spotify.com/v1'
SEARCH_LIMIT_MAX = 10               # Spotify's current maximum for /search
READ_ATTEMPTS = 3
MAX_INLINE_WAIT = 5.0               # a read waits this long at most for Retry-After before giving up
DEFAULT_RETRY_AFTER = 5.0
MAX_RETRY_AFTER = 24 * 3600.0


class SpotifyClient:
    def __init__(self, auth, transport: Transport, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, meter: Optional[CallMeter] = None):
        self.auth = auth
        self.transport = transport
        self.clock = clock
        self.sleep = sleep
        self.meter = meter or CallMeter()
        self.paused_until = 0.0
        self.pause_kind = ''

    # Public calls ---------------------------------------------------------------------------
    def search_tracks(self, text: str, limit: int = SEARCH_LIMIT_MAX) -> list:
        text = text.strip()[:200]
        if not text:
            return []
        body = self._call('GET', '/search', 'search', params={
            'q': text, 'type': 'track', 'limit': max(1, min(limit, SEARCH_LIMIT_MAX)), 'market': 'from_token'})
        items = ((body or {}).get('tracks') or {}).get('items')
        if not isinstance(items, list):
            raise Malformed('Spotify\'s search answer had no track list.')
        return items

    def track(self, track_id: str) -> dict:
        body = self._call('GET', f'/tracks/{quote(track_id, safe="")}', 'track', params={'market': 'from_token'})
        if not isinstance(body, dict):
            raise Malformed('Spotify sent no track.')
        return body

    def playback(self) -> Optional[dict]:
        """None when Spotify reports no current playback (HTTP 204)."""
        body = self._call('GET', '/me/player', 'playback', params={'market': 'from_token'})
        if body is not None and not isinstance(body, dict):
            raise Malformed('Spotify sent an unreadable playback state.')
        return body

    def devices(self) -> list:
        body = self._call('GET', '/me/player/devices', 'devices')
        items = (body or {}).get('devices')
        if not isinstance(items, list):
            raise Malformed('Spotify\'s device answer had no device list.')
        return items

    def queue(self) -> dict:
        body = self._call('GET', '/me/player/queue', 'queue')
        if not isinstance(body, dict) or not isinstance(body.get('queue', []), list):
            raise Malformed('Spotify sent an unreadable queue.')
        return body

    def add_to_queue(self, track_uri: str, device_id: str = '') -> None:
        """Send one Add to Queue. Returns when Spotify answered "command received" (204).

        Raises Uncertain when the command may have reached Spotify without an answer."""
        params = {'uri': track_uri}
        if device_id:
            params['device_id'] = device_id
        self._call('POST', '/me/player/queue', 'add_to_queue', params=params, write=True)

    # Machinery ------------------------------------------------------------------------------
    def _check_pause(self) -> None:
        remaining = self.paused_until - self.clock()
        if remaining > 0:
            cls = QuotaExceeded if self.pause_kind == 'quota' else RateLimited
            raise cls(f'Spotify asked the harness to wait {remaining:.0f} more seconds. Nothing was sent.',
                      429, remaining)

    def _call(self, method: str, path: str, operation: str, params: Optional[dict] = None,
              write: bool = False):
        attempts = 1 if write else READ_ATTEMPTS
        auth_retried = False
        attempt = 0
        while True:
            attempt += 1
            self._check_pause()
            token = self.auth.access_token()            # AuthRequired / Unreachable: nothing sent
            started = self.clock()
            try:
                r = self.transport.request(method, API + path, {'Authorization': f'Bearer {token}',
                                                                 'Accept': 'application/json'}, params=params)
            except TransportError as exc:
                self.meter.record(operation, self.clock() - started, 'transport')
                if exc.sent is False:
                    if attempt < attempts:
                        self.sleep(min(2.0 ** attempt, 8.0))
                        continue
                    raise Unreachable(str(exc)) from exc
                if write:
                    raise Uncertain('Spotify did not answer. The song may or may not have been added; check the '
                                    'queue before trying again.') from exc
                if attempt < attempts:
                    self.sleep(min(2.0 ** attempt, 8.0))
                    continue
                raise Unreachable(str(exc)) from exc
            seconds = self.clock() - started
            if r.status in (200, 201, 202, 204):
                self.meter.record(operation, seconds)
                if r.status == 204 or not r.body or write:
                    return None         # a write's 2xx means accepted, whatever the body says
                try:
                    return json.loads(r.body.decode('utf-8'))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise Malformed('Spotify sent an answer that is not JSON.') from exc
            error = _error(r.status, r.body, r.headers)
            self.meter.record(operation, seconds, error.kind)
            if r.status == 401 and not auth_retried:
                # The request was refused before it was processed, so even a write may go again once.
                self.auth.token_rejected(token)
                auth_retried = True
                attempt -= 1
                continue
            if isinstance(error, (RateLimited, QuotaExceeded)):
                self.paused_until = self.clock() + error.retry_after
                self.pause_kind = 'quota' if isinstance(error, QuotaExceeded) else 'rate'
                if (not write and isinstance(error, RateLimited) and attempt < attempts
                        and error.retry_after <= MAX_INLINE_WAIT):
                    self.sleep(error.retry_after)
                    continue
                raise error
            if isinstance(error, ServiceError):
                if write:
                    raise Uncertain(f'Spotify had an error ({r.status}) while taking the song. It may or may not '
                                    'have been added; check the queue before trying again.', r.status) from error
                if attempt < attempts:
                    self.sleep(min(error.retry_after or 2.0 ** attempt, 8.0))
                    continue
            raise error


def _retry_after(headers: dict) -> float:
    try:
        value = float(headers.get('retry-after', DEFAULT_RETRY_AFTER))
    except (TypeError, ValueError):
        value = DEFAULT_RETRY_AFTER
    return max(1.0, min(value, MAX_RETRY_AFTER))


def _error(status: int, body: bytes, headers: dict) -> SpotifyError:
    message, reason = '', ''
    try:
        err = json.loads(body.decode('utf-8')).get('error') if body else None
        if isinstance(err, dict):
            message, reason = str(err.get('message', ''))[:200], str(err.get('reason', ''))[:64]
        elif isinstance(err, str):
            message = err[:200]
    except (UnicodeDecodeError, ValueError, AttributeError):
        pass
    if status == 429:
        if reason == 'QUOTA_EXCEEDED':
            return QuotaExceeded('Spotify\'s quota for this developer account is used up. The harness will wait '
                                 'rather than work around it.', status, _retry_after(headers))
        return RateLimited('Spotify asked the harness to slow down.', status, _retry_after(headers))
    if status == 401:
        return AuthRequired('Spotify did not accept the sign-in. Sign in again.', status)
    if reason == 'NO_ACTIVE_DEVICE' or (status == 404 and 'device' in message.lower()):
        return NoActiveDevice('No active Spotify device. Start playing something in Spotify first; the harness '
                              'will not wake or switch a device for you.', status)
    if status == 403:
        if reason == 'PREMIUM_REQUIRED' or 'premium' in message.lower():
            return Forbidden('Spotify says this needs Premium (the app owner needs Premium in development mode).',
                             status)
        return Forbidden('Spotify refused this. Check that your account is added under Users Management in the '
                         'app\'s dashboard, and that the device accepts remote commands.', status)
    if status == 404:
        return NotFound('Spotify could not find that.', status)
    if status >= 500:
        return ServiceError(f'Spotify had a server error ({status}).', status, None)
    return SpotifyError(f'Spotify answered {status}{": " + message if message else ""}.', status)
