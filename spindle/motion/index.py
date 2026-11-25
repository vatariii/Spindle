"""A persistent album index: replaying an album shows its cover with no lookup.

Each entry maps one release (performer, album title as Windows reports it,
quality) to a complete video inside the motion cache. Entries are validated
on every read and can never point outside the cache.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

INDEX_VERSION = 1


def _canonical(text: str) -> str:
    # Stable across tracks of one album: ASCII case and whitespace only; other
    # characters are kept exactly, with no locale-dependent folding.
    return ' '.join(''.join(c.lower() if c.isascii() else c for c in (text or '')
                            if c not in '\r\n\0').split())


def identity(artist: str, album_artist: str, album: str, quality: str) -> str:
    return '|'.join(('spindle-motion-v1', _canonical(album_artist or artist), _canonical(album), quality))


class AlbumIndex:
    def __init__(self, cache):
        self.cache = cache
        self.folder = Path(cache.root) / 'albums'
        self._lock = threading.Lock()

    def _file(self, key: str) -> Path:
        return self.folder / (hashlib.sha256(key.encode('utf-8')).hexdigest()[:24] + '.json')

    def lookup(self, artist: str, album_artist: str, album: str, quality: str) -> Path | None:
        if not album or not (artist or album_artist):
            return None
        key = identity(artist, album_artist, album, quality)
        with self._lock:
            try:
                record = json.loads(self._file(key).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return None
        if not isinstance(record, dict) or record.get('v') != INDEX_VERSION or record.get('key') != key:
            return None
        relative = record.get('video')
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
            return None
        path = self.cache.videos / relative
        if not self.cache.contains(path):
            return None
        self.cache.touch(path)
        return path

    def remember(self, artist: str, album_artist: str, album: str, quality: str, video: Path) -> bool:
        if not album or not (artist or album_artist) or not self.cache.contains(video):
            return False
        key = identity(artist, album_artist, album, quality)
        relative = Path(video).resolve().relative_to(self.cache.videos.resolve()).as_posix()
        target = self._file(key)
        with self._lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                temp = target.with_suffix('.tmp')
                temp.write_text(json.dumps({'v': INDEX_VERSION, 'key': key, 'video': relative}), encoding='utf-8')
                temp.replace(target)
                return True
            except OSError:
                return False
