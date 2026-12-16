"""Typed contracts for music providers.

They describe what a provider can do, so Apple Music and Spotify each keep their own behaviour
instead of one being bent to fit the other.

Two kinds of state are kept apart on purpose:

* Spindle's own durable request state (the queue store) is the record of what viewers asked
  for and what Spindle has tried. It survives restarts and is never inferred from a provider.
* A provider's native playback state (what is playing, what its own queue shows) is an
  observation at a moment in time. It can be stale, partial or unavailable.

A provider only claims the capabilities it really has. Apple Music's Play Next and a plain
"add to queue" are different capabilities, and neither implies removal, reordering or exact
timing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Protocol, runtime_checkable

_PROVIDER_NAME = re.compile(r'^[a-z][a-z0-9_]{1,31}$')
MAX_NATIVE_ID_CHARS = 128


class ProviderError(RuntimeError):
    """A provider could not do what was asked. Subclasses say why."""


class Unsupported(ProviderError):
    """The provider does not have this capability."""


class ProviderMismatch(ProviderError):
    """A track from one provider was offered to another."""


class RateLimited(ProviderError):
    """The provider asked Spindle to wait (a 429 with Retry-After, or a quota pause). Raised by reads
    and sign-in requests as well as writes: whichever call learns it, nothing more is sent to that
    provider until ``retry_after`` seconds have passed. ``reason`` is a short machine word."""

    def __init__(self, message: str = 'The provider asked Spindle to wait.', retry_after: float = 30.0,
                 reason: str = 'rate_limited'):
        super().__init__(message)
        self.retry_after = max(0.0, float(retry_after))
        self.reason = reason


class NotSubmitted(ProviderError):
    """Raised by a provider's ``submit`` only when it is certain nothing reached the service
    (for example it refused locally during a rate-limit pause, or could not open a connection).

    This is the only exception the delivery worker reads as "nothing was added". Any other
    exception from ``submit`` may have happened after the service acted, so it is uncertain."""


@dataclass(frozen=True)
class ProviderId:
    """A provider's stable machine name, such as ``apple_music``."""
    name: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not _PROVIDER_NAME.match(self.name):
            raise ValueError(f'Not a provider name: {self.name!r}')

    def __str__(self) -> str:
        return self.name


APPLE_MUSIC = ProviderId('apple_music')
SYNTHETIC = ProviderId('synthetic')
SPOTIFY = ProviderId('spotify')


@dataclass(frozen=True)
class TrackRef:
    """One recording as one provider identifies it.

    IDs are only meaningful inside their provider: an Apple Music ID and another provider's ID
    are never compared, translated or treated as equivalent.
    """
    provider: ProviderId
    native_id: str

    def __post_init__(self):
        if not isinstance(self.provider, ProviderId):
            raise TypeError('provider must be a ProviderId')
        if not isinstance(self.native_id, str) or not self.native_id.strip():
            raise ValueError('A track reference needs an ID.')
        if len(self.native_id) > MAX_NATIVE_ID_CHARS or any(c.isspace() for c in self.native_id):
            raise ValueError('Not a usable track ID.')

    def __str__(self) -> str:
        return f'{self.provider}:{self.native_id}'


class Rating(Enum):
    """Content rating as the provider reports it. Unknown is never read as clean."""
    EXPLICIT = 'explicit'
    CLEAN = 'clean'
    UNKNOWN = 'unknown'


class Availability(Enum):
    AVAILABLE = 'available'
    UNAVAILABLE = 'unavailable'     # the provider says it cannot be played here
    UNKNOWN = 'unknown'


class Provenance(Enum):
    """How Spindle learned about a track."""
    SEARCH = 'search'               # a text search result
    LINK = 'link'                   # resolved from a link or URI the user gave
    PLAYBACK = 'playback'           # seen as playing or queued in the provider
    SYNTHETIC = 'synthetic'         # made up for tests and demonstrations


@dataclass(frozen=True)
class ProviderTrack:
    ref: TrackRef
    title: str
    artists: tuple[str, ...]
    album: str = ''
    duration_ms: int = 0            # 0 when unknown
    rating: Rating = Rating.UNKNOWN
    availability: Availability = Availability.UNKNOWN
    url: str = ''                   # the provider's own page for attribution, if any
    provenance: Provenance = Provenance.SEARCH
    # The provider's own cover image URL, shown as delivered (never stored on disk), or ''.
    artwork: str = ''

    def __post_init__(self):
        if not self.title.strip():
            raise ValueError('A track needs a title.')
        if isinstance(self.artists, str):
            raise TypeError('artists is a tuple of names')
        if self.duration_ms < 0:
            raise ValueError('duration_ms cannot be negative')

    @property
    def provider(self) -> ProviderId:
        return self.ref.provider

    @property
    def artist_line(self) -> str:
        return ', '.join(self.artists)


class Capability(Enum):
    SEARCH = 'search'                       # text search
    RESOLVE_LINK = 'resolve_link'           # a provider link or URI to one exact track
    PLAYBACK_SNAPSHOT = 'playback_snapshot'
    DEVICES = 'devices'
    READ_QUEUE = 'read_queue'
    PLAY_NEXT = 'play_next'                 # placed directly after the current song (Apple's Play Next)
    ADD_TO_QUEUE = 'add_to_queue'           # appended to the provider's own queue; position not guaranteed
    REMOVE_FROM_QUEUE = 'remove_from_queue'
    REORDER_QUEUE = 'reorder_queue'
    # Apple Music on Windows: a read-only check that one particular song is in Playing Next. It is
    # not a full queue read, so it never claims READ_QUEUE.
    VERIFY_PLACEMENT = 'verify_placement'
    # The provider calls a gate right before its one irreversible action, so the caller can commit
    # "about to send" durably at the last safe moment (Apple Music's background delivery).
    GATED_SUBMIT = 'gated_submit'


@dataclass(frozen=True)
class Device:
    native_id: str
    name: str
    kind: str = ''
    active: bool = False
    restricted: bool = False        # the provider will not accept commands for it


@dataclass(frozen=True)
class PlaybackSnapshot:
    provider: ProviderId
    observed_at: float              # monotonic seconds, from the caller's clock
    item: Optional[ProviderTrack] = None
    is_playing: bool = False
    progress_ms: Optional[int] = None
    device: Optional[Device] = None
    # Providers that report playback by name only (Apple Music's media session has no catalog ID)
    # fill these instead of ``item``.
    title: str = ''
    artist: str = ''
    album: str = ''
    # Optional signals for telling a new play of the same track from a seek or a replay
    # (spindle.providers.occurrence). '' means the provider did not say. ``context`` is opaque and
    # is only ever compared in memory, never stored.
    repeat: str = ''                # 'off', 'track' or 'context'
    context: str = ''

    def age(self, now: float) -> float:
        return max(0.0, now - self.observed_at)


@dataclass(frozen=True)
class QueueSnapshot:
    """What the provider's own queue showed. ``complete`` is False when the provider only
    returns part of it, so absence from ``upcoming`` proves nothing."""
    provider: ProviderId
    observed_at: float
    current: Optional[ProviderTrack] = None
    upcoming: tuple[ProviderTrack, ...] = ()
    complete: bool = False

    def count(self, ref: TrackRef) -> int:
        return sum(1 for t in self.upcoming if t.ref == ref)


class Outcome(Enum):
    """What happened to one queue submission, from Spindle's point of view."""
    CONFIRMED = 'confirmed'         # the provider itself attributed a queue entry to this submission
    ACCEPTED = 'accepted'           # the provider acknowledged the command; placement and playback unproven
    NOT_SENT = 'not_sent'           # definitely never reached the provider; safe to try again
    REJECTED = 'rejected'           # the provider answered no; nothing was added
    UNCERTAIN = 'uncertain'         # it may have been added; never retried automatically
    UNAVAILABLE = 'unavailable'     # this track cannot be queued; retrying will not help


@dataclass(frozen=True)
class SubmitResult:
    outcome: Outcome
    reason: str
    ref: Optional[TrackRef] = None
    retry_after: Optional[float] = None     # seconds, when the provider said when to come back
    detail: str = ''                        # a short machine-readable cause, e.g. 'no_active_device'

    @property
    def may_have_added(self) -> bool:
        return self.outcome in (Outcome.CONFIRMED, Outcome.ACCEPTED, Outcome.UNCERTAIN)

    @property
    def safe_to_retry(self) -> bool:
        """Only a submission that provably added nothing may be sent again automatically."""
        return self.outcome in (Outcome.NOT_SENT, Outcome.REJECTED)


@runtime_checkable
class MusicProvider(Protocol):
    """The smallest surface a provider offers. Methods for capabilities a provider lacks raise
    :class:`Unsupported`; callers check :attr:`capabilities` first."""
    id: ProviderId
    capabilities: frozenset

    def search(self, query: str, limit: int = 10) -> list[ProviderTrack]: ...
    def resolve(self, link: str) -> ProviderTrack: ...
    def playback(self) -> Optional[PlaybackSnapshot]: ...
    def devices(self) -> list[Device]: ...
    def queue(self) -> QueueSnapshot: ...
    def submit(self, ref: TrackRef, capability: Capability) -> SubmitResult: ...


def require(provider: MusicProvider, capability: Capability) -> None:
    if capability not in provider.capabilities:
        raise Unsupported(f'{provider.id} cannot {capability.value.replace("_", " ")}.')


def preflight(provider: MusicProvider, ref: TrackRef, capability: Capability) -> None:
    """Everything that can refuse a submission before anything is sent: the track belongs to a
    different provider, or the placement is not one the provider offers. Call it before the
    write intent is saved; it never contacts the provider."""
    if not isinstance(ref, TrackRef):
        raise ValueError('A submission needs a track reference.')
    if ref.provider != provider.id:
        raise ProviderMismatch(f'{ref} cannot be sent to {provider.id}.')
    if capability not in (Capability.PLAY_NEXT, Capability.ADD_TO_QUEUE):
        raise ValueError(f'{capability.value} is not a way to submit a track.')
    require(provider, capability)


def submit(provider: MusicProvider, ref: TrackRef, capability: Capability) -> SubmitResult:
    """Send one track to the provider it belongs to, with one placement it supports.

    Refuses before anything is sent when the track belongs to a different provider or the
    placement is not one the provider offers. The delivery worker calls :func:`preflight` and
    ``provider.submit`` separately, so a refusal is never confused with a failure after sending.
    """
    preflight(provider, ref, capability)
    return provider.submit(ref, capability)


@dataclass
class CallMeter:
    """Counts provider calls without recording what was asked or any credential."""
    calls: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    total_seconds: float = 0.0
    seconds_by_operation: dict = field(default_factory=dict)

    def record(self, operation: str, seconds: float, error: str = '') -> None:
        self.calls[operation] = self.calls.get(operation, 0) + 1
        self.total_seconds += max(0.0, seconds)
        self.seconds_by_operation[operation] = self.seconds_by_operation.get(operation, 0.0) + max(0.0, seconds)
        if error:
            self.errors[error] = self.errors.get(error, 0) + 1

    def summary(self) -> dict:
        mean_ms = {op: round(1000 * self.seconds_by_operation.get(op, 0.0) / n, 1) for op, n in self.calls.items() if n}
        return {'calls': dict(self.calls), 'errors': dict(self.errors),
                'seconds': round(self.total_seconds, 3), 'mean_ms': mean_ms}
