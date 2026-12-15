"""What can go wrong talking to Spotify, as types the harness can act on."""
from __future__ import annotations

from typing import Optional


class SpotifyError(RuntimeError):
    kind = 'error'

    def __init__(self, message: str, status: int = 0, retry_after: Optional[float] = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class AuthRequired(SpotifyError):
    kind = 'auth_required'          # sign in (again)


class Forbidden(SpotifyError):
    kind = 'forbidden'              # e.g. not Premium, not allow-listed, or a restricted device


class NoActiveDevice(SpotifyError):
    kind = 'no_active_device'


class NotFound(SpotifyError):
    kind = 'not_found'


class RateLimited(SpotifyError):
    kind = 'rate_limited'           # short-term: come back after Retry-After


class QuotaExceeded(SpotifyError):
    kind = 'quota_exceeded'         # a long pause the harness will not try to work around


class ServiceError(SpotifyError):
    kind = 'service_error'          # 5xx


class Malformed(SpotifyError):
    kind = 'malformed'              # an answer that does not have the documented shape


class Unreachable(SpotifyError):
    kind = 'unreachable'            # no connection; nothing was sent


class Uncertain(SpotifyError):
    kind = 'uncertain'              # a write may have reached Spotify; do not resend it


class AppConfigError(AuthRequired):
    kind = 'app_config'             # Spotify refused the app itself (Client ID, redirect, allow-list)
