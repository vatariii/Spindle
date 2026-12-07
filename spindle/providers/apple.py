"""How today's Apple Music pieces map onto the provider contracts.

These are pure translations, used only by tests for now. They do not change or call the
released delivery path: the catalog, the Apple Music bridge and the delivery worker keep
working exactly as before. They show that Apple's existing results already fit the shared
vocabulary, which is the seam a second provider would plug into.
"""
from __future__ import annotations

from .contracts import (APPLE_MUSIC, Availability, Capability, Outcome, ProviderTrack, Provenance, Rating,
                        SubmitResult, TrackRef)

# What Spindle can do with Apple Music on Windows today. Play Next places a request right after
# the current song; there is no supported removal or reordering.
APPLE_MUSIC_CAPABILITIES = frozenset({Capability.SEARCH, Capability.RESOLVE_LINK,
                                      Capability.PLAYBACK_SNAPSHOT, Capability.READ_QUEUE,
                                      Capability.PLAY_NEXT})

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
