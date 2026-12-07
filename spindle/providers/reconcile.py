"""Reading a provider's queue before and after a submission, and what it can and cannot prove.

Queue snapshots only show titles in order. When the same recording was already queued, a new
copy cannot be told apart from the old one, and a snapshot that only shows part of the queue
cannot prove that something is missing. These helpers say so instead of guessing.
"""
from __future__ import annotations

from enum import Enum

from .contracts import Outcome, QueueSnapshot, SubmitResult, TrackRef


class Observation(Enum):
    SEEN_NEW = 'seen_new'           # one more copy than before: this submission landed
    AMBIGUOUS = 'ambiguous'         # it was already queued, so a new copy cannot be attributed
    NOT_SEEN = 'not_seen'           # absent from a complete, newer snapshot
    UNKNOWN = 'unknown'             # partial or stale snapshots, or different providers


def observe(before: QueueSnapshot | None, after: QueueSnapshot | None, ref: TrackRef) -> Observation:
    if before is None or after is None:
        return Observation.UNKNOWN
    if not (before.provider == after.provider == ref.provider):
        return Observation.UNKNOWN
    if after.observed_at <= before.observed_at:
        return Observation.UNKNOWN
    was, now = before.count(ref), after.count(ref)
    if now > was:
        return Observation.SEEN_NEW
    if was > 0:
        return Observation.AMBIGUOUS
    if after.current is not None and after.current.ref == ref:
        # It may have been queued and already started, or been playing anyway.
        return Observation.AMBIGUOUS
    return Observation.NOT_SEEN if after.complete else Observation.UNKNOWN


def settle(result: SubmitResult, observation: Observation) -> SubmitResult:
    """Combine a submission result with what the queue showed afterwards.

    Only a clear sighting upgrades a result. Nothing here ever turns an uncertain or accepted
    submission into one that is safe to send again; that takes a person.
    """
    if observation is Observation.SEEN_NEW and result.outcome in (Outcome.ACCEPTED, Outcome.UNCERTAIN):
        return SubmitResult(Outcome.CONFIRMED, 'Seen in the queue afterwards.', result.ref, detail='seen_new')
    if observation is Observation.AMBIGUOUS and result.outcome is Outcome.ACCEPTED:
        return SubmitResult(Outcome.ACCEPTED, 'Accepted. The same song was already queued, so the new copy '
                            'cannot be told apart.', result.ref, detail='ambiguous_duplicate')
    if observation is Observation.NOT_SEEN and result.outcome is Outcome.ACCEPTED:
        return SubmitResult(Outcome.UNCERTAIN, 'Accepted, but not seen in the queue afterwards. Check before '
                            'sending it again.', result.ref, detail='accepted_not_seen')
    return result
