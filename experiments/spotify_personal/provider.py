"""The harness's Spotify client behind Spindle's provider contracts.

It offers only what Spotify's Web API offers: search, a link to one track, playback state,
devices, a partial view of the queue, and "add to queue". It does not offer Play Next (Spotify
places queued songs after any already queued), removal, reordering or exact timing.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from spindle.providers.contracts import (Capability, Outcome, PlaybackSnapshot, ProviderError, ProviderTrack,
                                         Provenance, QueueSnapshot, SubmitResult, TrackRef, Unsupported, require)

from . import links, parse
from .api import SpotifyClient
from .errors import (AuthRequired, Forbidden, NoActiveDevice, NotFound, QuotaExceeded, RateLimited, SpotifyError,
                     Uncertain, Unreachable)
from .parse import SPOTIFY

CAPABILITIES = frozenset({Capability.SEARCH, Capability.RESOLVE_LINK, Capability.PLAYBACK_SNAPSHOT,
                          Capability.DEVICES, Capability.READ_QUEUE, Capability.ADD_TO_QUEUE})


class SpotifyProvider:
    id = SPOTIFY
    capabilities = CAPABILITIES

    def __init__(self, client: SpotifyClient, clock: Callable[[], float] = time.perf_counter):
        # perf_counter, not monotonic: on Windows monotonic ticks every ~16 ms, so a queue read
        # just after a submission could carry the same timestamp and be ignored as not newer.
        self.client = client
        self.clock = clock

    def search(self, query: str, limit: int = 10) -> list[ProviderTrack]:
        require(self, Capability.SEARCH)
        found = (parse.track(item) for item in self.client.search_tracks(query, limit))
        return [t for t in found if t is not None]

    def resolve(self, link: str) -> ProviderTrack:
        require(self, Capability.RESOLVE_LINK)
        found = parse.track(self.client.track(links.track_id(link)), Provenance.LINK)
        if found is None:
            raise ProviderError('That link is not a song.')
        return found

    def playback(self) -> Optional[PlaybackSnapshot]:
        require(self, Capability.PLAYBACK_SNAPSHOT)
        body = self.client.playback()
        if body is None:
            return None
        dev = parse.device(body['device']) if isinstance(body.get('device'), dict) else None
        progress = body.get('progress_ms') if isinstance(body.get('progress_ms'), int) else None
        return PlaybackSnapshot(SPOTIFY, self.clock(), parse.track(body.get('item'), Provenance.PLAYBACK),
                                body.get('is_playing') is True, progress, dev)

    def devices(self):
        require(self, Capability.DEVICES)
        return [parse.device(d) for d in self.client.devices()]

    def queue(self) -> QueueSnapshot:
        require(self, Capability.READ_QUEUE)
        body = self.client.queue()
        upcoming = tuple(t for t in (parse.track(i, Provenance.PLAYBACK) for i in body.get('queue') or [])
                         if t is not None)
        # Spotify does not document how much of the queue this returns, so it is never treated as
        # complete: a song missing from it is not proof that it is not queued.
        return QueueSnapshot(SPOTIFY, self.clock(), parse.track(body.get('currently_playing'), Provenance.PLAYBACK),
                             upcoming, complete=False)

    def submit(self, ref: TrackRef, capability: Capability, device_id: str = '') -> SubmitResult:
        if ref.provider != SPOTIFY:
            return SubmitResult(Outcome.NOT_SENT, 'That song belongs to another provider.', ref,
                                detail='provider_mismatch')
        require(self, capability)
        if capability is not Capability.ADD_TO_QUEUE:
            raise Unsupported('Spotify only offers adding to the queue.')
        try:
            self.client.add_to_queue(parse.uri(ref), device_id)
        except Uncertain as exc:
            return SubmitResult(Outcome.UNCERTAIN, str(exc), ref, detail='uncertain')
        except (Unreachable, AuthRequired) as exc:
            return SubmitResult(Outcome.NOT_SENT, str(exc), ref, detail=exc.kind)
        except (RateLimited, QuotaExceeded) as exc:
            # Refused here during a pause: never sent. Answered 429 by Spotify: refused there.
            outcome = Outcome.NOT_SENT if getattr(exc, 'local', False) else Outcome.REJECTED
            return SubmitResult(outcome, str(exc), ref, retry_after=exc.retry_after, detail=exc.kind)
        except (NoActiveDevice, Forbidden, NotFound) as exc:
            return SubmitResult(Outcome.REJECTED, str(exc), ref, detail=exc.kind)
        except SpotifyError as exc:
            # Any other definite answer (4xx) means Spotify refused it.
            return SubmitResult(Outcome.REJECTED, str(exc), ref, detail=exc.kind)
        return SubmitResult(Outcome.ACCEPTED, 'Spotify received the command. Where it lands in the queue is up to '
                            'Spotify.', ref)
