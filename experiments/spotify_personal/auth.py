"""Authorization Code with PKCE for a user-owned Spotify app. No client secret is used.

Refresh is single-flight: when several calls find the access token expired at once, one
refresh runs and the others wait for its result. A refresh answer that includes a new refresh
token replaces the old one at once; the old one is not used again. The stored refresh token is
only deleted when Spotify says it is no longer valid, never because of a network problem.
"""
from __future__ import annotations

import json
import threading
import time
import webbrowser
from typing import Callable, Optional
from urllib.parse import urlencode

from . import callback, pkce
from .errors import AuthRequired, Malformed, ServiceError, Unreachable
from .tokens import MemoryTokenStore, TokenStore, Tokens
from .transport import Transport, TransportError

AUTHORIZE_URL = 'https://accounts.spotify.com/authorize'
TOKEN_URL = 'https://accounts.spotify.com/api/token'
# The fewest scopes the harness needs. Get Playback State and Get Available Devices need
# user-read-playback-state; Get the User's Queue lists user-read-currently-playing as well; Add
# Item to Playback Queue needs user-modify-playback-state. No playlist or library access.
SCOPES = ('user-read-playback-state', 'user-read-currently-playing', 'user-modify-playback-state')
_FORM = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}


class Auth:
    def __init__(self, client_id: str, redirect_uri: str, transport: Transport,
                 store: Optional[TokenStore] = None, clock: Callable[[], float] = time.time,
                 open_browser: Callable[[str], bool] = webbrowser.open, scopes=SCOPES):
        if not client_id or not client_id.isalnum() or len(client_id) > 64:
            raise ValueError('That does not look like a Spotify Client ID.')
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.transport = transport
        self.store = store or MemoryTokenStore()
        self.clock = clock
        self.open_browser = open_browser
        self.scopes = tuple(scopes)
        self._tokens: Optional[Tokens] = None
        self._lock = threading.Lock()
        self.refreshes = 0

    # Sign-in -------------------------------------------------------------------------------
    def authorize_url(self, pair: pkce.PkcePair) -> str:
        return AUTHORIZE_URL + '?' + urlencode({
            'client_id': self.client_id, 'response_type': 'code', 'redirect_uri': self.redirect_uri,
            'code_challenge_method': 'S256', 'code_challenge': pair.challenge, 'state': pair.state,
            'scope': ' '.join(self.scopes),
        })

    def login(self, port: int, path: str, timeout: float = 180.0, cancel: threading.Event | None = None,
              wait=callback.wait_for_code) -> None:
        """Open the browser to Spotify's consent page and wait on the loopback port for the answer."""
        pair = pkce.new_pair()
        url = self.authorize_url(pair)
        opened = {}

        def ready():
            opened['ok'] = bool(self.open_browser(url))

        result = wait(port, path, pair.state, timeout, cancel, ready)
        if result.error:
            raise AuthRequired({'timeout': 'Sign-in timed out.', 'cancelled': 'Sign-in cancelled.',
                                'access_denied': 'Access was not granted in the browser.'}
                               .get(result.error, f'Sign-in did not complete ({result.error}).'))
        self._accept(self._token_call({'grant_type': 'authorization_code', 'code': result.code,
                                       'redirect_uri': self.redirect_uri, 'client_id': self.client_id,
                                       'code_verifier': pair.verifier}), previous_refresh='')

    # Tokens --------------------------------------------------------------------------------
    @property
    def signed_in(self) -> bool:
        return self._tokens is not None or bool(self.store.load_refresh())

    def access_token(self) -> str:
        tokens = self._tokens
        if tokens is not None and tokens.fresh(self.clock()):
            return tokens.access_token
        with self._lock:
            tokens = self._tokens          # another thread may have refreshed while we waited
            if tokens is not None and tokens.fresh(self.clock()):
                return tokens.access_token
            return self._refresh_locked().access_token

    def token_rejected(self, access_token: str) -> None:
        """Spotify answered 401 to this token: refresh before the next call, once."""
        with self._lock:
            if self._tokens is not None and self._tokens.access_token == access_token:
                self._tokens = Tokens('', self._tokens.refresh_token, 0, self._tokens.scope)

    def _refresh_locked(self) -> Tokens:
        refresh = self._tokens.refresh_token if self._tokens else self.store.load_refresh()
        if not refresh:
            raise AuthRequired('Sign in to Spotify first.')
        self.refreshes += 1
        payload = self._token_call({'grant_type': 'refresh_token', 'refresh_token': refresh,
                                    'client_id': self.client_id})
        return self._accept(payload, previous_refresh=refresh)

    def _accept(self, payload: dict, previous_refresh: str) -> Tokens:
        try:
            tokens = Tokens.from_response(payload, self.clock(), previous_refresh)
        except ValueError as exc:
            raise Malformed(str(exc)) from exc
        missing = set(self.scopes) - set(tokens.scope) if tokens.scope else set()
        if missing:
            raise AuthRequired('Spotify did not grant: ' + ', '.join(sorted(missing)) + '. Sign in again.')
        self._tokens = tokens
        if tokens.refresh_token != previous_refresh:
            self.store.save_refresh(tokens.refresh_token)
        return tokens

    def _token_call(self, form: dict) -> dict:
        try:
            r = self.transport.request('POST', TOKEN_URL, dict(_FORM), data=form)
        except TransportError as exc:
            # A token call has no side effect worth protecting; the next call simply tries again.
            raise Unreachable(str(exc)) from exc
        try:
            body = json.loads(r.body.decode('utf-8')) if r.body else {}
        except ValueError:
            body = {}
        if r.status == 200 and isinstance(body, dict):
            return body
        error = body.get('error') if isinstance(body, dict) else ''
        if r.status in (400, 401) and error in ('invalid_grant', 'invalid_client', 'unauthorized_client'):
            if form.get('grant_type') == 'refresh_token':
                self.store.clear()
                self._tokens = None
            raise AuthRequired('Spotify no longer accepts this sign-in. Sign in again.', r.status)
        if r.status >= 500:
            raise ServiceError('Spotify sign-in is having trouble. Try again shortly.', r.status)
        raise AuthRequired(f'Spotify sign-in failed ({r.status}{": " + error if error else ""}).', r.status)

    def unlink(self) -> None:
        """Forget the sign-in here. To revoke the app entirely, remove it at spotify.com/account/apps."""
        with self._lock:
            self._tokens = None
            self.store.clear()
