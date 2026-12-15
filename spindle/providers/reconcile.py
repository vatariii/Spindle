"""What reading a provider's queue before and after a submission can and cannot show.

A queue read is an observation, not proof of causation. A song can appear in a provider's
queue because the viewer, the streamer, another app or another device added it; it can come
into view in a partial snapshot because earlier songs played; it can leave because it started
playing. None of that can be told apart from "our submission landed" by comparing titles.

So observations are recorded as evidence next to a submission's own outcome and never change
it. An acknowledged submission stays ACCEPTED, an uncertain one stays UNCERTAIN, whatever the
queue shows. Only a provider that can correlate a queue entry with the exact submission (Apple
Music's native verification in Spindle, for example) reports CONFIRMED, and it does so itself.
Nothing here ever makes a submission safe to send again.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum

from .contracts import Outcome, QueueSnapshot, SubmitResult, TrackRef


class Observation(Enum):
    MATCHING_CHANGE = 'matching_change'   # more copies than before: consistent with the add, not proof
    ALREADY_PRESENT = 'already_present'   # it was queued (or playing) before, so nothing can be attributed
    ABSENT = 'absent'                     # missing from newer and older complete snapshots
    NO_VISIBLE_CHANGE = 'no_visible_change'   # partial view without a new copy: says nothing
    UNKNOWN = 'unknown'                   # missing, stale or foreign snapshots


_SENTENCES = {
    Observation.MATCHING_CHANGE: 'A matching song appeared in the queue afterwards. That does not prove it was this '
                                 'request: someone else may have added it.',
    Observation.ALREADY_PRESENT: 'The same song was already in the queue or playing, so a new copy cannot be told '
                                 'apart.',
    Observation.ABSENT: 'Not in the queue afterwards.',
    Observation.NO_VISIBLE_CHANGE: 'Not in the part of the queue the player shows. It may still be queued further '
                                   'down.',
    Observation.UNKNOWN: 'The queue could not be compared.',
}


# Monotonic times are only comparable within one run of the program.
_RUN = uuid.uuid4().hex[:12]


def summarize(snapshot: QueueSnapshot | None, ref: TrackRef) -> dict | None:
    """The part of a queue snapshot that matters for one track, small enough to store with
    the request before its write is sent: counts only, no titles of other songs."""
    if snapshot is None:
        return None
    return {'provider': snapshot.provider.name, 'count': snapshot.count(ref), 'complete': bool(snapshot.complete),
            'playing': snapshot.current is not None and snapshot.current.ref == ref,
            'observed_at': snapshot.observed_at, 'run': _RUN}


def observe(before, after: QueueSnapshot | None, ref: TrackRef) -> Observation:
    """Compare a snapshot (or a stored :func:`summarize` of one) with a later snapshot."""
    if isinstance(before, QueueSnapshot):
        before = summarize(before, ref)
    if not isinstance(before, dict) or after is None:
        return Observation.UNKNOWN
    if not (before.get('provider') == after.provider.name == ref.provider.name):
        return Observation.UNKNOWN
    if before.get('run') == _RUN and after.observed_at <= before.get('observed_at', float('inf')):
        return Observation.UNKNOWN
    was, now = int(before.get('count', 0)), after.count(ref)
    playing_before = bool(before.get('playing'))
    if now > was:
        return Observation.MATCHING_CHANGE
    if was > 0 or playing_before:
        return Observation.ALREADY_PRESENT
    if after.current is not None and after.current.ref == ref:
        # It started playing between the reads; anyone may have queued it.
        return Observation.MATCHING_CHANGE
    return Observation.ABSENT if (after.complete and before.get('complete')) else Observation.NO_VISIBLE_CHANGE


@dataclass(frozen=True)
class Evidence:
    """A submission's own outcome, with what the queue showed kept beside it."""
    result: SubmitResult
    observation: Observation = Observation.UNKNOWN

    @property
    def outcome(self) -> Outcome:
        return self.result.outcome

    @property
    def safe_to_retry(self) -> bool:
        return self.result.safe_to_retry

    @property
    def observed_match(self) -> bool:
        return self.observation is Observation.MATCHING_CHANGE

    @property
    def contradicted(self) -> bool:
        """Acknowledged, yet absent from complete views: a person should look."""
        return self.observation is Observation.ABSENT and self.result.outcome is Outcome.ACCEPTED

    def sentence(self) -> str:
        return _SENTENCES[self.observation]


def settle(result: SubmitResult, observation: Observation) -> Evidence:
    """Keep the outcome exactly as the provider reported it and attach the observation."""
    return Evidence(result, observation)


def sentence(observation: Observation) -> str:
    return _SENTENCES[observation]
