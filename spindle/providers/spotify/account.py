"""The streamer's Spotify connection, as Settings drives it.

One :class:`SpotifyAccount` per Client ID. It owns the sign-in (PKCE, no client secret), the Web
API client, the provider the delivery worker uses, and an in-memory cover cache. Nothing here
keeps the streamer's Spotify profile, e-mail, display name or listening history: Spindle never
asks for the scopes that would return them.

* :meth:`sign_in` opens Spotify's consent page in the browser and waits on the loopback redirect
  (``http://127.0.0.1:43827/callback``), on its own thread.
* :meth:`disconnect` forgets the sign-in on this PC (deleting the saved refresh token from
  Windows Credential Manager and checking it is gone). Revoking the app at Spotify is a link the
  streamer follows themselves.
"""
from __future__ import annotations

import re
import threading
import weakref
import webbrowser
from typing import Callable, Optional

from . import limits
from .api import SpotifyClient
from .auth import Auth, UnlinkResult
from .covers import SpotifyCovers
from .errors import SpotifyError
from .provider import SpotifyProvider
from .tokens import Cleared, open_store
from .transport import RequestsTransport

REDIRECT_PORT = 43827
CALLBACK_PATH = '/callback'
REDIRECT_URI = f'http://127.0.0.1:{REDIRECT_PORT}{CALLBACK_PATH}'
DASHBOARD_URL = 'https://developer.spotify.com/dashboard'
REVOKE_URL = 'https://www.spotify.com/account/apps/'
SIGN_IN_TIMEOUT = 300.0
_CLIENT_ID = re.compile(r'^[0-9a-f]{32}$')


def normalize_client_id(value: str) -> str:
    """The Client ID as Spotify shows it (32 hexadecimal characters), or '' when it is not one."""
    value = (value or '').strip().lower()
    return value if _CLIENT_ID.match(value) else ''


def forget_saved_sign_in(client_id: str, backend=None) -> Cleared:
    """Delete the saved sign-in kept for a Client ID (used when the Client ID changes)."""
    client_id = normalize_client_id(client_id)
    if not client_id:
        return Cleared.ABSENT
    store = open_store(client_id, backend)
    return store.clear()


class SpotifyAccount:
    def __init__(self, client_id: str, *, transport=None, store=None, keyring_backend=None,
                 open_browser: Callable[[str], bool] = webbrowser.open, port: int = REDIRECT_PORT,
                 on_change: Optional[Callable[[], None]] = None, wait=None):
        client_id = normalize_client_id(client_id)
        if not client_id:
            raise ValueError('A Spotify Client ID is 32 letters and digits, from your app in the Spotify developer '
                             'dashboard.')
        self.client_id = client_id
        self.port = port
        self.redirect_uri = f'http://127.0.0.1:{port}{CALLBACK_PATH}'
        self.transport = transport or RequestsTransport()
        self.store = store if store is not None else open_store(client_id, keyring_backend)
        pause = limits.Pause()
        self.auth = Auth(client_id, self.redirect_uri, self.transport, self.store, open_browser=open_browser,
                         pause=pause)
        self.client = SpotifyClient(self.auth, self.transport, pause=pause)
        # The parts must not refer back to the account: in such a circle an account that was closed and
        # replaced (a new Client ID) kept its locks and thread until Python's next full collection.
        me = weakref.ref(self)

        def connection() -> str:
            account = me()
            return 'signed_out' if account is None else account.connection()
        self.provider = SpotifyProvider(self.client, connection)
        self.covers = SpotifyCovers(self.provider.image, wait_hint=pause.remaining)
        self.on_change = on_change or (lambda: None)
        self._wait = wait
        self._lock = threading.Lock()
        self._cancel: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._listeners: list = []
        self.last_message = ''

    # State ---------------------------------------------------------------------------------
    @property
    def remembers_sign_in(self) -> bool:
        """The sign-in survives a restart (Windows Credential Manager confirmed working). Read from
        the sign-in's own store: it falls back to memory if Credential Manager stops saving."""
        return bool(getattr(self.auth.store, 'persistent', False))

    @property
    def sign_in_id(self) -> str:
        """The current sign-in's id ('' when signed out). Spotify requests are stamped with it."""
        return self.auth.sign_in_id

    @property
    def signing_in(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def connection(self) -> str:
        """'pending', 'connected' or 'signed_out', read locally (never calls Spotify)."""
        if self.signing_in:
            return 'pending'
        return 'connected' if self.auth.signed_in else 'signed_out'

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Also call ``listener`` (no arguments, any thread) whenever the sign-in state changes. The
        playback reader uses it to wake at once instead of waiting out its idle pace."""
        with self._lock:
            self._listeners.append(listener)

    def _changed(self) -> None:
        try:
            self.on_change()
        except Exception:
            pass
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                pass

    # Sign-in -------------------------------------------------------------------------------
    def sign_in(self) -> bool:
        """Start a sign-in on its own thread. False when one is already waiting."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            cancel = threading.Event()
            self._cancel = cancel
            self.last_message = 'Waiting for you to allow Spindle in the browser.'
            thread = threading.Thread(target=self._sign_in, args=(cancel,), daemon=True, name='SpotifySignIn')
            self._thread = thread
        thread.start()
        self._changed()
        return True

    def _sign_in(self, cancel: threading.Event) -> None:
        try:
            kwargs = {'timeout': SIGN_IN_TIMEOUT, 'cancel': cancel}
            if self._wait is not None:
                kwargs['wait'] = self._wait
            self.auth.login(self.port, CALLBACK_PATH, **kwargs)
            self.covers.clear()             # a new sign-in (perhaps someone else) starts with no covers
            message = 'Connected to Spotify.'
            if self.auth.storage_warning:
                message += ' ' + self.auth.storage_warning
            elif not self.remembers_sign_in:
                message += (' Windows Credential Manager could not be used, so you will sign in again next time '
                            'Spindle starts.')
        except SpotifyError as exc:
            message = str(exc)
        except Exception as exc:            # a busy port, for example; the message never holds a token
            message = str(exc) or type(exc).__name__
        with self._lock:
            if self._cancel is cancel:
                self.last_message = message
            self._thread = None
        self._changed()

    def cancel_sign_in(self) -> None:
        with self._lock:
            if self._cancel is not None:
                self._cancel.set()

    # Disconnect ----------------------------------------------------------------------------
    def disconnect(self) -> UnlinkResult:
        """Forget the sign-in on this PC and drop every cover kept in memory."""
        self.cancel_sign_in()
        result = self.auth.unlink()
        self.covers.clear()
        self.last_message = result.message
        self._changed()
        return result

    def close(self) -> None:
        """Stop the cover thread and close the HTTP connections. A request already on its way
        finishes; nothing new is sent through this account afterwards."""
        self.cancel_sign_in()
        self.covers.stop()
        close = getattr(self.transport, 'close', None)
        if close is not None:
            try:
                close()
            except Exception:
                pass
