"""Public Apple iTunes catalog search, with cautious scoring and exact-link lookup.

Note: catalog lookup does not imply a song is playable in the user's subscription.
"""
import json
import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import urlparse, parse_qs, urlencode
from urllib.request import urlopen, Request as UrlRequest

from . import __version__
from .models import Track


class CatalogError(RuntimeError):
    pass


class CatalogUnavailable(CatalogError):
    """Apple's catalog did not answer (offline, rate-limited or failing), as opposed to no match."""


# Longest !sr text Spindle searches for, and the longest song link it reads.
MAX_REQUEST_CHARS = 160
MAX_LINK_CHARS = 2048


# Latin letters with no Unicode decomposition. The original rule dropped them
# ("Mø" became "m"); they now fold to their plain spelling, like accents do.
_LATIN_FOLD = str.maketrans({'ø': 'o', 'æ': 'ae', 'œ': 'oe', 'ł': 'l', 'đ': 'd', 'ð': 'd', 'þ': 'th',
                             'ı': 'i', 'ħ': 'h', 'ŋ': 'n', 'ŧ': 't', 'ĸ': 'k'})


def _folds_accents(base: str) -> bool:
    """Accents are ignored on Latin and Greek letters, as Spindle always did for Latin.

    In other scripts a mark changes the letter (ば is not は, й is not и), so it is kept.
    """
    return unicodedata.name(base, '').startswith(('LATIN', 'GREEK'))


def norm(text: str) -> str:
    """Song identity key: lower-case words of letters and digits in any script.

    For ASCII text the result is identical to the original a-z/0-9 rule. Case,
    full-width forms and Latin or Greek accents are folded; punctuation and
    symbols separate words. Text with no letters or digits gives ''.
    """
    out, base = [], ''
    for ch in unicodedata.normalize('NFKD', str(text or '').casefold()):
        if unicodedata.combining(ch):
            if base and not _folds_accents(base) and unicodedata.category(base)[0] in 'LN':
                out.append(ch)
            continue
        base = ch
        out.append(ch)
    folded = unicodedata.normalize('NFC', ''.join(out)).translate(_LATIN_FOLD)
    words, word = [], []
    for ch in folded:
        # Spacing modifier letters (ʻ ʼ ˈ …) separate words, as punctuation does:
        # "Hawaiʻi" stays "hawai i", the same as the original rule.
        if unicodedata.category(ch)[0] in 'LNM' and not 'ʰ' <= ch <= '˿':
            word.append(ch)
        elif word:
            words.append(''.join(word))
            word = []
    if word:
        words.append(''.join(word))
    return ' '.join(words)


def same_song(title_a: str, artist_a: str, title_b: str, artist_b: str) -> bool:
    """Identical title and artist keys. An empty key never matches anything."""
    ta, aa, tb, ab = norm(title_a), norm(artist_a), norm(title_b), norm(artist_b)
    return bool(ta and aa and ta == tb and aa == ab)


def track_from_api(item: dict) -> Track:
    return Track(title=item.get('trackName', '').strip(), artist=item.get('artistName', '').strip(),
                 album=item.get('collectionName', '').strip(), duration_ms=int(item.get('trackTimeMillis') or 0),
                 track_id=str(item.get('trackId') or ''), url=item.get('trackViewUrl') or '',
                 explicitness=str(item.get('trackExplicitness') or ''))


# Only an explicit marker requests the clean version. A bare trailing "clean"
# is ambiguous with real titles (for example "Clean" by Taylor Swift).
_CLEAN_MARKER = re.compile(r'\s*(?:\((?:clean)\)|\[(?:clean)\]|\bclean version)\s*$', re.IGNORECASE)


def split_clean_request(text: str) -> tuple[str, bool]:
    """Return (query without marker, clean_requested)."""
    match = _CLEAN_MARKER.search(text or '')
    if not match:
        return text, False
    return text[:match.start()].strip(), True


# Album names that mark an alternate recording of the same title. Apple's
# search can rank these identically to the standard album.
_ALTERNATE_EDITION = re.compile(
    r'\b(a ?capp?ella|instrumental|karaoke|live|acoustic|remix(?:es)?|sped up|slowed|demo|'
    r'commentary|8d|reverb)\b')


def _markers(text: str) -> set[str]:
    """Alternate-version words in text, with spellings unified.

    Apple writes both "A Cappella" and "A Capella" (seen on Nov 24, 2026).
    """
    found = set()
    for marker in _ALTERNATE_EDITION.findall(norm(text or '')):
        if marker.replace(' ', '').startswith('acap'):
            marker = 'a cappella'
        elif marker.startswith('remix'):
            marker = 'remix'
        found.add(marker)
    return found


def _guest_artists(artist: str) -> list[str]:
    """Artists credited after the first one, e.g. "Ariana Grande & Mariah Carey"."""
    parts = [norm(part) for part in re.split(r'\s*[&,]\s*', artist or '')]
    return [part for part in parts[1:] if part]


def names_a_guest(query: str, track: Track) -> bool:
    """The request names an artist credited on this recording besides the main one."""
    words = set(norm(query).split())
    return any(set(guest.split()) <= words for guest in _guest_artists(track.artist))


def prefer_standard_edition(chosen: Track, candidates: list[Track], query: str) -> Track:
    """Avoid a cappella, instrumental, live and similar albums on a tie.

    Only tracks with the identical normalized title and artist are considered,
    in catalog order. An alternate album is kept when the requester's own
    words name it (for example "a cappella").
    """
    asked = _markers(query)

    def alternate(track):
        return bool(_markers(track.album) - asked)

    if not alternate(chosen):
        return chosen
    for track in candidates:
        if same_song(track.title, track.artist, chosen.title, chosen.artist) and not alternate(track):
            return track
    return chosen


def prefer_variant(chosen: Track, candidates: list[Track], prefer_clean: bool) -> Track:
    """Swap to the same title and artist in the preferred explicitness.

    Explicit is preferred unless the requester asked for clean. Only an
    identical normalized title and artist qualifies; remixes, live recordings
    and other alternate versions have different titles and are never used.
    If the preferred variant is not in the catalog results, the chosen track
    is kept as is.
    """
    want = 'cleaned' if prefer_clean else 'explicit'
    if chosen.explicitness in (want, 'notExplicit'):
        return chosen
    for track in candidates:
        if track.explicitness == want and same_song(track.title, track.artist, chosen.title, chosen.artist):
            return track
    return chosen


def is_song_url(text: str) -> bool:
    parsed = urlparse(text.strip())
    return parsed.scheme == 'https' and parsed.hostname in ('music.apple.com', 'itunes.apple.com')


def apple_song_id(url: str) -> str | None:
    if not is_song_url(url):
        return None
    parsed = urlparse(url)
    qp = parse_qs(parsed.query)
    if qp.get('i') and re.fullmatch(r'\d{5,20}', qp['i'][0]):
        return qp['i'][0]
    if '/song/' in parsed.path:
        tail = parsed.path.rstrip('/').rsplit('/', 1)[-1]
        if re.fullmatch(r'\d{5,20}', tail):
            return tail
    return None  # Don't accidentally queue an album ID.


def _unify_spellings(text: str) -> str:
    """One word for "a cappella", "a capella", "acappella" and "acapella"."""
    return re.sub(r'\ba ?capp?ella\b', 'acapella', text)


def relevance(query: str, track: Track) -> float:
    q = _unify_spellings(norm(query))
    title, artist = _unify_spellings(norm(track.title)), norm(track.artist)
    qt = set(q.split())
    all_tokens = set((title + ' ' + artist).split())
    coverage = len(qt & all_tokens) / max(len(qt), 1)
    title_fit = max(SequenceMatcher(None, q, title).ratio(),
                    SequenceMatcher(None, q, title + ' ' + artist).ratio(),
                    SequenceMatcher(None, q, artist + ' ' + title).ratio())
    score = .67 * coverage + .33 * title_fit
    if qt and title and set(title.split()).issubset(qt):
        score += .12
    # Alternate versions rank lower unless the request asks for them: by name
    # ("live", "a cappella"), or by naming a guest artist credited on that
    # recording ("yes and ariana grande mariah carey" is the remix with Mariah
    # Carey). Only bracketed title parts count, so a song called "Live Your
    # Life" is not treated as a live recording; "remix" and "karaoke" count
    # anywhere in the title.
    lowered = track.title.lower()
    markers = _markers(' '.join(re.findall(r'[\(\[]([^\)\]]*)[\)\]]', track.title)))
    if 'remix' in lowered:
        markers.add('remix')
    if 'karaoke' in lowered:
        markers.add('karaoke')
    unasked = markers - _markers(query)
    if unasked and not names_a_guest(query, track):
        score -= sum(.25 if marker == 'karaoke' else .22 for marker in unasked)
    return score


def title_evidence(query: str, track: Track) -> bool:
    """The request names this song, not only its artist.

    The track needs a non-empty title and artist, and the request must name a
    word of the title that is not also a word of the artist ("the killers" does
    not name "The Man"). Also accepted: the title written as consecutive words
    ("mmm bop" for "MMMBop"), the whole title in scripts written without spaces,
    and, for a song titled with the artist's own words, all of those words.
    """
    title = _unify_spellings(norm(track.title))
    artist, q = norm(track.artist), _unify_spellings(norm(query))
    if not title or not artist or not q:
        return False
    words, title_words, artist_words = q.split(), set(title.split()), set(artist.split())
    distinct = title_words - artist_words
    if not distinct:
        return title_words <= set(words)
    if distinct & set(words):
        return True
    compact = title.replace(' ', '')
    if any(''.join(words[i:j]) == compact for i in range(len(words)) for j in range(i + 2, len(words) + 1)):
        return True
    return not re.search(r'[a-z]', title) and title in q


# The catalog's answers are read only up to this size; real ones are a few dozen kB.
MAX_CATALOG_BYTES = 1024 * 1024
USER_AGENT = f'Spindle/{__version__} (Apple Music request manager)'


class Catalog:
    def __init__(self, country='US', fetch=None):
        self.country = country
        self.fetch = fetch or self._fetch

    @staticmethod
    def _fetch(url: str) -> dict:
        req = UrlRequest(url, headers={'User-Agent': USER_AGENT})
        try:
            with urlopen(req, timeout=10) as r:
                # Read at most MAX_CATALOG_BYTES (plus one, to tell a larger answer): a search is a few
                # dozen kB, so anything past the limit is not a catalog answer and is not parsed.
                body = r.read(MAX_CATALOG_BYTES + 1)
        except Exception as exc:
            raise CatalogUnavailable('Apple catalog search is unavailable. Try again shortly.') from exc
        if len(body) > MAX_CATALOG_BYTES:
            raise CatalogUnavailable('Apple catalog sent an unexpectedly large answer. Try again shortly.')
        try:
            return json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CatalogUnavailable('Apple catalog sent an answer Spindle could not read. Try again shortly.') from exc

    def search(self, query: str) -> list[Track]:
        query = query.strip()
        # A song link is read in full (tracking parameters can make it long); text is capped.
        query = query[:MAX_LINK_CHARS] if is_song_url(query) else query[:MAX_REQUEST_CHARS]
        if not query:
            raise CatalogError('Use !sr followed by a song and artist.')
        if is_song_url(query):
            song_id = apple_song_id(query)
            if not song_id:
                raise CatalogError('Please share a direct Apple Music song link, not an album or playlist link.')
            url = 'https://itunes.apple.com/lookup?' + urlencode({'id': song_id, 'entity': 'song', 'country': self.country})
        else:
            url = 'https://itunes.apple.com/search?' + urlencode({'term': query, 'media': 'music', 'entity': 'song',
                                                                   'country': self.country, 'limit': 35})
        payload = self.fetch(url)
        results = payload.get('results', []) if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise CatalogUnavailable('Apple catalog sent an answer Spindle could not read. Try again shortly.')
        found = []
        for r in results:
            if not (isinstance(r, dict) and r.get('kind') == 'song' and r.get('trackId')):
                continue
            try:
                found.append(track_from_api(r))
            except (AttributeError, TypeError, ValueError):
                continue        # a song entry with fields of the wrong type is skipped, never guessed at
        if is_song_url(query):
            found = [t for t in found if t.track_id == apple_song_id(query)]
        else:
            found.sort(key=lambda t: relevance(query, t), reverse=True)
        return found

    def best(self, query: str, prefer_clean: bool = False) -> Track:
        tracks = self.search(query)
        if not tracks:
            raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
        if is_song_url(query):
            # A direct link names one exact recording; honour it as requested.
            return tracks[0]
        chosen = prefer_standard_edition(self._best_scored(query, tracks), tracks, query)
        return prefer_variant(chosen, tracks, prefer_clean)

    def _best_scored(self, query: str, tracks: list[Track]) -> Track:
        # The provider-neutral rules (spindle.matching), which import this module, so imported here.
        from .matching import choose
        return choose(query, tracks, 'an Apple Music song link')
