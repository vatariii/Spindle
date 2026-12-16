"""Spotify behind Spindle's provider contracts.

It offers only what Spotify's Web API offers: search, a link to one track, playback state,
devices, a partial view of the queue, and "add to queue". It does not offer Play Next (Spotify
places queued songs after any already queued), removal, reordering or exact timing, and it
never starts, pauses, skips or moves playback.

Errors are translated for the delivery worker:

* a wait Spotify asked for (429, or the separate quota signal) is raised from reads as
  :class:`~spindle.providers.contracts.RateLimited`, so every later call waits too;
* a submission returns a :class:`~spindle.providers.contracts.SubmitResult` whose outcome says
  whether anything can have reached Spotify (only a refusal that provably added nothing is ever
  retried, and an unknown outcome is only ever checked, never resent);
* any other read failure is a :class:`~spindle.providers.contracts.ProviderError`.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from ..contracts import (Capability, Outcome, PlaybackSnapshot, ProviderError, ProviderTrack, Provenance,
                         QueueSnapshot, RateLimited as ProviderRateLimited, SPOTIFY, SubmitResult, TrackRef,
                         Unsupported, require)
from . import links, parse
from .errors import (AppConfigError, AuthRequired, Forbidden, NoActiveDevice, NotFound, QuotaExceeded, RateLimited,
                     ServiceError, SpotifyError, Uncertain, Unreachable)

CAPABILITIES = frozenset({Capability.SEARCH, Capability.RESOLVE_LINK, Capability.PLAYBACK_SNAPSHOT,
                          Capability.DEVICES, Capability.READ_QUEUE, Capability.ADD_TO_QUEUE})


class SignedOut(ProviderError):
    """Spindle has no usable Spotify sign-in. Nothing was sent."""


def _detail(exc: SpotifyError) -> str:
    """A short machine word for the diagnostics panel (spindle.gui.provider_health.PROBLEM_WORDS)."""
    if isinstance(exc, NoActiveDevice):
        return 'no_active_device'
    if isinstance(exc, Forbidden):
        return 'restricted_device' if 'restricted' in str(exc).lower() else 'refused'
    if isinstance(exc, AppConfigError):
        return 'refused'
    if isinstance(exc, AuthRequired):
        return 'access_expired'
    if isinstance(exc, QuotaExceeded):
        return 'quota_exceeded'
    if isinstance(exc, RateLimited):
        return 'rate_limited'
    if isinstance(exc, Unreachable):
        return 'connect_failed'
    if isinstance(exc, ServiceError):
        return 'server_error'
    if isinstance(exc, NotFound):
        return 'unavailable'
    return 'refused'


def _read_error(exc: SpotifyError) -> ProviderError:
    """A failed read as the contracts' error: a wait becomes RateLimited, everything else a
    ProviderError carrying Spotify's plain explanation (never a token or a raw answer)."""
    if isinstance(exc, (RateLimited, QuotaExceeded)):
        wait = exc.retry_after if exc.retry_after is not None else 30.0
        return ProviderRateLimited(str(exc), wait, 'quota_exceeded' if isinstance(exc, QuotaExceeded)
                                   else 'rate_limited')
    if isinstance(exc, AuthRequired) and not isinstance(exc, AppConfigError):
        return SignedOut(str(exc))
    return ProviderError(str(exc))


class SpotifyProvider:
    id = SPOTIFY
    capabilities = CAPABILITIES

    def __init__(self, client, connection: Callable[[], str] = lambda: 'unknown',
                 clock: Callable[[], float] = time.perf_counter):
        # perf_counter, not monotonic: on Windows monotonic ticks every ~16 ms, so a queue read
        # just after a submission could carry the same timestamp and be ignored as not newer.
        self.client = client
        self._connection = connection
        self.clock = clock

    def connection(self) -> str:
        """The sign-in state, read locally (spindle.gui.provider_health.CONNECTION_WORDS)."""
        return self._connection()

    def _read(self, call, *args):
        try:
            return call(*args)
        except SpotifyError as exc:
            raise _read_error(exc) from None

    # MusicProvider ------------------------------------------------------------------------
    def search(self, query: str, limit: int = 10) -> list[ProviderTrack]:
        require(self, Capability.SEARCH)
        found = (parse.track(item) for item in self._read(self.client.search_tracks, query, limit))
        return [t for t in found if t is not None]

    def resolve(self, link: str) -> ProviderTrack:
        require(self, Capability.RESOLVE_LINK)
        try:
            native_id = links.track_id(link)
        except links.LinkError as exc:
            raise Unsupported(str(exc)) from None
        found = parse.track(self._read(self.client.track, native_id), Provenance.LINK)
        if found is None:
            raise ProviderError('That link is not a song.')
        return found

    def playback(self) -> Optional[PlaybackSnapshot]:
        require(self, Capability.PLAYBACK_SNAPSHOT)
        body = self._read(self.client.playback)
        if body is None:
            return None
        try:
            dev = parse.device(body['device']) if isinstance(body.get('device'), dict) else None
            item = parse.track(body.get('item'), Provenance.PLAYBACK)
        except SpotifyError as exc:
            raise _read_error(exc) from None
        progress = body.get('progress_ms') if isinstance(body.get('progress_ms'), int) else None
        repeat = body.get('repeat_state') if body.get('repeat_state') in ('off', 'track', 'context') else ''
        context = body.get('context') if isinstance(body.get('context'), dict) else {}
        context_uri = context.get('uri') if isinstance(context.get('uri'), str) else ''
        return PlaybackSnapshot(SPOTIFY, self.clock(), item, body.get('is_playing') is True, progress, dev,
                                repeat=repeat, context=context_uri[:200])

    def devices(self):
        require(self, Capability.DEVICES)
        try:
            return [parse.device(d) for d in self._read(self.client.devices)]
        except SpotifyError as exc:
            raise _read_error(exc) from None

    def queue(self) -> QueueSnapshot:
        require(self, Capability.READ_QUEUE)
        body = self._read(self.client.queue)
        try:
            upcoming = tuple(t for t in (parse.track(i, Provenance.PLAYBACK) for i in body.get('queue') or [])
                             if t is not None)
            current = parse.track(body.get('currently_playing'), Provenance.PLAYBACK)
        except SpotifyError as exc:
            raise _read_error(exc) from None
        # Spotify does not document how much of the queue this returns, so it is never treated as
        # complete: a song missing from it is not proof that it is not queued.
        return QueueSnapshot(SPOTIFY, self.clock(), current, upcoming, complete=False)

    def submit(self, ref: TrackRef, capability: Capability, device_id: str = '',
               sign_in_id: Optional[str] = None) -> SubmitResult:
        """Add one song. With ``sign_in_id`` (the sign-in the request was taken under) it is sent only
        through that sign-in; with any other, nothing is sent (NOT_SENT)."""
        if ref.provider != SPOTIFY:
            return SubmitResult(Outcome.NOT_SENT, 'That song belongs to another provider.', ref,
                                detail='provider_mismatch')
        require(self, capability)
        if capability is not Capability.ADD_TO_QUEUE:
            raise Unsupported('Spotify only offers adding to the queue.')
        try:
            if sign_in_id is None:
                self.client.add_to_queue(parse.uri(ref), device_id)
            else:
                self.client.add_to_queue(parse.uri(ref), device_id, sign_in_id=sign_in_id)
        except Uncertain as exc:
            return SubmitResult(Outcome.UNCERTAIN, str(exc), ref, detail='uncertain')
        except (Unreachable, AuthRequired) as exc:
            # Refused before anything was sent: no connection, or no usable sign-in.
            return SubmitResult(Outcome.NOT_SENT, str(exc), ref, detail=_detail(exc))
        except (RateLimited, QuotaExceeded) as exc:
            # Refused here during a pause: never sent. Answered 429 by Spotify: refused there.
            outcome = Outcome.NOT_SENT if getattr(exc, 'local', False) else Outcome.REJECTED
            return SubmitResult(outcome, str(exc), ref, retry_after=exc.retry_after, detail=_detail(exc))
        except SpotifyError as exc:
            # Any other definite answer (4xx) means Spotify refused it; nothing was added.
            return SubmitResult(Outcome.REJECTED, str(exc), ref, detail=_detail(exc))
        return SubmitResult(Outcome.ACCEPTED, 'Spotify received the command. Where it lands in the queue is up to '
                            'Spotify.', ref)

    def image(self, url: str) -> bytes:
        """A cover image as delivered (memory only), or b''."""
        try:
            return self.client.image(url) if url else b''
        except Exception:
            return b''
