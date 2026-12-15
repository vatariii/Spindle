"""Telling a new play of the same track from a seek, a pause or a replay, from two playback reads.

A provider's playback read says which track is playing and how far into it. Two reads of the same
track a few seconds apart are usually one play continuing. Sometimes the track ended and began
again between them (it was queued twice, or the listener chose it again); sometimes the listener
only dragged the position back. A track ID alone cannot tell these apart, so this module compares
progress with the time that passed and the track's length, and says "ambiguous" whenever the
reads could fit more than one story.

Even RESTARTED is only plausible: a listener who drags the position back to the start just as the
track would have ended produces exactly the same two reads. Callers keep it as matching evidence
of a possible new play, never as proof that a request played or where it was placed.

Only the reads the delivery worker already makes are used: nothing here asks the provider for
anything. Nothing here is stored either; the context value is compared in memory only.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

# Reads are a few seconds apart and providers round progress, so small differences are noise.
TOLERANCE_MS = 3000


@dataclass(frozen=True)
class Sample:
    """One playback read, reduced to what the comparison needs."""
    track: Optional[str]            # the provider's track ID, or None when nothing is loaded
    playing: bool
    progress_ms: Optional[int]      # None when the provider did not say
    duration_ms: int                # 0 when unknown
    at: float                       # the caller's monotonic clock, in seconds
    repeat: str = ''                # 'off', 'track', 'context', or '' when unknown
    context: str = ''               # opaque; compared with the previous read only

    @classmethod
    def of(cls, snapshot, at: float) -> 'Sample':
        item = getattr(snapshot, 'item', None) if snapshot is not None else None
        if item is None:
            return cls(None, False, None, 0, at)
        progress = getattr(snapshot, 'progress_ms', None)
        return cls(item.ref.native_id, bool(snapshot.is_playing),
                   int(progress) if isinstance(progress, (int, float)) and progress >= 0 else None,
                   int(item.duration_ms or 0), at, str(getattr(snapshot, 'repeat', '') or ''),
                   str(getattr(snapshot, 'context', '') or ''))


class Transition(Enum):
    FIRST = 'first'             # nothing earlier to compare with (start, restart, switch, nothing loaded before)
    CHANGED = 'changed'         # a different track
    CONTINUING = 'continuing'   # the same play: progress moved with time, or stood still while paused
    RESTARTED = 'restarted'     # the same track plausibly ended in the gap and began again, or was sought back
                                # to the start at that moment: a possible new occurrence, never proof
    SEEK = 'seek'               # the position jumped without the track ending: the same occurrence
    AMBIGUOUS = 'ambiguous'     # a new occurrence cannot be told from a seek or a replay
    UNKNOWN = 'unknown'         # progress or length missing: nothing can be said


def classify(previous: Optional[Sample], current: Sample, tolerance_ms: int = TOLERANCE_MS) -> Transition:
    if previous is None or previous.track is None or current.track is None:
        return Transition.FIRST
    if current.track != previous.track:
        return Transition.CHANGED
    duration = current.duration_ms or previous.duration_ms
    if previous.progress_ms is None or current.progress_ms is None or duration <= 0:
        return Transition.UNKNOWN
    elapsed = max(0.0, (current.at - previous.at) * 1000.0)
    delta = current.progress_ms - previous.progress_ms
    if not previous.playing and not current.playing and abs(delta) <= tolerance_ms:
        return Transition.CONTINUING        # paused at both reads, position unchanged
    if elapsed + tolerance_ms >= duration:
        # The gap could hold a whole play (or several): any position fits more than one story.
        return Transition.AMBIGUOUS
    if -tolerance_ms <= delta <= elapsed + tolerance_ms:
        return Transition.CONTINUING        # played on, or paused for part of the gap
    if delta > 0:
        return Transition.SEEK              # further than time allows: a jump forward
    # The position went back. A new play is plausible only if the earlier read was close enough to
    # the end to finish within the gap, and the new position is no further than the time since.
    remaining = duration - previous.progress_ms
    since_end = elapsed - remaining
    if remaining <= elapsed + tolerance_ms and current.progress_ms <= max(0.0, since_end) + tolerance_ms:
        if current.repeat == 'track' or previous.repeat == 'track':
            return Transition.AMBIGUOUS     # repeat-one replays the same item: not necessarily a new copy
        return Transition.RESTARTED
    return Transition.SEEK
