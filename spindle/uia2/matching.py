"""Pure matching and verification rules for the background delivery alpha.

Nothing here touches Windows; every decision that authorizes a queue write is
a plain function with unit tests.

Normalization is deliberately conservative: Unicode NFKC, case folding,
typographic quotes mapped to ASCII, and runs of whitespace collapsed. Matching
is exact equality after that. Punctuation is NOT stripped, so "Kill Bill" and
"Kill Bill (Live)" never match, and collaborations must match Apple's own
artist string exactly. Anything that does not match fails closed.
"""
from __future__ import annotations

import re
import unicodedata

# Validated scope from the Windows pilots: zero to two upcoming songs before
# insertion (three rows after). Larger or virtualized queues are deferred.
MAX_QUEUE_ROWS_BEFORE_ADD = 2
MAX_QUERY_CHARS = 120

_QUOTES = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"'})
_DURATION = re.compile(r'\d+:\d{2}')
QUEUE_SEPARATOR = ' — '  # Apple shows "artist — album" in Playing Next.


class QueueLayoutError(ValueError):
    """Playing Next showed text in a shape we have not validated."""


class AmbiguousSelection(RuntimeError):
    """Two equally ranked candidates; no automatic choice is made."""


def norm(text) -> str:
    value = unicodedata.normalize('NFKC', str(text or '')).translate(_QUOTES)
    return ' '.join(value.casefold().split())


def search_query(title: str, artist: str) -> str:
    query = f'{title.strip()} {artist.strip()}'
    if not title.strip() or not artist.strip() or len(query) > MAX_QUERY_CHARS:
        raise ValueError('Song title and artist are required and must be short enough to search.')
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
    if not norm(row_name).startswith(norm(f'{title} {combined}') + ' '):
        raise QueueLayoutError('Playing Next row name and its text disagree.')
    return {'title': title, 'artist': artist.strip(), 'album': album.strip(), 'duration': duration}


def row_matches(row: dict, title: str, artist: str) -> bool:
    return norm(row.get('title')) == norm(title) and norm(row.get('artist')) == norm(artist)


def same_queue(a: dict, b: dict) -> bool:
    return a.get('state') == b.get('state') and a.get('rows') == b.get('rows')


def already_queued(state: dict, title: str, artist: str) -> bool:
    return any(row_matches(r, title, artist) for r in state.get('rows', []))


def verified_append(before: dict, first: dict, second: dict, title: str, artist: str) -> bool:
    """Exactly one new matching row appended; the previous queue is unchanged.

    Playback advancing during the attempt (first row consumed) is NOT accepted
    here; it leaves the request uncertain for read-only reconciliation rather
    than being guessed as success.
    """
    existing = before.get('rows', [])
    after = first.get('rows', [])
    return (before.get('state') in ('empty', 'visible')
            and len(existing) <= MAX_QUEUE_ROWS_BEFORE_ADD
            and not already_queued(before, title, artist)
            and first.get('state') == 'visible' and same_queue(first, second)
            and len(after) == len(existing) + 1
            and after[:-1] == existing
            and row_matches(after[-1], title, artist)
            and sum(row_matches(r, title, artist) for r in after) == 1)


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
    base = norm(f'{title} {artist}')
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
