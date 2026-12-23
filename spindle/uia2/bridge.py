"""Dedicated COM worker for the background delivery alpha.

All alpha UIA calls run on one daemon thread that initializes COM as a
multithreaded apartment and owns the only ``Uia2Client``. Calls are strictly
serialized.

Timeouts: a COM call cannot be cancelled reliably. When a call times out, the
attempt's stop flag is set (it is checked before every write), the caller gets
an uncertain result, and the bridge refuses new work until the running call
actually returns. No replacement worker is ever started while one may still be
inside Apple Music.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
from concurrent.futures import CancelledError, Future, TimeoutError as FutureTimeout
from datetime import datetime
from pathlib import Path

from ..models import Track
from ..native_queue import Delivery

DELIVER_TIMEOUT = 45.0
VERIFY_TIMEOUT = 20.0
KEEP_RECORDS = 60
CLOSING = 'Spindle is closing; nothing was sent to Apple Music.'
NOT_CHECKED = 'Spindle is closing; Playing Next was not checked.'


def attempt_record_sink(folder: Path):
    """Write one JSON record per attempt, keeping the most recent files only.

    Records hold timings, milestones, queue snapshots, the requested song and
    focus observations. They contain no viewer names, tokens or window titles.
    """
    def sink(record: dict):
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        path = folder / f'background-attempt-{stamp}.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding='utf-8')
        tmp.replace(path)
        files = sorted(folder.glob('background-attempt-*.json'))
        for old in files[:-KEEP_RECORDS]:
            try:
                old.unlink()
            except OSError:
                pass
    return sink


class Uia2Bridge:
    def __init__(self, backend_factory=None, record_sink=None,
                 deliver_timeout=DELIVER_TIMEOUT, verify_timeout=VERIFY_TIMEOUT):
        self.backend_factory = backend_factory
        self.record_sink = record_sink
        self.deliver_timeout = deliver_timeout
        self.verify_timeout = verify_timeout
        self.tasks: queue.Queue = queue.Queue()
        self.worker = None
        self.lock = threading.Lock()
        self._state = threading.Lock()
        self._busy = False
        self._stuck = False  # a timed-out call is still running
        self._closed = False

    # ------------------------------------------------------------- worker

    def _default_backend(self):
        from .backend import Uia2Backend
        from .session import Uia2Client
        return Uia2Backend(Uia2Client(), record_sink=self.record_sink)

    def _run(self):
        backend, startup_error = None, ''
        try:
            if self.backend_factory is not None:
                backend = self.backend_factory()
            else:
                from .session import com_initialize_mta
                com_initialize_mta()
                backend = self._default_backend()
        except Exception as exc:
            startup_error = f'Background delivery could not start: {type(exc).__name__}: {str(exc)[:200]}'
        while True:
            kind, track, gate, stop, future, position = self.tasks.get()
            if future is None:
                return                  # shutdown()
            if not future.set_running_or_notify_cancel():
                continue                # cancelled before it started: nothing was sent for it
            with self._state:
                self._busy = True
            look = kind == 'inspect'    # a look that could not be made says nothing about the queue
            try:
                if backend is None:
                    result = Delivery(False, startup_error, uncertain=look)
                elif look:
                    result = backend.inspect_queue(track, stop)
                else:
                    result = backend.deliver(track, gate, stop, position)
            except Exception as exc:
                result = Delivery(False, f'{type(exc).__name__}: {str(exc)[:200]}', uncertain=look)
            finally:
                with self._state:
                    self._busy = False
                    self._stuck = False
            if not future.done():
                future.set_result(result)

    def _ensure_worker(self):
        with self.lock:
            if self.worker is None and not self._closed:
                if self.backend_factory is None and sys.platform != 'win32':
                    return False
                self.worker = threading.Thread(target=self._run, daemon=True, name='SpindleBackgroundUIA')
                self.worker.start()
        return True

    def _put(self, *task) -> bool:
        """Queue one call for the worker; False when Spindle is closing."""
        with self.lock:
            if self._closed:
                return False
            self.tasks.put(task)
            return True

    def shutdown(self):
        """Cancel calls that have not started and let the worker thread end once the running one returns.
        That one is left alone, so what it did is still recorded. Nothing new is accepted. Never waits,
        and may be called again."""
        with self.lock:
            if self._closed:
                return
            self._closed = True
            while True:
                try:
                    future = self.tasks.get_nowait()[4]
                except queue.Empty:
                    break
                future.cancel()
            self.tasks.put((None,) * 6)

    # ------------------------------------------------------------- public

    @property
    def stuck(self) -> bool:
        with self._state:
            return self._stuck

    def _mark_stuck_if_running(self):
        with self._state:
            if self._busy:
                self._stuck = True

    def deliver(self, track: Track, gate, position: str = 'end') -> Delivery:
        if not self._ensure_worker():
            return Delivery(False, 'Background delivery is only available on Windows.')
        if self.stuck:
            return Delivery(False, 'A previous Apple Music call has not finished yet; this request will wait.')
        stop = threading.Event()
        future = Future()
        if not self._put('deliver', track, gate, stop, future, position):
            return Delivery(False, CLOSING)
        try:
            return future.result(timeout=self.deliver_timeout)
        except CancelledError:
            return Delivery(False, CLOSING)     # it never started
        except FutureTimeout:
            stop.set()  # checked before every write, even if the task has not started
            self._mark_stuck_if_running()
            return Delivery(False, 'Apple Music did not respond in time. If the song was sent, Spindle '
                            'will only check for it and never add it again.', uncertain=True)

    def check_present(self, track: Track) -> Delivery:
        """Guarded look at Playing Next (may open and close the panel).

        verified=True: the song is there. uncertain=True: could not tell.
        """
        if not self._ensure_worker():
            return Delivery(False, 'Background delivery is only available on Windows.', uncertain=True)
        if self.stuck:
            return Delivery(False, 'A previous Apple Music call has not finished yet.', uncertain=True)
        stop = threading.Event()
        future = Future()
        if not self._put('inspect', track, None, stop, future, None):
            return Delivery(False, NOT_CHECKED, uncertain=True)
        try:
            return future.result(timeout=self.verify_timeout)
        except CancelledError:
            return Delivery(False, NOT_CHECKED, uncertain=True)
        except FutureTimeout:
            stop.set()
            self._mark_stuck_if_running()
            return Delivery(False, 'Apple Music did not respond while checking Playing Next.', uncertain=True)
