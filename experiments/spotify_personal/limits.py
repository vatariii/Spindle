"""Waiting when Spotify says to: Retry-After, and the separate quota signal.

* A valid Retry-After (seconds, or an HTTP date) is honoured as given and never shortened.
* An absent, malformed or non-finite Retry-After falls back to a conservative wait: 30 s for an
  ordinary 429 and one hour for QUOTA_EXCEEDED. The harness never probes repeatedly to find
  out whether a quota has come back.
* A pause covers every call made through the same client, from any thread, and can only be
  lengthened while it lasts. A small random delay is added at its end so that waiting
  callers do not all fire at once.
"""
from __future__ import annotations

import math
import random
import threading
import time
from email.utils import parsedate_to_datetime
from typing import Callable

RATE_FALLBACK_SECONDS = 30.0
QUOTA_FALLBACK_SECONDS = 3600.0
MIN_WAIT_SECONDS = 1.0
MAX_JITTER_SECONDS = 30.0


def retry_after(headers: dict, quota: bool = False, wall: Callable[[], float] = time.time) -> float:
    raw = (headers or {}).get('retry-after')
    fallback = QUOTA_FALLBACK_SECONDS if quota else RATE_FALLBACK_SECONDS
    if raw is None:
        return fallback
    text = str(raw).strip()
    try:
        value = float(text)
    except ValueError:
        try:
            value = parsedate_to_datetime(text).timestamp() - wall()
        except (TypeError, ValueError, IndexError, OverflowError):
            return fallback
    if not math.isfinite(value) or value < 0:
        return fallback
    return max(MIN_WAIT_SECONDS, value)


class Pause:
    """A shared "do not call until" time, safe to use from several threads."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, rng: Callable[[float, float], float] = None):
        self.clock = clock
        self.rng = rng or random.uniform
        self._lock = threading.Lock()
        self.until = 0.0
        self.kind = ''

    def extend(self, seconds: float, kind: str) -> float:
        """Pause for at least ``seconds`` (plus a little jitter). Returns the total remaining."""
        jitter = self.rng(0.0, min(MAX_JITTER_SECONDS, max(0.5, seconds * 0.1)))
        with self._lock:
            end = self.clock() + seconds + max(0.0, jitter)
            if end > self.until:
                self.until = end
                self.kind = kind
            elif kind == 'quota':
                self.kind = 'quota'             # a quota answer inside a longer pause still says quota
            return self.until - self.clock()

    def remaining(self) -> float:
        with self._lock:
            return max(0.0, self.until - self.clock())

    @property
    def quota(self) -> bool:
        return self.kind == 'quota' and self.remaining() > 0
