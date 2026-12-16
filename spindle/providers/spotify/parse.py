"""Spotify Web API objects as provider contracts. Anything without the documented shape is refused."""
from __future__ import annotations

import re
from typing import Optional

from ..contracts import Availability, Device, ProviderTrack, Provenance, Rating, SPOTIFY, TrackRef
from .errors import Malformed

_ID = re.compile(r'^[0-9A-Za-z]{22}$')
MAX_TEXT = 300
_IMAGE_HOST = 'https://i.scdn.co/image/'


def _text(value, field: str, required: bool = True) -> str:
    if value is None and not required:
        return ''
    if not isinstance(value, str) or (required and not value.strip()):
        raise Malformed(f'Spotify sent a track without a usable {field}.')
    return value[:MAX_TEXT]


def artwork_url(album, largest: int = 640, smallest: int = 0) -> str:
    """The URL of the album image closest to ``largest`` pixels wide (never smaller than
    ``smallest`` when there is a choice), from Spotify's own image host only, or ''."""
    images = album.get('images') if isinstance(album, dict) else None
    if not isinstance(images, list):
        return ''
    usable = []
    for image in images:
        if not isinstance(image, dict):
            continue
        url, width = image.get('url'), image.get('width')
        if isinstance(url, str) and url.startswith(_IMAGE_HOST) and len(url) < 200:
            usable.append((width if isinstance(width, int) and width > 0 else 0, url))
    if not usable:
        return ''
    fitting = [u for u in usable if u[0] == 0 or smallest <= u[0] <= largest]
    pool = fitting or usable
    return max(pool, key=lambda u: u[0])[1]


def track(obj, provenance: Provenance = Provenance.SEARCH) -> Optional[ProviderTrack]:
    """A track object, or None for something that is not a track (an episode or an ad)."""
    if obj is None:
        return None
    if not isinstance(obj, dict):
        raise Malformed('Spotify sent something that is not a track.')
    if obj.get('type', 'track') != 'track':
        return None
    native_id = obj.get('id')
    if not isinstance(native_id, str) or not _ID.match(native_id):
        if obj.get('is_local'):
            return None                 # a local file in the user's library has no catalog ID
        raise Malformed('Spotify sent a track without a valid ID.')
    artists = obj.get('artists')
    if not isinstance(artists, list) or not artists:
        raise Malformed('Spotify sent a track without artists.')
    names = tuple(_text(a.get('name') if isinstance(a, dict) else None, 'artist name') for a in artists[:10])
    album = obj.get('album') if isinstance(obj.get('album'), dict) else {}
    duration = obj.get('duration_ms')
    duration = duration if isinstance(duration, int) and 0 <= duration < 24 * 3600 * 1000 else 0
    # Spotify's "explicit": true means explicit lyrics; false means "no OR unknown", so false
    # cannot be shown as clean.
    rating = Rating.EXPLICIT if obj.get('explicit') is True else Rating.UNKNOWN
    playable = obj.get('is_playable')
    availability = (Availability.AVAILABLE if playable is True
                    else Availability.UNAVAILABLE if playable is False else Availability.UNKNOWN)
    url = (obj.get('external_urls') or {}).get('spotify', '') if isinstance(obj.get('external_urls'), dict) else ''
    if not (isinstance(url, str) and url.startswith('https://open.spotify.com/')):
        url = f'https://open.spotify.com/track/{native_id}'
    return ProviderTrack(TrackRef(SPOTIFY, native_id), _text(obj.get('name'), 'name'), names,
                         _text(album.get('name'), 'album', required=False), duration, rating, availability,
                         url, provenance, artwork=artwork_url(album))


def device(obj) -> Device:
    if not isinstance(obj, dict) or not isinstance(obj.get('name'), str):
        raise Malformed('Spotify sent a device without a name.')
    native_id = obj.get('id') if isinstance(obj.get('id'), str) else ''
    return Device(native_id, obj['name'][:MAX_TEXT], str(obj.get('type') or '')[:40],
                  active=obj.get('is_active') is True, restricted=obj.get('is_restricted') is True)


def uri(ref: TrackRef) -> str:
    if ref.provider != SPOTIFY or not _ID.match(ref.native_id):
        raise ValueError(f'{ref} is not a Spotify track.')
    return f'spotify:track:{ref.native_id}'
