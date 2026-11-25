"""One background worker that resolves animated covers, one release at a time.

* Serial: at most one lookup runs; a newer track cancels an obsolete lookup.
* Coalescing: asking again for the release already being looked up does not
  start a second lookup; the answer goes to the newest request.
* Memory: answers are remembered (found ones for hours, misses for minutes),
  so moving between songs of one album never repeats a lookup.
* Politeness: after a rate limit or outage the worker stays off the network
  for a few minutes and uses only covers already cached.
* Stale answers are never delivered as current: every answer carries the
  serial of the request it belongs to, and the receiver drops old serials.
"""
from __future__ import annotations

import threading
import time

from .remote import MotionQuery, Outcome

POSITIVE_TTL = 6 * 3600
NEGATIVE_TTL = 15 * 60
QUIET_AFTER_LIMIT = 3 * 60
MAX_REMEMBERED = 512


class MotionResolver:
    def __init__(self, source, deliver, *, positive_ttl=POSITIVE_TTL, negative_ttl=NEGATIVE_TTL,
                 quiet_after_limit=QUIET_AFTER_LIMIT, clock=time.monotonic, on_start=None):
        self.source = source
        self.on_start = on_start          # runs once on the worker thread (cache housekeeping)
        self.deliver = deliver            # deliver(serial, query, outcome) from the worker thread
        self.positive_ttl = positive_ttl
        self.negative_ttl = negative_ttl
        self.quiet_after_limit = quiet_after_limit
        self.clock = clock
        self.lookups = 0                  # completed source lookups, for diagnostics and tests
        self._cv = threading.Condition()
        self._pending: tuple[int, MotionQuery] | None = None
        self._running_release = ''
        self._cancel_running = threading.Event()
        self._memory: dict[str, tuple[float, Outcome]] = {}
        self._quiet_until = 0.0
        self._stop = False
        self._thread = threading.Thread(target=self._run, name='spindle-motion', daemon=True)
        self._thread.start()

    def request(self, serial: int, query: MotionQuery):
        with self._cv:
            if self._running_release and self._running_release != query.release:
                self._cancel_running.set()        # the track moved on: that lookup is obsolete
            self._pending = (serial, query)
            self._cv.notify_all()

    def forget(self):
        with self._cv:
            self._memory.clear()

    def forget_release(self, release: str):
        """Drop one remembered answer (its video turned out to be unplayable)."""
        with self._cv:
            self._memory.pop(release, None)

    def stop(self, timeout: float = 2.0):
        with self._cv:
            self._stop = True
            self._cancel_running.set()
            self._cv.notify_all()
        self._thread.join(timeout)

    @property
    def busy(self) -> bool:
        with self._cv:
            return bool(self._running_release) or self._pending is not None

    def _remembered(self, release: str) -> Outcome | None:
        hit = self._memory.get(release)
        if not hit:
            return None
        at, outcome = hit
        ttl = self.positive_ttl if outcome.video else self.negative_ttl
        if self.clock() - at >= ttl:
            del self._memory[release]
            return None
        if outcome.video and not outcome.video.exists():   # evicted from the cache meanwhile
            del self._memory[release]
            return None
        return outcome

    def _run(self):
        if self.on_start is not None:
            try:
                self.on_start()
            except Exception:
                pass
        while not self._stop:
            try:
                if self._iteration():
                    return
            except Exception:
                # Never let one unexpected error end animated covers for the session.
                with self._cv:
                    self._running_release = ''
                time.sleep(0.5)

    def _iteration(self) -> bool:
        """One request handled. Returns True when the worker should stop."""
        if True:
            with self._cv:
                self._cv.wait_for(lambda: self._stop or self._pending is not None)
                if self._stop:
                    return True
                serial, query = self._pending
                self._pending = None
                remembered = self._remembered(query.release)
                if remembered is None:
                    self._running_release = query.release
                    self._cancel_running = threading.Event()
                    cancel = self._cancel_running
                    allow_network = self.clock() >= self._quiet_until
            if remembered is not None:
                self._safe_deliver(serial, query, remembered)
                return False
            try:
                outcome = self.source.resolve(query, cancel, allow_network)
            except Exception:
                outcome = Outcome(None, 'failed')     # a failing lookup must never take the app down
            with self._cv:
                self._running_release = ''
                self.lookups += 1
                if self._stop:
                    return True
                if cancel.is_set() or outcome.how == 'cancelled':
                    return False                      # obsolete; the newer request is pending
                if outcome.how == 'unavailable':
                    if allow_network:
                        self._quiet_until = self.clock() + self.quiet_after_limit
                else:
                    if len(self._memory) >= MAX_REMEMBERED:
                        self._memory.clear()
                    self._memory[query.release] = (self.clock(), outcome)
                # The same release asked for again while running: answer the newest serial.
                if self._pending and self._pending[1].release == query.release:
                    serial, query = self._pending
                    self._pending = None
            self._safe_deliver(serial, query, outcome)
            return False

    def _safe_deliver(self, serial, query, outcome):
        try:
            self.deliver(serial, query, outcome)
        except Exception:
            pass
