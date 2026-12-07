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

import threading
import time
from datetime import datetime, timezone
from .catalog import norm
from .models import Track
from .providers.contracts import (Capability, Outcome, ProviderError, ProviderMismatch, SubmitResult, TrackRef,
                                  Unsupported, submit)
from .providers.reconcile import Observation, observe, sentence, summarize
from .providers.session import ProviderSession, ProviderSwitchBlocked, ensure_usable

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


class AutoQueueService:
    # Without song information from Windows there is no song change to wait
    # for, so a placed request is looked for in Playing Next this often.
    NO_MEDIA_CHECK_SECONDS = 60

    def __init__(self, store, native_queue, is_enabled, on_status=None,
                 on_change=None, retry_seconds=8.0, max_retry_seconds=60.0,
                 alpha_enabled=None, on_interference=None, now_playing=None,
                 provider_session: ProviderSession | None = None, clock=None):
        self.store = store
        # None means Apple Music, exactly as before providers existed.
        self.session = ensure_usable(provider_session) if provider_session is not None else None
        # Read through the module so tests that replace time.monotonic still apply.
        self.clock = clock or (lambda: time.monotonic())
        self._stepping = False          # run_once(): never block the caller
        self._generation = 0
        self._attempt_lock = threading.Lock()
        self._accepted_while = {}       # request id -> track id playing when the provider accepted it
        self._last_playing = _UNSET     # append providers: the track id last seen playing
        self._next_watch = 0.0
        self.native_queue = native_queue
        self.is_enabled = is_enabled
        # Background delivery alpha: opt-in, and switched off for the rest of
        # the session as soon as Apple Music is observed taking focus.
        self.alpha_enabled = alpha_enabled or (lambda: False)
        self.on_interference = on_interference or (lambda reason: None)
        self.alpha_tripped = False
        # One request at a time (background delivery): a request is placed with
        # Play Next only once the previous one has started playing.
        self.now_playing = now_playing or (lambda: None)
        self._placed_while = {}  # request id -> song playing when it was placed
        self._next_check = {}
        self._no_song_since = {}
        self.on_status = on_status or (lambda message: None)
        self.on_change = on_change or (lambda: None)
        self.retry_seconds = retry_seconds
        self.max_retry_seconds = max_retry_seconds
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread = None
        self.next_retry = {}
        self.failure_count = {}
        self.permanent_failures = {}
        self._last_error = {}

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
            # Retry from Spindle: a set-aside request goes back to its place in line.
            return_to_line = getattr(self.store, 'return_to_line', None)
            if callable(return_to_line) and return_to_line(request_id):
                self.on_change()
        self.wake_event.set()

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()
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

    def _alpha_active(self):
        return (not self.alpha_tripped and bool(self.alpha_enabled())
                and callable(getattr(self.native_queue, 'enqueue_background', None)))

    def _trip(self, reason):
        """Observed interference: stop using the alpha path until re-enabled."""
        if not self.alpha_tripped:
            self.alpha_tripped = True
            # Stop background calls at once, before the interface processes the
            # pause; the streamer's Settings choice turns it back on (reset_alpha).
            if hasattr(self.native_queue, 'background_alpha'):
                self.native_queue.background_alpha = False
            self.on_status(
                'Background delivery paused: ' + str(reason)[:200]
                + ' Requests are still saved. To turn it back on, tick Background delivery in '
                'Settings again; Spindle does not need to restart. The attempt record is in the '
                'diagnostics folder.'
            )
            self.on_interference(str(reason))

    def reset_alpha(self):
        """Called when the streamer turns background delivery back on."""
        self.alpha_tripped = False
        self.wake()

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
        deadline = self.next_retry.get(request_id, 0)
        if time.monotonic() < deadline:
            self._wait(min(deadline - time.monotonic(), 3))
            return
        if not callable(getattr(self.native_queue, 'check_present', None)):
            self._quiet_status(
                request_id, 'Read-only verification unavailable.',
                f'Request #{request_id} is awaiting verification; no duplicate '
                'will be inserted.',
            )
            self._backoff(request_id, minimum=30)
            self._wait(3)
            return
        try:
            result = self.native_queue.check_present(self._track(request))
        except Exception as exc:
            from .native_queue import Delivery
            result = Delivery(False, type(exc).__name__)
        if getattr(result, 'interference', False):
            # Apple Music came to the front during the check: the same rule as an
            # attempt. Pause background delivery; the request stays verification-only,
            # and the check is not counted as evidence that the song is absent.
            self._trip(result.reason)
            self.next_retry[request_id] = time.monotonic() + 30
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
                    'confirmed in Apple Music. Please check Playing Next: press ✓ if the song '
                    'is there, or × to drop the request. Spindle keeps checking but will not add it again.'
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

    def _deliver_one(self):
        if not self.is_enabled():
            self._wait(2)
            return
        if self.session is not None and not self.session.is_apple:
            self._append_step(self.session)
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
        request_id = request.id
        now = time.monotonic()
        deadline = self.next_retry.get(request_id, 0)
        if now < deadline:
            self._wait(min(deadline - now, 3))
            return

        if self._alpha_active():
            if self._waiting_for_previous_request():
                return
            self._deliver_background(request)
            return

        # Persist BEFORE touching Apple Music. If the app exits mid-request,
        # the next process starts in verification-only mode.
        if not self.store.begin_delivery(request_id):
            self._wait(0.1)
            return
        self.on_change()
        track = self._track(request)
        try:
            delivery = self.native_queue.enqueue(
                track, first_request=not bool(self.store.queued(APPLE)),
            )
        except Exception as exc:
            from .native_queue import Delivery
            # Unknown external failure: might have occurred after Add.
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
        self._finish(request_id, track, delivery, released=None)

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
        check = getattr(self.native_queue, 'check_present', None)
        if not callable(check):
            self._wait(3)
            return True
        try:
            result = check(self._track(request))
        except Exception as exc:
            from .native_queue import Delivery
            result = Delivery(False, type(exc).__name__, uncertain=True)
        if getattr(result, 'interference', False):
            # Apple Music came to the front during the check: same rule as an
            # attempt. Pause background delivery and leave the request alone.
            self._trip(result.reason)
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

    def _forget(self, request_id):
        self._placed_while.pop(request_id, None)
        self._next_check.pop(request_id, None)
        self._no_song_since.pop(request_id, None)

    def _deliver_background(self, request):
        """Alpha path: one Play Next for the oldest pending request.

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
            return
        self.on_change()
        track = self._track(request)

        def gate(before_snapshot):
            return self.store.mark_add_in_flight(request_id, token, before_snapshot)

        try:
            delivery = self.native_queue.enqueue_background(track, gate, position='next')
        except Exception as exc:
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
        if delivery.verified:
            placed_while = self._playing_key(self.now_playing())
            self._placed_while[request_id] = placed_while
            if placed_while is None:
                self._next_check[request_id] = time.monotonic() + self.NO_MEDIA_CHECK_SECONDS
        if delivery.interference:
            self._trip(delivery.reason)
        released = None
        if not delivery.verified:
            # Atomic: refused by SQLite once add_in_flight is committed.
            released = self.store.release_unsubmitted(request_id, token)
            if released and delivery.uncertain:
                delivery = Delivery(False, 'Apple Music did not respond before Add to Queue, so nothing '
                                    'was added. ' + delivery.reason)
            elif not released:
                # add_in_flight was committed: verification-only, never permanent.
                delivery = Delivery(False, delivery.reason, uncertain=True,
                                    interference=delivery.interference,
                                    add_attempted=delivery.add_attempted, warnings=delivery.warnings)
        if delivery.warnings and delivery.verified:
            self.on_status('Apple Music focus notifications were recorded for review: '
                           + ' '.join(delivery.warnings))
        self._finish(request_id, track, delivery, released=released)

    def _finish(self, request_id, track, delivery, released):
        if delivery.verified:
            if self.store.mark_queued(request_id):
                self.on_status(
                    'Automatically added to Apple Music Up Next: '
                    + track.title + ' — ' + track.artist
                )
                self.on_change()
            self.next_retry.pop(request_id, None)
            self.failure_count.pop(request_id, None)
            self._last_error.pop(request_id, None)
            self.wake()
            return

        if delivery.uncertain:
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
        self._backoff(request_id)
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

    # Provider switching (developer tools and tests) -------------------------------------------
    def switch_provider(self, session: ProviderSession | None):
        """Deliver to another provider from now on. Refused while a write is being sent or a
        request of the current provider is still being checked; nothing is ever moved between
        providers, and requests of the old provider simply wait for it."""
        if session is not None:
            ensure_usable(session)
        if not self._attempt_lock.acquire(blocking=False):
            raise ProviderSwitchBlocked('A request is being sent right now. Try again in a moment.')
        try:
            if self.store.verifying(self.provider_name):
                raise ProviderSwitchBlocked('A request is still being checked with the current provider. Resolve it '
                                            'first.')
            self.session = session if session is not None and not session.is_apple else None
            self._generation += 1
            for table in (self.next_retry, self.failure_count, self.permanent_failures, self._last_error,
                          self._placed_while, self._next_check, self._no_song_since, self._accepted_while):
                table.clear()
            self._last_playing = _UNSET
            self._next_watch = 0.0
        finally:
            self._attempt_lock.release()
        self.wake()

    # Append-only providers --------------------------------------------------------------------
    def _append_step(self, session):
        provider = session.name
        # Accepted songs can start playing while an uncertain one is being looked into.
        self._watch_playback(session)
        verifying = self.store.verifying(provider)
        if verifying:
            # As with Apple Music: no further adds until a possibly added request is resolved.
            self._append_reconcile(session, verifying[0])
            return
        pending = self.store.deliverable(provider)
        if not pending:
            self._wait(2)
            return
        request = pending[0]        # FIFO: never bypass an earlier request
        now = self.clock()
        deadline = max(self.next_retry.get(request.id, 0), session.paused_until)
        if now < deadline:
            self._wait(min(deadline - now, 3))
            return
        self._append_deliver(session, request)

    def _append_backoff(self, request_id, minimum=None):
        seconds = self._backoff(request_id, minimum)
        self.next_retry[request_id] = self.clock() + seconds
        return seconds

    def _snapshot(self, session):
        """A read-only look at the provider's queue, or None. Never raises."""
        provider = session.provider
        if Capability.READ_QUEUE not in provider.capabilities:
            return None
        try:
            return provider.queue()
        except Exception:
            return None

    def _append_deliver(self, session, request):
        name = session.profile.display_name
        generation = self._generation
        try:
            ref = TrackRef(session.profile.id, request.track_id)
        except (TypeError, ValueError):
            ref = None
        with self._attempt_lock:
            if generation != self._generation or self.session is not session:
                return
            token = self.store.claim(request.id, session.name)
            if not token:
                self._wait(0.1)
                return
            self.on_change()
            if ref is None:
                self.store.release_refused(request.id, token, 'This request has no usable track ID.', 'unavailable',
                                           set_aside=True)
                self.on_change()
                return
            before = self._snapshot(session)
            # Committed before the write is sent: from here on this request is never sent
            # again automatically, whatever happens to this process.
            if not self.store.mark_add_in_flight(request.id, token, summarize(before, ref)):
                self.store.release_unsubmitted(request.id, token)
                self.on_change()
                return
            try:
                result = submit(session.provider, ref, Capability.ADD_TO_QUEUE)
            except (ProviderMismatch, Unsupported, ValueError) as exc:
                # Refused by the contract before anything was sent.
                result = SubmitResult(Outcome.UNAVAILABLE, str(exc), ref, detail='unsupported')
            except Exception as exc:
                result = SubmitResult(Outcome.UNCERTAIN, f'{type(exc).__name__} while sending. It may or may not '
                                      'have been added.', ref, detail='exception')
            self._append_finish(session, request, token, ref, before, result, generation, name)

    def _append_finish(self, session, request, token, ref, before, result, generation, name):
        outcome = result.outcome
        rid = request.id
        if outcome in (Outcome.ACCEPTED, Outcome.CONFIRMED):
            after = self._snapshot(session)
            seen = observe(before, after, ref)
            evidence = _evidence(seen, 'after_add')
            self.store.record_acceptance(rid, token, evidence,
                                         'confirmed' if outcome is Outcome.CONFIRMED else 'accepted')
            if generation == self._generation:
                current = after.current.ref.native_id if after is not None and after.current is not None else None
                self._accepted_while[rid] = current
                for table in (self.next_retry, self.failure_count, self._last_error):
                    table.pop(rid, None)
            word = 'confirmed' if outcome is Outcome.CONFIRMED else 'accepted'
            self.on_status(f'{name} {word} request #{rid}: {request.title} — {request.artist}. {sentence(seen)}')
            self.on_change()
            self.wake()
            return
        if outcome is Outcome.UNCERTAIN:
            self.store.mark_uncertain(rid, token, result.reason)
            if generation == self._generation:
                self._append_backoff(rid, minimum=APPEND_CHECK_SECONDS)
            self.on_status(f'Request #{rid} may already be in {name}: {result.reason} Spindle will only check; it '
                           'will not send it again.')
            self.on_change()
            return
        if outcome is Outcome.UNAVAILABLE:
            self.store.release_refused(rid, token, result.reason, 'unavailable', set_aside=True)
            self.on_status(f'Request #{rid} ({request.title} — {request.artist}) was set aside: {result.reason} '
                           f'Nothing was added to {name}. Remove it in Spindle.')
            self.on_change()
            self.wake()
            return
        # NOT_SENT or REJECTED: the provider proved nothing was added.
        self.store.release_refused(rid, token, result.reason, outcome.value)
        if result.retry_after:
            session.pause(result.retry_after, result.reason, self.clock)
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
        """An add that may have reached the provider: look, never send again."""
        rid = request.id
        name = session.profile.display_name
        state = self.store.delivery_state(rid) or {}
        if state.get('delivery_phase') == 'claimed':
            # Stopped before add_in_flight was committed, which always happens before the
            # write: nothing was sent, so it goes back in line.
            if self.store.release_unsubmitted(rid):
                self.on_change()
            return
        deadline = self.next_retry.get(rid, 0)
        if self.clock() < deadline:
            self._wait(min(deadline - self.clock(), 3))
            return
        try:
            ref = TrackRef(session.profile.id, request.track_id)
        except (TypeError, ValueError):
            ref = None
        after = self._snapshot(session) if ref is not None else None
        seen = observe(state.get('before_snapshot'), after, ref) if ref is not None else Observation.UNKNOWN
        self.store.record_observation(rid, _evidence(seen, 'check'))
        self._append_backoff(rid, minimum=APPEND_CHECK_SECONDS)
        checks = self.failure_count.get(rid, 0)
        if checks >= APPEND_CHECKS_BEFORE_QUARANTINE and state.get('delivery_phase') != 'quarantined':
            if self.store.quarantine(rid, f'Could not tell whether it was added. {sentence(seen)}'):
                self.on_status(f'Request #{rid} ({request.title} — {request.artist}) may or may not be in {name}. '
                               f'{sentence(seen)} Look in {name}, then mark it played or remove it. Spindle will not '
                               'send it again on its own.')
                self.on_change()
        else:
            self._quiet_status(rid, sentence(seen),
                               f'Request #{rid} may already be in {name}. Checking only; Spindle will not send it '
                               'twice.')
        self._wait(1)

    def _watch_playback(self, session):
        """Mark accepted requests played when their song starts. Polls only while there are
        accepted requests, and at most every PLAYBACK_WATCH_SECONDS."""
        accepted = self.store.queued(session.name)
        provider = session.provider
        if not accepted or Capability.PLAYBACK_SNAPSHOT not in provider.capabilities:
            return
        now = self.clock()
        if now < self._next_watch:
            return
        self._next_watch = now + PLAYBACK_WATCH_SECONDS
        try:
            snap = provider.playback()
        except (ProviderError, Exception):
            return
        current = snap.item.ref.native_id if snap is not None and snap.item is not None else None
        previous, self._last_playing = self._last_playing, current
        if previous is _UNSET or current is None or current == previous:
            return      # no transition seen in this run, so nothing to attribute
        for request in accepted:
            if request.track_id != current:
                continue
            if self.store.change(request.id, 'played'):
                self._accepted_while.pop(request.id, None)
                self.on_change()
            break


def _evidence(seen: Observation, when: str) -> dict:
    return {'observation': seen.value, 'when': when,
            'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
