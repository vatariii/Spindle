"""Strict, offline album identity matching for animated artwork.

An animated cover is shown only when the release it belongs to is the release
that is playing. Matching is deliberately conservative: a different edition, a
similar title or a different artist never shares a cover. No network here.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

APOSTROPHES = {"'", '’', '‘', 'ʼ', '`', '´'}
DASHES = {'-', '‐', '‑', '‒', '–', '—', '―', '−'}
# Latin letters that Unicode does not decompose into a base letter and a mark.
LATIN_SPECIAL = {
    'ß': 'ss', 'æ': 'ae', 'œ': 'oe', 'ø': 'o', 'ł': 'l', 'đ': 'd', 'ð': 'd', 'þ': 'th',
    'ħ': 'h', 'ı': 'i', 'ŀ': 'l', 'ŧ': 't', 'ĸ': 'k', 'ŋ': 'n', 'ĳ': 'ij',
}

# Words that mark a bracketed group or a " - " suffix as an edition qualifier.
EDITION_WORDS = frozenset('''
    deluxe remaster remastered remasters anniversary expanded edition version live single ep bonus
    special collector collectors super platinum mono stereo acoustic instrumental demo demos reissue
    redux extended remix remixes sped slowed explicit clean complete legacy edit 3am tour limited
    director directors standard mix mixes international japan japanese commentary
'''.split())
# Qualifier words that do not tell two releases apart ("Deluxe" == "Deluxe Edition").
FILLER_WORDS = frozenset('edition version the a an and of explicit clean'.split())
CANONICAL = {'remastered': 'remaster', 'remasters': 'remaster', 'collector': 'collectors', 'demos': 'demo',
             'mixes': 'mix', 'remixes': 'remix', 'directors': 'director'}
# Edition words that only repackage the same recordings: a release without any
# edition may stand in for one that has only these (and years or "20th").
PACKAGING_WORDS = frozenset('''
    deluxe remaster anniversary expanded bonus special collectors super platinum reissue complete legacy standard
    limited international japan japanese tour edition version explicit clean 3am
'''.split())
# Album titles that carry an unbracketed edition suffix followed by punctuation,
# e.g. "eternal sunshine deluxe: brighter days ahead" (but not Sade's "Love Deluxe").
PLAIN_SUFFIX = re.compile(r'\s+(?:deluxe|expanded|anniversary edition)\s*(?::|\s-\s|\s–\s|\s—\s)', re.IGNORECASE)
FIRST_ARTIST_SEPARATORS = (',', ';', ' & ', ' / ', ' x ', ' X ', ' feat.', ' feat ', ' ft.', ' ft ', ' featuring ',
                           ' Feat.', ' Ft.', ' with ', ' and ')


def _fold(ch: str) -> str:
    low = ch.lower()
    if low in LATIN_SPECIAL:
        return LATIN_SPECIAL[low]
    if ord(ch) < 0x250:      # Latin: drop accents ("é" -> "e")
        return ''.join(c for c in unicodedata.normalize('NFKD', low) if not unicodedata.combining(c))
    return low


def normalize_name(text: str) -> str:
    """Lowercase, accent-free, punctuation-free words separated by single spaces.

    Apostrophes vanish ("Don't" -> "dont"); "&" and "+" read as "and"; letters
    of other scripts are kept as they are.
    """
    out = []
    for ch in unicodedata.normalize('NFC', text or ''):
        if ch in APOSTROPHES:
            continue
        if ch in '&+':
            out.append(' and ')
            continue
        category = unicodedata.category(ch)
        if category[0] in 'LN':
            out.append(_fold(ch))
        elif category[0] == 'M':
            if not 0x300 <= ord(ch) < 0x370:   # keep marks of other scripts, drop Latin accents
                out.append(ch)
        else:
            out.append(' ')
    return ' '.join(''.join(out).split())


@dataclass(frozen=True)
class AlbumKey:
    base: str
    edition: frozenset = field(default_factory=frozenset)


def _edition_words(normalized_group: str) -> set:
    return {CANONICAL.get(w, w) for w in normalized_group.split() if w not in FILLER_WORDS}


def _is_edition(normalized_group: str) -> bool:
    return any(w in EDITION_WORDS for w in normalized_group.split())


def album_key(album: str) -> AlbumKey:
    """Split an album title into its base title and its edition qualifiers."""
    text = ''.join('-' if ch in DASHES else ch for ch in album or '')
    edition: set = set()
    kept = []
    i = 0
    while i < len(text):
        opener = text[i]
        if opener in '([':
            closer = ')' if opener == '(' else ']'
            end = text.find(closer, i + 1)
            if end != -1:
                inner = text[i + 1:end]
                group = normalize_name(inner)
                if _is_edition(group):
                    edition |= _edition_words(group)
                else:
                    kept.append(f' {inner} ')
                i = end + 1
                continue
        kept.append(opener)
        i += 1
    remaining = ''.join(kept)
    while True:
        dash = remaining.rfind(' - ')
        if dash == -1:
            break
        suffix = normalize_name(remaining[dash + 3:])
        if not _is_edition(suffix):
            break
        edition |= _edition_words(suffix)
        remaining = remaining[:dash]
    return AlbumKey(normalize_name(remaining), frozenset(edition))


def artist_keys(artist: str) -> list[str]:
    """The full credit, then the first listed artist when that differs."""
    full = normalize_name(artist)
    if not full:
        return []
    first = artist
    for separator in FIRST_ARTIST_SEPARATORS:
        at = first.find(separator)
        if at > 0:
            first = first[:at]
    keys = [full]
    lead = normalize_name(first)
    if lead and lead != full:
        keys.append(lead)
    return keys


def base_album_query(album: str) -> str:
    """One fallback search title with a descriptive edition removed, or ''."""
    original = album_key(album)
    if not original.base:
        return ''
    for opener in '([':
        at = album.rfind(opener)
        if at > 0:
            shorter = album[:at].rstrip()
            if shorter and album_key(shorter).base == original.base:
                return shorter
    dash = album.rfind(' - ')
    if dash > 0:
        prefix = album[:dash]
        if album_key(prefix).base == original.base:
            return prefix
    found = PLAIN_SUFFIX.search(album)
    if found and found.start() >= 2:
        return album[:found.start()].strip()
    return ''


def packaging_only(edition) -> bool:
    """An edition that repackages the same recordings (Deluxe, Remastered, 20th Anniversary...).

    Words that change the recordings themselves (Taylor's Version, Live, Remix,
    Acoustic, Instrumental, Sped Up, Demo...) are not packaging.
    """
    return all(w in PACKAGING_WORDS or re.fullmatch(r'\d+(?:st|nd|rd|th)?', w) for w in edition)


def compatible_album_title(requested: str, returned: str) -> bool:
    """True when the returned release is the requested one.

    An edition that only repackages the same recordings may stand in for the
    base title in either direction. Two different explicit editions never
    match, and neither do similar titles or a different recording
    ("1989 (Taylor's Version)" is not "1989"; "Folklore (Live)" is not "Folklore").
    """
    want, got = album_key(requested), album_key(returned)
    if not want.base or not got.base:
        return False
    if want.base == got.base:
        if want.edition == got.edition:
            return True
        if not want.edition:
            return packaging_only(got.edition)
        if not got.edition:
            return packaging_only(want.edition)
        return False
    want_base = base_album_query(requested)
    got_base = base_album_query(returned)
    return ((bool(want_base) and album_key(want_base).base == got.base and not got.edition)
            or (bool(got_base) and album_key(got_base).base == want.base and not want.edition))


def _credits(catalog_artist: str) -> list[str]:
    """The full official credit plus each complete name in it."""
    names = [normalize_name(catalog_artist)]
    part = []
    i = 0
    while i < len(catalog_artist):
        if catalog_artist.startswith(' & ', i) or catalog_artist.startswith(' and ', i):
            step = 3 if catalog_artist.startswith(' & ', i) else 5
        elif catalog_artist[i] in ',;':
            step = 1
        else:
            part.append(catalog_artist[i])
            i += 1
            continue
        names.append(normalize_name(''.join(part)))
        part = []
        i += step
    names.append(normalize_name(''.join(part)))
    return [n for n in names if n]


def catalog_artist_matches(artist: str, album_artist: str, catalog_artist: str) -> bool:
    """The playing artist (or album artist) is one complete name in the official credit."""
    acceptable = artist_keys(artist)
    for key in artist_keys(album_artist):
        if key not in acceptable:
            acceptable.append(key)
    if not acceptable or not catalog_artist:
        return False
    return any(name in acceptable for name in _credits(catalog_artist))


def verified_soundtrack_track(title: str, artist: str, album: str, official_artist: str, official_album: str,
                              official_id: int, motion_artist: str, motion_album: str,
                              track_artist: str, track_title: str) -> bool:
    """Allow a soundtrack performer to differ from the album's composer credit.

    Only when the official catalog lists this exact track, credited to the
    playing performer, on this exact soundtrack edition.
    """
    wanted = normalize_name(album)
    if 'soundtrack' not in wanted or not title or not artist or not official_id:
        return False
    if wanted != normalize_name(official_album) or wanted != normalize_name(motion_album):
        return False
    return (normalize_name(motion_artist) == normalize_name(official_artist)
            and normalize_name(track_artist) == normalize_name(artist)
            and normalize_name(track_title) == normalize_name(title))


def release_key(artist: str, album_artist: str, album: str, quality: str) -> str:
    """A stable in-memory key for one release at one quality."""
    performer = album_artist or artist
    key = album_key(album)
    return '\x1f'.join((normalize_name(performer), key.base, ';'.join(sorted(key.edition)), quality))
