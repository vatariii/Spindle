"""The blocklist's index (D-02): it answers exactly as reading every rule in order did.

``LinearMatcher`` below is the matching as it was before the index, kept only here to compare with.
Everything is synthetic: made-up songs, viewers and IDs, in a temporary folder.
"""
import json
import random
import threading

import pytest

from spindle import policy
from spindle.policy import (LOCAL_IDS, MAX_LABEL_CHARS, Blocklist, BlocklistError, Match, Rule, credited_names,
                            normalize, song_key)


class LinearMatcher:
    """The matcher Spindle had before the index: each question reads the rules from the first on."""

    def __init__(self, rules):
        self.rules = [Rule(**vars(r)) for r in rules]

    def viewer_match(self, viewer_id, viewer_name=''):
        viewer_id = str(viewer_id or '')
        if not viewer_id or viewer_id in LOCAL_IDS:
            return None
        rule = next((r for r in self.rules if r.kind == 'viewer' and r.key == viewer_id), None)
        if rule is None:
            return None
        if viewer_name and rule.label != viewer_name:
            rule.label = str(viewer_name)[:MAX_LABEL_CHARS]
        return Match(Rule(**vars(rule)), 'Your song requests are blocked in this channel.')

    def track_match(self, provider, track_id, title, artist):
        names = credited_names(artist, title)
        key = song_key(title, artist)
        for rule in self.rules:
            if rule.kind == 'song' and ((rule.provider == provider and track_id and rule.track_id == track_id)
                                        or (key and rule.key == key)):
                return Match(Rule(**vars(rule)), f'{title} — {artist} is on the streamer\'s blocklist.')
        for rule in self.rules:
            if rule.kind == 'artist' and rule.key in names:
                return Match(Rule(**vars(rule)), f'{rule.label} is on the streamer\'s blocklist.')
        return None

    def link_match(self, provider, track_id):
        if not track_id:
            return None
        rule = next((r for r in self.rules if r.kind == 'song' and r.provider == provider
                     and r.track_id == track_id), None)
        return Match(Rule(**vars(rule)), 'That song is on the streamer\'s blocklist.') if rule else None


ARTISTS = ['Beyoncé', 'BEYONCE', 'ＢＥＹＯＮＣＥ', 'JAY-Z', 'jay z', 'AC/DC', 'ac-dc', "Don't", 'Dont', '!!!', 'ガラス', 'カラス',
           'Моё', 'Моe', 'Sørensen', 'Straße', 'STRASSE', 'Halo', 'Halo Halo', 'I', 'ı', 'İ', '봄날', 'the', '']
TITLES = ['Halo', 'HALO', 'Halo (Live)', 'Paper Comets', 'paper  comets', 'Duet (feat. JAY-Z)', 'Duet (with ガラス & Halo)',
          'Duet [ft. Beyoncé, AC/DC]', 'ガラス', 'カラス', '???', "Don't", '']
JOINS = [', ', ' & ', ' feat. ', ' ft. ', ' featuring ', ' x ', ' feat ']
PROVIDERS = ['apple_music', 'spotify', '']
IDS = ['', '100001', '100002', '100003', 'ZZZ1', 'ZZZ2']
VIEWERS = ['v-1', 'v-2', 'V-1', '3', 'local', '', 'v-4']


def credit(rnd, extra=()):
    return rnd.choice(JOINS).join(rnd.choice([*ARTISTS, *extra]) for _ in range(rnd.choice((1, 1, 2, 3, 4))))


def random_rule(rnd, n):
    """A rule as a file could hold it: duplicates and competing rules are common, some fields are odd."""
    kind = rnd.choice(policy.KINDS)
    title, artist = rnd.choice(TITLES), credit(rnd)
    if kind == 'artist':
        name = rnd.choice(ARTISTS)
        key = normalize(name) if rnd.random() < 0.9 else name            # a key typed by hand into the file
        label = name
    elif kind == 'viewer':
        key, label = rnd.choice(VIEWERS), f'name{rnd.randrange(3)}'
    else:
        key, label = song_key(title, artist), f'{title} — {artist}'
    junk = rnd.random() < 0.1                                            # song fields on other kinds
    return Rule(kind, key, label, rnd.choice(PROVIDERS) if kind == 'song' or junk else '',
                rnd.choice(IDS) if kind == 'song' or junk else '', reason=f'rule {n}')


def load(folder, rules):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'blocklist.json').write_text(json.dumps({'version': 1, 'rules': [vars(r) for r in rules]}),
                                           encoding='utf-8')
    return Blocklist(folder)


def ask_both(rnd, blocklist, linear, questions, extra_ids=(), extra_viewers=(), extra_artists=()):
    """The same random questions to both; returns how many matched. ``reason`` tells equal rules apart."""
    hits = 0
    for _ in range(questions):
        provider = rnd.choice(PROVIDERS)
        track_id = rnd.choice([*IDS, *extra_ids])
        title, artist = rnd.choice(TITLES), credit(rnd, extra_artists)
        got = blocklist.track_match(provider, track_id, title, artist)
        assert got == linear.track_match(provider, track_id, title, artist), (provider, track_id, title, artist)
        hits += got is not None
        got = blocklist.link_match(provider, track_id)
        assert got == linear.link_match(provider, track_id), (provider, track_id)
        hits += got is not None
        viewer = rnd.choice([*VIEWERS, *extra_viewers])
        got = blocklist.viewer_match(viewer)
        assert got == linear.viewer_match(viewer), viewer
        hits += got is not None
    return hits


# ---------------------------------------------------------------------- the same answers as before

@pytest.mark.parametrize('seed', range(40))
def test_random_competing_rules_match_as_the_linear_matcher_did(tmp_path, seed):
    rnd = random.Random(seed)
    # Rules without a key are not read from a file, so the comparison starts from what was loaded.
    blocklist = load(tmp_path, [random_rule(rnd, n) for n in range(rnd.choice((1, 3, 10, 60)))])
    linear = LinearMatcher(blocklist.rules())
    ask_both(rnd, blocklist, linear, 150)


@pytest.mark.parametrize('count', (0, 100, 5000))
def test_large_lists_match_as_the_linear_matcher_did(tmp_path, count):
    rnd = random.Random(f'size {count}')
    rules = []
    for n in range(count):
        rule = random_rule(rnd, n)
        if rnd.random() < 0.9:                       # mostly rules of their own, spread through the list
            m = rnd.randrange(count)
            rule.key = {'artist': f'band {m}', 'viewer': f'id-{m}', 'song': song_key(f'Song {m}', f'Band {m}')}[rule.kind]
            if rule.kind == 'song':
                rule.track_id = str(500_000 + m)
        rule.key = rule.key or f'key {n}'            # none skipped: exactly this many rules
        rules.append(rule)
    blocklist = load(tmp_path, rules)
    assert len(blocklist.rules()) == count
    linear = LinearMatcher(blocklist.rules())
    some = [rnd.randrange(count) for _ in range(60)] if count else [1, 2]
    hits = ask_both(rnd, blocklist, linear, 400, [str(500_000 + m) for m in some], [f'id-{m}' for m in some],
                    [f'BAND  {m}' for m in some])
    assert (hits > 100) == (count > 0)               # the questions really do meet the rules
    for m in some:
        for provider in PROVIDERS:
            song = (provider, 'other', f'song {m}', f'Band {m}')
            assert blocklist.track_match(*song) == linear.track_match(*song)


@pytest.mark.parametrize('seed', range(12))
def test_the_index_follows_every_change_and_a_reload(tmp_path, seed, monkeypatch):
    rnd = random.Random(f'changes {seed}')
    blocklist = load(tmp_path, [random_rule(rnd, n) for n in range(30)])
    monkeypatch.setattr(policy, 'write_atomically', lambda path, text: path.write_text(''.join(text),
                                                                                      encoding='utf-8'))
    linear = LinearMatcher(blocklist.rules())
    for step in range(60):
        have = blocklist.rules()
        what = rnd.choice(('add', 'add', 'remove', 'edit', 'rename', 'reload'))
        target = rnd.choice(have) if have else None
        try:
            if what == 'add' or target is None:
                kind, title, artist = rnd.choice(policy.KINDS), rnd.choice(TITLES), rnd.choice(ARTISTS)
                blocklist.add(kind, artist, key=rnd.choice(VIEWERS), provider=rnd.choice(PROVIDERS),
                              track_id=rnd.choice(IDS), title=title, artist=artist, reason=f'step {step}')
            elif what == 'remove':
                blocklist.remove(target.kind, target.key)
            elif what == 'edit':
                blocklist.edit(target.kind, target.key, label=rnd.choice(ARTISTS), title=rnd.choice(TITLES),
                               artist=rnd.choice(ARTISTS), reason=f'step {step}')
            elif what == 'rename':
                viewer = rnd.choice(VIEWERS)
                assert blocklist.viewer_match(viewer, f'new{step}') == linear.viewer_match(viewer, f'new{step}')
                assert blocklist.rules() == linear.rules             # only that rule's name changed
            else:
                blocklist = Blocklist(tmp_path)
        except BlocklistError:
            assert blocklist.rules() == have                         # refused: nothing changed
        linear = LinearMatcher(blocklist.rules())
        ask_both(rnd, blocklist, linear, 12)


def test_the_first_rule_wins_and_a_song_rule_before_any_artist_rule(tmp_path):
    song = song_key('Halo', 'Beyoncé & JAY-Z')
    rules = [Rule('artist', 'jay z', 'JAY-Z', reason='a1'), Rule('artist', 'beyonce', 'Beyoncé', reason='a2'),
             Rule('song', song, 'by title', 'spotify', 'S1', reason='s1'),
             Rule('song', 'other', 'by ID', 'apple_music', '100001', reason='s2'),
             Rule('song', song, 'by title again', 'apple_music', '100001', reason='s3'),
             Rule('viewer', 'v-1', 'first', reason='v1'), Rule('viewer', 'v-1', 'second', reason='v2')]

    def reason(match):
        return match.rule.reason
    b = load(tmp_path / 'a', rules)
    assert reason(b.track_match('apple_music', '100001', 'Halo', 'Beyoncé & JAY-Z')) == 's1'    # title before the ID rule
    assert reason(b.track_match('apple_music', '100001', 'Else', 'JAY-Z')) == 's2'
    assert reason(b.track_match('apple_music', 'x', 'Else', 'Beyoncé & JAY-Z')) == 'a1'         # list order, not credit order
    assert reason(b.link_match('apple_music', '100001')) == 's2'
    assert reason(b.viewer_match('v-1')) == 'v1'
    b = load(tmp_path / 'b', rules[::-1])
    assert reason(b.track_match('spotify', 'S1', 'Halo', 'Beyoncé & JAY-Z')) == 's3'
    assert reason(b.track_match('apple_music', 'x', 'Else', 'Beyoncé & JAY-Z')) == 'a2'
    assert reason(b.viewer_match('v-1')) == 'v2'


# ---------------------------------------------------------------------- the cost

def test_a_match_does_not_read_every_rule(tmp_path, monkeypatch):
    rules = [Rule('artist', f'band {n}', f'Band {n}') for n in range(2000)]
    rules += [Rule('viewer', f'id-{n}', f'viewer{n}') for n in range(1500)]
    rules += [Rule('song', song_key(f'Song {n}', 'Nobody'), f'Song {n}', 'apple_music', str(n)) for n in range(1500)]
    b = load(tmp_path, rules)
    reads = []
    original = Rule.__getattribute__

    def counted(self, name):
        if name in ('kind', 'key'):
            reads.append(name)
        return original(self, name)
    monkeypatch.setattr(Rule, '__getattribute__', counted)
    assert b.track_match('apple_music', '100001', 'Paper Comets', 'Juniper Vale') is None
    assert b.link_match('apple_music', '100001') is None
    assert b.viewer_match('v-fan', 'fan') is None
    assert len(reads) == 0
    assert b.track_match('apple_music', 'x', 'Paper Comets', 'Band 1999') is not None
    assert b.track_match('apple_music', 'x', 'Song 1499', 'Nobody') is not None
    assert b.link_match('apple_music', '1499') is not None
    assert b.viewer_match('id-1499', 'viewer1499') is not None
    assert len(reads) <= 8                          # the one rule found, copied for the answer


# ---------------------------------------------------------------------- failed saves, renames, threads

def test_a_change_that_cannot_be_saved_leaves_matching_as_it_was(tmp_path, monkeypatch):
    b = Blocklist(tmp_path)
    b.add('artist', 'Loud Band')
    b.add('song', '', title='Halo', artist='Beyoncé', provider='apple_music', track_id='100001')
    revision, before = b.snapshot()
    told = []
    b.listeners.append(lambda: told.append(1))

    def full(path, text):
        raise OSError('disk full')
    monkeypatch.setattr(policy, 'write_atomically', full)
    with pytest.raises(BlocklistError):
        b.add('artist', 'Quiet Band')
    with pytest.raises(BlocklistError):
        b.remove('artist', 'loud band')
    with pytest.raises(BlocklistError):
        b.edit('song', song_key('Halo', 'Beyoncé'), title='Halo', artist='Someone Else')
    assert b.track_match('apple_music', 'x', 'Song', 'Quiet Band') is None
    assert b.track_match('apple_music', 'x', 'Song', 'Loud Band')
    assert b.track_match('spotify', 'x', 'Halo', 'Beyonce') and b.link_match('apple_music', '100001')
    assert b.track_match('spotify', 'x', 'Halo', 'Someone Else') is None
    assert b.snapshot() == (revision, before) and told == []


def test_a_renamed_viewer_is_shown_under_the_new_name_even_if_it_cannot_be_saved(tmp_path, monkeypatch):
    b = Blocklist(tmp_path)
    b.add('viewer', 'oldname', key='v-9')
    b.add('artist', 'Loud Band')
    told = []
    b.listeners.append(lambda: told.append(1))
    earlier = b.viewer_match('v-9', 'oldname')
    revision = b.revision
    assert b.viewer_match('v-9', 'newname').rule.label == 'newname'
    assert b.revision == revision + 1 and b.viewer_match('v-9').rule.label == 'newname'
    assert [r.label for r in b.rules()] == ['newname', 'Loud Band'] == [r.label for r in Blocklist(tmp_path).rules()]
    assert earlier.rule.label == 'oldname' and told == []            # an answer already given does not change
    b.viewer_match('v-9', 'newname')
    assert b.revision == revision + 1                                # the same name again: nothing to save

    def full(path, text):
        raise OSError('disk full')
    monkeypatch.setattr(policy, 'write_atomically', full)
    assert b.viewer_match('v-9', 'third').rule.label == 'third' == b.rules('viewer')[0].label
    assert b.track_match('apple_music', 'x', 'Song', 'Loud Band')


def test_a_match_asked_during_a_save_that_fails_never_sees_that_rule(tmp_path, monkeypatch):
    b = Blocklist(tmp_path)
    b.add('artist', 'Loud Band')
    saving, asking, fail = threading.Event(), threading.Event(), threading.Event()

    def held(path, text):
        saving.set()
        assert fail.wait(10)
        raise OSError('disk full')
    monkeypatch.setattr(policy, 'write_atomically', held)
    refused, answers = [], []

    def add():
        try:
            b.add('artist', 'Quiet Band')
        except BlocklistError as exc:
            refused.append(str(exc))

    def ask():
        asking.set()
        answers.append(b.track_match('apple_music', 'x', 'Song', 'Quiet Band'))
        answers.append(b.track_match('apple_music', 'x', 'Song', 'Loud Band'))
    threads = [threading.Thread(target=add), threading.Thread(target=ask)]
    threads[0].start()
    assert saving.wait(10)
    threads[1].start()
    assert asking.wait(10)
    fail.set()
    for t in threads:
        t.join(10)
        assert not t.is_alive()
    assert 'disk full' in refused[0]
    assert answers[0] is None and answers[1].rule.label == 'Loud Band'


def test_matches_stay_whole_while_other_threads_change_the_list(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, 'write_atomically', lambda path, text: None)
    b = Blocklist(tmp_path)
    b.add('artist', 'Always Blocked')
    b.add('viewer', 'pest', key='v-pest')
    start, stop, problems = threading.Barrier(5), threading.Event(), []

    def change(n):
        start.wait(10)
        for i in range(150):
            b.add('song', '', title=f'Song {n}', artist='Comes And Goes', provider='apple_music', track_id=f'{n}')
            if b.link_match('apple_music', f'{n}') is None:          # its own change is seen at once
                problems.append(('added', n, i))
            b.remove('song', song_key(f'Song {n}', 'Comes And Goes'))
            if b.link_match('apple_music', f'{n}') is not None:
                problems.append(('removed', n, i))

    def ask(n):
        start.wait(10)
        while not stop.is_set():
            match = b.track_match('apple_music', f'{n}', f'Song {n}', 'Always Blocked')
            if match is None or (match.rule.kind, match.rule.key) not in (
                    ('artist', 'always blocked'), ('song', song_key(f'Song {n}', 'Comes And Goes'))):
                problems.append(('track', match))
            if b.viewer_match('v-pest', f'pest{n}') is None:
                problems.append(('viewer', n))
    writers = [threading.Thread(target=change, args=(n,)) for n in range(2)]
    readers = [threading.Thread(target=ask, args=(n,)) for n in range(2)]
    for t in writers + readers:
        t.start()
    start.wait(10)
    for t in writers:
        t.join(60)
    stop.set()
    for t in readers:
        t.join(10)
    assert not any(t.is_alive() for t in writers + readers)
    assert problems == []
    assert sorted(r.kind for r in b.rules()) == ['artist', 'viewer']
