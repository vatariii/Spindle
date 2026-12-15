"""What the harness does, separated from how it reads commands, so it can be tested.

Every change to playback (only ever "add one song to the queue") needs a person to pick the
song and confirm it. Nothing plays, skips, pauses, switches device or reorders by itself.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from spindle.providers.contracts import (Availability, Capability, Outcome, ProviderError, ProviderTrack, Rating,
                                         SubmitResult, TrackRef)
from spindle.providers.reconcile import Observation, observe, sentence

from . import links
from .errors import SpotifyError
from .parse import SPOTIFY
from .unresolved import UnresolvedNote

ATTRIBUTION = 'Song information from Spotify.'


def describe(t: ProviderTrack) -> str:
    bits = [f'{t.title} - {t.artist_line}']
    if t.album:
        bits.append(f'[{t.album}]')
    if t.duration_ms:
        bits.append(f'{t.duration_ms // 60000}:{t.duration_ms // 1000 % 60:02d}')
    if t.rating is Rating.EXPLICIT:
        bits.append('(explicit)')
    if t.availability is Availability.UNAVAILABLE:
        bits.append('(not playable for this account)')
    return ' '.join(bits)


@dataclass
class Pending:
    """The last add whose result is not settled, kept until a person resolves it."""
    ref: TrackRef
    title: str
    result: SubmitResult
    before: object = None


@dataclass
class Session:
    provider: object
    mode: str = 'mock'                          # 'mock' or 'live'
    results: list = field(default_factory=list)
    pending: Optional[Pending] = None
    clock: Callable[[], float] = time.monotonic
    note: UnresolvedNote = field(default_factory=UnresolvedNote)
    outcomes: dict = field(default_factory=dict)    # add outcome -> count, for the sanitized report

    def __post_init__(self):
        saved = self.note.load()
        if saved and self.pending is None:
            try:
                ref = TrackRef(SPOTIFY, saved['track_id'])
            except ValueError:
                self.note.clear()
                return
            self.pending = Pending(ref, f'the song with ID {ref.native_id}',
                                   SubmitResult(Outcome.UNCERTAIN, 'From an earlier run.', ref, detail='earlier_run'))

    @property
    def blocked(self) -> bool:
        return self.pending is not None and self.pending.result.outcome is Outcome.UNCERTAIN

    # Reading ---------------------------------------------------------------------------------
    def find(self, text: str) -> list[str]:
        text = text.strip()
        if not text:
            return ['Type a song and artist, or paste a Spotify song link.']
        try:
            if links.looks_like_link(text):
                self.results = [self.provider.resolve(text)]
            else:
                self.results = self.provider.search(text, 10)
        except (SpotifyError, ProviderError, links.LinkError, ValueError) as exc:
            self.results = []
            return [str(exc)]
        if not self.results:
            return ['No songs found.']
        lines = [f'  {n}. {describe(t)}' for n, t in enumerate(self.results, 1)]
        return lines + [f'  {ATTRIBUTION} Open a result on Spotify with: open N']

    def now(self) -> list[str]:
        try:
            snap = self.provider.playback()
        except SpotifyError as exc:
            return [str(exc)]
        if snap is None:
            return ['Nothing is playing and no device is active. Start playback in Spotify yourself; the harness '
                    'never starts playback or switches devices.']
        dev = snap.device
        lines = [f'Device: {dev.name} ({dev.kind}){" - restricted, will not accept commands" if dev.restricted else ""}'
                 if dev else 'Device: unknown']
        lines.append(('Playing: ' if snap.is_playing else 'Paused: ') + (describe(snap.item) if snap.item
                                                                           else 'something that is not a song'))
        return lines + [f'  {ATTRIBUTION}']

    def devices(self) -> list[str]:
        try:
            found = self.provider.devices()
        except SpotifyError as exc:
            return [str(exc)]
        if not found:
            return ['No devices. Open Spotify on this PC or another device.']
        return [f'  {"*" if d.active else " "} {d.name} ({d.kind}){" restricted" if d.restricted else ""}'
                for d in found] + ['  * = active. The harness never switches devices.']

    def queue(self) -> list[str]:
        try:
            q = self.provider.queue()
        except SpotifyError as exc:
            return [str(exc)]
        lines = [f'Now: {describe(q.current)}' if q.current else 'Now: nothing']
        lines += [f'  {n}. {describe(t)}' for n, t in enumerate(q.upcoming, 1)] or ['  (queue is empty)']
        if not q.complete:
            lines.append('  Spotify shows only part of the queue; a song missing here may still be queued.')
        return lines

    # The one write ---------------------------------------------------------------------------
    def choose(self, pick: str) -> Optional[ProviderTrack]:
        try:
            n = int(pick)
        except ValueError:
            return None
        return self.results[n - 1] if 1 <= n <= len(self.results) else None

    def add(self, track: ProviderTrack, confirmed: bool) -> list[str]:
        if not confirmed:
            return ['Not added.']
        if self.blocked:
            return [f'An earlier add of {self.pending.title} may or may not have landed. Run "check" to look at the '
                    'queue, then "forget" once you have looked in Spotify, before adding another.']
        if track.availability is Availability.UNAVAILABLE:
            return ['Spotify says this song is not playable for this account, so it was not sent.']
        try:
            before = self.provider.queue()
        except SpotifyError:
            before = None
        result = self.provider.submit(track.ref, Capability.ADD_TO_QUEUE)
        self.outcomes[result.outcome.value] = self.outcomes.get(result.outcome.value, 0) + 1
        lines = [_outcome_line(result)]
        if result.outcome is Outcome.UNCERTAIN:
            # Remember it before anything else can fail, so a crash or exit cannot hide it.
            self.note.save(track.ref.native_id, result.outcome.value)
        if result.may_have_added:
            try:
                after = self.provider.queue()
            except SpotifyError as exc:
                after = None
                lines.append(f'Could not read the queue afterwards: {exc}')
            if after is not None:
                lines.append('Queue: ' + sentence(observe(before, after, track.ref)))
            self.pending = Pending(track.ref, track.title, result, before)
        return lines

    def check(self) -> list[str]:
        """Read the queue for the unsettled add. Observes only: never resends or confirms it."""
        if self.pending is None:
            return ['Nothing to check.']
        try:
            after = self.provider.queue()
        except SpotifyError as exc:
            return [str(exc)]
        ref = self.pending.ref
        observation = observe(self.pending.before, after, ref)
        visible = after.count(ref) > 0 or (after.current is not None and after.current.ref == ref)
        if visible:
            head = (f'{self.pending.title} is in your queue or playing. '
                    + ('' if observation is Observation.MATCHING_CHANGE else 'It may have been there before. ')
                    + 'Someone else could also have added it, so this add is not confirmed.')
        else:
            head = (f'{self.pending.title} is not in the part of the queue Spotify shows. It may still be queued '
                    'further down, or it may not have landed.')
        return [head, 'Look in Spotify. When you are satisfied, run "forget". Nothing is resent automatically.']

    def forget(self) -> list[str]:
        if self.pending is None:
            return ['Nothing to forget.']
        title, self.pending = self.pending.title, None
        self.note.clear()
        return [f'Stopped tracking the earlier add of {title}. This sent nothing new, and it cannot undo or confirm '
                'that add: look in Spotify to see whether it is there.']


def _outcome_line(result: SubmitResult) -> str:
    labels = {Outcome.CONFIRMED: 'Confirmed.',
              Outcome.ACCEPTED: 'Accepted: Spotify acknowledged the command. That is not proof it is in the queue.',
              Outcome.NOT_SENT: 'Not sent.', Outcome.REJECTED: 'Spotify refused it.',
              Outcome.UNCERTAIN: 'Unknown: it may or may not have been added. It will not be resent.',
              Outcome.UNAVAILABLE: 'Not playable for this account.'}
    extra = f' Try again after {result.retry_after:.0f} s.' if result.retry_after else ''
    return f'{labels[result.outcome]} {result.reason}{extra}'.strip()
