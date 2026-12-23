"""HTTP for Spotify: official Spotify hosts only, TLS verified, bounded, never redirected.

A failed call says whether the request can have reached Spotify. That decides whether a write
may be retried: a connection that never opened sent nothing, while a read timeout or a reset
after sending may have delivered it. A TLS failure can come at any moment, so only a refused
certificate counts as never sent.
"""
from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol
from urllib.parse import urlsplit

MAX_BODY_BYTES = 1_000_000
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0

# Exact host and path prefixes Spindle may call. Anything else is refused before sending.
# i.scdn.co is Spotify's image host: covers are shown as delivered and kept in memory only.
ALLOWED = {
    'accounts.spotify.com': ('/api/token',),
    'api.spotify.com': ('/v1/search', '/v1/tracks/', '/v1/me/player', '/v1/me/player/devices',
                        '/v1/me/player/queue'),
    'i.scdn.co': ('/image/',),
}
MAX_IMAGE_BYTES = 2_000_000
_ALLOWED_METHODS = {('accounts.spotify.com', '/api/token'): {'POST'},
                    ('api.spotify.com', '/v1/me/player/queue'): {'GET', 'POST'}}


class TransportError(RuntimeError):
    def __init__(self, message: str, sent: Optional[bool]):
        super().__init__(message)
        self.sent = sent            # False: never left this PC. None: may have reached Spotify.


class NotAllowed(TransportError):
    def __init__(self, message: str):
        super().__init__(message, sent=False)


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict = field(default_factory=dict)     # lower-case names
    body: bytes = b''


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict, data: Optional[dict] = None,
                params: Optional[dict] = None) -> Response: ...


def check_allowed(method: str, url: str) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if parts.scheme != 'https' or parts.port or parts.username or host not in ALLOWED:
        raise NotAllowed(f'Refused to call {host or "an unknown host"}: not an allowed Spotify endpoint.')
    path = parts.path
    if not any(path == p or (p.endswith('/') and path.startswith(p) and '/' not in path[len(p):])
               for p in ALLOWED[host]):
        raise NotAllowed(f'Refused to call {host}{path}: not an allowed Spotify endpoint.')
    methods = _ALLOWED_METHODS.get((host, path), {'GET'})
    if method.upper() not in methods:
        raise NotAllowed(f'Refused {method} {path}.')


def _certificate_refused(exc: BaseException) -> bool:
    """Whether this TLS error is Spotify's certificate failing its check. Only what requests and urllib3
    wrapped is looked at, not whatever else was being handled at the time."""
    waiting, seen = [exc], []
    while waiting:
        found = waiting.pop()
        if isinstance(found, ssl.SSLCertVerificationError):
            return True
        if any(found is s for s in seen):
            continue
        seen.append(found)
        waiting += [inner for inner in (getattr(found, 'reason', None), found.__cause__, *found.args)
                    if isinstance(inner, BaseException)]
    return False


class RequestsTransport:
    """The real transport, with the ``requests`` library the app already ships."""

    def __init__(self, session=None, connect_timeout=CONNECT_TIMEOUT, read_timeout=READ_TIMEOUT):
        import requests
        self._requests = requests
        self.session = session or requests.Session()
        self.session.trust_env = False          # no proxies from the environment
        try:
            from ... import __version__
            self.session.headers['User-Agent'] = f'Spindle/{__version__} (Spotify song requests)'
        except Exception:
            pass
        self.timeout = (connect_timeout, read_timeout)
        self.closed = False

    def close(self):
        """Close the pooled connections. Nothing is sent after this: a later request is refused
        before it leaves (sent=False), so a caller never takes it for a lost write."""
        self.closed = True
        self.session.close()

    def request(self, method, url, headers, data=None, params=None):
        check_allowed(method, url)
        if self.closed:
            raise TransportError('Spotify connection was closed. Nothing was sent.', sent=False)
        exc_mod = self._requests.exceptions
        answered = False
        try:
            with self.session.request(method, url, headers=headers, data=data, params=params,
                                      timeout=self.timeout, allow_redirects=False, verify=True,
                                      stream=True) as r:
                answered = True
                body = bytearray()
                limit = MAX_IMAGE_BYTES if (urlsplit(url).hostname or '') == 'i.scdn.co' else MAX_BODY_BYTES
                for chunk in r.iter_content(65536):
                    body += chunk
                    if len(body) > limit:
                        raise TransportError('Spotify sent an unexpectedly large answer.', sent=True)
                return Response(r.status_code, {k.lower(): v for k, v in r.headers.items()}, bytes(body))
        except TransportError:
            raise
        except exc_mod.ConnectTimeout as exc:
            raise TransportError('Could not connect to Spotify (timed out).', sent=False) from None
        except exc_mod.SSLError as exc:
            # The certificate is checked before anything is written. Any other TLS failure may be from
            # after that, while the answer was awaited or read.
            if not answered and _certificate_refused(exc):
                raise TransportError('Spotify\'s certificate could not be verified.', sent=False) from None
            raise TransportError('The secure connection to Spotify broke.', sent=None) from None
        except exc_mod.ConnectionError as exc:
            text = repr(exc)
            never = any(k in text for k in ('NewConnectionError', 'NameResolutionError', 'getaddrinfo'))
            raise TransportError('Could not connect to Spotify.' if never else 'The connection to Spotify broke.',
                                 sent=False if never else None) from None
        except exc_mod.Timeout as exc:          # read timeout: the request was sent
            raise TransportError('Spotify did not answer in time.', sent=None) from None
        except exc_mod.RequestException as exc:
            raise TransportError('The request to Spotify failed.', sent=None) from None


class ScriptedTransport:
    """For tests: answers from a callable, with the same allow-list as the real transport."""

    def __init__(self, handler: Callable[[str, str, dict, Optional[dict], Optional[dict]], Response]):
        self.handler = handler
        self.calls: list[tuple[str, str]] = []

    def request(self, method, url, headers, data=None, params=None):
        check_allowed(method, url)
        self.calls.append((method, urlsplit(url).path))
        return self.handler(method, url, headers, data, params)
