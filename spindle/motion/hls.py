"""Finite, unencrypted HLS retrieval from Apple's CDN into a bounded local cache.

Each animated cover is stored as one complete local video file, so playback
never depends on the network and loops cleanly:

* byte-range playlists (one fragmented MP4 described by ranges) download that
  single MP4;
* fragmented-MP4 segment playlists join the init segment and every fragment
  into one MP4 (a valid fragmented MP4);
* MPEG-TS segment playlists join the segments into one .ts stream.

Only HTTPS URLs on apple.com or mzstatic.com are ever requested, redirects
included. Live, encrypted, oversized, truncated or malformed renditions are
refused. Downloads stream straight to disk (no whole-file copies in memory),
have an overall deadline and a minimum speed, and stop promptly when
cancelled. The cache has a total size budget and evicts the least recently
used covers, never the one that is playing.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .. import __version__

MAX_MANIFEST = 256 * 1024
MAX_SEGMENT = 20 * 1024 * 1024
MAX_ALBUM = 100 * 1024 * 1024
MAX_SEGMENTS = 128
MIN_VIDEO_BYTES = 4096
TRUSTED_DOMAINS = ('apple.com', 'mzstatic.com')
# Pixel caps. 'tiny', 'small' and 'medium' are Smart's choices for covers shown
# small; 'balanced' and 'maximum' are also user choices.
QUALITY_LIMIT = {'tiny': 360, 'small': 486, 'medium': 768, 'balanced': 1080, 'maximum': 2160}
USER_AGENT = f'Spindle/{__version__} (animated album artwork)'
CDN_TIMEOUT = 7.0          # one socket operation
DOWNLOAD_DEADLINE = 90.0   # one whole file, however it trickles in
MIN_RATE = 32 * 1024       # bytes per second, judged after the first 10 seconds
CHUNK = 64 * 1024


def trusted_host(host: str) -> bool:
    host = (host or '').lower().rstrip('.')
    return any(host == d or host.endswith('.' + d) for d in TRUSTED_DOMAINS)


def apple_cdn_url(url: str) -> bool:
    """An HTTPS URL on Apple's own domains: plain ASCII, no credentials, port or odd host syntax."""
    if not isinstance(url, str) or not 12 <= len(url) <= 4096 or not url.startswith('https://'):
        return False
    if any(ord(c) <= 0x20 or ord(c) >= 0x7f for c in url):
        return False   # control characters, spaces and non-ASCII never appear in Apple's URLs
    authority = url[8:].split('/', 1)[0].split('?', 1)[0].split('#', 1)[0]
    if not authority or any(c in authority for c in '@:\\%'):
        return False
    return trusted_host(authority)


def motion_playlist_url(url: str) -> bool:
    """The artwork service may only point at Apple's motion-artwork playlists."""
    if not apple_cdn_url(url):
        return False
    parts = urlsplit(url)
    host = (parts.hostname or '').rstrip('.')
    return (host == 'itunes.apple.com' or host.endswith('.itunes.apple.com')) and parts.path.endswith('.m3u8')


def absolute_url(base: str, child: str) -> str | None:
    """Resolve a playlist entry against its playlist, staying on Apple's CDN."""
    child = (child or '').strip()
    if not child or '\r' in child or '\n' in child:
        return None
    if child.startswith('https://'):
        return child if apple_cdn_url(child) else None
    if child.startswith('//'):
        return 'https:' + child if apple_cdn_url('https:' + child) else None
    if ':' in child.split('/', 1)[0]:
        return None   # any other scheme (http:, file:, data:)
    origin_end = base.find('/', 8)
    if origin_end == -1:
        return None
    if child.startswith('/'):
        joined = base[:origin_end] + child
    else:
        path = re.split(r'[?#]', base, maxsplit=1)[0]
        slash = path.rfind('/')
        if slash < origin_end:
            return None
        joined = path[:slash + 1] + child
    if '/../' in joined or '/./' in joined or joined.endswith('/..'):
        return None
    return joined if apple_cdn_url(joined) else None


def _lines(text: str) -> list[str]:
    return [line.rstrip('\r') for line in text.split('\n')]


def _attribute(tag: str, name: str) -> str | None:
    match = re.search(rf'(?:^|[:,]){name}=("([^"]*)"|[^,]*)', tag)
    if not match:
        return None
    return match.group(2) if match.group(2) is not None else match.group(1)


def choose_media_playlists(master: str, url: str, quality: str) -> list[str]:
    """Full-motion renditions that fit the quality cap, best first.

    I-frame (trick-play) streams are never used: they hold sparse key frames,
    not continuous motion. H.264 is preferred at equal size; HEVC is allowed
    only at maximum quality. If nothing fits the cap, the smallest full-motion
    rendition is used rather than no motion at all.
    """
    limit = QUALITY_LIMIT.get(quality, 1080)
    rows = _lines(master)
    variants = []
    for i, line in enumerate(rows[:-1]):
        if not line.startswith('#EXT-X-STREAM-INF:'):
            continue
        codecs = _attribute(line, 'CODECS') or ''
        h264, hevc = 'avc1.' in codecs, ('hvc1.' in codecs or 'hev1.' in codecs)
        if not h264 and not (quality == 'maximum' and hevc):
            continue
        target = absolute_url(url, rows[i + 1])
        size = re.match(r'(\d+)x(\d+)$', _attribute(line, 'RESOLUTION') or '')
        if not target or not size:
            continue
        width, height = int(size.group(1)), int(size.group(2))
        if width <= 0 or height <= 0:
            continue
        bandwidth = _attribute(line, 'BANDWIDTH') or ''
        variants.append((width * height, max(width, height), h264, int(bandwidth) if bandwidth.isdigit() else 0, target))
    fitting = [v for v in variants if v[1] <= limit]
    if not fitting and variants:
        smallest = min(v[0] for v in variants)
        fitting = [v for v in variants if v[0] == smallest]
    fitting.sort(key=lambda v: (-v[0], not v[2], -v[3]))
    ordered = []
    for *_, target in fitting:
        if target not in ordered:
            ordered.append(target)
    return ordered


# ------------------------------------------------------------------ network

class _AppleOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not apple_cdn_url(newurl):
            raise urllib.error.HTTPError(newurl, code, 'redirect left Apple CDN', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_AppleOnlyRedirects())
NETWORK_ERRORS = (OSError, ValueError, urllib.error.URLError, http.client.HTTPException)


def stream_https(url: str, cap: int, sink, cancelled: threading.Event, deadline: float = DOWNLOAD_DEADLINE) -> int | None:
    """GET an Apple CDN URL, passing chunks to sink(bytes). Returns the byte count, or None.

    Refuses bodies over `cap`, bodies shorter than their declared length, and
    transfers that outlive the deadline or fall below a minimum speed. Cancel
    is checked on every receive.
    """
    if not apple_cdn_url(url) or cancelled.is_set():
        return None
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    started = time.monotonic()
    try:
        with _opener.open(request, timeout=CDN_TIMEOUT) as response:
            if response.status != 200 or not apple_cdn_url(response.geturl()):
                return None
            declared = response.headers.get('Content-Length')
            expected = int(declared) if declared and declared.isdigit() else None
            if expected is not None and expected > cap:
                return None
            total = 0
            while True:
                if cancelled.is_set():
                    return None
                elapsed = time.monotonic() - started
                if elapsed > deadline or (elapsed > 10 and total / elapsed < MIN_RATE):
                    return None
                chunk = response.read1(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    return None
                sink(chunk)
            if expected is not None and total != expected:
                return None   # the connection closed early: a truncated file is never kept
            return total
    except NETWORK_ERRORS:
        return None


def fetch_https(url: str, cap: int, cancelled: threading.Event) -> bytes | None:
    """GET a small Apple CDN resource (a playlist) into memory."""
    parts = []
    size = stream_https(url, cap, parts.append, cancelled, deadline=20.0)
    return b''.join(parts) if size is not None else None


# ------------------------------------------------------------------ validating media

def mp4_well_formed(path: Path) -> bool:
    """Top-level ISO BMFF boxes start with ftyp and add up exactly to the file length."""
    try:
        size = path.stat().st_size
        if size < MIN_VIDEO_BYTES:
            return False
        with open(path, 'rb') as f:
            offset, first, seen = 0, True, set()
            while offset < size:
                f.seek(offset)
                header = f.read(16)
                if len(header) < 8:
                    return False
                box = int.from_bytes(header[:4], 'big')
                kind = header[4:8]
                if first and kind != b'ftyp':
                    return False
                first = False
                if box == 1:
                    if len(header) < 16:
                        return False
                    box = int.from_bytes(header[8:16], 'big')
                    if box < 16:
                        return False
                elif box == 0:
                    box = size - offset
                elif box < 8:
                    return False
                seen.add(kind)
                offset += box
            return offset == size and (b'moov' in seen or b'moof' in seen)
    except OSError:
        return False


def ts_well_formed(path: Path) -> bool:
    """MPEG-TS: whole 188-byte packets, each starting with the sync byte (sampled)."""
    try:
        size = path.stat().st_size
        if size < MIN_VIDEO_BYTES or size % 188:
            return False
        with open(path, 'rb') as f:
            for packet in range(0, size // 188, 16):
                f.seek(packet * 188)
                if f.read(1) != b'\x47':
                    return False
        return True
    except OSError:
        return False


def _extension(url: str) -> str:
    path = urlsplit(url).path.lower()
    for ext in ('.mp4', '.m4s', '.m4v', '.ts', '.aac'):
        if path.endswith(ext):
            return ext
    return ''


def _finite_and_clear(media: str) -> bool:
    return (media.lstrip('﻿').startswith('#EXTM3U') and '#EXT-X-ENDLIST' in media
            and '#EXT-X-KEY:' not in media and '#EXT-X-SESSION-KEY:' not in media
            and '#EXT-X-STREAM-INF:' not in media)


def build_single_mp4(media: str, playlist_url: str, download, cancelled, out: Path) -> bool:
    """A byte-range playlist over one complete MP4: download that one file to `out`."""
    if not _finite_and_clear(media) or '#EXT-X-BYTERANGE:' not in media:
        return False
    source = None
    segments = 0
    range_end = 0
    for row in _lines(media):
        if row.startswith('#EXT-X-MAP:'):
            full = absolute_url(playlist_url, _attribute(row, 'URI') or '')
            if not full or (source and source != full):
                return False
            source = full
        elif row.startswith('#EXT-X-BYTERANGE:'):
            spec = row.split(':', 1)[1].strip()
            length, _, start = spec.partition('@')
            if not length.isdigit() or (start and not start.isdigit()):
                return False
            begin = int(start) if start else range_end
            if int(length) == 0 or begin + int(length) > MAX_ALBUM:
                return False   # over budget: try a smaller rendition before downloading
            range_end = max(range_end, begin + int(length))
        elif row and not row.startswith('#'):
            full = absolute_url(playlist_url, row)
            if not full or (source and source != full):
                return False
            source = full
            segments += 1
    if not source or not 1 <= segments <= MAX_SEGMENTS or _extension(source) not in ('.mp4', '.m4v'):
        return False
    with open(out, 'wb') as f:
        size = download(source, MAX_ALBUM, f.write, cancelled)
    if size is None or size < range_end:   # the playlist's ranges must all be present
        return False
    return mp4_well_formed(out)


def build_joined(media: str, playlist_url: str, download, cancelled, out_dir: Path) -> Path | None:
    """A segment playlist: join init + segments into one local file in out_dir."""
    if not _finite_and_clear(media) or '#EXT-X-BYTERANGE:' in media:
        return None
    plan: list[str] = []
    init_seen = False
    kinds = set()
    for row in _lines(media):
        if row.startswith('#EXT-X-MAP:'):
            if init_seen or plan:
                return None   # one init segment, before any media segment
            full = absolute_url(playlist_url, _attribute(row, 'URI') or '')
            if not full:
                return None
            init_seen = True
            plan.append(full)
        elif row.startswith('#'):
            if 'URI=' in row:
                return None   # never follow unknown tags that reference other resources
        elif row.strip():
            remote = absolute_url(playlist_url, row)
            if not remote:
                return None
            kinds.add('ts' if _extension(remote) == '.ts' else 'mp4')
            plan.append(remote)
    segments = len(plan) - (1 if init_seen else 0)
    if not segments or segments > MAX_SEGMENTS or len(kinds) != 1:
        return None
    kind = kinds.pop()
    if (kind == 'mp4') != init_seen:
        return None
    out = out_dir / ('artwork.mp4' if kind == 'mp4' else 'artwork.ts')
    total = 0
    with open(out, 'wb') as f:
        for remote in plan:
            if cancelled.is_set():
                return None
            size = download(remote, min(MAX_SEGMENT, MAX_ALBUM - total), f.write, cancelled)
            if size is None:
                return None
            total += size
    ok = mp4_well_formed(out) if kind == 'mp4' else ts_well_formed(out)
    return out if ok else None


# ------------------------------------------------------------------ the cache

COMPLETE = '.complete'
USED = '.used'
VIDEO_NAMES = ('artwork.mp4', 'artwork.ts')


def _as_download(fetch):
    """Adapt a bytes-returning fetch(url, cap, cancelled) to download(url, cap, sink, cancelled)."""
    def download(url, cap, sink, cancelled):
        data = fetch(url, cap, cancelled)
        if data is None or len(data) > cap:
            return None
        sink(data)
        return len(data)
    return download


class MotionCache:
    """Complete local covers under `root/videos`, kept within a size budget."""

    def __init__(self, root: Path, budget_bytes: int, fetch=fetch_https, download=None):
        self.root = Path(root)
        self.videos = self.root / 'videos'
        self.budget = int(budget_bytes)
        self.fetch = fetch
        self.download = download or (stream_https if fetch is fetch_https else _as_download(fetch))
        self.pinned: set[Path] = set()     # entries in use by the player: never evicted
        self._lock = threading.Lock()

    def entry_for(self, url: str) -> Path:
        return self.videos / hashlib.sha256(url.encode('utf-8')).hexdigest()[:24]

    @staticmethod
    def video_in(entry: Path) -> Path | None:
        if not (entry / COMPLETE).is_file():
            return None
        for name in VIDEO_NAMES:
            path = entry / name
            if path.is_file() and path.stat().st_size >= MIN_VIDEO_BYTES:
                return path
        return None

    def contains(self, path: Path) -> bool:
        """The path is a complete video inside this cache (never anywhere else)."""
        try:
            resolved = Path(path).resolve()
            root = self.videos.resolve()
        except OSError:
            return False
        if root not in resolved.parents or resolved.parent.parent != root:
            return False
        return resolved.name in VIDEO_NAMES and self.video_in(resolved.parent) == resolved.parent / resolved.name

    def touch(self, path: Path):
        try:
            (Path(path).parent / USED).write_text(str(time.time()), encoding='ascii')
        except OSError:
            pass

    def pin(self, path: Path | None):
        self.pinned = {Path(path).parent} if path else set()

    def discard(self, path: Path):
        """Forget a cover that turned out to be unplayable, so it is fetched again next time."""
        entry = Path(path).parent
        if self.contains(path):
            with self._lock:
                self.pinned.discard(entry)
                shutil.rmtree(entry, ignore_errors=True)

    def cache(self, playlist_url: str, quality: str, cancelled: threading.Event) -> Path | None:
        """Download one cover completely, or return the copy already cached."""
        if not apple_cdn_url(playlist_url):
            return None
        entry = self.entry_for(playlist_url + '|' + quality)
        with self._lock:
            ready = self.video_in(entry)
        if ready:
            self.touch(ready)
            return ready
        building = entry.with_name(f'{entry.name}-building-{os.getpid()}-{threading.get_ident()}')
        try:   # an unwritable or full cache is found out before anything is downloaded
            shutil.rmtree(building, ignore_errors=True)
            building.mkdir(parents=True)
            (building / USED).write_text(str(time.time()), encoding='ascii')
        except OSError:
            shutil.rmtree(building, ignore_errors=True)
            return None
        try:
            master = self.fetch(playlist_url, MAX_MANIFEST, cancelled)
            if not master:
                return None
            text = master.decode('utf-8', 'replace')
            candidates = (choose_media_playlists(text, playlist_url, quality)
                          if '#EXT-X-STREAM-INF:' in text else [playlist_url])
            for media_url in candidates:
                if cancelled.is_set():
                    return None
                if media_url == playlist_url:
                    media = text
                else:
                    body = self.fetch(media_url, MAX_MANIFEST, cancelled)
                    if not body:
                        continue
                    media = body.decode('utf-8', 'replace')
                for name in VIDEO_NAMES:
                    (building / name).unlink(missing_ok=True)
                video = None
                if build_single_mp4(media, media_url, self.download, cancelled, building / 'artwork.mp4'):
                    video = building / 'artwork.mp4'
                elif '#EXT-X-BYTERANGE:' not in media:
                    video = build_joined(media, media_url, self.download, cancelled, building)
                if video is None or cancelled.is_set():
                    continue
                path = self._commit(entry, building, video.name)
                if path:
                    self.prune(protect={entry})
                return path
            return None
        finally:
            shutil.rmtree(building, ignore_errors=True)

    def _commit(self, entry: Path, building: Path, name: str) -> Path | None:
        try:
            (building / COMPLETE).write_text('1', encoding='ascii')
            with self._lock:
                shutil.rmtree(entry, ignore_errors=True)
                for attempt in range(3):   # antivirus can hold a new file open for a moment
                    try:
                        building.rename(entry)
                        return entry / name
                    except OSError:
                        if attempt == 2:
                            raise
                        time.sleep(0.2)
        except OSError:
            return None

    def _entries(self):
        try:
            return [p for p in self.videos.iterdir() if p.is_dir()]
        except OSError:
            return []

    @staticmethod
    def _size(entry: Path) -> int:
        try:
            return sum(f.stat().st_size for f in entry.iterdir() if f.is_file())
        except OSError:
            return 0

    @staticmethod
    def _last_used(entry: Path) -> float:
        for marker in (USED, COMPLETE):
            try:
                return (entry / marker).stat().st_mtime
            except OSError:
                continue
        return 0.0

    def total_bytes(self) -> int:
        return sum(self._size(e) for e in self._entries())

    def prune(self, protect=()):
        """Remove abandoned partial downloads, then least recently used covers over budget."""
        protect = {Path(p) for p in protect} | set(self.pinned)
        with self._lock:
            entries = self._entries()
            day_ago = time.time() - 86400
            for entry in list(entries):
                if '-building-' in entry.name:
                    try:
                        old = entry.stat().st_mtime < day_ago
                    except OSError:
                        old = True
                    if old:
                        shutil.rmtree(entry, ignore_errors=True)
                    entries.remove(entry)
                elif not (entry / COMPLETE).is_file() and entry not in protect:
                    shutil.rmtree(entry, ignore_errors=True)
                    entries.remove(entry)
            total = sum(self._size(e) for e in entries)
            for entry in sorted(entries, key=self._last_used):
                if total <= self.budget:
                    break
                if entry in protect:
                    continue
                before = self._size(entry)
                shutil.rmtree(entry, ignore_errors=True)
                total -= before - (self._size(entry) if entry.exists() else 0)   # a file held open stays counted

    def clear(self):
        with self._lock:
            for entry in self._entries():
                if entry not in self.pinned:
                    shutil.rmtree(entry, ignore_errors=True)
