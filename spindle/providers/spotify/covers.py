"""Spotify covers, kept in memory only and shown as delivered.

Spotify's album images are fetched from Spotify's own image host (``i.scdn.co``) when a request or
the current song needs one, and kept in a small in-memory cache for this run. They are never
written to disk, never cropped into another image, never used to look anything up elsewhere and
never sent anywhere. Disconnecting Spotify empties the cache.

Every cache has a generation, unique in this run. Clearing it (disconnect, a new sign-in, a switch
away from Spotify) or stopping it moves to a new one, and a fetch that started under an earlier
generation is thrown away when it lands: it is neither kept nor announced.
"""
from __future__ import annotations

import itertools
import queue
import threading
from collections import OrderedDict
from typing import Callable, Optional

MAX_COVERS = 200
MAX_URLS = 2000

_generations = itertools.count(1)      # shared by every cache, so an old stamp never matches a new one


class SpotifyCovers:
    def __init__(self, fetch: Callable[[str], bytes], on_ready: Optional[Callable[[str], None]] = None):
        self.fetch = fetch
        self.on_ready = on_ready             # called with the track ID, on the fetch thread
        self._urls: OrderedDict = OrderedDict()      # track ID -> image URL
        self._images: OrderedDict = OrderedDict()    # track ID -> bytes
        self._failed: set = set()
        self._pending: set = set()
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._stopped = False
        self._generation = next(_generations)

    @property
    def generation(self) -> int:
        """Changes on every clear and stop; a cover or answer stamped with an earlier one is stale."""
        return self._generation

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
            if url is None or track_id in self._failed or track_id in self._pending or self._stopped:
                return None
            self._pending.add(track_id)
            generation = self._generation
        self._want(track_id, url, generation)
        return None

    def _want(self, track_id: str, url: str, generation: int) -> None:
        self._queue.put((track_id, url, generation))
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name='SpotifyCovers')
                self._thread.start()

    def _run(self) -> None:
        while True:
            track_id, url, generation = self._queue.get()      # one idle daemon thread; stop() ends it
            if track_id is None:
                return
            with self._lock:
                if self._stopped:
                    return
                if generation != self._generation:             # asked for before a clear
                    continue
                if track_id in self._images or track_id in self._failed:
                    self._pending.discard(track_id)
                    continue
            try:
                data = self.fetch(url)
            except Exception:
                data = b''
            with self._lock:
                if self._stopped:
                    return
                if generation != self._generation:             # cleared while it was on its way
                    continue
                self._pending.discard(track_id)
                if not data:
                    self._failed.add(track_id)
                    continue
                self._images[track_id] = data
                while len(self._images) > MAX_COVERS:
                    self._images.popitem(last=False)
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
            self._failed.clear()
            self._pending.clear()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._generation = next(_generations)
            self._urls.clear()
            self._images.clear()
            self._failed.clear()
            self._pending.clear()
        self._queue.put((None, None, None))
