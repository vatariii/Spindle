"""Provider-neutral song matching and the explicit-content policy.

Matching (B4) reuses the text rules in :mod:`spindle.catalog` (``norm``, ``relevance``,
``title_evidence``), which Apple Music has always used, so every provider picks a song the same
way: by how well the request's words fit the title and artist, never by taking the first search
result. A song link names one exact recording and is never replaced by a search.

The content policy (B2) is based on the explicit flag each provider gives a recording. It is not
a check of the lyrics, and a song a provider does not flag can still contain explicit content.
"""
from __future__ import annotations

from .catalog import CatalogError, _markers, relevance, same_song, title_evidence
from .models import Track

# ------------------------------------------------------------------ matching (B4)

# The lowest relevance accepted as a match. A title alone that matches exactly scores 1.12;
# a request that also names the artist scores about 1.1; one extra or misspelt word still clears it.
CONFIDENT = .73
# A different song scoring within this of the best one is a tie: the viewer is asked to add the
# artist instead of Spindle guessing.
TIE_MARGIN = .035
# Lengths a single song plausibly has. Only used to break exact ties (a recording with no length,
# or a 2-hour mix, comes after a normal one); it never makes a weak match acceptable.
PLAUSIBLE_MS = (30_000, 20 * 60_000)


def plausible_length(track: Track) -> bool:
    low, high = PLAUSIBLE_MS
    try:
        return low <= int(track.duration_ms or 0) <= high
    except (TypeError, ValueError):
        return False


def rank(query: str, tracks: list[Track]) -> list[tuple[float, Track]]:
    """(score, track), best first. Ties keep a plausible length first, then the provider's order."""
    scored = [(relevance(query, track), not plausible_length(track), index, track)
              for index, track in enumerate(tracks)]
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [(score, track) for score, _, _, track in scored]


def missing_version(query: str, track: Track) -> str:
    """A version the request names ("live", "acoustic", "remix") that this recording is not, or ''.

    The words are looked for in the title, artist and album, so "Live Your Life" or an album
    called "Acoustic Sessions" counts as naming them.
    """
    asked = _markers(query)
    if not asked:
        return ''
    missing = asked - _markers(f'{track.title} {track.artist} {track.album}')
    return sorted(missing)[0] if missing else ''


def not_confident(link_name: str) -> str:
    return f'I could not confidently match that song. Add the artist or use {link_name}.'


SEVERAL_MATCHED = 'Several songs matched. Please include the artist and title or use a direct song link.'


def choose(query: str, tracks: list[Track], link_name: str = 'an Apple Music song link') -> Track:
    """The one song the request names, or :class:`CatalogError` asking the viewer to be clearer.

    Refused: a best match under :data:`CONFIDENT`; one whose title the request does not name
    (only its artist, for example); a different song within :data:`TIE_MARGIN` of it (two artists
    with a song called "Hello"); and a request naming a version ("live") the best match is not.
    Several recordings of the same title and artist are not a tie; the caller picks among them.
    """
    if not tracks:
        raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
    ranked = rank(query, tracks)
    best_score, top = ranked[0]
    if best_score < CONFIDENT or not title_evidence(query, top):
        raise CatalogError(not_confident(link_name))
    # The strongest *different* song, wherever it is in the list: another copy of the top song
    # in second place must not hide a third song that ties with it.
    rival = next((score for score, track in ranked[1:]
                  if not same_song(track.title, track.artist, top.title, top.artist)), None)
    if rival is not None and rival >= best_score - TIE_MARGIN:
        raise CatalogError(SEVERAL_MATCHED)
    version = missing_version(query, top)
    if version:
        raise CatalogError(_clip(f'I found {top.title} — {top.artist}, but not {"an" if version[0] in "aeiou" else "a"} {version} version. Leave out '
                                 f'"{version}" for that recording, or use {link_name}.'))
    return top


def _clip(text: str, limit: int = 380) -> str:
    """Chat replies stay well under Twitch's 500-character limit, even with long titles."""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


# ------------------------------------------------------------ content policy (B2)

EXPLICIT, CLEAN, UNKNOWN = 'explicit', 'clean', 'unknown'

# Spindle's stored explicitness strings (Apple's trackExplicitness; other providers are mapped to
# them in spindle.providers.session). Anything else, including a missing, misspelt or non-text
# flag, is unknown: never read as clean.
_CLASSES = {'explicit': EXPLICIT, 'cleaned': CLEAN, 'notExplicit': CLEAN}


def content_class(explicitness) -> str:
    """'explicit', 'clean' or 'unknown' for a stored explicitness flag."""
    return _CLASSES.get(explicitness, UNKNOWN) if isinstance(explicitness, str) else UNKNOWN


# Policies. ALLOW is the default and admits everything, as Spindle always has.
ALLOW = 'allow'
NO_EXPLICIT = 'no_explicit'     # refuse songs the provider flags explicit (and unknowns it should have flagged)
CLEAN_ONLY = 'clean_only'       # admit only songs the provider positively marks clean
POLICIES = (ALLOW, NO_EXPLICIT, CLEAN_ONLY)

# Providers whose catalog only ever flags explicit recordings, so "not flagged" is unknown rather
# than clean (Spotify's explicit: false means "no or unknown"). Everywhere else a missing flag is
# missing data and is treated as possibly explicit.
FLAGS_EXPLICIT_ONLY = frozenset({'spotify'})
# Providers whose delivery picks the clean or explicit row itself from the request (Apple Music's
# Add to Queue looks for the clean edition when the request asks for it). Elsewhere the exact
# recording found is the one sent.
VARIANT_CHOSEN_AT_DELIVERY = frozenset({'apple_music'})

_FALSE = ('false', 'no', 'off', '0')
_TRUE = ('true', 'yes', 'on', '1')


def explicit_policy(settings) -> str:
    """The policy in force for a Settings object.

    ``explicit_policy`` (one of :data:`POLICIES`), if Settings has it, wins. Otherwise the
    existing ``allow_explicit`` switch: True (the default) is ALLOW, False is NO_EXPLICIT. A
    value that is neither (a hand-edited settings file) fails closed to NO_EXPLICIT, since a
    content filter should not be turned off by a typo.
    """
    chosen = getattr(settings, 'explicit_policy', None)
    if chosen in POLICIES:
        return chosen
    allow = getattr(settings, 'allow_explicit', True)
    if isinstance(allow, str):
        allow = True if allow.strip().casefold() in _TRUE else False if allow.strip().casefold() in _FALSE else None
    elif isinstance(allow, int) and allow in (0, 1):     # bool is an int
        allow = bool(allow)
    else:
        allow = None
    return ALLOW if allow is True else NO_EXPLICIT


def filters_explicit(settings) -> bool:
    return explicit_policy(settings) != ALLOW


def admission_refusal(track: Track, policy: str, provider: str, service: str,
                      clean_requested: bool = False) -> str | None:
    """A short chat reply refusing this recording under ``policy``, or None to admit it.

    Never substitutes another song: the caller has already preferred a clean recording of the
    same title and artist where the catalog offered one. Used at admission only.
    """
    kind = content_class(track.explicitness)
    name = f'{track.title} — {track.artist}'
    if policy != ALLOW:
        if kind == EXPLICIT:
            return _clip(f'{name} is marked explicit in {service}, and explicit songs are off on this channel. '
                         'Try another song.')
        if kind == UNKNOWN and (policy == CLEAN_ONLY or provider not in FLAGS_EXPLICIT_ONLY):
            if policy == CLEAN_ONLY and provider in FLAGS_EXPLICIT_ONLY:
                return _clip(f'{service} does not mark songs as clean, and this channel only takes songs marked '
                             f'clean, so {name} cannot be requested.')
            return _clip(f'{service} does not say whether {name} is explicit, and this channel only takes songs '
                         'known to be clean. Try another song.')
    if (clean_requested and kind == EXPLICIT and provider not in VARIANT_CHOSEN_AT_DELIVERY):
        # Only the explicit recording turned up, and this provider sends exactly what was found.
        return _clip(f'Only an explicit version of {name} turned up in {service}, so it cannot be requested as '
                     'clean. Try the request without "(clean)" or another song.')
    return None
