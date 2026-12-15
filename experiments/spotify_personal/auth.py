"""Authorization Code with PKCE for a user-owned Spotify app. No client secret is used.

* Refresh is single-flight: when several calls find the access token expired at once, one
  refresh runs and the others use its result.
* A refresh answer with a new refresh token replaces the old one at once. If the credential
  store refuses to save the new one, the harness keeps working from memory for this run,
  removes the old (now replaced) entry if it can, and says so.
* The stored refresh token is deleted only when Spotify says that token is invalid
  (``invalid_grant``). ``invalid_client`` and ``unauthorized_client`` are about the app's
  configuration, not the token, so they leave it alone and say what to check.
* After ``unlink`` nothing refreshes from a stored token until you sign in again, even if the
  credential store could not delete it.
* A throttled token endpoint (429) pauses sign-in and refresh calls like any other 429.
"""
from __future__ import annotations

import json
import threading
import time
import webbrowser
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlencode

from . import callback, limits, pkce
from .errors import AppConfigError, AuthRequired, Malformed, QuotaExceeded, RateLimited, ServiceError, Unreachable
from .tokens import Cleared, MemoryTokenStore, StoreFailure, TokenStore, Tokens
from .transport import Transport, TransportError

AUTHORIZE_URL = 'https://accounts.spotify.com/authorize'
TOKEN_URL = 'https://accounts.spotify.com/api/token'
# The fewest scopes the harness needs. Get Playback State and Get Available Devices need
# user-read-playback-state; Get the User's Queue lists user-read-currently-playing as well; Add
# Item to Playback Queue needs user-modify-playback-state. No playlist or library access.
SCOPES = ('user-read-playback-state', 'user-read-currently-playing', 'user-modify-playback-state')
_FORM = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}


@dataclass(frozen=True)
class UnlinkResult:
    stored: Cleared                 # what happened to the copy in the credential store
    message: str


class Auth:
    def __init__(self, client_id: str, redirect_uri: str, transport: Transport,
                 store: Optional[TokenStore] = None, clock: Callable[[], float] = time.time,
                 open_browser: Callable[[str], bool] = webbrowser.open, scopes=SCOPES,
                 pause: Optional[limits.Pause] = None):
        if not client_id or not client_id.isalnum() or len(client_id) > 64:
            raise ValueError('That does not look like a Spotify Client ID.')
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.transport = transport
        self.store = store or MemoryTokenStore()
        self.clock = clock
        self.open_browser = open_browser
        self.scopes = tuple(scopes)
        self.pause = pause or limits.Pause()
        self._tokens: Optional[Tokens] = None
        self._lock = threading.Lock()
        self._generation = 0            # bumped by unlink, so a sign-in that finishes later is dropped
        self._unlinked = False          # after unlink, never refresh from the store until a new sign-in
        self.refreshes = 0
        self.refresh_checked = False    # a refresh actually succeeded in this run (not just a saved token)
        self.rotations = 0              # refresh answers that carried a new refresh token
        self.storage_warning = ''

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
        with self._lock:
            generation = self._generation

        def ready():
            self.open_browser(url)

        result = wait(port, path, pair.state, timeout, cancel, ready)
        if result.error:
            raise AuthRequired({'timeout': 'Sign-in timed out.', 'cancelled': 'Sign-in cancelled.',
                                'access_denied': 'Access was not granted in the browser.'}
                               .get(result.error, f'Sign-in did not complete ({result.error[:64]}).'))
        payload = self._token_call({'grant_type': 'authorization_code', 'code': result.code,
                                    'redirect_uri': self.redirect_uri, 'client_id': self.client_id,
                                    'code_verifier': pair.verifier})
        with self._lock:
            if generation != self._generation:
                raise AuthRequired('You unlinked while signing in, so this sign-in was not kept.')
            self._unlinked = False
            self._accept_locked(payload, previous_refresh='')

    # Tokens --------------------------------------------------------------------------------
    @property
    def granted_scopes(self) -> tuple:
        """The scope names Spotify granted for the current access token (names only)."""
        tokens = self._tokens
        return tuple(sorted(tokens.scope)) if tokens is not None else ()

    @property
    def used_this_run(self) -> bool:
        return self._tokens is not None and bool(self._tokens.access_token)

    def refresh_now(self) -> dict:
        """Prove that the saved sign-in still works: one refresh-token call, even if the access token
        is fresh. Returns plain facts (no token): whether Spotify rotated the refresh token, how long
        the new access token lasts, and where the sign-in is kept."""
        with self._lock:
            before = self.rotations
            tokens = self._refresh_locked()
            rotated = self.rotations > before
        return {'rotated': rotated, 'expires_in': max(0, int(tokens.expires_at - self.clock())),
                'kept_in': 'Windows Credential Manager' if self.store.persistent else 'memory only'}

    @property
    def signed_in(self) -> bool:
        """True when there is a sign-in to use: a token from this run, or a saved refresh token. A saved
        token is only a promise until a refresh succeeds (see ``refresh_checked``)."""
        if self._tokens is not None:
            return True
        if self._unlinked:
            return False
        try:
            return bool(self.store.load_refresh())
        except StoreFailure:
            return False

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
        if self._tokens is not None:
            refresh = self._tokens.refresh_token
        elif self._unlinked:
            refresh = None
        else:
            try:
                refresh = self.store.load_refresh()
            except StoreFailure as exc:
                raise AuthRequired(f'{exc} Sign in again.') from None
        if not refresh:
            raise AuthRequired('Sign in to Spotify first.')
        self.refreshes += 1
        payload = self._token_call({'grant_type': 'refresh_token', 'refresh_token': refresh,
                                    'client_id': self.client_id})
        return self._accept_locked(payload, previous_refresh=refresh)

    def _accept_locked(self, payload: dict, previous_refresh: str) -> Tokens:
        try:
            tokens = Tokens.from_response(payload, self.clock(), previous_refresh)
        except ValueError as exc:
            raise Malformed(str(exc)) from None
        missing = set(self.scopes) - set(tokens.scope) if tokens.scope else set()
        if missing:
            raise AuthRequired('Spotify did not grant: ' + ', '.join(sorted(missing)) + '. Sign in again and allow '
                               'all three permissions.')
        self._tokens = tokens
        if previous_refresh:
            self.refresh_checked = True
            if tokens.refresh_token != previous_refresh:
                self.rotations += 1
        if tokens.refresh_token != previous_refresh:
            self._save_locked(tokens.refresh_token)
        return tokens

    def _save_locked(self, refresh_token: str) -> None:
        try:
            self.store.save_refresh(refresh_token)
            return
        except StoreFailure:
            pass
        # The new token lives in memory for this run. The stored one has been replaced by Spotify
        # (or belongs to an older sign-in), so remove it rather than leave a stale credential.
        old_store, self.store = self.store, MemoryTokenStore()
        self.store.save_refresh(refresh_token)
        cleared = old_store.clear()
        self.storage_warning = ('Windows Credential Manager stopped accepting the sign-in, so it is kept in memory '
                                'until you quit.' + (' The older saved sign-in could not be removed; delete '
                                                     '"Spindle Spotify harness (experimental)" in Credential Manager.'
                                                     if cleared is Cleared.FAILED else ''))

    def _token_call(self, form: dict) -> dict:
        remaining = self.pause.remaining()
        if remaining > 0:
            cls = QuotaExceeded if self.pause.quota else RateLimited
            raise cls(f'Spotify sign-in asked the harness to wait {remaining:.0f} more seconds. Nothing was sent.',
                      429, remaining)
        try:
            r = self.transport.request('POST', TOKEN_URL, dict(_FORM), data=form)
        except TransportError as exc:
            # A token call changes nothing worth protecting; the next call simply tries again.
            raise Unreachable(str(exc)) from None
        try:
            body = json.loads(r.body.decode('utf-8')) if r.body else {}
        except (UnicodeDecodeError, ValueError):
            body = {}
        if not isinstance(body, dict):
            body = {}
        if r.status == 200:
            return body
        error = body.get('error') if isinstance(body.get('error'), str) else ''
        if r.status == 429:
            quota = 'QUOTA_EXCEEDED' in json.dumps(body)
            wait = self.pause.extend(limits.retry_after(r.headers, quota), 'quota' if quota else 'rate')
            cls = QuotaExceeded if quota else RateLimited
            raise cls('Spotify sign-in is being rate limited. The harness will wait.', 429, wait)
        if r.status in (400, 401) and error == 'invalid_grant':
            if form.get('grant_type') == 'refresh_token':
                # Spotify says this refresh token is no longer valid: it is safe and right to forget it.
                self._tokens = None
                self.store.clear()
            raise AuthRequired('Spotify no longer accepts this sign-in. Sign in again.', r.status)
        if r.status in (400, 401) and error in ('invalid_client', 'unauthorized_client'):
            raise AppConfigError('Spotify refused this app (' + error + '). Check the Client ID, that the redirect URI '
                                 f'{self.redirect_uri} is registered exactly, and that your account is in User '
                                 'Management. Your saved sign-in was kept.', r.status)
        if r.status >= 500:
            raise ServiceError('Spotify sign-in is having trouble. Try again shortly.', r.status)
        raise AuthRequired(f'Spotify sign-in failed ({r.status}{": " + error[:64] if error else ""}).', r.status)

    def unlink(self) -> UnlinkResult:
        """Forget the sign-in here. It does not revoke the app at Spotify."""
        with self._lock:
            self._generation += 1
            self._tokens = None
            self._unlinked = True
            cleared = self.store.clear()
        revoke = ' To revoke the app itself, remove it at https://www.spotify.com/account/apps/'
        if cleared is Cleared.FAILED:
            return UnlinkResult(cleared, 'Signed out for this run, but the saved sign-in could not be removed from '
                                'Windows Credential Manager and may still be there. Delete the entry "Spindle Spotify '
                                'harness (experimental)" in Credential Manager.' + revoke)
        if cleared is Cleared.ABSENT:
            return UnlinkResult(cleared, 'Signed out. No sign-in was saved on this PC.' + revoke)
        return UnlinkResult(cleared, 'Signed out and removed the saved sign-in from this PC.' + revoke)
