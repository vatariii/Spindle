"""An in-memory provider with invented songs, for tests and demonstrations only.

It behaves like a real provider in the ways that matter to Spindle's design: it has a current
song, its own queue, devices, and submissions that can fail in each of the ways a network
provider can, including the dangerous one where a write lands but the answer is lost.
"""
from __future__ import annotations

import time
from typing import Callable, Iterable, Optional

from .contracts import (Availability, Capability, Device, Outcome, PlaybackSnapshot, ProviderError,
                        ProviderId, ProviderTrack, Provenance, QueueSnapshot, Rating, SubmitResult,
                        SYNTHETIC, TrackRef, Unsupported, require)

_SONGS = (
    ('Paper Comets', ('The Lanterns',), 'Night Ferry', 201000, Rating.CLEAN),
    ('Glass Harbour', ('Mira Vale',), 'Tidelines', 187000, Rating.UNKNOWN),
    ('Static Bloom', ('North Arcade',), 'Signals', 243000, Rating.EXPLICIT),
    ('Slow Orbit', ('Juniper & Ash',), 'Satellites', 228000, Rating.CLEAN),
    ('Copper Rain', ('The Lanterns',), 'Night Ferry', 195000, Rating.CLEAN),
    ('Unreleased Demo', ('Mira Vale',), 'Vault', 150000, Rating.UNKNOWN),
    ('Lighthouse Radio', ('Oro Lane',), 'Coastal', 214000, Rating.CLEAN),
    ('Midnight Ferris', ('Kite Season',), 'Funfair', 199000, Rating.EXPLICIT),
)

ALL_CAPABILITIES = frozenset({Capability.SEARCH, Capability.RESOLVE_LINK, Capability.PLAYBACK_SNAPSHOT,
                              Capability.DEVICES, Capability.READ_QUEUE, Capability.ADD_TO_QUEUE})

# Failures a test can ask for on the next submission.
FAULTS = ('not_sent', 'rejected', 'no_device', 'rate_limited', 'lost_after_write', 'lost_before_write',
          'unavailable', 'server_error', 'raise_after_write', 'queue_unreadable')


class FakeProvider:
    def __init__(self, provider_id: ProviderId = SYNTHETIC, capabilities: Iterable[Capability] = ALL_CAPABILITIES,
                 clock: Callable[[], float] = time.monotonic, queue_view_limit: Optional[int] = None):
        self.id = provider_id
        self.capabilities = frozenset(capabilities)
        self.clock = clock
        self.queue_view_limit = queue_view_limit
        self.catalog = {}
        for n, (title, artists, album, ms, rating) in enumerate(_SONGS, start=1):
            ref = TrackRef(provider_id, f'syn{n:04d}')
            available = Availability.UNAVAILABLE if album == 'Vault' else Availability.AVAILABLE
            self.catalog[ref.native_id] = ProviderTrack(ref, title, artists, album, ms, rating, available,
                                                        f'https://example.invalid/track/{ref.native_id}',
                                                        Provenance.SYNTHETIC)
        self.devices_list = [Device('dev-desk', 'Desk speakers', 'computer', active=True)]
        self.current: Optional[ProviderTrack] = self.catalog['syn0001']
        self.upcoming: list[ProviderTrack] = []
        self.submissions = 0        # every call that reached submit(), whatever happened
        self._faults: list[str] = []

    # Test controls ---------------------------------------------------------------------------
    def fail_next(self, fault: str) -> None:
        if fault not in FAULTS:
            raise ValueError(fault)
        self._faults.append(fault)

    def track(self, native_id: str) -> ProviderTrack:
        return self.catalog[native_id]

    def external_add(self, native_id: str) -> None:
        """Someone else (another app, the listener, another device) queues a song."""
        self.upcoming.append(self.catalog[native_id])

    def set_device_active(self, active: bool) -> None:
        self.devices_list = [Device(d.native_id, d.name, d.kind, active=active, restricted=d.restricted)
                             for d in self.devices_list]

    # Provider surface ------------------------------------------------------------------------
    def search(self, query: str, limit: int = 10) -> list[ProviderTrack]:
        require(self, Capability.SEARCH)
        words = query.lower().split()
        if not words:
            return []
        found = [t for t in self.catalog.values()
                 if all(w in f'{t.title} {t.artist_line}'.lower() for w in words)]
        return found[:max(1, min(limit, 50))]

    def resolve(self, link: str) -> ProviderTrack:
        require(self, Capability.RESOLVE_LINK)
        prefix = f'{self.id}:'
        if not link.startswith(prefix) or link[len(prefix):] not in self.catalog:
            raise ProviderError('Not a link to a song in this provider.')
        found = self.catalog[link[len(prefix):]]
        return ProviderTrack(found.ref, found.title, found.artists, found.album, found.duration_ms,
                             found.rating, found.availability, found.url, Provenance.LINK)

    def playback(self) -> Optional[PlaybackSnapshot]:
        require(self, Capability.PLAYBACK_SNAPSHOT)
        active = next((d for d in self.devices_list if d.active), None)
        if active is None:
            return None
        return PlaybackSnapshot(self.id, self.clock(), self.current, self.current is not None, 0, active)

    def devices(self) -> list[Device]:
        require(self, Capability.DEVICES)
        return list(self.devices_list)

    def queue(self) -> QueueSnapshot:
        require(self, Capability.READ_QUEUE)
        if self._faults and self._faults[0] == 'queue_unreadable':
            self._faults.pop(0)
            raise ProviderError('The queue could not be read.')
        shown = self.upcoming if self.queue_view_limit is None else self.upcoming[:self.queue_view_limit]
        complete = self.queue_view_limit is None or len(self.upcoming) <= self.queue_view_limit
        return QueueSnapshot(self.id, self.clock(), self.current, tuple(shown), complete)

    def submit(self, ref: TrackRef, capability: Capability) -> SubmitResult:
        if ref.provider != self.id:
            # The module-level submit() refuses this first; a provider still never trusts it.
            return SubmitResult(Outcome.NOT_SENT, 'That song belongs to another provider.', ref,
                                detail='provider_mismatch')
        require(self, capability)
        if capability is not Capability.ADD_TO_QUEUE:
            raise Unsupported(capability.value)
        self.submissions += 1
        fault = self._faults.pop(0) if self._faults and self._faults[0] != 'queue_unreadable' else ''
        track = self.catalog.get(ref.native_id)
        if fault == 'not_sent':
            return SubmitResult(Outcome.NOT_SENT, 'Could not reach the provider.', ref, detail='connect_failed')
        if fault == 'rate_limited':
            return SubmitResult(Outcome.REJECTED, 'Too many requests.', ref, retry_after=30.0, detail='rate_limited')
        if fault == 'no_device' or not any(d.active for d in self.devices_list):
            return SubmitResult(Outcome.REJECTED, 'No active device. Start playback on a device first.', ref,
                                detail='no_active_device')
        if fault == 'rejected':
            return SubmitResult(Outcome.REJECTED, 'The provider refused the request.', ref, detail='refused')
        if fault == 'unavailable' or track is None or track.availability is Availability.UNAVAILABLE:
            return SubmitResult(Outcome.UNAVAILABLE, 'This song cannot be played here.', ref, detail='unavailable')
        if fault == 'lost_before_write':
            return SubmitResult(Outcome.UNCERTAIN, 'No answer from the provider. It may or may not have been '
                                'added.', ref, detail='timeout')
        if fault == 'server_error':
            # A 5xx on a write: the provider may or may not have acted on it.
            return SubmitResult(Outcome.UNCERTAIN, 'The provider had a server error while taking the song.', ref,
                                detail='server_error')
        self.upcoming.append(track)
        if fault == 'raise_after_write':
            raise ConnectionResetError('connection dropped')
        if fault == 'lost_after_write':
            return SubmitResult(Outcome.UNCERTAIN, 'No answer from the provider. It may or may not have been '
                                'added.', ref, detail='timeout')
        return SubmitResult(Outcome.ACCEPTED, 'Accepted by the provider.', ref)

    # Simulated playback ----------------------------------------------------------------------
    def advance(self) -> None:
        """The current song ends and the next queued one starts."""
        self.current = self.upcoming.pop(0) if self.upcoming else None
