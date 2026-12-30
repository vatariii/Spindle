from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


class Said(str):
    """A line for the window's logs that knows whether it may name a song of Spotify's: ``spotify_since``
    is when the work it tells of began (time.perf_counter()), None for every other line. "Disconnect and
    delete" removes such lines by it, those that arrive late included. Behaves as the plain text."""
    spotify_since = None

    def __new__(cls, text: str, spotify_since=None):
        said = super().__new__(cls, text)
        said.spotify_since = spotify_since
        return said


@dataclass(frozen=True)
class Track:
    title: str
    artist: str
    album: str = ''
    duration_ms: int = 0
    track_id: str = ''
    url: str = ''
    playing: bool = False
    source: str = 'Apple Music'
    # Apple catalog trackExplicitness: 'explicit', 'cleaned', 'notExplicit' or ''.
    explicitness: str = ''
    # The requester explicitly asked for the clean version.
    clean_requested: bool = False
    # The provider this track belongs to. Its track_id means nothing to any other provider.
    provider: str = 'apple_music'
    # A song Spotify reports playing: the sign-in id it was read under (never an account identifier),
    # matched against the one a request was taken under. Not part of what makes two tracks equal,
    # and never shown or exported.
    sign_in: str = field(default='', compare=False, repr=False)

    @property
    def formatted(self) -> str:
        return f'{self.artist} — {self.title}'


@dataclass(frozen=True)
class Request:
    id: int
    title: str
    artist: str
    album: str
    duration_ms: int
    track_id: str
    url: str
    viewer_id: str
    viewer_name: str
    status: str
    created_at: str
    explicitness: str = ''
    clean_requested: bool = False
    delivery_phase: str = ''
    last_reason: str = ''
    provider: str = 'apple_music'
    delivery_outcome: str = ''
    observation: str = ''
    checks: int = 0                     # automatic read-only checks of an uncertain add
    updated_at: str = ''
    attempts: int = 0
    adds_refused: int = 0               # of attempts: answered that nothing was added
    # The sending side: Apple Music's delivery path, or for Spotify the sign-in id the request was
    # taken under (spindle.providers.spotify.tokens). Never an account identifier.
    delivery_backend: str = ''
