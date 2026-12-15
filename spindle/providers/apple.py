"""Apple Music as a provider: translations onto the shared contracts, and the adapter
(:class:`AppleMusicProvider`) that the app's provider session, command engine and delivery worker
use. The catalog, the native queue bridge and the media monitor keep their tested behaviour; the
adapter owns them behind the provider surface.
"""
from __future__ import annotations

from .contracts import (APPLE_MUSIC, Availability, Capability, Outcome, ProviderTrack, Provenance, Rating,
                        SubmitResult, TrackRef)

# What Spindle can do with Apple Music on Windows today. Play Next places a request right after
# the current song; there is no supported removal or reordering. Playing Next cannot be read as a
# whole: Spindle can only check whether one song is there (VERIFY_PLACEMENT), never READ_QUEUE.
APPLE_MUSIC_CAPABILITIES = frozenset({Capability.SEARCH, Capability.RESOLVE_LINK,
                                      Capability.PLAYBACK_SNAPSHOT, Capability.VERIFY_PLACEMENT,
                                      Capability.PLAY_NEXT, Capability.GATED_SUBMIT})

_RATINGS = {'explicit': Rating.EXPLICIT, 'cleaned': Rating.CLEAN, 'notExplicit': Rating.CLEAN}


def provider_track(track) -> ProviderTrack:
    """An Apple catalog :class:`spindle.models.Track` as a provider track.

    Catalog results say nothing about whether the song plays in the user's subscription, so
    availability stays unknown.
    """
    if not track.track_id:
        raise ValueError('An Apple Music track needs its catalog ID.')
    # Apple gives one artist line ("Simon & Garfunkel", "A & B"); splitting it would guess.
    artists = (track.artist,)
    return ProviderTrack(TrackRef(APPLE_MUSIC, str(track.track_id)), track.title, artists, track.album,
                         max(0, int(track.duration_ms or 0)), _RATINGS.get(track.explicitness, Rating.UNKNOWN),
                         Availability.UNKNOWN, track.url,
                         Provenance.LINK if track.url and '?i=' in track.url else Provenance.SEARCH)


def submit_result(delivery, ref: TrackRef | None = None) -> SubmitResult:
    """An Apple Music bridge :class:`~spindle.native_queue.Delivery` as a submission result.

    The order matters and mirrors the delivery worker: a verified song is confirmed; anything
    that may have reached Apple Music is uncertain; a song Apple Music cannot take is
    unavailable; everything else provably added nothing.
    """
    reason = str(getattr(delivery, 'reason', '') or '')
    if getattr(delivery, 'verified', False):
        return SubmitResult(Outcome.CONFIRMED, reason or 'Seen in Playing Next.', ref)
    if getattr(delivery, 'uncertain', False) or (getattr(delivery, 'interference', False)
                                                 and getattr(delivery, 'add_attempted', False)):
        return SubmitResult(Outcome.UNCERTAIN, reason, ref, detail='uncertain')
    if getattr(delivery, 'permanent', False):
        return SubmitResult(Outcome.UNAVAILABLE, reason, ref, detail='permanent')
    return SubmitResult(Outcome.NOT_SENT, reason, ref,
                        detail='interference' if getattr(delivery, 'interference', False) else '')


# The adapter ----------------------------------------------------------------------------------
import threading as _threading
import time as _time
from collections import OrderedDict as _OrderedDict

from .contracts import NotSubmitted, PlaybackSnapshot, Unsupported, preflight

_KNOWN_LIMIT = 512


class AppleMusicProvider:
    """Apple Music as a :class:`~spindle.providers.contracts.MusicProvider`, built around the
    pieces that already deliver requests: the catalog (search and links), the native queue bridge
    (Play Next through the Apple Music app's accessibility interface) and the media session (what
    is playing).

    The tested internals are not rewritten. Two things about Apple Music do not flatten into a
    plain synchronous ``submit``, and the adapter says so instead of hiding it:

    * Delivery is *verified*: the bridge places a song with Play Next and then reads Playing Next,
      so a success is CONFIRMED, not merely accepted. The bridge's own result (interference, focus
      warnings, permanent failures) is richer than an outcome, so the delivery worker uses
      :meth:`deliver` / :meth:`deliver_gated` / :meth:`verify` and keeps one state machine.
    * Background delivery is *gated* (``GATED_SUBMIT``): the bridge calls a gate right before its
      one irreversible click, and the worker commits add_in_flight in that gate.

    Apple Music has no device list and no readable queue, so ``devices()`` and ``queue()`` raise
    Unsupported; ``VERIFY_PLACEMENT`` (is this one song in Playing Next?) is offered instead.
    Playback is reported by name only (the media session has no catalog ID).
    """

    id = APPLE_MUSIC

    def __init__(self, catalog=None, native_queue=None, now_playing=None, clock=_time.monotonic):
        self.catalog = catalog
        self.native_queue = native_queue
        self.now_playing = now_playing or (lambda: None)
        self.clock = clock
        self._known = _OrderedDict()        # catalog ID -> spindle.models.Track seen by search/links
        self._lock = _threading.Lock()

    @property
    def capabilities(self) -> frozenset:
        caps = {Capability.PLAYBACK_SNAPSHOT}
        if self.catalog is not None:
            caps |= {Capability.SEARCH, Capability.RESOLVE_LINK}
        if self.native_queue is not None:
            caps.add(Capability.PLAY_NEXT)
            if self.can_verify:
                caps.add(Capability.VERIFY_PLACEMENT)
            if self.can_gate:
                caps.add(Capability.GATED_SUBMIT)
        return frozenset(caps)

    @property
    def can_verify(self) -> bool:
        return callable(getattr(self.native_queue, 'check_present', None))

    @property
    def can_gate(self) -> bool:
        return callable(getattr(self.native_queue, 'enqueue_background', None))

    def remember(self, track) -> None:
        """Keep a catalog result so a later submit by reference knows its title and artist (the
        bridge finds songs in the Apple Music app by name)."""
        if not getattr(track, 'track_id', ''):
            return
        with self._lock:
            self._known[str(track.track_id)] = track
            self._known.move_to_end(str(track.track_id))
            while len(self._known) > _KNOWN_LIMIT:
                self._known.popitem(last=False)

    # MusicProvider surface ----------------------------------------------------------------
    def search(self, query: str, limit: int = 10) -> list:
        if self.catalog is None:
            raise Unsupported('Apple Music search is not available here.')
        found = []
        for track in self.catalog.search(query)[:max(1, min(limit, 50))]:
            self.remember(track)
            found.append(provider_track(track))
        return found

    def resolve(self, link: str):
        from ..catalog import is_song_url
        if self.catalog is None or not is_song_url(link):
            raise Unsupported('Not an Apple Music song link.')
        track = self.catalog.best(link)
        self.remember(track)
        return provider_track(track)

    def playback(self):
        current = self.now_playing()
        if current is None:
            return None
        return PlaybackSnapshot(APPLE_MUSIC, self.clock(), None, bool(getattr(current, 'playing', False)),
                                title=current.title or '', artist=current.artist or '', album=current.album or '')

    def devices(self) -> list:
        raise Unsupported('Apple Music plays in the Apple Music app; it has no device list.')

    def queue(self):
        raise Unsupported('Apple Music Playing Next cannot be read as a whole; use verify().')

    def submit(self, ref: TrackRef, capability: Capability) -> SubmitResult:
        """Place one known song with Play Next and report the verified outcome."""
        preflight(self, ref, capability)
        with self._lock:
            track = self._known.get(ref.native_id)
        if track is None:
            raise NotSubmitted('Apple Music needs the song title and artist to place it; search or link it first.')
        return submit_result(self.deliver(track), ref)

    # The richer native operations the delivery worker uses ---------------------------------
    def deliver(self, track, first_request: bool = False):
        """Play Next in the foreground path; returns the bridge's Delivery."""
        return self.native_queue.enqueue(track, first_request=first_request)

    def deliver_gated(self, track, gate, position: str = 'next'):
        """Background Play Next; ``gate`` is called right before the irreversible action."""
        return self.native_queue.enqueue_background(track, gate, position=position)

    def verify(self, track):
        """Read-only: is this song in Playing Next? Returns the bridge's Delivery."""
        return self.native_queue.check_present(track)
