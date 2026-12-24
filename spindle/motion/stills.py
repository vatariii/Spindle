"""Small still covers for request rows, by Apple catalog track ID.

Only numeric catalog IDs are sent (to Apple's public iTunes Lookup API); the
images come from Apple's CDN and are kept in a small least-recently-used disk
cache. Used only after the streamer has seen the artwork notice.

Failures are polite: after a rate limit, an error status or no answer at all,
nothing is asked again for a quiet period, and an ID is recorded as having no
cover only when Apple answered properly without one.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

from .hls import apple_cdn_url, fetch_https
from .remote import ITUNES_HOST, get_json

MAX_IDS_PER_LOOKUP = 50
MAX_IMAGE = 2 * 1024 * 1024
SIZE = 300
MISS_TTL = 6 * 3600
QUIET_AFTER_FAILURE = 10 * 60
MAX_MISSES = 2000


def _is_image(data: bytes) -> bool:
    return data[:3] == b'\xff\xd8\xff' or data[:8] == b'\x89PNG\r\n\x1a\n' or data[8:12] == b'WEBP'


def sized(url: str, size: int = SIZE) -> str:
    """Apple artwork URLs carry their size, e.g. .../100x100bb.jpg."""
    return re.sub(r'/\d+x\d+(bb|cc|sr)?\.(jpg|png|webp)$', f'/{size}x{size}bb.jpg', url)


class StillCovers:
    def __init__(self, root: Path, budget_bytes: int = 64 * 1024 * 1024, get=get_json, fetch=fetch_https,
                 clock=time.monotonic):
        self.folder = Path(root) / 'stills'
        self.budget = budget_bytes
        self.get = get
        self.fetch = fetch
        self.clock = clock
        self.quiet_until = 0.0
        self._misses: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def path_for(self, track_id: str) -> Path:
        return self.folder / f'{track_id}.img'

    def cached(self, track_id: str) -> Path | None:
        if not str(track_id).isdigit():
            return None
        # Asked each time a row without a cover is painted. A Path would enter the name in Python's table of
        # shared strings every time; the places of the forgotten ones fill it until it doubles, for good.
        path = os.path.join(self.folder, f'{track_id}.img')
        return Path(path) if os.path.isfile(path) else None

    def resting(self) -> bool:
        return self.clock() < self.quiet_until

    def _miss(self, track_id: str):
        self._misses[track_id] = self.clock()
        self._misses.move_to_end(track_id)
        while len(self._misses) > MAX_MISSES:
            self._misses.popitem(last=False)

    def wanted(self, track_ids) -> list[str]:
        now = self.clock()
        out = []
        for track_id in track_ids:
            track_id = str(track_id or '')
            if (track_id.isdigit() and track_id not in out and not self.cached(track_id)
                    and now - self._misses.get(track_id, -MISS_TTL) >= MISS_TTL):
                out.append(track_id)
        return out

    def fetch_many(self, track_ids, cancelled: threading.Event) -> list[str]:
        """Download covers for these IDs; returns the IDs that now have one."""
        ready = []
        if self.resting():
            return ready
        ids = self.wanted(track_ids)
        for start in range(0, len(ids), MAX_IDS_PER_LOOKUP):
            batch = ids[start:start + MAX_IDS_PER_LOOKUP]
            status, data = self.get(ITUNES_HOST, '/lookup?id=' + ','.join(batch), cancelled)
            if cancelled.is_set():
                break
            results = data.get('results') if isinstance(data, dict) else None
            if status != 200 or not isinstance(results, list):
                # Rate limited, refused, offline or garbled: rest, and record nothing as missing.
                self.quiet_until = self.clock() + QUIET_AFTER_FAILURE
                break
            found = {}
            for item in results[:MAX_IDS_PER_LOOKUP * 2]:
                if not isinstance(item, dict):
                    continue
                track_id = str(item.get('trackId') or '')
                art = item.get('artworkUrl100')
                if track_id in batch and isinstance(art, str):
                    found[track_id] = sized(art)
            for track_id in batch:
                url = found.get(track_id)
                if not url or not apple_cdn_url(url):
                    self._miss(track_id)          # Apple answered and has no usable cover for it
                    continue
                image = self.fetch(url, MAX_IMAGE, cancelled)
                if cancelled.is_set():
                    return ready
                if image is None:
                    self.quiet_until = self.clock() + QUIET_AFTER_FAILURE
                    return ready
                if not _is_image(image):
                    self._miss(track_id)
                    continue
                if self._save(track_id, image):
                    ready.append(track_id)
        if ready:
            self.prune()
        return ready

    def _save(self, track_id: str, image: bytes) -> bool:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            temp = self.folder / f'{track_id}.{threading.get_ident()}.tmp'
            temp.write_bytes(image)
            temp.replace(self.path_for(track_id))
            return True
        except OSError:
            return False

    def prune(self):
        with self._lock:
            try:
                files = [(f, f.stat()) for f in self.folder.glob('*.img')]
            except OSError:
                return
            total = sum(s.st_size for _, s in files)
            for f, s in sorted(files, key=lambda x: x[1].st_mtime):
                if total <= self.budget:
                    break
                try:
                    f.unlink()
                    total -= s.st_size
                except OSError:
                    pass

    def touch(self, track_id: str):
        path = self.cached(track_id)
        if path:
            try:
                path.touch()
            except OSError:
                pass
