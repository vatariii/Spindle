"""Automatic, ordered request delivery worker.

Viewer !sr requests are accepted immediately and delivered asynchronously.
No per-request broadcaster approval is required. A failed attempt remains
pending and is retried with bounded backoff after Apple Music becomes usable.
The native adapter verifies Playing Next before any DB status changes.

Apple Music (the default, and the only provider in the released app) uses the
path below unchanged. An append-only provider (only ever a synthetic one, in
tests and developer tools) goes through ``_append_*``: the add is committed as
in flight before it is sent, an acknowledgement is recorded as *accepted* (not
confirmed), an uncertain add is only ever observed, and only a provider-proven
"nothing was added" lets a request go back in line.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from .catalog import norm
from .models import Track
from .providers.apple import AppleMusicProvider
from .providers.contracts import (Capability, NotSubmitted, Outcome, ProviderError, ProviderMismatch, RateLimited,
                                  SubmitResult, TrackRef, Unsupported, preflight)
from .providers.occurrence import Sample, Transition, classify
from .providers.reconcile import Observation, observe, sentence, summarize
from .providers.session import ProviderSession, ProviderSwitchBlocked, display_name, ensure_usable

_UNSET = object()


QUARANTINE_AFTER_CHECKS = 6

# A request that Apple Music cannot take (Delivery.permanent: no exact match in
# its search, or too long to search) is set aside after this many such
# failures, so it stops blocking the requests behind it. Three, at least a
# minute apart, rules out a search that was slow once or a brief network
# problem, while the line waits only about two minutes. Other failures
# (focus protection, interference, Apple Music closed, accessibility errors,
# timeouts) never count and keep the normal retry policy.
PERMANENT_FAILURE_LIMIT = 3
PERMANENT_RETRY_SECONDS = 60.0

APPLE = 'apple_music'
# Append-only providers: read-only checks of an uncertain add before asking the streamer.
APPEND_CHECKS_BEFORE_QUARANTINE = 3
APPEND_CHECK_SECONDS = 30.0
NO_DEVICE_RETRY_SECONDS = 60.0
PLAYBACK_WATCH_SECONDS = 15.0
# However often the worker is woken, one uncertain add is read at most this often.
MIN_CHECK_GAP_SECONDS = 5.0
# How often the worker forgets its notes about requests that are no longer live.
PRUNE_SECONDS = 60
# An accepted request leaves the live list after this long without Spindle seeing playback move on
# from it. It stays in history as "no longer tracked" (or "seen playing, then no longer tracked"),
# never as played. Six hours covers a long stream's backlog of append-only adds; shorter would
# drop requests still waiting deep in a long queue, longer would keep finished ones on the list.
ACCEPTED_RETENTION_SECONDS = 6 * 3600.0
EXPIRY_SWEEP_SECONDS = 60.0
# Short machine words a provider may report as the cause of a refusal or failure. Anything else is
# shown as "other", so a provider's own text never reaches the diagnostics.
_PROBLEMS = frozenset({'no_active_device', 'restricted_device', 'access_expired', 'signed_out', 'rate_limited', 'quota_exceeded',
                       'read_failed', 'connect_failed', 'timeout', 'server_error', 'refused', 'unavailable',
                       'no_answer', 'exception', 'not_submitted', 'provider_mismatch', 'uncertain'})


class AutoQueueService:
    # Without song information from Windows there is no song change to wait
    # for, so a placed request is looked for in Playing Next this often.
    NO_MEDIA_CHECK_SECONDS = 60

    def __init__(self, store, native_queue, is_enabled, on_status=None,
                 on_change=None, retry_seconds=8.0, max_retry_seconds=60.0,
                 alpha_enabled=None, on_interference=None, now_playing=None,
                 provider_session: ProviderSession | None = None, clock=None, on_health=None):
        self.store = store
        # None means Apple Music, exactly as before providers existed.
        self.session = ensure_usable(provider_session) if provider_session is not None else None
        # Read through the module so tests that replace time.monotonic still apply.
        self.clock = clock or (lambda: time.monotonic())
        self._stepping = False          # run_once(): never block the caller
        self.spotify_since = None       # when this step for Spotify began (see models.Said), None for any other
        self._generation = 0
        self._attempt_lock = threading.Lock()
        self._aside_until = float('-inf')       # clock() until which nothing new is sent (stand_aside)
        self._sample = None             # append providers: the last playback read (occurrence.Sample)
        self._next_watch = 0.0          # fallback reads only (no playback monitor attached)
        # Playback observations from the session's feed (spindle.providers.playback_feed): the last
        # one applied, so a duplicate, an out-of-order or a stale one is never taken as evidence.
        self._feed_seq = 0
        self._feed_at = float('-inf')
        self._feed_generation = 0
        self._feed_mode = False         # True while observations come from the monitor, not our own reads
        self.stale_observations = 0     # observations dropped as stale, duplicate or out of order
        self.fallback_reads = 0         # playback reads the worker made itself (no monitor attached)
        self._observed = {}             # request id -> track id seen playing (matching track observed)
        self._manual_checks = []        # request ids the streamer asked to check once, in order
        self._last_check_at = {}        # request id -> clock() of its last read-only check
        self._next_sweep = 0.0
        self._next_prune = 0.0
        # The streamer's blocklist, checked again just before a waiting request is sent: a callable
        # taking the request and returning a reason it is blocked, or None (spindle.policy).
        self.policy_check = None
        self._signed_out_said = False   # the "not signed in" sentence was given (said once per sign-out)
        self._health = _fresh_health()
        self.worker_id = uuid.uuid4().hex[:12]
        self._apple_adapter = None
        self.native_queue = native_queue
        self.is_enabled = is_enabled
        # Background delivery: follows the streamer's setting and nothing else. When Apple Music is
        # seen coming to the front, that one attempt stops and is tried again later; the setting
        # is never changed here. on_interference only observes (diagnostics and tests).
        self.alpha_enabled = alpha_enabled or (lambda: False)
        self.on_interference = on_interference or (lambda reason: None)
        # One request at a time (background delivery): a request is placed with
        # Play Next only once the previous one has started playing.
        self.now_playing = now_playing or (lambda: None)
        self._placed_while = {}  # request id -> song playing when it was placed
        self._next_check = {}
        self._no_song_since = {}
        self.on_status = on_status or (lambda message: None)
        self.on_change = on_change or (lambda: None)
        # Told (on this thread, with the session concerned) when what the diagnostics show changes:
        # a pause, a problem, a device change, or the first success after trouble. Never on a timer.
        self.on_health = on_health or (lambda session: None)
        self._troubled = False
        self.retry_seconds = retry_seconds
        self.max_retry_seconds = max_retry_seconds
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread = None
        self.next_retry = {}
        self.failure_count = {}
        self.permanent_failures = {}
        self._last_error = {}
        self._listen(self.session)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(
                target=self._run, name='SpindleAutoQueue', daemon=True,
            )
            self.thread.start()
        self.wake()

    def wake(self, request_id=None):
        """Handle new requests, settings changes, and player availability."""
        if request_id is not None:
            self.next_retry.pop(request_id, None)
            self.failure_count.pop(request_id, None)
            self.permanent_failures.pop(request_id, None)
            # Retry from Spindle: a set-aside request goes back to its place in line. A Spotify
            # request set aside because the sign-in changed is the streamer's choice to send it
            # through the sign-in in use now, so it is stamped with that one.
            return_to_line = getattr(self.store, 'return_to_line', None)
            session = self.session
            sign_in = session.sign_in_id() if session is not None and hasattr(session, 'sign_in_id') else ''
            if callable(return_to_line):
                moved = (return_to_line(request_id, rebind=(session.name, sign_in)) if sign_in
                         else return_to_line(request_id))
                if moved:
                    self.on_change()
        self.wake_event.set()

    def stand_aside(self, seconds: float) -> None:
        """Something waits to run between two sends (disconnecting, a new Client ID): send nothing new for
        this long. A send already under way finishes as usual. It ends by itself, so whoever waits says it
        again while it waits, and 0 ends it at once."""
        self._aside_until = self.clock() + seconds if seconds > 0 else float('-inf')
        if seconds <= 0:
            self.wake_event.set()

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()
        feed = getattr(self.session, 'feed', None)
        if feed is not None:
            feed.unlisten(self._feed_woke)      # a playback feed that outlives this worker must not keep it
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

    def _wait(self, seconds):
        if not self._stepping:
            self.wake_event.wait(timeout=max(0.05, seconds))
        self.wake_event.clear()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self._deliver_one()
            except Exception as exc:
                self.on_status('Automatic queue worker error: ' + type(exc).__name__)
                self._wait(10)

    @staticmethod
    def _track(request):
        return Track(
            request.title, request.artist, request.album,
            request.duration_ms, request.track_id, request.url,
            explicitness=getattr(request, 'explicitness', ''),
            clean_requested=bool(getattr(request, 'clean_requested', False)),
        )

    @property
    def apple(self) -> AppleMusicProvider:
        """The Apple Music provider adapter around the current native queue bridge. Built from the
        session when it carries one, otherwise around ``native_queue`` (which tests replace)."""
        session_provider = getattr(self.session, 'provider', None) if self.session is not None else None
        if isinstance(session_provider, AppleMusicProvider) and session_provider.native_queue is self.native_queue:
            return session_provider
        if self._apple_adapter is None or self._apple_adapter.native_queue is not self.native_queue:
            self._apple_adapter = AppleMusicProvider(None, self.native_queue, self.now_playing)
        return self._apple_adapter

    def _alpha_active(self):
        return bool(self.alpha_enabled()) and self.apple.can_gate

    # After Apple Music is seen coming to the front, Spindle leaves it alone at least this long
    # before touching it again, so a game is not interrupted by quick repeats.
    INTERFERENCE_WAIT_SECONDS = 30

    def _interference(self, request_id, reason, outcome='stopped'):
        """Apple Music came to the front during an attempt or a check. Background delivery stays on.

        ``outcome``: 'stopped' (nothing was added; tried again after a wait), 'checking' (the add
        may have gone through, so only Playing Next is checked from now on), 'added' (confirmed) or
        'check' (a read-only look at Playing Next stopped; it looks again after a wait)."""
        start = f'Apple Music came to the front while Spindle was working on request #{request_id}'
        if outcome == 'check':
            message = (f'Apple Music came to the front while Spindle was checking Playing Next for request '
                       f'#{request_id}, so the check stopped. Spindle looks again shortly.')
        elif outcome == 'added':
            message = start + '. The song was added and confirmed.'
        elif outcome == 'checking':
            message = (start + ', so that step stopped. It may already be in Apple Music, so Spindle '
                       'checks Playing Next and does not add it again.')
        else:
            message = start + ', so that step stopped safely before anything was added. Spindle tries again shortly.'
        self._quiet_status(request_id, reason, message + ' Background delivery stays on; the attempt record '
                           'is in the diagnostics folder.')
        self.on_interference(str(reason))

    def _backoff(self, request_id, minimum=None):
        count = self.failure_count.get(request_id, 0) + 1
        self.failure_count[request_id] = count
        seconds = min(
            self.max_retry_seconds,
            self.retry_seconds * (2 ** min(count - 1, 4)),
        )
        if minimum is not None:
            seconds = max(seconds, minimum)
        self.next_retry[request_id] = time.monotonic() + seconds
        return seconds

    def _quiet_status(self, request_id, reason, message):
        reason = str(reason)[:180]
        if self._last_error.get(request_id) != reason:
            self.on_status(message + ' ' + reason)
            self._last_error[request_id] = reason

    def _reconcile(self, request):
        """No further Add actions until a possibly successful request is resolved."""
        request_id = request.id
        state = self.store.delivery_state(request_id) or {}
        if state.get('delivery_phase') == 'claimed' and state.get('delivery_backend') == 'uia2':
            # A background attempt stopped (for example Spindle closed) before
            # it committed add_in_flight, which it always does right before
            # Play Next. Nothing was sent, so the request goes back in line.
            # A stale attempt still running elsewhere cannot add it: its gate
            # needs the token that this release clears.
            if self.store.release_unsubmitted(request_id):
                self.on_change()
            return
        if state.get('delivery_phase') in ('claimed', ''):
            # A foreground attempt commits nothing before it clicks Add to Queue, so one that
            # stopped part way (Spindle closed or crashed) may have added the song. It is
            # checked only, and the streamer can settle it from here.
            if self.store.settle_uncertain_claim(
                    request_id, 'Spindle stopped while adding this request, so it may already be in Apple Music.'):
                self.on_change()
        deadline = self.next_retry.get(request_id, 0)
        if time.monotonic() < deadline:
            self._wait(min(deadline - time.monotonic(), 3))
            return
        if not self.apple.can_verify:
            self._quiet_status(
                request_id, 'Read-only verification unavailable.',
                f'Request #{request_id} is awaiting verification; no duplicate '
                'will be inserted.',
            )
            self._backoff(request_id, minimum=30)
            self._wait(3)
            return
        try:
            result = self.apple.verify(self._track(request))
        except Exception as exc:
            from .native_queue import Delivery
            result = Delivery(False, type(exc).__name__)
        if getattr(result, 'interference', False):
            # Apple Music came to the front during the check: the same rule as an
            # attempt. The request stays verification-only, the check is not counted
            # as evidence that the song is absent, and the next check waits.
            self._interference(request_id, result.reason, 'check')
            self.next_retry[request_id] = time.monotonic() + self.INTERFERENCE_WAIT_SECONDS
            self.on_change()
            self._wait(3)
            return
        if result.verified:
            if self.store.mark_queued(request_id):
                self.on_status(
                    f'Apple Music Playing Next verified request #{request_id}: '
                    f'{request.title} — {request.artist}'
                )
                self.on_change()
            self.next_retry.pop(request_id, None)
            self.failure_count.pop(request_id, None)
            self._last_error.pop(request_id, None)
            self.wake()
            return
        self._backoff(request_id, minimum=30)
        checks = self.failure_count.get(request_id, 0)
        if checks >= QUARANTINE_AFTER_CHECKS and getattr(request, 'delivery_phase', '') != 'quarantined':
            if self.store.quarantine(request_id, result.reason):
                self.on_status(
                    f'Request #{request_id} ({request.title} — {request.artist}) could not be '
                    'confirmed in Apple Music. Please check Playing Next: Mark played if the song '
                    'is there, or Mark resolved to stop tracking it. Spindle keeps checking but will not add it again.'
                )
                self.on_change()
        else:
            self._quiet_status(
                request_id, result.reason,
                f'Request #{request_id} may already be in Apple Music. '
                'Checking only; Spindle will not automatically add it twice.',
            )
        self._wait(3)

    @property
    def provider_name(self) -> str:
        return self.session.name if self.session is not None else APPLE

    def run_once(self):
        """One step of the worker, on the caller's thread, without waiting (tests and developer
        demos). Never use it alongside start()."""
        self._stepping = True
        try:
            self._deliver_one()
        finally:
            self._stepping = False

    def _per_request_tables(self):
        return (self.next_retry, self.failure_count, self.permanent_failures, self._last_error,
                self._placed_while, self._next_check, self._no_song_since, self._observed, self._last_check_at)

    def memory_sizes(self) -> dict:
        """How many requests each per-request memory holds (diagnostics and stress runs)."""
        names = ('next_retry', 'failure_count', 'permanent_failures', 'last_error', 'placed_while', 'next_check',
                 'no_song_since', 'observed', 'last_check_at')
        return {name: len(table) for name, table in zip(names, self._per_request_tables())}

    def _prune_memory(self):
        """Forget what this worker remembers about requests that are no longer live (played,
        removed or resolved). Live requests keep everything, evidence included. At most every
        PRUNE_SECONDS, and never while an attempt is being made."""
        now = self.clock()
        if now < self._next_prune:
            return
        self._next_prune = now + PRUNE_SECONDS
        if not self._attempt_lock.acquire(blocking=False):
            return
        try:
            live = {r.id for r in self.store.active()}
            for table in self._per_request_tables():
                for rid in [rid for rid in table if rid not in live]:
                    table.pop(rid, None)
            self._manual_checks[:] = [rid for rid in self._manual_checks if rid in live]
        finally:
            self._attempt_lock.release()

    def _deliver_one(self):
        self._prune_memory()
        if not self.is_enabled():
            self._wait(2)
            return
        # Local only (one indexed read a minute): accepted requests of any append-only provider,
        # active or not, leave the live list on time even while that provider is unreachable.
        self._sweep_accepted()
        if self.clock() < self._aside_until:
            self._wait(0.1)
            return
        session = self.session
        self.spotify_since = time.perf_counter() if session is not None and session.is_spotify else None
        if session is not None and not session.is_apple:
            self._append_step(session)
            return

        # Durable state survives restarts, crashes and external UIA timeouts.
        # An ambiguous insertion is NEVER retried as a new Add action.
        # Only Apple Music requests: a request of another provider is never sent here.
        verifying = self.store.verifying(APPLE)
        if verifying:
            self._reconcile(verifying[0])
            return

        pending = self.store.deliverable(APPLE)
        if not pending:
            self._wait(2)
            return

        # Preserve FIFO; never bypass an earlier request that's still pending.
        request = pending[0]
        if self._blocked_now(request):
            return
        request_id = request.id
        now = time.monotonic()
        deadline = self.next_retry.get(request_id, 0)
        if now < deadline:
            self._wait(min(deadline - now, 3))
            return

        if self._alpha_active() and self._waiting_for_previous_request():
            return

        # The attempt lock is held from the claim until Apple Music has answered, as on the
        # append path: a switch to another music service waits for it (or is refused), so it can
        # never land between choosing this request and sending it.
        if not self._attempt_lock.acquire(timeout=0.5):
            self._wait(0.1)
            return
        try:
            if self.session is not None and not self.session.is_apple:
                return                      # the switch won: this request waits for Apple Music
            if self._alpha_active():
                outcome = self._deliver_background(request)
            else:
                outcome = self._deliver_foreground(request)
        finally:
            self._attempt_lock.release()
        if outcome is not None:
            self._finish(*outcome)

    def _deliver_foreground(self, request):
        """Foreground path: persist BEFORE touching Apple Music. If the app exits mid-request, the
        next process starts in verification-only mode. Returns what _finish needs, or None."""
        request_id = request.id
        if not self.store.begin_delivery(request_id):
            self._wait(0.1)
            return None
        self.on_change()
        track = self._track(request)
        try:
            delivery = self.apple.deliver(track, first_request=not bool(self.store.queued(APPLE)))
        except Exception as exc:
            from .native_queue import Delivery
            # Unknown external failure: might have occurred after Add.
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
        return request_id, track, delivery, None

    @staticmethod
    def _playing_key(track):
        if track is None or not getattr(track, 'title', ''):
            return None
        return (norm(track.title), norm(track.artist))

    def _waiting_for_previous_request(self) -> bool:
        """True while an earlier request is placed in Apple Music but not yet playing.

        Requests are placed with Play Next, which puts a song right after the
        current one. Placing a second request before the first has started
        would put it in front of the first, so the line waits. The engine marks
        a request played when its song starts; this method also notices when a
        waiting request was skipped or removed in Apple Music so the line does
        not stall.
        """
        from .native_queue import played_track_match
        waiting = self.store.queued(APPLE)
        if not waiting:
            return False
        request = waiting[0]
        current = self.now_playing()
        key = self._playing_key(current)
        placed = self._placed_while.get(request.id, _UNSET)
        if current is not None and played_track_match(request.title, request.artist, current):
            if placed is not _UNSET and placed == key:
                # The same song was already playing when the request was
                # placed; the requested copy is still waiting its turn.
                self._wait(2)
                return True
            if self.store.change(request.id, 'played'):
                self.on_change()
            self._forget(request.id)
            return False
        if placed is not _UNSET and placed == key and key is not None:
            self._wait(2)  # still the song that was playing when it was placed
            return True
        if key is None and placed is not _UNSET and placed is not None:
            # Windows reports no song: usually the moment between two songs.
            # Looking at Playing Next now could find the request gone because
            # it just started, so wait; only after a minute fall back to looking.
            since = self._no_song_since.setdefault(request.id, time.monotonic())
            if time.monotonic() - since < self.NO_MEDIA_CHECK_SECONDS:
                self._wait(2)
                return True
        else:
            self._no_song_since.pop(request.id, None)
        # Something else is playing (or Spindle restarted): look at Playing Next.
        due = self._next_check.get(request.id, 0)
        if time.monotonic() < due:
            self._wait(min(due - time.monotonic(), 3))
            return True
        if not self.apple.can_verify:
            self._wait(3)
            return True
        try:
            result = self.apple.verify(self._track(request))
        except Exception as exc:
            from .native_queue import Delivery
            result = Delivery(False, type(exc).__name__, uncertain=True)
        if getattr(result, 'interference', False):
            # Apple Music came to the front during the check: same rule as an
            # attempt. Leave the request alone and look again after a wait.
            self._interference(request.id, result.reason, 'check')
            self._next_check[request.id] = time.monotonic() + self.INTERFERENCE_WAIT_SECONDS
            self._wait(3)
            return True
        if result.verified:
            self._placed_while[request.id] = key  # look again only when the song changes
            if key is None:
                self._next_check[request.id] = time.monotonic() + self.NO_MEDIA_CHECK_SECONDS
            else:
                self._next_check.pop(request.id, None)
            self._wait(2)
            return True
        if result.uncertain:
            self._next_check[request.id] = time.monotonic() + 20
            self._quiet_status(
                request.id, result.reason,
                f'Request #{request.id} is waiting to play; Playing Next could not be checked yet.',
            )
            self._wait(3)
            return True
        # Playing Next was read and the song is not there. If it has started
        # playing meanwhile (the check takes a few seconds), it was played.
        now = self.now_playing()
        if now is not None and played_track_match(request.title, request.artist, now):
            if self.store.change(request.id, 'played'):
                self.on_change()
            self._forget(request.id)
            return False
        # Otherwise skipped or removed (or, without song information from
        # Windows, possibly played).
        if self.store.change(request.id, 'removed'):
            self.store.note_reason(
                request.id,
                'No longer in Apple Music Playing Next ('
                + ('played, skipped or removed' if key is None else 'skipped or removed') + ').',
            )
            self.on_status(
                f'Request #{request.id} ({request.title} — {request.artist}) is no longer in Apple Music '
                'Playing Next, so the next request will be placed.'
            )
            self.on_change()
        self._forget(request.id)
        return False

    def _blocked_now(self, request) -> bool:
        """A waiting request that a blocklist rule added after it was taken now matches: it is set aside,
        not sent (the streamer can see why, and wake it after unblocking). Only for a request that was
        never sent; an uncertain or sent one is never changed. Returns True when it was set aside."""
        check = self.policy_check
        if check is None or request.status != 'pending' or request.delivery_outcome == 'uncertain':
            return False
        try:
            reason = check(request)
        except Exception:
            # A blocklist problem never stops delivery of requests that were accepted under it.
            return False
        if not reason:
            return False
        if self.store.set_aside(request.id, f'Blocked after it was requested: {reason} Not sent.'):
            self.on_status(f'Not sent: {request.title} — {request.artist}. {reason}')
            self.on_change()
        self._wait(0.1)
        return True

    def _forget(self, request_id):
        self._placed_while.pop(request_id, None)
        self._next_check.pop(request_id, None)
        self._no_song_since.pop(request_id, None)

    def _deliver_background(self, request):
        """Alpha path: one Play Next for the oldest pending request. Returns what _finish needs, or
        None. Called with the attempt lock held.

        The claim token ties the durable add_in_flight commit to this attempt.
        Whether a write may have happened is decided by the database, not by
        the adapter's message: if add_in_flight was never committed, nothing
        was added and the request is released; otherwise it is verified
        read-only and never added again.
        """
        from .native_queue import Delivery
        request_id = request.id
        token = self.store.claim(request_id, 'uia2')
        if not token:
            self._wait(0.1)
            return None
        self.on_change()
        track = self._track(request)

        def gate(before_snapshot):
            return self.store.mark_add_in_flight(request_id, token, before_snapshot)

        try:
            delivery = self.apple.deliver_gated(track, gate, position='next')
        except Exception as exc:
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
        if delivery.verified:
            placed_while = self._playing_key(self.now_playing())
            self._placed_while[request_id] = placed_while
            if placed_while is None:
                self._next_check[request_id] = time.monotonic() + self.NO_MEDIA_CHECK_SECONDS
        released = None
        if not delivery.verified:
            # Atomic: refused by SQLite once add_in_flight is committed.
            released = self.store.release_unsubmitted(request_id, token)
            if released and delivery.uncertain:
                delivery = Delivery(False, 'Apple Music did not respond before Add to Queue, so nothing '
                                    'was added. ' + delivery.reason, interference=delivery.interference)
            elif not released:
                # add_in_flight was committed: verification-only, never permanent.
                delivery = Delivery(False, delivery.reason, uncertain=True,
                                    interference=delivery.interference,
                                    add_attempted=delivery.add_attempted, warnings=delivery.warnings)
        if delivery.interference:
            self._interference(request_id, delivery.reason,
                               'added' if delivery.verified else 'checking' if delivery.uncertain else 'stopped')
        if delivery.warnings and delivery.verified:
            self.on_status('Apple Music focus notifications were recorded for review: '
                           + ' '.join(delivery.warnings))
        return request_id, track, delivery, released, token

    def _finish(self, request_id, track, delivery, released, token=''):
        if delivery.verified:
            if self.store.mark_queued(request_id):
                self.on_status(
                    'Automatically added to Apple Music Up Next: '
                    + track.title + ' — ' + track.artist
                )
                self.on_change()
            elif self.store.record_late_answer(request_id, token, 'confirmed'):
                self.on_change()            # settled, or seen playing, while it was being added
            self.next_retry.pop(request_id, None)
            self.failure_count.pop(request_id, None)
            self._last_error.pop(request_id, None)
            self.wake()
            return

        if delivery.uncertain:
            if released is None:
                # Foreground attempt: the claim becomes "sent, checking only", so the streamer
                # can act on it at once instead of waiting for quarantine.
                self.store.settle_uncertain_claim(request_id, delivery.reason)
            self._quiet_status(
                request_id, delivery.reason,
                f'Request #{request_id} may already be queued. '
                'Spindle will verify without repeating Add to Queue.',
            )
            self._backoff(request_id, minimum=30)
            self.on_change()
            self._wait(3)
            return

        # Proven pre-insertion failures (including foreground protection)
        # may safely return to Pending for another attempt later.
        if released is None:
            released = self.store.release_unsubmitted(request_id)
        if released:
            self.on_change()
        if getattr(delivery, 'permanent', False) and not delivery.interference:
            if not self._count_permanent(request_id, track, delivery):
                self._wait(3)
            return
        self._quiet_status(
            request_id, delivery.reason,
            f'Automatic queue request #{request_id} pending; '
            'will retry without interrupting the active game.',
        )
        self._backoff(request_id, minimum=self.INTERFERENCE_WAIT_SECONDS if delivery.interference else None)
        self._wait(3)

    def _count_permanent(self, request_id, track, delivery) -> bool:
        """Count a failure Apple Music cannot recover from; set the request aside at the limit."""
        count = self.permanent_failures.get(request_id, 0) + 1
        self.permanent_failures[request_id] = count
        if count < PERMANENT_FAILURE_LIMIT:
            self._quiet_status(
                request_id, delivery.reason,
                f'Request #{request_id} could not be placed ({count} of {PERMANENT_FAILURE_LIMIT} tries); '
                'Spindle tries again in a minute.',
            )
            self._backoff(request_id, minimum=PERMANENT_RETRY_SECONDS)
            return False
        if self.store.set_aside(request_id, delivery.reason):
            reason = str(delivery.reason).strip()[:200]
            if reason and not reason.endswith(('.', '!', '?')):
                reason += '.'
            self.on_status(
                f'Request #{request_id} ({track.title} — {track.artist}) was set aside after '
                f'{PERMANENT_FAILURE_LIMIT} tries. {reason} Nothing was added to Apple Music, and the '
                'next request goes ahead. Retry it in Spindle or remove it.'
            )
            self.on_change()
        for table in (self.next_retry, self.failure_count, self.permanent_failures, self._last_error):
            table.pop(request_id, None)
        self.wake()
        return True


    # Provider switching (developer preview and tests) ------------------------------------------
    def switch_provider(self, session: ProviderSession | None):
        """Deliver to another provider from now on. Refused while a write is being sent or a
        request of the current provider is unresolved (sending, being checked or needing a look);
        nothing is ever moved between providers, and requests of the old provider wait for it.
        Use :class:`spindle.providers.runtime.ProviderRuntime` to switch the whole app at once."""
        if session is not None:
            ensure_usable(session)
        if not self._attempt_lock.acquire(blocking=False):
            raise ProviderSwitchBlocked('A request is being sent right now. Try again in a moment.')
        try:
            if self.store.verifying(self.provider_name):
                raise ProviderSwitchBlocked('A request of the current provider is unresolved. Check it, mark it '
                                            'resolved, or wait for it first.')
            self._install(session)
        finally:
            self._attempt_lock.release()
        self.wake()

    def _install(self, session):
        """Swap the session under the attempt lock. Every per-request memory is cleared and the
        generation moves on, so a result that arrives late from the previous provider can never
        touch the new provider's requests."""
        previous = self.session
        self.session = session if session is not None and not session.is_apple else None
        if previous is not self.session:
            self._unlisten(previous)
        self._listen(self.session)
        self._generation += 1
        for table in self._per_request_tables():
            table.clear()
        self._manual_checks.clear()
        self._sample = None
        self._next_watch = 0.0
        self._next_sweep = 0.0
        self._health = _fresh_health()
        self._signed_out_said = False
        self._troubled = False
        self._reset_feed(self.session)

    def request_check(self, request_id: int) -> None:
        """The streamer asked for one read-only check of an uncertain request ("Check queue").
        It runs on the worker thread, is not counted toward the automatic limit, works on a
        request that needs a look, and never sends anything."""
        if request_id not in self._manual_checks:
            self._manual_checks.append(request_id)
        self.wake_event.set()

    # Playback observations ----------------------------------------------------------------------
    def _feed_woke(self) -> None:
        self.wake_event.set()

    def _listen(self, session) -> None:
        feed = getattr(session, 'feed', None) if session is not None else None
        if feed is not None:
            feed.listen(self._feed_woke)
            self._reset_feed(session)

    def _unlisten(self, session) -> None:
        feed = getattr(session, 'feed', None) if session is not None else None
        if feed is not None:
            feed.unlisten(self._feed_woke)
            feed.set_demand(False)

    def _reset_feed(self, session) -> None:
        """Only observations published from now on are used (one published earlier was read for a
        session or a moment this worker has left behind)."""
        feed = getattr(session, 'feed', None) if session is not None else None
        self._feed_seq = feed.last_seq if feed is not None else 0
        self._feed_at = float('-inf')
        self._feed_generation = 0
        self._feed_mode = False

    # Append-only providers --------------------------------------------------------------------
    def _paused(self, session) -> bool:
        return session.paused_for(self.clock) > 0

    def _pause_ends(self, session, now: float) -> float:
        """When (on the worker clock, from ``now``) the provider's wait, its own or the shared one,
        ends; 0 when there is none."""
        left = session.paused_for(self.clock)
        return now + left if left > 0 else 0.0

    @staticmethod
    def _not_signed_in(session) -> bool:
        """Spotify with no sign-in to use (signed out, or a sign-in still being made). Read locally."""
        account = getattr(session, 'account', None)
        if not session.is_spotify or account is None:
            return False
        try:
            return account.connection() != 'connected'
        except Exception:
            return True

    def _wait_for_sign_in(self, session) -> None:
        """Signed out: nothing is claimed, sent, read or counted as a failure. Said once; the worker
        sleeps until woken (a sign-in wakes it) or a while passes."""
        name = session.profile.display_name
        while self._manual_checks:
            rid = self._manual_checks.pop(0)
            self.on_status(f'Request #{rid} was not checked: Spindle is not signed in to {name}. Nothing was read.')
        if not self._signed_out_said:
            self._signed_out_said = True
            waiting = len(self.store.deliverable(session.name)) + len(self.store.verifying(session.name))
            self.on_status(f'Spindle is not signed in to {name}, so nothing is being sent or checked. '
                           + (f'{waiting} request{"s" if waiting != 1 else ""} '
                              f'{"wait" if waiting != 1 else "waits"}; ' if waiting else '')
                           + f'sign in to {name} in Settings to go on.')
            self.on_change()
        self._wait(10)

    def _signed_in_again(self, session) -> None:
        """The first step with a sign-in after none: waits that piled up because no sign-in was there
        are dropped, so waiting requests go at once rather than after a backoff."""
        self._signed_out_said = False
        live = {r.id for r in self.store.deliverable(session.name)}
        for table in (self.next_retry, self.failure_count, self._last_error):
            for rid in [rid for rid in table if rid in live]:
                table.pop(rid, None)

    def _append_step(self, session):
        provider = session.name
        if self._not_signed_in(session):
            self._wait_for_sign_in(session)
            return
        if self._signed_out_said:
            self._signed_in_again(session)
        if self._manual_checks:
            # A check the streamer asked for goes first (it reports a pause instead of reading).
            self._append_check(session, self._manual_checks.pop(0), automatic=False)
            return
        # Accepted songs can start playing while an uncertain one is being looked into.
        self._watch_playback(session)
        verifying = self.store.verifying(provider)
        feed = getattr(session, 'feed', None)
        if verifying:
            if feed is not None:
                # A request in flight or being checked keeps the monitor at its faster pace (one the
                # streamer must resolve does not: nothing happens to it until they do).
                feed.set_demand(any(r.delivery_phase != 'quarantined' for r in verifying))
            request = verifying[0]
            if self._other_sign_in(session, request) and request.delivery_phase == 'add_in_flight':
                # Sent through an earlier sign-in: this sign-in's queue says nothing about it, so it is
                # not checked here. The streamer looks in Spotify and resolves it.
                if self.store.quarantine(request.id, OTHER_SIGN_IN_SENT):
                    self.on_status(f'Request #{request.id} ({request.title} — {request.artist}) was sent with an '
                                   f'earlier {session.profile.display_name} sign-in. {OTHER_SIGN_IN_SENT}')
                    self.on_change()
                return
            if request.delivery_phase == 'quarantined':
                # The automatic checks are used up: nothing reads the provider for it any more,
                # and no further adds go out until the streamer resolves it.
                self._wait(5)
                return
            # As with Apple Music: no further adds until a possibly added request is resolved.
            self._append_reconcile(session, request)
            return
        pending = self.store.deliverable(provider)
        if feed is not None:
            feed.set_demand(bool(pending))  # a rising demand wakes the monitor at once
        if not pending:
            self._wait(2)
            return
        request = pending[0]        # FIFO: never bypass an earlier request
        if self._blocked_now(request):
            return
        now = self.clock()
        deadline = max(self.next_retry.get(request.id, 0), self._pause_ends(session, now))
        if now < deadline:
            self._wait(min(deadline - now, 3))
            return
        self._append_deliver(session, request)

    @staticmethod
    def _other_sign_in(session, request) -> bool:
        """A request taken under a different sign-in than the one in use now (Spotify only; never
        while signed out, when no sign-in is in use to compare with)."""
        current = session.sign_in_id() if hasattr(session, 'sign_in_id') else ''
        return bool(current) and getattr(request, 'delivery_backend', '') != current

    def _append_backoff(self, request_id, minimum=None):
        seconds = self._backoff(request_id, minimum)
        self.next_retry[request_id] = self.clock() + seconds
        return seconds

    def _snapshot(self, session):
        """A read-only look at the provider's queue, or None. Never raises, never reads while
        the provider asked Spindle to wait."""
        provider = session.provider
        if Capability.READ_QUEUE not in provider.capabilities or self._paused(session):
            return None
        try:
            snapshot = provider.queue()
        except RateLimited as exc:
            self._pause(session, exc)
            return None
        except Exception:
            self._problem('read_failed')
            return None
        self._succeeded('queue_read')
        return snapshot

    # Pacing and health ------------------------------------------------------------------------
    def _pause(self, session, exc: RateLimited) -> None:
        """Any call that learns the provider wants Spindle to wait pauses every later call."""
        session.pause(exc.retry_after, str(exc)[:200] or 'The provider asked Spindle to wait.', self.clock)
        self._problem(exc.reason if exc.reason in _PROBLEMS else 'rate_limited')     # tells the diagnostics

    def _succeeded(self, operation: str) -> None:
        first = operation not in self._health['last_success']
        self._health['last_success'][operation] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        if first or self._troubled:         # a recovery (or a first success) changes what diagnostics say
            self._troubled = False
            self._health_changed()

    def _problem(self, word: str) -> None:
        self._health['last_problem'] = word if word in _PROBLEMS else 'other'
        self._health['last_problem_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        self._troubled = True
        self._health_changed()

    def _set_device(self, state: str) -> None:
        if self._health['device'] != state:
            self._health['device'] = state
            self._health_changed()

    def _health_changed(self) -> None:
        try:
            self.on_health(self.session)
        except Exception:               # the diagnostics never stop delivery
            pass

    def health(self) -> dict:
        """What the diagnostics may show about the active provider, from calls Spindle already
        made (it never asks the provider for this): when each kind of call last worked, the last
        problem as a short word, whether a device was available, and any pause. Plain values only:
        no song, account or device names, and nothing the provider sent back."""
        session = self.session
        out = {'provider': self.provider_name, 'last_success': dict(self._health['last_success']),
               'last_problem': self._health['last_problem'], 'last_problem_at': self._health['last_problem_at'],
               'device': self._health['device'], 'paused_for': 0.0, 'pause_reason': ''}
        if session is not None:
            out['paused_for'] = round(session.paused_for(self.clock), 1)
            if out['paused_for'] > 0:
                reason = getattr(session, 'current_pause_reason', None)
                out['pause_reason'] = reason(self.clock) if callable(reason) else session.pause_reason
        return out

    def _append_deliver(self, session, request):
        name = session.profile.display_name
        generation = self._generation
        # Everything that can refuse a submission is checked before the write intent is saved:
        # a refusal here provably sent nothing.
        try:
            ref = TrackRef(session.profile.id, request.track_id)
            preflight(session.provider, ref, Capability.ADD_TO_QUEUE)
        except (ProviderMismatch, Unsupported, TypeError, ValueError) as exc:
            if self.store.set_aside(request.id, f'Not sent: {exc}'):
                self.on_status(f'Request #{request.id} ({request.title} — {request.artist}) was set aside before '
                               f'anything was sent to {name}: {exc}')
                self.on_change()
            return
        with self._attempt_lock:
            if generation != self._generation or self.session is not session:
                return
            sign_in = session.sign_in_id() if hasattr(session, 'sign_in_id') else ''
            if sign_in and request.delivery_backend != sign_in:
                # Taken under another sign-in (another account, or another Client ID): never sent with
                # this one. Every such request is set aside at once; the streamer chooses.
                moved = self.store.set_aside_other_sign_ins(session.name, sign_in, OTHER_SIGN_IN_WAITING)
                if moved:
                    self.on_status(f'{len(moved)} {name} request{"s" if len(moved) != 1 else ""} '
                                   f'{"were" if len(moved) != 1 else "was"} taken with a different {name} sign-in '
                                   f'and {"were" if len(moved) != 1 else "was"} set aside. Nothing was sent. Wake '
                                   f'one to send it with the sign-in in use now, or remove it.')
                    self.on_change()
                return
            # The claim keeps the sign-in stamp (delivery_backend), so a request that goes back to
            # waiting is still tied to the sign-in it was taken under.
            token = self.store.claim(request.id, request.delivery_backend or session.name, owner=self.worker_id)
            if not token:
                self._wait(0.1)
                return
            self.on_change()
            before = self._snapshot(session)
            if self._paused(session):
                # The read just before the write was told to wait: nothing is sent, and the request
                # goes back to waiting untouched until the pause ends.
                self.store.release_unsubmitted(request.id, token)
                self.on_change()
                return
            # Committed before the write is sent: from here on this request is never sent
            # again automatically, whatever happens to this process.
            if not self.store.mark_add_in_flight(request.id, token, summarize(before, ref)):
                self.store.release_unsubmitted(request.id, token)
                self.on_change()
                return
            try:
                if session.is_spotify:
                    # Sent only with a token of the request's own sign-in (refused otherwise, unsent).
                    result = session.provider.submit(ref, Capability.ADD_TO_QUEUE,
                                                     sign_in_id=request.delivery_backend)
                else:
                    result = session.provider.submit(ref, Capability.ADD_TO_QUEUE)
                if not isinstance(result, SubmitResult):
                    result = SubmitResult(Outcome.UNCERTAIN, 'The provider gave no usable answer. It may or may not '
                                          'have been added.', ref, detail='no_answer')
            except NotSubmitted as exc:
                # The only exception that proves nothing reached the provider.
                result = SubmitResult(Outcome.NOT_SENT, str(exc), ref, detail='not_submitted')
            except Exception as exc:
                # Anything else may have happened after the provider acted (a ValueError included).
                result = SubmitResult(Outcome.UNCERTAIN, f'{type(exc).__name__} while sending. It may or may not '
                                      'have been added.', ref, detail='exception')
            self._append_finish(session, request, token, ref, before, result, generation, name)

    def _changed_meanwhile(self, request, token, outcome, name, what):
        """The streamer settled the request while it was being sent. Their decision stands; what became of
        the add is still kept with it."""
        if outcome is not Outcome.UNCERTAIN:            # what it says already
            self.store.record_late_answer(request.id, token, outcome.value)
        state = self.store.delivery_state(request.id) or {}
        now = state.get('status', 'gone')
        self.on_status(f'Request #{request.id} ({request.title} — {request.artist}) was changed in Spindle while it '
                       f'was being sent (now {now}). {name} {what}; Spindle left the request as it is now.')
        self.on_change()

    def _append_finish(self, session, request, token, ref, before, result, generation, name):
        outcome = result.outcome
        rid = request.id
        if outcome in (Outcome.ACCEPTED, Outcome.CONFIRMED):
            self._succeeded('submit')
            self._set_device('active')
            after = self._snapshot(session)
            seen = observe(before, after, ref)
            evidence = _evidence(seen, 'after_add')
            # Whether this very track was playing when the provider took it, kept with the request so
            # a restart still knows: a play already under way is never counted as this request's.
            evidence['playing_same'] = (None if after is None else
                                        after.current is not None and after.current.ref == ref)
            if not self.store.record_acceptance(rid, token, evidence,
                                                'confirmed' if outcome is Outcome.CONFIRMED else 'accepted'):
                self._changed_meanwhile(request, token, outcome, name,
                                        'accepted the song, so it may be in its queue')
                return
            if generation == self._generation:
                for table in (self.next_retry, self.failure_count, self._last_error):
                    table.pop(rid, None)
            word = 'confirmed' if outcome is Outcome.CONFIRMED else 'accepted'
            self.on_status(f'{name} {word} request #{rid}: {request.title} — {request.artist}. {sentence(seen)}')
            self.on_change()
            self.wake()
            return
        self._problem(result.detail or 'other')
        if result.detail in ('no_active_device', 'restricted_device'):
            self._set_device('none' if result.detail == 'no_active_device' else 'restricted')
        if outcome is Outcome.UNCERTAIN:
            if not self.store.mark_uncertain(rid, token, result.reason):
                self._changed_meanwhile(request, token, outcome, name, 'may have taken the song')
                return
            if generation == self._generation:
                self._append_backoff(rid, minimum=APPEND_CHECK_SECONDS)
                self._last_check_at[rid] = self.clock()
            self.on_status(f'Request #{rid} may already be in {name}: {result.reason} Spindle will only check; it '
                           'will not send it again.')
            self.on_change()
            return
        if outcome is Outcome.UNAVAILABLE:
            if self.store.release_refused(rid, token, result.reason, 'unavailable', set_aside=True):
                self.on_status(f'Request #{rid} ({request.title} — {request.artist}) was set aside: {result.reason} '
                               f'Nothing was added to {name}. Remove it in Spindle.')
            else:
                self._changed_meanwhile(request, token, outcome, name, 'did not take the song')
            self.on_change()
            self.wake()
            return
        # NOT_SENT or REJECTED: the provider proved nothing was added.
        released = self.store.release_refused(rid, token, result.reason, outcome.value)
        if result.retry_after:
            session.pause(result.retry_after, result.reason, self.clock)
        if not released:
            self._changed_meanwhile(request, token, outcome, name, 'did not take the song')
            return
        if generation == self._generation:
            minimum = NO_DEVICE_RETRY_SECONDS if result.detail == 'no_active_device' else result.retry_after
            seconds = self._append_backoff(rid, minimum=minimum)
        else:
            seconds = 0
        self._quiet_status(rid, result.reason,
                           f'Request #{rid} is still waiting; nothing was added to {name}. Spindle tries again in '
                           f'{int(seconds) or 1}s.')
        self.on_change()

    def _append_reconcile(self, session, request):
        """An add that may have reached the provider: look, never send again, and stop looking
        after APPEND_CHECKS_BEFORE_QUARANTINE automatic checks (counted in the database)."""
        rid = request.id
        if request.delivery_phase == 'claimed':
            # Stopped before add_in_flight, which always comes before the write: nothing was sent.
            # A claim of another live worker is left alone until its lease runs out.
            if self.store.release_stale_claim(rid, self.worker_id):
                self.on_change()
            else:
                self._wait(3)
            return
        now = self.clock()
        due = max(self.next_retry.get(rid, 0), self._last_check_at.get(rid, -1e18) + MIN_CHECK_GAP_SECONDS,
                  self._pause_ends(session, now))
        if now < due:
            self._wait(min(due - now, 3))
            return
        self._append_check(session, rid, automatic=True)

    def _append_check(self, session, rid, *, automatic: bool):
        """One read-only check of an uncertain add. Automatic checks are counted and end in
        quarantine; a check the streamer asked for is reported and never changes the request."""
        name = session.profile.display_name
        request = next((r for r in self.store.verifying(session.name) if r.id == rid), None)
        if request is None or request.delivery_phase == 'claimed':
            if not automatic:
                self.on_status(f'Request #{rid} is not waiting to be checked any more; nothing was read.')
            return
        if not automatic and self._paused(session):
            self.on_status(f'{name} asked Spindle to wait, so request #{rid} was not checked. Try again shortly.')
            return
        if self._other_sign_in(session, request):
            if not automatic:
                self.on_status(f'Request #{rid} was sent with an earlier {name} sign-in, so this sign-in\'s queue '
                               f'says nothing about it. Nothing was read. Look in {name}, then mark it played or '
                               'resolved.')
            return
        generation = self._generation
        state = self.store.delivery_state(rid) or {}
        try:
            ref = TrackRef(session.profile.id, request.track_id)
        except (TypeError, ValueError):
            ref = None
        self._last_check_at[rid] = self.clock()
        after = self._snapshot(session) if ref is not None else None
        if generation != self._generation:
            return          # switched provider while reading: this result belongs to nobody now
        if after is None and self._paused(session):
            # The read itself learned that the provider wants Spindle to wait: nothing was seen, so
            # nothing is recorded or counted, and the pause holds every later call.
            if not automatic:
                self.on_status(f'{name} asked Spindle to wait, so request #{rid} could not be checked. Try again '
                               'shortly.')
            return
        seen = observe(state.get('before_snapshot'), after, ref) if ref is not None else Observation.UNKNOWN
        # Tied to the attempt that was read: if the request was retried and sent again meanwhile, this
        # look at the earlier attempt is not recorded against the new one.
        checks = self.store.record_check(rid, _evidence(seen, 'check' if automatic else 'owner_check'),
                                         automatic=automatic, token=state.get('attempt_token', ''))
        if checks is None:
            self.on_change()        # resolved or changed by the streamer meanwhile
            return
        if not automatic:
            self.on_status(f'Checked {name} for request #{rid} ({request.title} — {request.artist}): {sentence(seen)} '
                           'Nothing was sent.')
            self.on_change()
            return
        self._append_backoff(rid, minimum=APPEND_CHECK_SECONDS)
        if checks >= APPEND_CHECKS_BEFORE_QUARANTINE:
            if self.store.quarantine(rid, f'Could not tell whether it was added. {sentence(seen)}'):
                self.on_status(f'Request #{rid} ({request.title} — {request.artist}) may or may not be in {name}. '
                               f'{sentence(seen)} Look in {name}, then mark it played or resolved. Spindle stopped '
                               'checking and will not send it again on its own.')
                self.on_change()
        else:
            self._quiet_status(rid, sentence(seen),
                               f'Request #{rid} may already be in {name}. Checking only; Spindle will not send it '
                               'twice.')
        self._wait(1)

    def _watch_playback(self, session):
        """Evidence about accepted requests from what is playing.

        The window's playback monitor is the one reader of the provider's playback: while it is
        attached to this session's feed, the worker only applies the observations it published
        (:meth:`_take_observations`) and never reads playback itself. Without a monitor (headless
        tests, developer tools) the worker falls back to its own read, at most every
        PLAYBACK_WATCH_SECONDS and only while accepted requests exist (:meth:`_fallback_read`).

        Seeing the requested track start playing does not prove the copy Spindle sent is the one
        playing (the listener or another app may have queued the same song). So it is recorded
        as "matching track observed playing", never as played; the request leaves the live list
        once playback moves on from that song, and history says why.

        A track that is already playing can play again (queued twice, chosen again). That counts
        only when two reads show it ending and beginning again (spindle.providers.occurrence), and
        then only as the same matching evidence, marked as a replay or a seek: a seek back to the
        start timed near the end looks exactly the same, so it is never proof of a new play. A
        repeat-one replay, a pause or a gap too long to tell is recorded as ambiguous."""
        provider = session.provider
        if Capability.PLAYBACK_SNAPSHOT not in provider.capabilities:
            return
        feed = getattr(session, 'feed', None)
        if feed is not None and feed.has_publisher:
            self._take_observations(session, feed)
            return
        if self._feed_mode:
            self._feed_mode = False
            self._sample = None         # the monitor's reads and ours are never compared with each other
        if not self._paused(session):
            self._fallback_read(session)

    def _fallback_read(self, session):
        provider = session.provider
        now = self.clock()
        if now < self._next_watch:
            return
        # What this sign-in's player plays is evidence only about requests sent through it.
        accepted = [r for r in self.store.queued(session.name) if not self._other_sign_in(session, r)]
        if not accepted:
            return
        self._next_watch = now + PLAYBACK_WATCH_SECONDS
        generation = self._generation
        self.fallback_reads += 1
        try:
            snap = provider.playback()
        except RateLimited as exc:
            self._pause(session, exc)
            return
        except Exception:
            self._problem('read_failed')
            return
        if generation != self._generation:
            return      # a late answer from a provider that is no longer active
        self._apply_playback(session, snap, self.clock(), accepted)

    def _take_observations(self, session, feed):
        """Apply the monitor's observations published since the last one taken, oldest first. A
        stale, duplicate or out-of-order one is dropped; when some were never seen (the feed no
        longer keeps them), the next one is not compared across the gap."""
        if not self._feed_mode:
            self._feed_mode = True
            self._sample = None
        observations, missing = feed.take(self._feed_seq)
        if not observations:
            if missing:
                self._feed_seq = feed.last_seq
                self._sample = None
            return
        if missing:
            self._sample = None         # observations were missed: no comparison across the gap
        for observation in observations:
            self._feed_seq = max(self._feed_seq, observation.seq)
            if not self._fresh(session, observation):
                self.stale_observations += 1
                continue
            # Read again for each observation: the one before may have recorded or retired a request.
            accepted = [r for r in self.store.queued(session.name) if not self._other_sign_in(session, r)]
            self._apply_playback(session, observation.snapshot, observation.observed_at, accepted)
            if self.session is not session:
                return

    def _fresh(self, session, observation) -> bool:
        """An observation counts only if it was read for this very session and sign-in, in the
        newest follow generation seen, and later than the last one applied."""
        if observation.session is not session:
            return False                # another session (switched meanwhile)
        current = session.sign_in_id() if hasattr(session, 'sign_in_id') else ''
        if (observation.sign_in_id or '') != (current or ''):
            return False                # another sign-in (signed out or in again meanwhile)
        if observation.generation < self._feed_generation:
            return False                # an older follow generation than one already applied
        if observation.observed_at <= self._feed_at:
            return False                # out of order, or the same read twice
        self._feed_generation = observation.generation
        self._feed_at = observation.observed_at
        return True

    def _apply_playback(self, session, snap, at, accepted):
        """One playback read (the monitor's or the worker's own, read at ``at`` on the reader's
        monotonic clock) applied to the accepted requests of this sign-in."""
        self._succeeded('playback_read')
        device = getattr(snap, 'device', None) if snap is not None else None
        self._set_device('none' if device is None else 'restricted' if device.restricted else 'active')
        if snap is None or snap.item is None:
            return      # nothing loaded: not a song change, and the last read stays the comparison
        sample = Sample.of(snap, at)
        previous, self._sample = self._sample, sample
        if not accepted:
            return      # nothing to look for; the read still serves as the next comparison
        # Only a song that is actually playing counts; a pause is not a song change.
        if not sample.playing:
            return
        for request in accepted:            # observed before a restart: kept in the database
            if request.id not in self._observed and _evidence_of(request).get('observation') == MATCHING:
                self._observed[request.id] = request.track_id
        current = sample.track
        transition = classify(previous, sample)
        if transition is Transition.CHANGED:
            for rid, track_id in list(self._observed.items()):
                if track_id != current:
                    if self.store.retire_observed(rid, 'A matching track was seen playing and playback then moved '
                                                       'on. Spindle cannot tell whether it was this copy.'):
                        self.on_change()
                    self._observed.pop(rid, None)
        candidates = [r for r in accepted if r.track_id == current and r.id not in self._observed]
        if not candidates:
            return
        if transition is Transition.AMBIGUOUS:
            for request in candidates:
                prior = _evidence_of(request)
                if prior.get('observation') != AMBIGUOUS:
                    self.store.record_observation(request.id, {
                        'observation': AMBIGUOUS, 'when': 'playback', 'playing_same': prior.get('playing_same'),
                        'at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
                    self.on_change()
            return
        match = None
        if transition in (Transition.CHANGED, Transition.RESTARTED):
            match = candidates[0]
        elif transition is Transition.FIRST:
            # No earlier read in this run (just started, restarted or switched). The track counts only if
            # it was known not to be playing when the provider accepted it: it has started since.
            match = next((r for r in candidates if _evidence_of(r).get('playing_same') is False), None)
        if match is None:
            return      # the same play continuing, a seek, or progress the provider did not report
        evidence = {'observation': MATCHING, 'when': 'playback',
                    'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        if transition is Transition.RESTARTED:
            # A new play and a seek back to the start near the end read the same: kept as such.
            evidence['occurrence'] = 'restart_or_seek'
        if self.store.record_observation(match.id, evidence):
            self._observed[match.id] = current
            if transition is Transition.RESTARTED:
                self.on_status(f'The same song was seen starting again for request #{match.id} ({match.title} — '
                               f'{match.artist}): a new play, or a seek back to the start. Spindle cannot tell '
                               'which, or whether it is the copy it sent.')
            else:
                self.on_status(f'Matching track observed playing for request #{match.id} ({match.title} — '
                               f'{match.artist}). Spindle cannot tell whether it is the copy it sent.')
            self.on_change()

    def _sweep_accepted(self):
        """Accepted requests of append-only providers leave the live list after
        ACCEPTED_RETENTION_SECONDS, so they never pile up. Local only: it reads the database, never
        a provider, so it runs on time whether the provider is active, paused, unreachable or not
        yet read since a restart. History says what Spindle saw, from the evidence kept with each
        request (not from memory): seen playing, seen ambiguously, or never seen."""
        now = self.clock()
        if now < self._next_sweep:
            return
        self._next_sweep = now + EXPIRY_SWEEP_SECONDS
        accepted = getattr(self.store, 'accepted', None)
        if not callable(accepted):
            return
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=ACCEPTED_RETENTION_SECONDS)
        for request in accepted():
            try:
                changed = datetime.fromisoformat(request.updated_at or request.created_at)
            except ValueError:
                continue
            if changed.tzinfo is None:
                changed = changed.replace(tzinfo=timezone.utc)
            if changed >= cutoff:
                continue
            name = display_name(request.provider)
            seen = _evidence_of(request).get('observation')
            if seen == MATCHING:
                done = self.store.retire_observed(
                    request.id, 'A matching track was seen playing; Spindle stopped tracking it before it saw '
                                'playback move on. It cannot tell whether it was this copy.')
            elif seen == AMBIGUOUS:
                done = self.store.retire_observed(
                    request.id, f'Accepted by {name}. The same song was seen playing again, but Spindle could not '
                                'tell a new play from a seek or replay, so it stopped tracking it.',
                    phase='expired_unobserved')
            else:
                done = self.store.retire_observed(
                    request.id, f'Accepted by {name} but never seen playing; Spindle stopped tracking it.',
                    phase='expired_unobserved')
            self._observed.pop(request.id, None)
            if done:
                self.on_change()


MATCHING = 'matching_track_playing'
AMBIGUOUS = 'same_track_ambiguous'
OTHER_SIGN_IN_WAITING = ('Taken with a different Spotify sign-in (another account or Client ID). Nothing was sent. '
                         'Wake it to send it with the sign-in in use now, or remove it.')
OTHER_SIGN_IN_SENT = ('Spindle cannot check the account it was sent to, so it stopped checking and will not send '
                      'it again. Look in Spotify, then mark it played or resolved.')


def _fresh_health() -> dict:
    return {'last_success': {}, 'last_problem': '', 'last_problem_at': '', 'device': 'unknown'}


def _evidence_of(request) -> dict:
    """The evidence stored with a request (its ``observation`` JSON), or {}."""
    raw = getattr(request, 'observation', '') or ''
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _evidence(seen: Observation, when: str) -> dict:
    return {'observation': seen.value, 'when': when,
            'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
