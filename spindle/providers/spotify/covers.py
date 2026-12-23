"""Spotify covers, kept in memory only and shown as delivered.

Spotify's album images are fetched from Spotify's own image host (``i.scdn.co``) when a request or
the current song needs one, and kept in a small in-memory cache for this run. They are never
written to disk, never cropped into another image, never used to look anything up elsewhere and
never sent anywhere. Disconnecting Spotify empties the cache.

Every cache has a generation, unique in this run. Clearing it (disconnect, a new sign-in, a switch
away from Spotify) or stopping it moves to a new one, and a fetch that started under an earlier
generation is thrown away when it lands: it is neither kept nor announced. It does not hold up the
new generation's covers either: those are fetched on a worker of their own.
"""
from __future__ import annotations

import itertools
import queue
import threading
import time
from collections import OrderedDict
from typing import Callable, Optional

MAX_COVERS = 200
MAX_COVER_BYTES = 24 * 1024 * 1024    # all covers together; the oldest go first past this
MAX_URLS = 2000
# A cover that could not be fetched is not asked for again for a while, then may be tried again: a
# 429 or a dropped connection never keeps a song coverless for the rest of the run. Bounded in size.
FAILED_RETRY_SECONDS = 120
MAX_FAILED = 500

_generations = itertools.count(1)      # shared by every cache, so an old stamp never matches a new one


class SpotifyCovers:
    def __init__(self, fetch: Callable[[str], bytes], on_ready: Optional[Callable[[str], None]] = None, *,
                 wait_hint: Optional[Callable[[], float]] = None, clock: Callable[[], float] = time.monotonic):
        self.fetch = fetch
        self.on_ready = on_ready             # called with the track ID, on the fetch thread
        self.wait_hint = wait_hint           # seconds Spotify asked Spindle to wait (a 429), if any
        self.clock = clock
        self._urls: OrderedDict = OrderedDict()      # track ID -> image URL
        self._images: OrderedDict = OrderedDict()    # track ID -> bytes
        self._bytes = 0
        self._failed: OrderedDict = OrderedDict()    # track ID -> clock() before which it is not tried again
        self.fetches = 0                             # counters for diagnostics and stress runs
        self.failures = 0
        self._pending: set = set()
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._busy = False                           # the worker has a fetch out
        self._stopped = False
        self._generation = next(_generations)

    @property
    def generation(self) -> int:
        """Changes on every clear and stop; a cover or answer stamped with an earlier one is stale."""
        return self._generation

    @property
    def stopped(self) -> bool:
        """The account was closed: nothing is fetched or kept any more."""
        return self._stopped

    def remember(self, track_id: str, url: str, generation: Optional[int] = None) -> None:
        """Note where a track's cover is (from a search, link or playback answer). With
        ``generation``, an answer read before the latest clear is ignored."""
        if not track_id or not url:
            return
        with self._lock:
            if self._stopped or (generation is not None and generation != self._generation):
                return
            self._urls[track_id] = url
            self._urls.move_to_end(track_id)
            while len(self._urls) > MAX_URLS:
                self._urls.popitem(last=False)

    def get(self, track_id: str) -> Optional[bytes]:
        """The cover's bytes if already fetched, else None, and a fetch is started when the URL is
        known. Never blocks on the network."""
        with self._lock:
            data = self._images.get(track_id)
            if data is not None:
                self._images.move_to_end(track_id)
                return data
            url = self._urls.get(track_id)
            if url is None or self._failed_now(track_id) or track_id in self._pending or self._stopped:
                return None
            self._pending.add(track_id)
            generation = self._generation
        self._want(track_id, url, generation)
        return None

    def _failed_now(self, track_id: str) -> bool:
        """Under the lock: the cover failed recently and is not to be tried yet."""
        retry_at = self._failed.get(track_id)
        if retry_at is None:
            return False
        if self.clock() >= retry_at:
            del self._failed[track_id]
            return False
        return True

    def _fail(self, track_id: str) -> None:
        """Under the lock: note a failed fetch, for FAILED_RETRY_SECONDS or as long as Spotify asked."""
        wait = FAILED_RETRY_SECONDS
        if self.wait_hint is not None:
            try:
                wait = max(wait, float(self.wait_hint() or 0))
            except Exception:
                pass
        self._failed[track_id] = self.clock() + wait
        self._failed.move_to_end(track_id)
        self.failures += 1
        while len(self._failed) > MAX_FAILED:
            self._failed.popitem(last=False)

    def _keep(self, track_id: str, data: bytes) -> None:
        """Under the lock: keep a cover, within MAX_COVERS and MAX_COVER_BYTES (oldest out first)."""
        old = self._images.pop(track_id, None)
        if old is not None:
            self._bytes -= len(old)
        self._images[track_id] = data
        self._bytes += len(data)
        while self._images and (len(self._images) > MAX_COVERS or self._bytes > MAX_COVER_BYTES):
            _gone, image = self._images.popitem(last=False)
            self._bytes -= len(image)

    def stats(self) -> dict:
        """Sizes and counters, for diagnostics; no track IDs or URLs."""
        with self._lock:
            return {'urls': len(self._urls), 'covers': len(self._images), 'bytes': self._bytes,
                    'failed': len(self._failed), 'pending': len(self._pending), 'fetches': self.fetches,
                    'failures': self.failures}

    def _want(self, track_id: str, url: str, generation: int) -> None:
        with self._lock:
            if self._stopped or generation != self._generation:
                return                                  # cleared since it was asked for
            self._queue.put((track_id, url, generation))
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, args=(self._queue,), daemon=True,
                                                name='SpotifyCovers')
                self._thread.start()

    def _let_go(self) -> None:
        """Under the lock, after a clear: a worker whose fetch is still out finishes it on its own (the
        result is thrown away) and ends; the next cover starts a new one. An idle worker is kept."""
        if self._busy:
            self._queue.put((None, None, None))
            self._queue, self._thread, self._busy = queue.Queue(), None, False

    def _run(self, wanted: queue.Queue) -> None:
        while True:
            track_id, url, generation = wanted.get()    # one idle daemon thread; stop() ends it
            if track_id is None:
                return
            with self._lock:
                if self._stopped:
                    return
                if generation != self._generation:             # asked for before a clear
                    continue
                if track_id in self._images or self._failed_now(track_id):
                    self._pending.discard(track_id)
                    continue
                self.fetches += 1
                self._busy = True
            try:
                data = self.fetch(url)
            except Exception:
                data = b''
            with self._lock:
                if self._stopped:
                    return
                if generation != self._generation:             # cleared while it was on its way
                    continue
                self._busy = False
                self._pending.discard(track_id)
                if not data:
                    self._fail(track_id)
                    continue
                self._keep(track_id, data)
            if self.on_ready is not None:
                try:
                    self.on_ready(track_id)
                except Exception:
                    pass

    def clear(self) -> None:
        """Forget every cover and URL. A fetch still out is discarded when it lands."""
        with self._lock:
            self._generation = next(_generations)
            self._urls.clear()
            self._images.clear()
            self._bytes = 0
            self._failed.clear()
            self._pending.clear()
            self._let_go()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._generation = next(_generations)
            self._urls.clear()
            self._images.clear()
            self._bytes = 0
            self._failed.clear()
            self._pending.clear()
            self._queue.put((None, None, None))
