"""The streamer's blocklist: artists, songs and viewers who are not taken as requests.

One policy for every way a request comes in (chat, the request box in Spindle, and Channel Points),
whichever music service is in use. It is kept in ``blocklist.json`` beside the settings, written in
one step so a crash never leaves half a file.

Matching is exact after normalising, never a substring, so blocking "Halo" never blocks "Halo Halo"
or every song with "halo" in it:

* **Artist**: the whole credited artist, or one of the names in a credit joined by ",", "&",
  "feat." or "ft." ("Beyoncé & JAY-Z" is caught by a rule for JAY-Z), or a name in the title's
  "(feat. ...)" part.
* **Song**: the music service's own song ID (meaningful only within that service), or the exact
  title and artist, which also catches the same song from another service.
* **Viewer**: the Twitch user ID, which stays the same when they rename. The name is kept only to
  show the rule to the streamer and is updated when they are seen under a new one.

Normalising: Unicode compatibility forms, case-folding, accents dropped from Latin letters only
("Beyonce" matches "Beyoncé"; Japanese voicing marks and other scripts are left as they are),
apostrophes removed and other punctuation treated as a space.

The broadcaster and the request box are never blocked as viewers, but their requests still follow
the artist and song rules: the streamer's exemption from limits is not an exemption from content
rules. A rule added after a request was taken stops it at delivery if nothing was sent yet; a request
already sent, or whose sending is uncertain, is never changed.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from copy import copy
from dataclasses import asdict, dataclass, field
from operator import attrgetter
from pathlib import Path

from .settings import data_dir, write_atomically

_log = logging.getLogger(__name__)

KINDS = ('artist', 'song', 'viewer')
FILE_NAME = 'blocklist.json'
MAX_RULES = 5000                # far more than any streamer needs; keeps the file and checks small
MAX_LABEL_CHARS = 200
MAX_REASON_CHARS = 200
# Viewer ids that are never viewers: the request box in Spindle.
LOCAL_IDS = frozenset({'local'})

_APOSTROPHES = re.compile(r"['‘’ʼ`´]")
_CREDIT_SPLIT = re.compile(r'\s*(?:,|&|\bfeat\.?(?=\s)|\bft\.?(?=\s)|\bfeaturing\b)\s*', re.IGNORECASE)
_FEATURED = re.compile(r'[(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[)\]]', re.IGNORECASE)


def _is_latin_base(ch: str) -> bool:
    return ch.isascii() or 'LATIN' in unicodedata.name(ch, '')


def normalize(text) -> str:
    """The form two names are compared in. Empty for anything with no letters or digits."""
    text = unicodedata.normalize('NFKC', str(text or '')).casefold()
    text = _APOSTROPHES.sub('', text)
    out, base = [], ''
    for ch in unicodedata.normalize('NFD', text):
        cat = unicodedata.category(ch)
        if cat.startswith('M'):
            if base and _is_latin_base(base):
                continue            # an accent on a Latin letter: dropped
            out.append(ch)          # a mark in another script is part of the letter: kept
            continue
        base = ch
        out.append(ch if (cat[0] in 'LN') else ' ')
    return ' '.join(unicodedata.normalize('NFC', ''.join(out)).split())


def credited_names(artist: str, title: str = '') -> set[str]:
    """Every name an artist rule can match for a song: the whole credit and each name in it."""
    names = {normalize(artist)}
    for part in _CREDIT_SPLIT.split(artist or ''):
        names.add(normalize(part))
    for featured in _FEATURED.findall(title or ''):
        for part in _CREDIT_SPLIT.split(featured):
            names.add(normalize(part))
    names.discard('')
    return names


def song_key(title: str, artist: str) -> str:
    t, a = normalize(title), normalize(artist)
    return f'{t}␟{a}' if t and a else ''


def id_key(provider: str, track_id: str) -> str:
    """The key of a song rule whose title or artist has no letters or digits, so only its ID can match.
    It tells such rules apart, and starts as no song_key can."""
    return f'␟{provider}␟{track_id}' if track_id else ''


@dataclass
class Rule:
    kind: str                     # 'artist', 'song' or 'viewer'
    key: str                      # normalised name, song key, or Twitch user id
    label: str                    # what the streamer sees
    provider: str = ''            # song rules: the service the song ID belongs to
    track_id: str = ''            # song rules: that service's song ID
    reason: str = ''
    added_by: str = ''            # 'Spindle' or 'moderator <name>'
    added_at: str = ''

    def phrase(self) -> str:
        """'artist Beyoncé', 'song Halo — Beyoncé', 'viewer @name' (for a sentence)."""
        return {'artist': 'artist ', 'song': 'song ', 'viewer': 'viewer @'}[self.kind] + self.label

    def describe(self) -> str:
        kind = {'artist': 'Artist', 'song': 'Song', 'viewer': 'Viewer'}[self.kind]
        return f'{kind}: {self.label}'


@dataclass
class Match:
    rule: Rule
    message: str                  # a short sentence for chat and the request list


class BlocklistError(ValueError):
    """A rule that cannot be added, with a sentence to show."""


class _Index:
    """The rules as they were published, and where the first rule for each thing to match stands.

    Never changed once made: a change to the list publishes a new one, so whoever reads it sees the
    list before the change or after it. Only first places are kept, because the first rule wins."""

    __slots__ = ('rules', 'viewers', 'songs', 'tracks', 'artists')

    def __init__(self, rules=()):
        self.rules = tuple(rules)
        self.viewers = {}             # Twitch user id -> place
        self.songs = {}               # song key -> place
        self.tracks = {}              # (provider, song ID) -> place
        self.artists = {}             # normalised name -> place
        for place, rule in enumerate(self.rules):
            if rule.kind == 'song':
                if rule.key:
                    self.songs.setdefault(rule.key, place)
                if rule.track_id:
                    self.tracks.setdefault((rule.provider, rule.track_id), place)
            else:
                (self.viewers if rule.kind == 'viewer' else self.artists).setdefault(rule.key, place)

    def first(self, places) -> Rule | None:
        """The rule that stands first among these places (None for each thing no rule names)."""
        place = min((p for p in places if p is not None), default=None)
        return None if place is None else self.rules[place]


def _file_pieces(rules):
    """blocklist.json rule by rule, exactly as json.dumps(..., indent=2, ensure_ascii=False) writes it. Made
    whole, the text of 5,000 rules took 10 MB for a moment at every !block."""
    quoted = json.JSONEncoder(ensure_ascii=False).encode
    yield '{\n  "version": 1,\n  "rules": ['
    before = '\n'
    for rule in rules:
        fields = ',\n'.join([f'      "{name}": {quoted(getattr(rule, name))}' for name in Rule.__dataclass_fields__])
        yield f'{before}    {{\n{fields}\n    }}'
        before = ',\n'
    yield '\n  ]\n}' if rules else ']\n}'


class Blocklist:
    """Thread-safe: chat, the interface and the delivery worker use it at the same time."""

    def __init__(self, directory: Path | None = None):
        self.path = Path(directory or data_dir()) / FILE_NAME
        self._lock = threading.RLock()
        self._rules: list[Rule] = []  # the list being changed; a rule in it is replaced, never altered
        self._index = _Index()        # what is matched against: set by _publish() after every change
        self.load_problem = ''
        self.listeners = []           # called with no arguments after every change
        self.revision = 0             # goes up by one with every saved change (for views that redraw)
        self._load()

    # ------------------------------------------------------------------ storage

    def _load(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            rules = []
            for item in raw.get('rules', []):
                if not isinstance(item, dict) or item.get('kind') not in KINDS:
                    continue
                rule = Rule(**{k: str(item.get(k) or '') for k in Rule.__dataclass_fields__})
                if rule.kind == 'song':
                    rule.key = rule.key or id_key(rule.provider, rule.track_id)     # saved so before 1.0.0
                if rule.key:
                    rules.append(rule)
            self._rules = rules[:MAX_RULES]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            # Never overwrite a file Spindle could not read: it is kept beside, and the streamer told.
            aside = self.path.with_name(f'blocklist.unreadable-{time.strftime("%Y%m%d-%H%M%S")}.json')
            try:
                os.replace(self.path, aside)
                self.load_problem = (f'The blocklist could not be read, so Spindle started with an empty one. '
                                     f'The old file was kept as {aside.name}.')
            except OSError:
                self.load_problem = 'The blocklist could not be read, so Spindle started with an empty one.'
            _log.warning('blocklist unreadable: %s', type(exc).__name__)
            self._rules = []
        self._publish()

    def _publish(self):
        """Make the list as it stands now the one matched against (under the lock, once it is saved)."""
        self._index = _Index(self._rules)

    def _save(self):
        write_atomically(self.path, _file_pieces(self._rules))

    def _changed(self):
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:              # a listener's problem never undoes a saved rule
                _log.exception('blocklist listener failed')

    # ------------------------------------------------------------------ reading

    def rules(self, kind: str | None = None) -> list[Rule]:
        with self._lock:
            return [Rule(**asdict(r)) for r in self._rules if kind is None or r.kind == kind]

    def snapshot(self) -> tuple[int, list[Rule]]:
        """(revision, copies of every rule) read together, for a view that draws the whole list.
        Cheaper than rules(): each copy is shallow (a rule holds only strings)."""
        with self._lock:
            return self.revision, [copy(r) for r in self._rules]

    def counts(self) -> dict:
        """Rules of each kind. Asked at every redraw of Studio: each rule is read once, without a step of
        Python for each, where a busy thread could cut in."""
        with self._lock:
            found = Counter(map(attrgetter('kind'), self._rules))
        return {kind: found[kind] for kind in KINDS}

    def search(self, text: str) -> list[Rule]:
        """Rules whose label or reason contains ``text`` (for finding a rule, never for matching)."""
        wanted = normalize(text)
        rules = self.rules()
        if not wanted:
            return rules
        return [r for r in rules if wanted in normalize(r.label) or wanted in normalize(r.reason)]

    def find(self, kind: str, key: str) -> Rule | None:
        with self._lock:
            for rule in self._rules:
                if rule.kind == kind and rule.key == key:
                    return Rule(**asdict(rule))
        return None

    # ------------------------------------------------------------------ matching

    def viewer_match(self, viewer_id: str, viewer_name: str = '') -> Match | None:
        viewer_id = str(viewer_id or '')
        if not viewer_id or viewer_id in LOCAL_IDS:
            return None
        with self._lock:
            place = self._index.viewers.get(viewer_id)
            if place is None:
                return None
            rule = self._index.rules[place]
            if viewer_name and rule.label != viewer_name:
                # Seen under a new name: the rule follows the ID, and shows the name in use now.
                rule = copy(rule)
                rule.label = str(viewer_name)[:MAX_LABEL_CHARS]
                self._rules[place] = rule
                self._publish()           # shown under the new name even if it cannot be saved
                self.revision += 1
                try:
                    self._save()
                except OSError:
                    pass
            return Match(Rule(**asdict(rule)), 'Your song requests are blocked in this channel.')

    def track_match(self, provider: str, track_id: str, title: str, artist: str) -> Match | None:
        names = credited_names(artist, title)
        key = song_key(title, artist)
        with self._lock:
            index = self._index
        # Empty keys and song IDs are not in the index, so they match nothing.
        rule = index.first((index.songs.get(key), index.tracks.get((provider, track_id))))
        if rule is not None:
            return Match(Rule(**asdict(rule)), f'{title} — {artist} is on the streamer\'s blocklist.')
        rule = index.first(index.artists.get(name) for name in names)
        if rule is not None:
            return Match(Rule(**asdict(rule)), f'{rule.label} is on the streamer\'s blocklist.')
        return None

    def link_match(self, provider: str, track_id: str) -> Match | None:
        """A song link's ID, checked before anything is looked up."""
        if not track_id:
            return None
        with self._lock:
            index = self._index
        rule = index.first((index.tracks.get((provider, track_id)),))
        return Match(Rule(**asdict(rule)), 'That song is on the streamer\'s blocklist.') if rule else None

    def request_match(self, request) -> Match | None:
        """For a saved request (at delivery): the viewer, then the song."""
        return (self.viewer_match(request.viewer_id)
                or self.track_match(request.provider, request.track_id, request.title, request.artist))

    # ------------------------------------------------------------------ changing

    def add(self, kind: str, label: str, *, key: str = '', provider: str = '', track_id: str = '',
            reason: str = '', added_by: str = 'Spindle', title: str = '', artist: str = '') -> tuple[Rule, bool]:
        """Add a rule; returns (rule, added). Adding one that exists returns it with added False."""
        if kind not in KINDS:
            raise BlocklistError('Choose artist, song or viewer.')
        label = ' '.join(str(label or '').split())[:MAX_LABEL_CHARS]
        if kind == 'artist':
            key = normalize(label)
            if not key:
                raise BlocklistError('Type an artist name.')
        elif kind == 'song':
            key = song_key(title, artist) if (title or artist) else (key or '')
            if not key and not track_id:
                raise BlocklistError('A song needs its title and artist.')
            key = key or id_key(provider, track_id)
            label = label or f'{title} — {artist}'
        else:
            key = str(key or '').strip()
            if not key:
                raise BlocklistError('Spindle needs to have seen this viewer in chat to block them.')
            if key in LOCAL_IDS:
                raise BlocklistError('The request box in Spindle cannot be blocked.')
        rule = Rule(kind, key, label, provider if kind == 'song' else '', track_id if kind == 'song' else '',
                    ' '.join(str(reason or '').split())[:MAX_REASON_CHARS], str(added_by or '')[:80],
                    time.strftime('%Y-%m-%dT%H:%M:%S'))
        with self._lock:
            existing = next((r for r in self._rules if r.kind == kind and key and r.key == key), None)
            if kind == 'song' and existing is None and track_id:
                existing = next((r for r in self._rules if r.kind == 'song' and r.provider == provider
                                 and r.track_id == track_id), None)
            if existing is not None:
                return Rule(**asdict(existing)), False
            if len(self._rules) >= MAX_RULES:
                raise BlocklistError(f'The blocklist is full ({MAX_RULES} rules). Remove some first.')
            self._rules.append(rule)
            try:
                self._save()
            except OSError as exc:
                self._rules.remove(rule)
                raise BlocklistError(f'The blocklist could not be saved: {exc}') from None
            self._publish()
            self.revision += 1
        self._changed()
        return Rule(**asdict(rule)), True

    def remove(self, kind: str, key: str) -> Rule | None:
        with self._lock:
            rule = next((r for r in self._rules if r.kind == kind and r.key == key), None)
            if rule is None:
                return None
            index = self._rules.index(rule)
            self._rules.remove(rule)
            try:
                self._save()
            except OSError as exc:
                self._rules.insert(index, rule)
                raise BlocklistError(f'The blocklist could not be saved: {exc}') from None
            self._publish()
            self.revision += 1
        self._changed()
        return rule

    def edit(self, kind: str, key: str, *, label: str | None = None, reason: str | None = None,
             title: str = '', artist: str = '') -> Rule:
        """Change one rule in a single write: its reason, and for an artist or song what it names.

        The rule is replaced where it stands, so there is never a moment (or a file on disk) without
        it. What a rule matches is worked out exactly as :meth:`add` does. A song rule given a new
        title or artist no longer carries the song ID it was added with (that ID is another song).
        A viewer rule's name always follows their Twitch account, so only its reason changes. A
        change that would duplicate another rule is refused and nothing changes."""
        with self._lock:
            old = next((r for r in self._rules if r.kind == kind and r.key == key), None)
            if old is None:
                raise BlocklistError('That rule is no longer on the blocklist.')
            new = copy(old)
            if reason is not None:
                new.reason = ' '.join(str(reason or '').split())[:MAX_REASON_CHARS]
            if kind == 'artist' and label is not None:
                new.label = ' '.join(str(label or '').split())[:MAX_LABEL_CHARS]
                new.key = normalize(new.label)
                if not new.key:
                    raise BlocklistError('Type an artist name.')
            elif kind == 'song' and (title or artist):
                new_key = song_key(title, artist)
                if not new_key:
                    raise BlocklistError('A song needs its title and artist.')
                new.label = ' '.join(f'{title} — {artist}'.split())[:MAX_LABEL_CHARS]
                if new_key != old.key:
                    new.key, new.provider, new.track_id = new_key, '', ''
            if new.key != old.key and any(r.kind == kind and r.key == new.key for r in self._rules):
                raise BlocklistError(f'{new.phrase()[:1].upper()}{new.phrase()[1:]} is already blocked.')
            if new == old:
                return copy(old)
            index = self._rules.index(old)
            self._rules[index] = new
            try:
                self._save()
            except OSError as exc:
                self._rules[index] = old
                raise BlocklistError(f'The blocklist could not be saved: {exc}') from None
            self._publish()
            self.revision += 1
        self._changed()
        return copy(new)
