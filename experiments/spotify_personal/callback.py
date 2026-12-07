"""A one-shot loopback listener for the OAuth redirect.

It binds to 127.0.0.1 only, accepts one GET on the exact registered path, checks ``state``,
and stops after the first valid answer, a timeout, or cancellation. It never prints the query.
"""
from __future__ import annotations

import errno
import secrets
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

LOOPBACK = '127.0.0.1'

_DONE_PAGE = (b'<!doctype html><meta charset="utf-8"><title>Spindle harness</title>'
              b'<p style="font:16px system-ui;margin:3em">You can close this tab and return to the harness.</p>')


class CallbackError(RuntimeError):
    pass


class PortBusy(CallbackError):
    pass


@dataclass(frozen=True, repr=False)
class CallbackResult:
    code: str = ''
    error: str = ''

    def __repr__(self):
        return f'CallbackResult(code={"<redacted>" if self.code else ""}, error={self.error!r})'


class _Server(HTTPServer):
    allow_reuse_address = False         # never share the port with another listener


def wait_for_code(port: int, path: str, state: str, timeout: float = 180.0,
                  cancel: threading.Event | None = None, on_ready=None) -> CallbackResult:
    expected_host = f'{LOOPBACK}:{port}'
    outcome: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):       # keep codes out of any console or log
            pass

        def _reply(self, status: int, body: bytes = b''):
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path != path or self.headers.get('Host', '') != expected_host:
                self._reply(404)
                return
            query = parse_qs(parts.query, max_num_fields=8)
            got_state = (query.get('state') or [''])[0]
            if not secrets.compare_digest(got_state.encode(), state.encode()):
                self._reply(400, b'<p>This sign-in answer does not match. Start again from the harness.</p>')
                outcome.setdefault('result', CallbackResult(error='state_mismatch'))
                return
            if 'error' in query:
                outcome['result'] = CallbackResult(error=(query['error'][0] or 'denied')[:64])
            else:
                code = (query.get('code') or [''])[0]
                outcome['result'] = CallbackResult(code=code) if code else CallbackResult(error='no_code')
            self._reply(200, _DONE_PAGE)

        def do_POST(self):
            self._reply(405)

    try:
        server = _Server((LOOPBACK, port), Handler)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(exc, 'winerror', None) in (10048, 10013):
            raise PortBusy(f'Port {port} on {LOOPBACK} is in use. Close whatever uses it and try again; '
                           'the port must match the redirect URI registered with Spotify.') from exc
        raise
    server.timeout = 0.25
    deadline = time.monotonic() + timeout
    try:
        if on_ready:
            on_ready()
        while 'result' not in outcome:
            if cancel is not None and cancel.is_set():
                return CallbackResult(error='cancelled')
            if time.monotonic() >= deadline:
                return CallbackResult(error='timeout')
            server.handle_request()
            if outcome.get('result') is not None and outcome['result'].error == 'state_mismatch':
                # A stray or forged answer: keep waiting for the real one until the deadline.
                outcome.pop('result')
        return outcome['result']
    finally:
        server.server_close()
