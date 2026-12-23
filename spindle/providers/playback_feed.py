"""One reader of a provider's playback, shared by the window and the delivery worker.

The window's media monitor (:class:`spindle.media_monitor.PlaybackMonitor`) is the only thing that
reads Spotify's playback state while it follows a session. Each read becomes an immutable
:class:`PlaybackObservation` published on the session's :class:`PlaybackFeed`; the delivery worker
takes them from there instead of reading playback itself, so one read serves both.

An observation says where and when it was read (the session, the sign-in, the monitor's follow
generation, a monotonic observation time and a sequence number), so the worker can drop one that
is stale (another session, sign-in or an older generation), out of order, a duplicate, or
preceded by observations it never saw. A matching song seen playing stays evidence, never proof.

The feed also carries the other direction: the worker says whether it has requests waiting or in
flight (``demand``), which keeps the monitor at its faster pace, and a rising demand, a sign-in
change or a provider switch wakes the monitor at once instead of waiting for its next read.

Nothing here calls a provider. Without an attached publisher (headless tests, developer tools)
the worker falls back to its own, separately throttled read.
"""
from __future__ import annotations

import threading
import weakref
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

MAX_PENDING = 32            # observations kept for the worker; older ones count as missing


@dataclass(frozen=True)
class PlaybackObservation:
    """One playback read, as the worker may use it. Immutable."""
    seq: int                        # the feed's own order of publication, from 1
    observed_at: float              # the reader's monotonic clock, in seconds, when the read was made
    generation: int                 # the reader's follow generation when the read started
    sign_in_id: str                 # the sign-in the read was made with ('' for providers without one)
    snapshot: Optional[object]      # the provider's PlaybackSnapshot, or None when nothing is loaded
    session: object = field(default=None, compare=False, repr=False)
    track_id: str = ''
    title: str = ''
    artist: str = ''
    progress_ms: Optional[int] = None
    playing: bool = False
    device_active: Optional[bool] = None    # None when the provider named no device

    @classmethod
    def of(cls, seq: int, session, sign_in_id: str, generation: int, observed_at: float,
           snapshot) -> 'PlaybackObservation':
        item = getattr(snapshot, 'item', None) if snapshot is not None else None
        device = getattr(snapshot, 'device', None) if snapshot is not None else None
        return cls(seq, observed_at, generation, sign_in_id or '', snapshot, session,
                   track_id=item.ref.native_id if item is not None else '',
                   title=getattr(item, 'title', '') if item is not None else '',
                   artist=getattr(item, 'artist_line', '') if item is not None else '',
                   progress_ms=getattr(snapshot, 'progress_ms', None) if snapshot is not None else None,
                   playing=bool(getattr(snapshot, 'is_playing', False)) if item is not None else False,
                   device_active=None if device is None else bool(getattr(device, 'active', False)))


class PlaybackFeed:
    """Where one session's playback observations meet: one publisher, any number of listeners."""

    def __init__(self, max_pending: int = MAX_PENDING):
        self._lock = threading.Lock()
        self._pending: deque = deque(maxlen=max_pending)
        self._seq = 0
        self._publisher = None
        self._publisher_wake: Optional[Callable[[], None]] = None
        self._listeners: list = []
        self._demand = False
        self.published = 0              # observations published (diagnostics and tests)

    # The publisher (the window's media monitor) ----------------------------------------------
    def attach(self, publisher, wake: Callable[[], None]) -> None:
        """``publisher`` reads playback for this session from now on; ``wake`` hurries its next read."""
        with self._lock:
            self._publisher, self._publisher_wake = publisher, wake

    def detach(self, publisher) -> None:
        with self._lock:
            if self._publisher is publisher:
                self._publisher, self._publisher_wake = None, None

    @property
    def has_publisher(self) -> bool:
        with self._lock:
            return self._publisher is not None

    def poke(self) -> None:
        """Something changed (a sign-in, a new request): the publisher reads again now, not later."""
        with self._lock:
            wake = self._publisher_wake
        if wake is not None:
            wake()

    def publish(self, session, sign_in_id: str, generation: int, observed_at: float,
                snapshot) -> PlaybackObservation:
        with self._lock:
            self._seq += 1
            observation = PlaybackObservation.of(self._seq, session, sign_in_id, generation, observed_at, snapshot)
            self._pending.append(observation)
            self.published += 1
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:           # a listener never stops the reader
                pass
        return observation

    def forget(self) -> None:
        """Drop the observations still kept: they name what was playing (Spotify's data is deleted)."""
        with self._lock:
            self._pending.clear()

    # The worker -------------------------------------------------------------------------------
    def listen(self, wake: Callable[[], None]) -> None:
        with self._lock:
            if wake not in self._listeners:
                self._listeners.append(wake)

    def unlisten(self, wake: Callable[[], None]) -> None:
        with self._lock:
            if wake in self._listeners:
                self._listeners.remove(wake)

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def take(self, after_seq: int) -> tuple:
        """The observations published after ``after_seq``, oldest first, and whether any published
        after it are no longer kept (missing: the worker must not compare across them)."""
        with self._lock:
            found = [o for o in self._pending if o.seq > after_seq]
            if found:
                missing = found[0].seq > after_seq + 1
            else:
                missing = self._seq > after_seq
            return found, missing

    def set_demand(self, wanted: bool) -> None:
        """The worker has requests waiting or in flight. A rising demand wakes the publisher."""
        with self._lock:
            rising = wanted and not self._demand
            self._demand = bool(wanted)
            wake = self._publisher_wake if rising else None
        if wake is not None:
            wake()

    @property
    def demand(self) -> bool:
        with self._lock:
            return self._demand


def weak_poke(feed: PlaybackFeed) -> Callable[[], None]:
    """A callable that pokes ``feed`` while it exists, and does nothing once it is gone."""
    ref = weakref.ref(feed)

    def poke():
        target = ref()
        if target is not None:
            target.poke()
    return poke
