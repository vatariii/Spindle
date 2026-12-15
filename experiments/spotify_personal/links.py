"""Spotify track links and URIs, read locally. Nothing here ever fetches a URL."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

MAX_LINK_CHARS = 2048
_ID = re.compile(r'^[0-9A-Za-z]{22}$')
_LOCALE = re.compile(r'^intl-[a-z]{2}(?:-[a-z]{2})?$', re.IGNORECASE)
_KINDS = ('album', 'playlist', 'artist', 'episode', 'show', 'user', 'audiobook', 'chapter')


class LinkError(ValueError):
    pass


def looks_like_link(text: str) -> bool:
    t = text.strip().lower()
    return t.startswith(('spotify:', 'https://', 'http://', 'open.spotify.com/')) or bool(_ID.match(text.strip()))


def track_id(text: str) -> str:
    """The 22-character track ID in a track link, ``spotify:track:`` URI or bare ID."""
    text = text.strip()
    if not text or len(text) > MAX_LINK_CHARS:
        raise LinkError('Paste a Spotify song link.')
    if _ID.match(text):
        return text
    if text.lower().startswith('spotify:'):
        parts = text.split(':')
        if len(parts) == 3 and parts[1] == 'track' and _ID.match(parts[2]):
            return parts[2]
        raise LinkError(_not_a_song(parts[1] if len(parts) > 1 else ''))
    if text.lower().startswith('open.spotify.com/'):
        text = 'https://' + text
    parts = urlsplit(text)
    if parts.scheme != 'https' or (parts.hostname or '').lower() != 'open.spotify.com' or parts.port:
        raise LinkError('Only open.spotify.com song links are read. Short links are not followed.')
    segments = [s for s in parts.path.split('/') if s]
    if segments and _LOCALE.match(segments[0]):
        segments = segments[1:]
    if len(segments) >= 2 and segments[0] == 'track' and _ID.match(segments[1]) and len(segments) == 2:
        return segments[1]
    raise LinkError(_not_a_song(segments[0] if segments else ''))


def _not_a_song(kind: str) -> str:
    if kind in _KINDS:
        return f'That is a Spotify {kind} link. Paste a link to one song.'
    return 'That is not a Spotify song link.'
