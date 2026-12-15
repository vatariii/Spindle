"""Provider contracts, the synthetic provider and the Apple Music mapping (no network, no UI)."""
import pytest

from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.providers import (APPLE_MUSIC, SYNTHETIC, Capability, Outcome, ProviderId, ProviderMismatch,
                               ProviderTrack, QueueSnapshot, Rating, SubmitResult, TrackRef, Unsupported, submit)
from spindle.providers.apple import APPLE_MUSIC_CAPABILITIES, provider_track, submit_result
from spindle.providers.fake import FakeProvider
from spindle.providers.reconcile import Observation, observe, settle


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        self.t += 1.0
        return self.t


def fake(**kw):
    return FakeProvider(clock=Clock(), **kw)


# Identity ------------------------------------------------------------------------------------

def test_track_ids_are_scoped_to_their_provider():
    other = ProviderId('other_music')
    a, b = TrackRef(APPLE_MUSIC, '12345'), TrackRef(other, '12345')
    assert a != b and str(a) == 'apple_music:12345'
    with pytest.raises(ValueError):
        ProviderId('Apple Music')
    for bad in ('', '  ', 'has space', 'x' * 200):
        with pytest.raises(ValueError):
            TrackRef(APPLE_MUSIC, bad)


def test_unknown_rating_is_never_read_as_clean():
    t = ProviderTrack(TrackRef(SYNTHETIC, 'x1'), 'Song', ('Artist',))
    assert t.rating is Rating.UNKNOWN
    with pytest.raises(TypeError):
        ProviderTrack(TrackRef(SYNTHETIC, 'x1'), 'Song', 'Artist')     # a bare string is not a tuple of names


# Capabilities and submission ------------------------------------------------------------------

def test_a_track_from_another_provider_is_refused_before_anything_is_sent():
    p = fake()
    foreign = TrackRef(APPLE_MUSIC, 'syn0002')            # same native ID, different provider
    with pytest.raises(ProviderMismatch):
        submit(p, foreign, Capability.ADD_TO_QUEUE)
    assert p.submissions == 0 and not p.upcoming


def test_only_offered_capabilities_can_be_used():
    p = fake(capabilities={Capability.SEARCH})
    ref = p.track('syn0002').ref
    with pytest.raises(Unsupported):
        submit(p, ref, Capability.ADD_TO_QUEUE)
    with pytest.raises(Unsupported):
        p.queue()
    full = fake()
    with pytest.raises(Unsupported):                       # adding to the queue is not Play Next
        submit(full, ref, Capability.PLAY_NEXT)
    with pytest.raises(ValueError):
        submit(full, ref, Capability.SEARCH)
    assert full.submissions == 0


def test_accepted_stays_accepted_even_when_a_matching_song_appears():
    """Finding A: seeing the song in the queue afterwards is evidence, not proof it was ours."""
    p = fake()
    ref = p.track('syn0002').ref
    before = p.queue()
    result = submit(p, ref, Capability.ADD_TO_QUEUE)
    assert result.outcome is Outcome.ACCEPTED and result.may_have_added and not result.safe_to_retry
    settled = settle(result, observe(before, p.queue(), ref))
    assert settled.observation is Observation.MATCHING_CHANGE and settled.observed_match
    assert settled.outcome is Outcome.ACCEPTED and not settled.safe_to_retry


@pytest.mark.parametrize('fault,outcome,safe', [
    ('not_sent', Outcome.NOT_SENT, True),
    ('rejected', Outcome.REJECTED, True),
    ('no_device', Outcome.REJECTED, True),
    ('rate_limited', Outcome.REJECTED, True),
    ('lost_after_write', Outcome.UNCERTAIN, False),
    ('lost_before_write', Outcome.UNCERTAIN, False),
    ('server_error', Outcome.UNCERTAIN, False),
    ('unavailable', Outcome.UNAVAILABLE, False),
])
def test_each_failure_says_whether_another_try_is_safe(fault, outcome, safe):
    p = fake()
    p.fail_next(fault)
    result = submit(p, p.track('syn0003').ref, Capability.ADD_TO_QUEUE)
    assert result.outcome is outcome and result.safe_to_retry is safe
    if fault == 'rate_limited':
        assert result.retry_after == 30.0


def test_a_lost_answer_stays_uncertain_whether_or_not_the_write_landed():
    """From the outside both cases look the same, so neither may be retried by itself, and a
    later queue read does not settle it either: someone else may have queued the song."""
    landed, lost = fake(), fake()
    landed.fail_next('lost_after_write')
    lost.fail_next('lost_before_write')
    for p in (landed, lost):
        r = submit(p, p.track('syn0004').ref, Capability.ADD_TO_QUEUE)
        assert r.outcome is Outcome.UNCERTAIN and not r.safe_to_retry
        assert p.submissions == 1
    assert len(landed.upcoming) == 1 and not lost.upcoming
    ref = landed.track('syn0004').ref
    empty = QueueSnapshot(SYNTHETIC, 0.0, complete=True)
    seen = settle(SubmitResult(Outcome.UNCERTAIN, '', ref), observe(empty, landed.queue(), ref))
    assert seen.observation is Observation.MATCHING_CHANGE and seen.outcome is Outcome.UNCERTAIN
    missing = settle(SubmitResult(Outcome.UNCERTAIN, '', ref), observe(empty, lost.queue(), ref))
    assert missing.observation is Observation.ABSENT and missing.outcome is Outcome.UNCERTAIN
    assert not seen.safe_to_retry and not missing.safe_to_retry


def test_unavailable_songs_are_not_queued_and_not_worth_retrying():
    p = fake()
    r = submit(p, p.track('syn0006').ref, Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.UNAVAILABLE and not r.safe_to_retry and not p.upcoming


def test_no_active_device_is_reported_not_silently_fixed():
    p = fake()
    p.devices_list = [d.__class__(d.native_id, d.name, d.kind, active=False) for d in p.devices_list]
    assert p.playback() is None
    r = submit(p, p.track('syn0002').ref, Capability.ADD_TO_QUEUE)
    assert r.detail == 'no_active_device' and not p.upcoming
    assert not any(d.active for d in p.devices())


# Reconciliation limits ------------------------------------------------------------------------

def test_a_song_already_queued_cannot_be_attributed():
    p = fake()
    ref = p.track('syn0005').ref
    p.upcoming.append(p.track('syn0005'))
    before = p.queue()
    p.fail_next('lost_before_write')                       # nothing new lands
    r = submit(p, ref, Capability.ADD_TO_QUEUE)
    assert observe(before, p.queue(), ref) is Observation.ALREADY_PRESENT
    assert settle(r, Observation.ALREADY_PRESENT).outcome is Outcome.UNCERTAIN


def test_someone_elses_add_looks_exactly_like_ours():
    """An unrelated add between the reads produces the same observation as a landed add."""
    p = fake()
    ref = p.track('syn0003').ref
    before = p.queue()
    p.fail_next('lost_before_write')                       # ours never lands...
    r = submit(p, ref, Capability.ADD_TO_QUEUE)
    p.external_add('syn0003')                              # ...but another app queues the same song
    seen = observe(before, p.queue(), ref)
    assert seen is Observation.MATCHING_CHANGE
    assert settle(r, seen).outcome is Outcome.UNCERTAIN and not settle(r, seen).safe_to_retry


def test_a_partial_queue_view_cannot_prove_absence():
    p = fake(queue_view_limit=2)
    p.upcoming.extend([p.track('syn0002'), p.track('syn0003')])
    before = p.queue()
    ref = p.track('syn0004').ref
    accepted = submit(p, ref, Capability.ADD_TO_QUEUE)     # lands third, outside the view
    after = p.queue()
    assert not after.complete and observe(before, after, ref) is Observation.NO_VISIBLE_CHANGE
    assert settle(accepted, Observation.NO_VISIBLE_CHANGE).outcome is Outcome.ACCEPTED


def test_stale_or_foreign_snapshots_prove_nothing():
    p = fake()
    ref = p.track('syn0002').ref
    newer, older = p.queue(), p.queue()
    assert observe(older, newer, ref) is Observation.UNKNOWN          # "after" is not newer
    other = QueueSnapshot(ProviderId('other_music'), 999.0, complete=True)
    assert observe(newer, other, ref) is Observation.UNKNOWN


def test_accepted_but_missing_from_a_complete_view_needs_a_person():
    ref = TrackRef(SYNTHETIC, 'syn0002')
    before = QueueSnapshot(SYNTHETIC, 1.0, complete=True)
    after = QueueSnapshot(SYNTHETIC, 2.0, complete=True)
    r = settle(SubmitResult(Outcome.ACCEPTED, '', ref), observe(before, after, ref))
    # The outcome is never rewritten; the contradiction is flagged for a person instead.
    assert r.outcome is Outcome.ACCEPTED and r.contradicted and not r.safe_to_retry


def test_a_stored_summary_compares_across_a_restart():
    from spindle.providers.reconcile import summarize
    p = fake()
    ref = p.track('syn0002').ref
    stored = summarize(p.queue(), ref)
    assert set(stored) == {'provider', 'count', 'complete', 'playing', 'observed_at', 'run'}
    stored = dict(stored, run='an-earlier-run', observed_at=10 ** 9)   # monotonic time from another run
    submit(p, ref, Capability.ADD_TO_QUEUE)
    assert observe(stored, p.queue(), ref) is Observation.MATCHING_CHANGE
    assert observe(None, p.queue(), ref) is Observation.UNKNOWN
    assert observe({'provider': 'other_music', 'count': 0}, p.queue(), ref) is Observation.UNKNOWN


def test_apple_tracks_keep_their_own_ids_and_ratings():
    t = provider_track(Track('Older', 'Lizzy McAlpine', 'Older', 218000, '1234', explicitness='explicit'))
    assert t.ref == TrackRef(APPLE_MUSIC, '1234') and t.rating is Rating.EXPLICIT
    assert provider_track(Track('A', 'B', track_id='9', explicitness='')).rating is Rating.UNKNOWN
    assert provider_track(Track('A', 'Simon & Garfunkel', track_id='9')).artists == ('Simon & Garfunkel',)
    with pytest.raises(ValueError):
        provider_track(Track('A', 'B'))


def test_apple_deliveries_map_to_the_same_outcomes():
    assert submit_result(Delivery(True, 'ok')).outcome is Outcome.CONFIRMED
    assert submit_result(Delivery(False, 'timed out', uncertain=True)).outcome is Outcome.UNCERTAIN
    assert submit_result(Delivery(False, 'focus', interference=True, add_attempted=True)).outcome \
        is Outcome.UNCERTAIN
    assert submit_result(Delivery(False, 'focus', interference=True)).outcome is Outcome.NOT_SENT
    assert submit_result(Delivery(False, 'no match', permanent=True)).outcome is Outcome.UNAVAILABLE
    assert submit_result(Delivery(False, 'Apple Music is closed')).safe_to_retry
    assert Capability.PLAY_NEXT in APPLE_MUSIC_CAPABILITIES
    assert Capability.REMOVE_FROM_QUEUE not in APPLE_MUSIC_CAPABILITIES
