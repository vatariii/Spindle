"""PKCE values for the OAuth Authorization Code flow (RFC 7636, S256)."""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass

_UNRESERVED = set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def challenge_for(verifier: str) -> str:
    if not 43 <= len(verifier) <= 128 or not set(verifier) <= _UNRESERVED:
        raise ValueError('A PKCE verifier is 43 to 128 unreserved characters.')
    return _b64url(hashlib.sha256(verifier.encode('ascii')).digest())


@dataclass(frozen=True, repr=False)
class PkcePair:
    verifier: str
    challenge: str
    state: str

    def __repr__(self) -> str:          # never print the verifier or state
        return 'PkcePair(<redacted>)'


def new_pair() -> PkcePair:
    verifier = _b64url(secrets.token_bytes(64))          # 86 characters, 512 bits
    return PkcePair(verifier, challenge_for(verifier), _b64url(secrets.token_bytes(24)))
