"""The Spotify Web API calls Spindle uses, and nothing else.

Reads (search, track, playback, devices, queue) are safe to repeat, so a failed read may be
tried again a couple of times with backoff. The one write, Add Item to Playback Queue, is not:
it is sent at most once per explicit request. If its outcome is unknown (a timeout, a broken
connection, a 5xx, a redirect or any answer that is neither success nor a definite refusal),
the client says so and never resends it. The only resend is after a 401, which Spotify returns
before processing the request.

A 429 pauses every call through this client, from any thread, until Retry-After has passed. A
429 whose reason is QUOTA_EXCEEDED is a separate, longer pause (see limits.py). No call is made
while a pause lasts; reads wait inline only for a short ordinary pause, never for a quota.
"""
from __future__ import annotations

import json
import time
from typing import Callable, Optional
from urllib.parse import quote

from ..contracts import CallMeter

from . import limits
from .errors import (AuthRequired, Forbidden, Malformed, NoActiveDevice, NotFound, QuotaExceeded, RateLimited,
                     ServiceError, SpotifyError, Uncertain, Unreachable)
from .transport import Transport, TransportError

API = 'https://api.spotify.com/v1'
SEARCH_LIMIT_MAX = 10               # Spotify's current maximum for /search
READ_ATTEMPTS = 3
MAX_INLINE_WAIT = 5.0               # a read waits this long at most for an ordinary pause


class SpotifyClient:
    def __init__(self, auth, transport: Transport, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, meter: Optional[CallMeter] = None,
                 pause: Optional[limits.Pause] = None):
        self.auth = auth
        self.transport = transport
        self.clock = clock
        self.sleep = sleep
        self.meter = meter or CallMeter()
        self.pause = pause or limits.Pause(clock)

    # Public calls ---------------------------------------------------------------------------
    def search_tracks(self, text: str, limit: int = SEARCH_LIMIT_MAX) -> list:
        text = text.strip()[:200]
        if not text:
            return []
        # No market parameter. Live qualification (Stage 4) showed that market=from_token on
        # /search is refused with 403 "Insufficient client scope" under the three playback
        # scopes Spindle asks for. Without it, Spotify applies the signed-in account's own country.
        body = self._call('GET', '/search', 'search', params={
            'q': text, 'type': 'track', 'limit': max(1, min(limit, SEARCH_LIMIT_MAX))})
        tracks = body.get('tracks') if isinstance(body, dict) else None
        items = tracks.get('items') if isinstance(tracks, dict) else None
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
        items = body.get('devices') if isinstance(body, dict) else None
        if not isinstance(items, list):
            raise Malformed('Spotify\'s device answer had no device list.')
        return items

    def queue(self) -> dict:
        body = self._call('GET', '/me/player/queue', 'queue')
        if body is None:
            return {'currently_playing': None, 'queue': []}     # 204: nothing playing
        if not isinstance(body, dict):
            raise Malformed('Spotify sent an unreadable queue.')
        items = body.get('queue', [])
        current = body.get('currently_playing')
        if not isinstance(items, list) or not (current is None or isinstance(current, dict)):
            raise Malformed('Spotify sent an unreadable queue.')
        return body

    def add_to_queue(self, track_uri: str, device_id: str = '', sign_in_id: Optional[str] = None) -> None:
        """Send one Add to Queue. Returns when Spotify answered success (2xx, "command received").

        With ``sign_in_id``, it is sent only with a token of that sign-in (AuthRequired otherwise,
        before anything is sent). Raises Uncertain when the command may have reached Spotify
        without a definite answer."""
        params = {'uri': track_uri}
        if device_id:
            params['device_id'] = device_id
        self._call('POST', '/me/player/queue', 'add_to_queue', params=params, write=True, sign_in_id=sign_in_id)

    def image(self, url: str) -> bytes:
        """A cover image from Spotify's image host, as delivered. Not authenticated, not retried,
        and refused for any other host by the transport's allow-list. Returns b'' on any failure."""
        if self.pause.remaining() > 0:
            return b''
        try:
            r = self.transport.request('GET', url, {'Accept': 'image/jpeg, image/png'})
        except TransportError:
            return b''
        return r.body if 200 <= r.status < 300 else b''

    # Machinery ------------------------------------------------------------------------------
    def _check_pause(self) -> None:
        remaining = self.pause.remaining()
        if remaining > 0:
            cls = QuotaExceeded if self.pause.quota else RateLimited
            error = cls(f'Spotify asked Spindle to wait {remaining:.0f} more seconds. Nothing was sent.',
                        429, remaining)
            error.local = True              # refused here, before anything was sent
            raise error

    def _call(self, method: str, path: str, operation: str, params: Optional[dict] = None,
              write: bool = False, sign_in_id: Optional[str] = None):
        attempts = 1 if write else READ_ATTEMPTS
        auth_retried = False
        attempt = 0
        while True:
            attempt += 1
            self._check_pause()
            # AuthRequired / Unreachable: nothing sent. A write is tied to the sign-in it was taken for.
            token = self.auth.access_token() if sign_in_id is None else self.auth.access_token(sign_in_id)
            self._check_pause()         # again: fetching the token takes time, and another call may have been told to wait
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
                    raise Unreachable(str(exc)) from None
                if write:
                    raise Uncertain('Spotify did not answer. The song may or may not have been added; check the '
                                    'queue before trying again.') from None
                if attempt < attempts:
                    self.sleep(min(2.0 ** attempt, 8.0))
                    continue
                raise Unreachable(str(exc)) from None
            seconds = self.clock() - started
            if 200 <= r.status < 300:
                self.meter.record(operation, seconds)
                if r.status == 204 or not r.body or write:
                    return None         # a write's 2xx means accepted, whatever the body says
                try:
                    return json.loads(r.body.decode('utf-8'))
                except (UnicodeDecodeError, ValueError):
                    raise Malformed('Spotify sent an answer that is not JSON.') from None
            error = _error(r.status, r.body, r.headers)
            self.meter.record(operation, seconds, error.kind)
            if r.status == 401 and not auth_retried:
                # Refused before it was processed, so even the write may go again, once.
                self.auth.token_rejected(token)
                auth_retried = True
                attempt -= 1
                continue
            if isinstance(error, (RateLimited, QuotaExceeded)):
                quota = isinstance(error, QuotaExceeded)
                error.retry_after = self.pause.extend(error.retry_after, 'quota' if quota else 'rate')
                if not write and not quota and attempt < attempts and error.retry_after <= MAX_INLINE_WAIT:
                    self.sleep(self.pause.remaining())
                    continue
                raise error
            if write and not (400 <= r.status < 500):
                # 5xx, 3xx, 1xx or anything else: Spotify may have acted on it.
                raise Uncertain(f'Spotify answered {r.status} while taking the song. It may or may not have been '
                                'added; check the queue before trying again.', r.status)
            if isinstance(error, ServiceError) and attempt < attempts:
                self.sleep(min(2.0 ** attempt, 8.0))
                continue
            raise error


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
            return QuotaExceeded('Spotify\'s quota for this developer account is used up. Spindle will wait '
                                 'rather than work around it.', status, limits.retry_after(headers, quota=True))
        return RateLimited('Spotify asked Spindle to slow down.', status, limits.retry_after(headers))
    if status == 401:
        return AuthRequired('Spotify did not accept the sign-in. Sign in again.', status)
    if reason == 'NO_ACTIVE_DEVICE' or (status == 404 and 'device' in message.lower()):
        return NoActiveDevice('No active Spotify device. Start playing something in Spotify first; Spindle '
                              'will not wake or switch a device for you.', status)
    if status == 403:
        if reason == 'PREMIUM_REQUIRED' or 'premium' in message.lower():
            return Forbidden('Spotify says this needs Premium (the app owner needs Premium in development mode).',
                             status)
        if 'restrict' in message.lower():
            return Forbidden('The active device does not accept remote commands (it is restricted). Use another '
                             'device.', status)
        return Forbidden('Spotify refused this. Check that your account is added under User Management in the '
                         'app\'s dashboard, and that the device accepts remote commands.', status)
    if status == 404:
        return NotFound('Spotify could not find that.', status)
    if status >= 500:
        return ServiceError(f'Spotify had a server error ({status}).', status, None)
    # Spindle's own words only: Spotify's message text is never stored or shown (PLAN.md 5.3, item 3).
    return SpotifyError(f'Spotify refused the request (error {status}).', status)
