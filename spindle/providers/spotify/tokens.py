"""Token handling. Tokens are never printed, logged or written to plain files.

Only the refresh token is kept between runs, in Windows Credential Manager, under its own entry
("Spindle Spotify", one per Client ID). The access token lives in memory for its hour. If
Credential Manager cannot be confirmed, nothing is kept and Spindle asks you to sign in again
next time.

Each sign-in has a *sign-in id*: a random value made when the streamer signs in, kept in the same
entry as the refresh token and gone with it. It is not an account identifier and says nothing
about the account. Spotify requests are stamped with the sign-in id they were taken under, so a
request is only ever sent through the sign-in it was taken for (see spindle.auto_queue).
"""
from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Protocol

KEYRING_SERVICE = 'Spindle Spotify'
EXPIRY_MARGIN_SECONDS = 60          # refresh a minute early
_SECURE_BACKENDS = ('WinVaultKeyring',)
SIGN_IN_PREFIX = 'spotify@'


def new_sign_in_id() -> str:
    """A fresh sign-in id: random, never derived from the account."""
    return SIGN_IN_PREFIX + secrets.token_hex(8)


@dataclass(repr=False)
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: float               # wall-clock seconds
    scope: frozenset = field(default_factory=frozenset)
    sign_in_id: str = ''            # the sign-in these tokens belong to (not a secret, not an account id)

    def __repr__(self) -> str:
        return f'Tokens(<redacted>, scope={sorted(self.scope)}, expires_at={self.expires_at:.0f})'

    __str__ = __repr__

    def fresh(self, now: float) -> bool:
        return bool(self.access_token) and now < self.expires_at - EXPIRY_MARGIN_SECONDS

    @classmethod
    def from_response(cls, payload: dict, now: float, previous_refresh: str = '', sign_in_id: str = '') -> 'Tokens':
        """Build tokens from a token endpoint answer. A refresh answer may or may not include a
        new refresh token; when it does the old one is replaced, when not the old one stays."""
        access = payload.get('access_token')
        if not isinstance(access, str) or not access:
            raise ValueError('The token answer had no access token.')
        refresh = payload.get('refresh_token') or previous_refresh
        if not isinstance(refresh, str) or not refresh:
            raise ValueError('The token answer had no refresh token.')
        try:
            lifetime = max(0, min(int(payload.get('expires_in', 0)), 24 * 3600))
        except (TypeError, ValueError):
            lifetime = 0
        scope = frozenset(str(payload.get('scope', '')).split())
        return cls(access, refresh, now + lifetime, scope, sign_in_id)


class Cleared(Enum):
    DELETED = 'deleted'         # it was there and is now gone (checked by reading it back)
    ABSENT = 'absent'           # nothing was stored
    FAILED = 'failed'           # it could not be removed, or is still there


class StoreFailure(RuntimeError):
    """The credential store refused a read or write. The message never contains a token."""


class TokenStore(Protocol):
    persistent: bool

    def load_refresh(self) -> Optional[str]: ...
    def save_refresh(self, refresh_token: str) -> None: ...
    def clear(self) -> Cleared: ...


class MemoryTokenStore:
    persistent = False

    def __init__(self):
        self._refresh: Optional[str] = None
        self._sign_in_id = ''

    def load_refresh(self):
        return self._refresh

    def load_sign_in(self):
        return self._refresh, self._sign_in_id

    def save_refresh(self, refresh_token):
        self._refresh = refresh_token

    def save_sign_in(self, refresh_token, sign_in_id):
        self._refresh, self._sign_in_id = refresh_token, sign_in_id

    def clear(self):
        had, self._refresh, self._sign_in_id = self._refresh is not None, None, ''
        return Cleared.DELETED if had else Cleared.ABSENT


class StoreUnavailable(RuntimeError):
    pass


class KeyringTokenStore:
    """The refresh token in Windows Credential Manager, under Spindle's Spotify entry.

    It never shares an entry with Spindle's Twitch sign-in."""
    persistent = True

    def __init__(self, account: str, backend=None):
        if backend is None:
            import keyring as backend
        self.backend = backend
        self.account = f'refresh:{account}'

    def validate(self) -> None:
        """Confirm the store is Windows Credential Manager and that it round-trips."""
        get = getattr(self.backend, 'get_keyring', None)
        name = type(get()).__name__ if get else type(self.backend).__name__
        if name not in _SECURE_BACKENDS:
            raise StoreUnavailable(f'Credential store {name} is not Windows Credential Manager.')
        probe_account = f'probe:{time.time_ns()}'
        try:
            self.backend.set_password(KEYRING_SERVICE, probe_account, 'probe')
            ok = self.backend.get_password(KEYRING_SERVICE, probe_account) == 'probe'
        except Exception as exc:
            raise StoreUnavailable('Windows Credential Manager could not be used.') from exc
        finally:
            try:
                self.backend.delete_password(KEYRING_SERVICE, probe_account)
            except Exception:
                pass
        if not ok:
            raise StoreUnavailable('Windows Credential Manager did not keep a test value.')

    def load_sign_in(self):
        """(refresh token or None, sign-in id or ''). An entry saved before sign-in ids existed has none."""
        try:
            raw = self.backend.get_password(KEYRING_SERVICE, self.account)
        except Exception:
            raise StoreFailure('Windows Credential Manager could not be read.') from None
        if not raw:
            return None, ''
        try:
            data = json.loads(raw)
            value, sign_in_id = data.get('refresh_token'), data.get('sign_in', '')
        except (ValueError, AttributeError):
            return None, ''
        value = value if isinstance(value, str) and value else None
        sign_in_id = sign_in_id if isinstance(sign_in_id, str) and sign_in_id.startswith(SIGN_IN_PREFIX) else ''
        return value, (sign_in_id if value else '')

    def load_refresh(self):
        return self.load_sign_in()[0]

    def save_sign_in(self, refresh_token, sign_in_id):
        try:
            self.backend.set_password(KEYRING_SERVICE, self.account,
                                      json.dumps({'refresh_token': refresh_token, 'sign_in': sign_in_id}))
        except Exception:
            raise StoreFailure('Windows Credential Manager refused to save the sign-in.') from None

    def save_refresh(self, refresh_token):
        self.save_sign_in(refresh_token, '')

    def clear(self) -> Cleared:
        """Delete the stored sign-in and read it back to be sure it is gone."""
        try:
            present = self.backend.get_password(KEYRING_SERVICE, self.account) is not None
        except Exception:
            present = None                      # unknown; try to delete anyway
        try:
            self.backend.delete_password(KEYRING_SERVICE, self.account)
        except Exception:
            pass                                # deleting nothing raises in keyring; checked below
        try:
            still = self.backend.get_password(KEYRING_SERVICE, self.account) is not None
        except Exception:
            return Cleared.FAILED
        if still:
            return Cleared.FAILED
        return Cleared.ABSENT if present is False else Cleared.DELETED


def open_store(account: str, backend=None) -> TokenStore:
    store = KeyringTokenStore(account, backend)
    try:
        store.validate()
        return store
    except StoreUnavailable:
        return MemoryTokenStore()


def redact(text: str, *secrets: str) -> str:
    """Remove any of the given secrets from a message before it is shown."""
    for s in secrets:
        if s and len(s) >= 6:
            text = text.replace(s, '<redacted>')
    return text
