"""Automatic, ordered Apple Music delivery worker.

Viewer !sr requests are accepted immediately and delivered asynchronously.
No per-request broadcaster approval is required. A failed attempt remains
pending and is retried with bounded backoff after Apple Music becomes usable.
The native adapter verifies Playing Next before any DB status changes.
"""
from __future__ import annotations

import threading
import time
from .models import Track


QUARANTINE_AFTER_CHECKS = 6


class AutoQueueService:
    def __init__(self, store, native_queue, is_enabled, on_status=None,
                 on_change=None, retry_seconds=8.0, max_retry_seconds=60.0,
                 alpha_enabled=None, on_interference=None):
        self.store = store
        self.native_queue = native_queue
        self.is_enabled = is_enabled
        # Background delivery alpha: opt-in, and switched off for the rest of
        # the session as soon as Apple Music is observed taking focus.
        self.alpha_enabled = alpha_enabled or (lambda: False)
        self.on_interference = on_interference or (lambda reason: None)
        self.alpha_tripped = False
        self.on_status = on_status or (lambda message: None)
        self.on_change = on_change or (lambda: None)
        self.retry_seconds = retry_seconds
        self.max_retry_seconds = max_retry_seconds
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread = None
        self.next_retry = {}
        self.failure_count = {}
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
        self.wake_event.set()

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

    def _wait(self, seconds):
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
            self.on_status(
                'Background delivery paused: ' + str(reason)[:200]
                + ' Requests are still saved. Review the attempt record in the '
                'diagnostics folder before turning it back on in Settings.'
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

    def _deliver_one(self):
        if not self.is_enabled():
            self._wait(2)
            return

        # Durable state survives restarts, crashes and external UIA timeouts.
        # An ambiguous insertion is NEVER retried as a new Add action.
        verifying = self.store.verifying()
        if verifying:
            self._reconcile(verifying[0])
            return

        pending = self.store.pending()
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
                track, first_request=not bool(self.store.queued()),
            )
        except Exception as exc:
            from .native_queue import Delivery
            # Unknown external failure: might have occurred after Add.
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
        self._finish(request_id, track, delivery, released=None)

    def _deliver_background(self, request):
        """Alpha path. Add to Queue only; Play Next is never used.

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
            delivery = self.native_queue.enqueue_background(track, gate)
        except Exception as exc:
            delivery = Delivery(False, type(exc).__name__, uncertain=True)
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
        self._quiet_status(
            request_id, delivery.reason,
            f'Automatic queue request #{request_id} pending; '
            'will retry without interrupting the active game.',
        )
        self._backoff(request_id)
        self._wait(3)
