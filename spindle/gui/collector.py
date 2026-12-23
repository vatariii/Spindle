"""Where Python's garbage collector runs: on the interface thread, between two events.

Left alone it runs on whichever thread happens to allocate, most often the album palette's worker, and at
any moment, also while Qt is in the middle of deleting something. PySide 6.12 is not safe then: when a
dialog whose layouts are nested is deleted, a layout for a moment still refers to a child that is already
freed, and a collection that starts at that moment ends the process with an access violation. A widget that
only a dead reference cycle still holds would also be destroyed on that thread.

Python's own counts and limits decide when, so a quiet app is not made to collect. Only the place changes, and
a full collection comes when it is due, without Python's extra wait for enough new objects.
(A collection stops every thread wherever it runs, so the interface never had that time for itself.)
"""
from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

EVERY_MS = 1000


class Collector(QObject):
    """Turns automatic collection off, and collects from a timer of the interface thread instead."""

    def __init__(self, parent: QObject | None = None, *, every: int = EVERY_MS):
        super().__init__(parent)
        self._was_on = gc.isenabled()
        gc.disable()
        self._timer = QTimer(self, interval=every)
        self._timer.timeout.connect(self.look)
        self._timer.start()

    def look(self) -> None:
        """Collect the oldest generation that is due, and the younger ones with it, as Python would have."""
        counts, limits = gc.get_count(), gc.get_threshold()
        if not limits[0] or counts[0] <= limits[0]:     # a limit of 0 is Python's "never"
            return
        for generation in (2, 1, 0):
            if counts[generation] > limits[generation]:
                gc.collect(generation)
                return

    def stop(self) -> None:
        self._timer.stop()
        if self._was_on:
            gc.enable()


def install(app) -> Collector:
    """For the life of the app (launch() does this once, before the first window and the first worker)."""
    return Collector(app)
