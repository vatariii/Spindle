"""What the harness does, separated from how it reads commands, so it can be tested.

Every change to playback (only ever "add one song to the queue") needs a person to pick the
song and confirm it. Nothing plays, skips, pauses, switches device or reorders by itself.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from spindle.providers.contracts import (Availability, Capability, Outcome, ProviderError, ProviderTrack, Rating,
                                         SubmitResult)
from spindle.providers.reconcile import observe, settle

from . import links
from .errors import SpotifyError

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
    """The last submission whose result is not settled, kept until a person resolves it."""
    track: ProviderTrack
    result: SubmitResult
    before: object = None


@dataclass
class Session:
    provider: object
    mode: str = 'mock'                          # 'mock' or 'live'
    results: list = field(default_factory=list)
    pending: Optional[Pending] = None
    clock: Callable[[], float] = time.monotonic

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
        if self.pending is not None and self.pending.result.outcome is Outcome.UNCERTAIN:
            return ['The last song may or may not have been added. Run "check" or "forget" before adding another.']
        if track.availability is Availability.UNAVAILABLE:
            return ['Spotify says this song is not playable for this account, so it was not sent.']
        try:
            before = self.provider.queue()
        except SpotifyError:
            before = None
        result = self.provider.submit(track.ref, Capability.ADD_TO_QUEUE)
        lines = [_outcome_line(result)]
        if result.may_have_added:
            try:
                after = self.provider.queue()
            except SpotifyError as exc:
                after = None
                lines.append(f'Could not read the queue afterwards: {exc}')
            settled = settle(result, observe(before, after, track.ref))
            if settled.outcome is not result.outcome:
                lines.append(_outcome_line(settled))
            result = settled
            self.pending = Pending(track, result, before) if result.outcome is not Outcome.CONFIRMED else None
        return lines

    def check(self) -> list[str]:
        """Read the queue again for an unsettled submission. Never resends it."""
        if self.pending is None:
            return ['Nothing to check.']
        try:
            after = self.provider.queue()
        except SpotifyError as exc:
            return [str(exc)]
        settled = settle(self.pending.result, observe(self.pending.before, after, self.pending.track.ref))
        if settled.outcome is Outcome.CONFIRMED:
            track, self.pending = self.pending.track, None
            return [f'Found it in your queue: {describe(track)}']
        if after.count(self.pending.track.ref) or (after.current and after.current.ref == self.pending.track.ref):
            return [f'{self.pending.track.title} is in your queue, but it may have been there before, so this add '
                    'cannot be confirmed. Look in Spotify, then run "forget".']
        return [f'Still not confirmed: {self.pending.track.title}. Spotify shows only part of the queue. Look in '
                'Spotify. If it is not there, run "forget" and add it again yourself.']

    def forget(self) -> list[str]:
        if self.pending is None:
            return ['Nothing to forget.']
        title, self.pending = self.pending.track.title, None
        return [f'Forgot the unconfirmed add of {title}. Nothing was sent.']


def _outcome_line(result: SubmitResult) -> str:
    labels = {Outcome.CONFIRMED: 'Confirmed.',
              Outcome.ACCEPTED: 'Accepted by Spotify (not yet seen in the queue).',
              Outcome.NOT_SENT: 'Not sent.', Outcome.REJECTED: 'Spotify refused it.',
              Outcome.UNCERTAIN: 'Unknown: it may or may not have been added. It will not be resent.',
              Outcome.UNAVAILABLE: 'Not playable for this account.'}
    extra = f' Try again after {result.retry_after:.0f} s.' if result.retry_after else ''
    return f'{labels[result.outcome]} {result.reason}{extra}'.strip()
