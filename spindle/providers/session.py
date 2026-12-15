"""Which music provider Spindle delivers requests to, for this run.

Apple Music is the default and the only real provider in the app. A synthetic provider can be
installed by tests and developer tools, and only when they ask for it explicitly; a packaged
build refuses it outright. Nothing here knows about any network music service, and there is
no setting, flag or environment variable that activates another provider.

A provider session bundles what the request engine needs from a provider:

* ``profile``  identity, wording and capabilities (Play Next, append to queue, ...)
* ``catalog``  turns a viewer's text or link into a :class:`spindle.models.Track`
* ``provider`` for append-only providers, the :class:`MusicProvider` that takes submissions

Apple Music keeps its existing catalog and native queue bridge; its session owns them through
:class:`spindle.providers.apple.AppleMusicProvider`.
"""
from __future__ import annotations

import itertools
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from .apple import APPLE_MUSIC_CAPABILITIES
from .contracts import APPLE_MUSIC, SYNTHETIC, Capability, ProviderId, Rating

_SESSIONS = itertools.count(1)
_LINKISH = re.compile(r'^(?:[a-z][a-z0-9+.-]*://|[a-z][a-z0-9_]*:[a-z]+:)', re.IGNORECASE)


class ProviderActivationRefused(RuntimeError):
    pass


class ProviderSwitchBlocked(RuntimeError):
    pass


@dataclass(frozen=True)
class ProviderProfile:
    id: ProviderId
    display_name: str
    capabilities: frozenset
    synthetic: bool = False

    @property
    def name(self) -> str:
        return self.id.name

    @property
    def placement(self) -> str:
        """How a request goes into the player: 'play_next', 'append' or 'none'."""
        if Capability.PLAY_NEXT in self.capabilities:
            return 'play_next'
        if Capability.ADD_TO_QUEUE in self.capabilities:
            return 'append'
        return 'none'

    def can(self, capability: Capability) -> bool:
        return capability in self.capabilities


APPLE_PROFILE = ProviderProfile(APPLE_MUSIC, 'Apple Music', APPLE_MUSIC_CAPABILITIES)

# Names for rows in the request history, including rows of a provider not active now.
_NAMES = {'apple_music': 'Apple Music', 'synthetic': 'Synthetic test provider'}


def display_name(provider: str) -> str:
    return _NAMES.get(provider, provider.replace('_', ' ').title() if provider else 'Apple Music')


def looks_like_link(text: str) -> bool:
    return bool(_LINKISH.match(text.strip()))


@dataclass
class ProviderSession:
    profile: ProviderProfile
    catalog: object
    provider: Optional[object] = None
    number: int = field(default_factory=lambda: next(_SESSIONS))
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    paused_until: float = 0.0           # monotonic; set from a provider's Retry-After
    pause_reason: str = ''
    allowed: bool = field(default=False, repr=False)    # set only by synthetic() after its checks

    @property
    def is_apple(self) -> bool:
        return self.profile.id == APPLE_MUSIC

    @property
    def name(self) -> str:
        return self.profile.name

    @classmethod
    def apple(cls, catalog, native_queue=None, now_playing=None, provider=None) -> 'ProviderSession':
        """Apple Music: the catalog, the native queue bridge and the media session behind one
        :class:`~spindle.providers.apple.AppleMusicProvider`."""
        from .apple import AppleMusicProvider
        if provider is None:
            provider = AppleMusicProvider(catalog, native_queue, now_playing)
        return cls(APPLE_PROFILE, provider.catalog if provider.catalog is not None else catalog, provider)

    @classmethod
    def synthetic(cls, profile: ProviderProfile, catalog, provider, *, allow_synthetic: bool = False
                  ) -> 'ProviderSession':
        """A synthetic session for tests and developer tools. Refused in a packaged build and
        unless the caller passes ``allow_synthetic=True``."""
        check_activation(profile, allow_synthetic=allow_synthetic)
        if provider is None or getattr(provider, 'id', None) != profile.id:
            raise ProviderActivationRefused('A synthetic session needs its own provider.')
        return cls(profile, catalog, provider, allowed=True)

    def pause(self, seconds: float, reason: str, clock=time.monotonic) -> None:
        """Send nothing to this provider until ``seconds`` have passed. Only ever lengthens."""
        with self.lock:
            until = clock() + max(0.0, float(seconds))
            if until > self.paused_until:
                self.paused_until, self.pause_reason = until, reason

    def inherit_pause(self, other: 'ProviderSession') -> None:
        """A replacement session for the same provider keeps the wait the provider asked for."""
        if other is self or other.name != self.name:
            return
        with other.lock:
            until, reason = other.paused_until, other.pause_reason
        with self.lock:
            if until > self.paused_until:
                self.paused_until, self.pause_reason = until, reason

    def paused_for(self, clock=time.monotonic) -> float:
        with self.lock:
            return max(0.0, self.paused_until - clock())


def ensure_usable(session: 'ProviderSession') -> 'ProviderSession':
    """The request engine and the delivery worker accept only Apple Music, or a synthetic
    session made through :meth:`ProviderSession.synthetic` outside a packaged build."""
    if session.is_apple:
        return session
    if not session.allowed or getattr(sys, 'frozen', False):
        raise ProviderActivationRefused(f'{session.profile.display_name} cannot be used here.')
    check_activation(session.profile, allow_synthetic=True)
    return session


def check_activation(profile: ProviderProfile, *, allow_synthetic: bool) -> None:
    # Only two kinds of provider can ever run here: Apple Music, and a synthetic provider made
    # up for tests. Anything else is refused, whatever its profile says about itself.
    if profile.id == APPLE_MUSIC:
        return
    if not profile.synthetic or profile.id != SYNTHETIC:
        raise ProviderActivationRefused(f'{profile.display_name} is not a provider this build supports.')
    if getattr(sys, 'frozen', False):
        raise ProviderActivationRefused('Synthetic providers are for development only and never run in a packaged '
                                        'build.')
    if not allow_synthetic:
        raise ProviderActivationRefused('A synthetic provider must be requested explicitly (allow_synthetic=True).')


# The explicitness strings Spindle already stores for Apple Music, for other providers' ratings.
# Unknown stays '' (unknown), never 'notExplicit'.
RATING_TO_EXPLICITNESS = {Rating.EXPLICIT: 'explicit', Rating.CLEAN: 'notExplicit', Rating.UNKNOWN: ''}


class ProviderCatalog:
    """Turns a viewer's text or link into a :class:`spindle.models.Track` for one provider.

    Used for synthetic sessions. Apple Music keeps its own catalog. A link is resolved only
    when it is this provider's own; anything else is refused, never searched or converted."""

    def __init__(self, provider, display_name: str):
        self.provider = provider
        self.display_name = display_name

    def is_link(self, text: str) -> bool:
        return text.strip().startswith(f'{self.provider.id}:')

    def best(self, query: str, prefer_clean: bool = False):
        from ..catalog import CatalogError, CatalogUnavailable
        from .contracts import Availability, ProviderError
        query = query.strip()
        try:
            if self.is_link(query):
                found = [self.provider.resolve(query)]
            else:
                found = self.provider.search(query, 10)
        except ProviderError as exc:
            if self.is_link(query):
                raise CatalogError(f'That is not a song link {self.display_name} knows.') from None
            raise CatalogUnavailable(f'{self.display_name} search is unavailable. Try again shortly.') from exc
        found = [t for t in found if t.ref.provider == self.provider.id]
        if not found:
            raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
        chosen = found[0]
        if prefer_clean:
            clean = next((t for t in found if t.rating is Rating.CLEAN and t.title == chosen.title), None)
            chosen = clean or chosen
        if chosen.availability is Availability.UNAVAILABLE:
            raise CatalogError(f'{chosen.title} cannot be played on {self.display_name}.')
        return track_from_provider(chosen, self.display_name)


def track_from_provider(track, display_name: str):
    from ..models import Track
    return Track(track.title, track.artist_line, track.album, track.duration_ms, track.ref.native_id, track.url,
                 source=display_name, explicitness=RATING_TO_EXPLICITNESS[track.rating],
                 provider=track.ref.provider.name)
