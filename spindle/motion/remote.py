"""Find an album's official animated cover and cache it.

Lookup order:
1. the local album index (no network at all);
2. the independent artwork service at artwork.m8tec.top, searched by artist
   and album only, with a few careful spelling variants;
3. a fallback through Apple's public iTunes Search API, which identifies
   matching catalog album IDs that the artwork service can then look up.

Every candidate is verified again against the playing release before any
video is downloaded, and only Apple CDN video URLs are accepted. A rate limit
or outage stops the lookup at once and the still cover stays.
"""
from __future__ import annotations

import http.client
import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from . import match as m
from .hls import USER_AGENT, motion_playlist_url

ARTWORK_HOST = 'artwork.m8tec.top'
ITUNES_HOST = 'itunes.apple.com'
SERVICE_CAP = 64 * 1024
ITUNES_CAP = 512 * 1024
JSON_TIMEOUT = 4.5
MAX_ALBUM_ID_LOOKUPS = 4
UNAVAILABLE = (0, 429, 503)


@dataclass(frozen=True)
class MotionQuery:
    title: str
    artist: str
    album: str
    album_artist: str = ''
    quality: str = 'balanced'

    @property
    def release(self) -> str:
        return m.release_key(self.artist, self.album_artist, self.album, self.quality)


@dataclass(frozen=True)
class Outcome:
    video: Path | None
    how: str      # index | service | catalog | none | unavailable | failed | cancelled


def _encode(text: str) -> str:
    return quote(text or '', safe='-_.~')


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith('https://' + req.host + '/'):
            raise urllib.error.HTTPError(newurl, code, 'redirect to another host refused', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SameHostRedirects())


def get_json(host: str, path: str, cancelled: threading.Event) -> tuple[int, dict | None]:
    """GET a small JSON document over HTTPS. Status 0 means no answer."""
    if cancelled.is_set():
        return 0, None
    cap = ITUNES_CAP if host == ITUNES_HOST else SERVICE_CAP
    request = urllib.request.Request(f'https://{host}{path}',
                                     headers={'Accept': 'application/json', 'User-Agent': USER_AGENT})
    try:
        with _opener.open(request, timeout=JSON_TIMEOUT) as response:
            status = response.status
            body = bytearray()
            while True:
                if cancelled.is_set():
                    return 0, None
                chunk = response.read(16384)
                if not chunk:
                    break
                if len(body) + len(chunk) > cap:
                    return status, None
                body += chunk
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return 0, None
    if status != 200:
        return status, None
    try:
        data = json.loads(bytes(body).decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return status, None
    return status, data if isinstance(data, dict) else None


def _text(data: dict, key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ''


def _results(data: dict | None, limit: int) -> list:
    items = data.get('results') if isinstance(data, dict) else None
    return [i for i in items[:limit] if isinstance(i, dict)] if isinstance(items, list) else []


class RemoteSource:
    def __init__(self, cache, index, get=get_json):
        self.cache = cache
        self.index = index
        self.get = get

    # ---------------------------------------------------------------- entry point

    def resolve(self, q: MotionQuery, cancelled: threading.Event, allow_network: bool = True) -> Outcome:
        self._soundtrack_memo = {}
        if not q.artist or not q.album or cancelled.is_set():
            return Outcome(None, 'none')
        indexed = self.index.lookup(q.artist, q.album_artist, q.album, q.quality)
        if indexed:
            return Outcome(indexed, 'index')
        if not allow_network:
            return Outcome(None, 'unavailable')
        for artist, album in self._attempts(q):
            if cancelled.is_set():
                return Outcome(None, 'cancelled')
            status, data = self.get(ARTWORK_HOST, f'/api/v1/artwork/search?artist={_encode(artist)}'
                                                  f'&album={_encode(album)}', cancelled)
            if cancelled.is_set():
                return Outcome(None, 'cancelled')
            if status in UNAVAILABLE:
                return Outcome(None, 'unavailable')
            if not data:
                continue
            video_url = self._verified_video(q, data, cancelled)
            if not video_url:
                continue
            # A broken video will not be repaired by another spelling: stop here.
            return self._download(q, video_url, cancelled, 'service')
        if cancelled.is_set():
            return Outcome(None, 'cancelled')
        return self._through_catalog(q, cancelled)

    def _attempts(self, q: MotionQuery) -> list[tuple[str, str]]:
        attempts: list[tuple[str, str]] = []

        def add(artist, album):
            if not artist or not album:
                return
            key = (m.normalize_name(artist), m.normalize_name(album))
            if all((m.normalize_name(a), m.normalize_name(b)) != key for a, b in attempts):
                attempts.append((artist, album))

        album_artist = q.album_artist or q.artist
        base = m.base_album_query(q.album)
        add(album_artist, q.album)
        add(q.artist, q.album)
        if base:
            add(album_artist, base)
            add(q.artist, base)
        performers = m.artist_keys(q.artist)
        if len(performers) > 1 and len(attempts) < 5:
            add(performers[-1], base or q.album)
        return attempts

    def _verified_video(self, q: MotionQuery, data: dict, cancelled) -> str:
        found_artist, found_album = _text(data, 'artist'), _text(data, 'album')
        if not m.compatible_album_title(q.album, found_album):
            return ''
        if not (m.catalog_artist_matches(q.artist, q.album_artist, found_artist)
                or self._soundtrack_performer(q, found_artist, found_album, cancelled)):
            return ''
        square = _text(data, 'url')
        # Only Apple's own motion-artwork playlists, whatever the service returns.
        return square if motion_playlist_url(square) else ''

    def _download(self, q: MotionQuery, video_url: str, cancelled, how: str) -> Outcome:
        video = self.cache.cache(video_url, q.quality, cancelled)
        if cancelled.is_set():
            return Outcome(None, 'cancelled')
        if not video:
            return Outcome(None, 'failed')
        self.index.remember(q.artist, q.album_artist, q.album, q.quality, video)
        return Outcome(video, how)

    # ---------------------------------------------------------------- verification

    def _soundtrack_performer(self, q: MotionQuery, motion_artist: str, motion_album: str, cancelled) -> bool:
        """A soundtrack's performer may differ from its composer credit, if Apple's catalog says so."""
        memo = getattr(self, '_soundtrack_memo', None)
        key = (m.normalize_name(motion_artist), m.normalize_name(motion_album))
        if memo is not None and key in memo:
            return memo[key]   # the same answer for every spelling tried in one lookup
        verified = self._soundtrack_performer_uncached(q, motion_artist, motion_album, cancelled)
        if memo is not None and not cancelled.is_set():
            memo[key] = verified
        return verified

    def _soundtrack_performer_uncached(self, q: MotionQuery, motion_artist: str, motion_album: str, cancelled) -> bool:
        wanted = m.normalize_name(q.album)
        if (cancelled.is_set() or not q.title or not q.artist or 'soundtrack' not in wanted
                or wanted != m.normalize_name(motion_album)):
            return False
        status, data = self.get(ITUNES_HOST, f'/search?term={_encode(q.album)}&entity=album&country=US&limit=35',
                                cancelled)
        if status != 200:
            return False
        albums = []
        for item in _results(data, 35):
            album_id = item.get('collectionId')
            if (isinstance(album_id, int) and album_id > 0
                    and m.normalize_name(_text(item, 'collectionName')) == wanted
                    and m.normalize_name(_text(item, 'artistName')) == m.normalize_name(motion_artist)):
                albums.append((album_id, _text(item, 'artistName'), _text(item, 'collectionName')))
                if len(albums) >= MAX_ALBUM_ID_LOOKUPS:
                    break
        for album_id, official_artist, official_album in albums:
            if cancelled.is_set():
                return False
            status, tracks = self.get(ITUNES_HOST, f'/lookup?id={album_id}&entity=song&limit=200', cancelled)
            if status != 200:
                continue
            for track in _results(tracks, 200):
                if track.get('collectionId') == album_id and m.verified_soundtrack_track(
                        q.title, q.artist, q.album, official_artist, official_album, album_id,
                        motion_artist, motion_album, _text(track, 'artistName'), _text(track, 'trackName')):
                    return True
        return False

    # ---------------------------------------------------------------- catalog fallback

    def _through_catalog(self, q: MotionQuery, cancelled) -> Outcome:
        """Find matching catalog album IDs, then ask the artwork service about each."""
        candidates: list[tuple[int, int]] = []

        def scan(album: str):
            status, data = self.get(ITUNES_HOST, f'/search?term={_encode(q.artist + " " + album)}'
                                                 '&entity=album&country=US&limit=25', cancelled)
            if status != 200:
                return
            for item in _results(data, 25):
                album_id = item.get('collectionId')
                title = _text(item, 'collectionName')
                if (not isinstance(album_id, int) or album_id <= 0
                        or not m.catalog_artist_matches(q.artist, q.album_artist, _text(item, 'artistName'))
                        or not m.compatible_album_title(q.album, title)):
                    continue
                priority = 0 if m.album_key(q.album) == m.album_key(title) else 1
                if all(c[1] != album_id for c in candidates):
                    candidates.append((priority, album_id))

        scan(q.album)
        base = m.base_album_query(q.album)
        if not candidates and base and not cancelled.is_set():
            scan(base)
        candidates.sort(key=lambda c: c[0])   # stable: exact editions first
        for _, album_id in candidates[:MAX_ALBUM_ID_LOOKUPS]:
            if cancelled.is_set():
                return Outcome(None, 'cancelled')
            public = f'https://music.apple.com/album/{album_id}'
            status, data = self.get(ARTWORK_HOST, f'/api/v1/artwork/url?url={_encode(public)}', cancelled)
            if cancelled.is_set():
                return Outcome(None, 'cancelled')
            if status in UNAVAILABLE:
                return Outcome(None, 'unavailable')
            if not data:
                continue
            video_url = self._verified_video(q, data, cancelled)
            if video_url:
                return self._download(q, video_url, cancelled, 'catalog')
        return Outcome(None, 'none')
