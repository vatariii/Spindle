"""Pure matching and verification rules for the background delivery alpha.

Nothing here touches Windows; every decision that authorizes a queue write is
a plain function with unit tests.

Normalization is deliberately conservative: Unicode NFKC, case folding,
typographic quotes mapped to ASCII, and runs of whitespace collapsed. Matching
is exact equality after that. Punctuation is NOT stripped, so "Kill Bill" and
"Kill Bill (Live)" never match. Between credited artists, "&" (Apple's
catalog) and "," (the Apple Music app) are the same. A card's or queue row's
accessible name may name only the lead artist (Apple Music does this for
songs with guests) as long as its visible text credits the requested
artists. A row whose text leaves off guest artists but has the same lead
artist and the exact title is accepted only when no row credits every
artist. Anything else that does not match fails closed.
"""
from __future__ import annotations

import re
import unicodedata

# Adds are confirmed from the end of the queue: the last TAIL_ROWS songs before
# the add must still be there, followed by exactly one new copy of the request.
# A long playlist in "Manually Added" is fine (read and scrolled live while
# minimized on Nov 23, 2026: all 20 rows readable in list order).
TAIL_ROWS = 5
MAX_QUERY_CHARS = 120

_QUOTES = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"'})
_DURATION = re.compile(r'\d+:\d{2}')
QUEUE_SEPARATOR = ' — '  # Apple shows "artist — album" in Playing Next.


class QueueLayoutError(ValueError):
    """Playing Next showed text in a shape we have not validated."""


class AmbiguousSelection(RuntimeError):
    """Two equally ranked candidates; no automatic choice is made."""


class QueryTooLong(ValueError):
    """The title and artist cannot be searched in Apple Music (missing, or too long)."""


def norm(text) -> str:
    value = unicodedata.normalize('NFKC', str(text or '')).translate(_QUOTES)
    return ' '.join(value.casefold().split())


# Apple's catalog credits "Ariana Grande & Mariah Carey"; the Apple Music app
# labels the same song "Ariana Grande, Mariah Carey" (read live on Nov 24,
# 2026). Between credited artists, "&" and "," are the same; names and order
# must still match exactly.
_ARTIST_SEPARATOR = re.compile(r'\s*(?:,|&)\s*')


def artist_names(artist) -> list[str]:
    return [name for name in _ARTIST_SEPARATOR.split(norm(artist)) if name]


def same_artist(a, b) -> bool:
    names = artist_names(a)
    return bool(names) and names == artist_names(b)


def same_credit(a, b) -> bool:
    """Same lead artist; one side may leave off guest artists.

    Read live on Nov 24, 2026: Apple Music's song rows for "yes, and? (Remix)"
    credit only "Ariana Grande", while Apple's catalog credits "Ariana Grande
    & Mariah Carey". Callers still require the exact title.
    """
    x, y = artist_names(a), artist_names(b)
    if not x or not y:
        return False
    shorter, longer = (x, y) if len(x) <= len(y) else (y, x)
    return longer[:len(shorter)] == shorter


def lead_credit_label(labels: list[str], title: str, artist: str) -> str | None:
    """The card label that credits the same lead artist, when the full credit is absent."""
    for label in labels:
        if label != norm(title) and same_credit(label, artist):
            return label
    return None


def labels_match(labels: list[str], title: str, artist: str) -> bool:
    """A search card's text shows the exact title and the same credited artists."""
    return norm(title) in labels and any(same_artist(label, artist) for label in labels)


def search_query(title: str, artist: str) -> str:
    query = f'{title.strip()} {artist.strip()}'
    if not title.strip() or not artist.strip() or len(query) > MAX_QUERY_CHARS:
        raise QueryTooLong(f'The song title and artist are needed and together must be at most {MAX_QUERY_CHARS} '
                           'characters for Spindle to search Apple Music; this request cannot be searched.')
    return query


# ---------------------------------------------------------------- queue rows

def parse_queue_row(row_name: str, labels: list[str]) -> dict:
    """Parse one Playing Next row: title, "artist — album", duration.

    Refuses unknown layouts rather than guessing the artist boundary.
    """
    if len(labels) != 3 or any(not str(x).strip() for x in labels):
        raise QueueLayoutError('Unrecognized Playing Next row layout.')
    title, combined, duration = (str(x).strip() for x in labels)
    if not _DURATION.fullmatch(duration):
        raise QueueLayoutError('Unrecognized duration label in Playing Next.')
    artist, sep, album = combined.partition(QUEUE_SEPARATOR)
    if not sep or not artist.strip() or not album.strip():
        raise QueueLayoutError('Artist and album label in Playing Next not recognized.')
    # The name repeats the text, but for songs with guest artists Apple Music
    # may drop the separator or the guests from it (as it does on search
    # cards). The title, lead artist and album must still agree.
    names = artist_names(artist)
    tail = QUEUE_SEPARATOR + album.strip()
    expected = {norm(f'{title} {combined}')}
    if names:
        expected |= {norm(f"{title} {' '.join(names)}{tail}"), norm(f'{title} {names[0]}{tail}')}
    if not any(norm(row_name).startswith(prefix + ' ') for prefix in expected):
        raise QueueLayoutError('Playing Next row name and its text disagree.')
    return {'title': title, 'artist': artist.strip(), 'album': album.strip(), 'duration': duration}


def row_matches(row: dict, title: str, artist: str) -> bool:
    return norm(row.get('title')) == norm(title) and same_credit(row.get('artist'), artist)


# Apple Music's displayed length of a queued song can change by a second
# between reads (observed: 2:48 -> 2:49, 3:11 -> 3:12).
DURATION_TOLERANCE_SECONDS = 1


def _seconds(label) -> int | None:
    match = _DURATION.fullmatch(str(label or ''))
    if not match:
        return None
    minutes, seconds = str(label).split(':')
    return int(minutes) * 60 + int(seconds)


def same_row(a: dict, b: dict) -> bool:
    """Same queued recording: title, artist and album; length within 1 second."""
    if any(norm(a.get(k)) != norm(b.get(k)) for k in ('title', 'artist', 'album')):
        return False
    da, db = _seconds(a.get('duration')), _seconds(b.get('duration'))
    if da is None or db is None:
        return a.get('duration') == b.get('duration')
    return abs(da - db) <= DURATION_TOLERANCE_SECONDS


def same_rows(a: list, b: list) -> bool:
    return len(a) == len(b) and all(same_row(x, y) for x, y in zip(a, b))


def same_queue(a: dict, b: dict) -> bool:
    return a.get('state') == b.get('state') and same_rows(a.get('rows', []), b.get('rows', []))


def already_queued(state: dict, title: str, artist: str, tail: int | None = None) -> bool:
    """Is the song in the queue (or, with ``tail``, among its last rows)?"""
    rows = state.get('rows', [])
    if tail is not None:
        rows = rows[-tail:] if tail else []
    return any(row_matches(r, title, artist) for r in rows)


def verified_append(before: dict, first: dict, second: dict, title: str, artist: str) -> bool:
    """Exactly one new copy of the song was appended at the END of the queue.

    Confirmed from the tail, so long queues work: the last row must be the
    requested song, and the rows just before it must be the last rows of the
    queue as it was before the add (up to TAIL_ROWS of them). Songs finishing
    at the top meanwhile are tolerated as long as at least one earlier row is
    still there to compare with. When the queue was empty before, the song must
    be last and appear exactly once (observed: adding while an album played
    moved the rest of the album into the queue ahead of the request).
    """
    existing = before.get('rows', [])
    after = first.get('rows', [])
    if not (before.get('state') in ('empty', 'visible')
            and first.get('state') == 'visible' and same_queue(first, second)
            and after and row_matches(after[-1], title, artist)):
        return False
    if not existing:
        return sum(row_matches(r, title, artist) for r in after) == 1
    tail = min(len(existing), TAIL_ROWS, len(after) - 1)
    if tail < 1 or already_queued(before, title, artist, tail=TAIL_ROWS):
        return False
    return same_rows(after[-1 - tail:-1], existing[-tail:])


def is_next(state: dict, title: str, artist: str) -> bool:
    rows = state.get('rows', [])
    return bool(rows) and row_matches(rows[0], title, artist)


def verified_play_next(before: dict, first: dict, second: dict, title: str, artist: str) -> bool:
    """The song was inserted at the TOP of the queue by Play Next.

    The first row must be the requested song (and not twice in a row), and the
    rows after it must be the first rows of the queue as it was before (up to
    TAIL_ROWS of them). When the queue was empty before, anything may follow
    except a second copy of the song (an album may move in behind it).
    """
    existing = before.get('rows', [])
    after = first.get('rows', [])
    if not (before.get('state') in ('empty', 'visible')
            and first.get('state') == 'visible' and same_queue(first, second)
            and after and row_matches(after[0], title, artist)
            and not is_next(before, title, artist)):
        return False
    if len(after) > 1 and row_matches(after[1], title, artist):
        return False
    if not existing:
        return True
    head = min(len(existing), TAIL_ROWS, len(after) - 1)
    return head >= 1 and same_rows(after[1:1 + head], existing[:head])


# ------------------------------------------------------- recording selection

def wanted_variant(explicitness: str, clean_requested: bool) -> str:
    """'explicit', 'clean' or 'unlabeled' (a song with no explicit version).

    Explicit is preferred unless the requester asked for clean ("(clean)" in
    the request, or a pasted link to a clean recording). The catalog's
    'cleaned' label on its own is NOT a request: Apple's public search often
    returns only the clean edition even when Apple Music offers the explicit
    one. Unknown explicitness is treated as wanting explicit. There is no
    automatic fallback from explicit to clean.
    """
    if clean_requested:
        return 'clean'
    if explicitness == 'notExplicit':
        return 'unlabeled'
    return 'explicit'


def classify_search_row(row_name: str, title: str, artist: str) -> str | None:
    """Classify a Songs result by its accessible name, or None if not exact."""
    name = norm(row_name)
    names = artist_names(artist)
    # Album cards list credited artists without separators ("... Ariana
    # Grande Mariah Carey Explicit"); song cards for "yes, and? (Remix)" name
    # only the lead artist ("... Ariana Grande Explicit") while their text
    # credits both (read live, Nov 24, 2026). The card's text must still
    # credit the requested artists (labels_match).
    bases = {norm(f'{title} {artist}'), norm(title) + ' ' + ', '.join(names),
             norm(title) + ' ' + ' '.join(names)}
    if names:
        bases.add(norm(title) + ' ' + names[0])
    for base in bases:
        if name == base:
            return 'unlabeled'
        if name == base + ' explicit':
            return 'explicit'
        if name == base + ' clean':
            return 'clean'
    return None


def choose_candidate(candidates: list[dict], wanted: str) -> dict | None:
    """First visible, actionable exact row of the wanted variant.

    Candidates: dicts with variant, visible, more_eligible, top, left. Unlabeled
    rows are never treated as clean or explicit. Returns None when no row of
    the wanted variant is actionable; raises AmbiguousSelection on a tie at an
    identical position. The release edition is not resolved (Apple's search
    cards expose no album or catalog ID), which the alpha accepts by policy.
    """
    eligible = [c for c in candidates
                if c.get('variant') == wanted and c.get('visible') and c.get('more_eligible')]
    if not eligible:
        return None
    eligible.sort(key=lambda c: (c['top'], c['left']))
    if len(eligible) > 1 and (eligible[0]['top'], eligible[0]['left']) == (
            eligible[1]['top'], eligible[1]['left']):
        raise AmbiguousSelection('Two matching songs occupy the same position.')
    return eligible[0]


def variant_label(wanted: str) -> str:
    return {'explicit': 'explicit', 'clean': 'clean', 'unlabeled': 'standard'}.get(wanted, wanted)
