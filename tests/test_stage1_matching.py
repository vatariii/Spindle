"""Stage 1 B2 (explicit-content policy) and B4 (song-match confidence).

Synthetic catalog answers only: Apple Music through Catalog's injectable fetch, Spotify through a
fake provider and tools/spotify_sim.py. Nothing reaches the network.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

import spotify_sim  # noqa: E402

from spindle import matching  # noqa: E402
from spindle.catalog import Catalog, CatalogError  # noqa: E402
from spindle.commands import CommandEngine  # noqa: E402
from spindle.matching import (ALLOW, CLEAN, CLEAN_ONLY, EXPLICIT, NO_EXPLICIT, UNKNOWN,  # noqa: E402
                              admission_refusal, content_class, explicit_policy)
from spindle.models import Track  # noqa: E402
from spindle.providers.contracts import Availability, ProviderTrack, Rating, SPOTIFY, TrackRef  # noqa: E402
from spindle.providers.session import ProviderSession  # noqa: E402
from spindle.providers.spotify.catalog import SpotifyCatalog  # noqa: E402
from spindle.queue_store import QueueStore  # noqa: E402
from spindle.settings import Settings  # noqa: E402

CHAT_LIMIT = 400


# ------------------------------------------------------------------ synthetic catalogs

def song(tid, name, artist, album='Album', ms=200000, exp='notExplicit'):
    item = {'kind': 'song', 'trackId': tid, 'collectionName': album, 'trackTimeMillis': ms,
            'trackViewUrl': f'https://music.apple.com/us/song/x/{tid}', 'trackExplicitness': exp}
    if name is not None:
        item['trackName'] = name
    if artist is not None:
        item['artistName'] = artist
    return item


class Fetch:
    """Answers every catalog URL with the same results and remembers the URLs asked."""

    def __init__(self, results):
        self.results, self.urls = results, []

    def __call__(self, url):
        self.urls.append(url)
        return {'results': list(self.results)}


def apple(query, results, **kw):
    return Catalog(fetch=Fetch(results)).best(query, **kw)


def spot(n, title, artists, explicit=False, playable=None, ms=200000):
    return ProviderTrack(TrackRef(SPOTIFY, f'synth{n:017d}'), title, tuple(artists), 'Album', ms,
                         Rating.EXPLICIT if explicit else Rating.UNKNOWN,
                         {True: Availability.AVAILABLE, False: Availability.UNAVAILABLE}.get(playable,
                                                                                            Availability.UNKNOWN),
                         f'https://open.spotify.com/track/synth{n:017d}')


class FakeSpotify:
    id = SPOTIFY

    def __init__(self, results, linked=None):
        self.results, self.linked, self.searches = results, linked, []

    def search(self, query, limit=10):
        self.searches.append(query)
        return list(self.results)

    def resolve(self, link):
        return self.linked


def spotify(query, results, prefer_clean=False):
    return SpotifyCatalog(FakeSpotify(results)).best(query, prefer_clean=prefer_clean)


# ------------------------------------------------------------------ B4: Apple Music

UP = [song(1, 'Up', 'Shania Twain'), song(2, 'Up', 'Cardi B', exp='explicit')]
BLINDING = [song(5, 'Blinding Lights (Remix)', 'The Weeknd & ROSALÍA'),
            song(6, 'Blinding Lights', 'The Weeknd', 'After Hours'),
            song(7, 'Blinding Lights (Live)', 'The Weeknd', 'Live at SoFi')]
HELLO = [song(15, 'Hello', 'Adele', '25', ms=295000), song(16, 'Hello', 'Adele', 'Hello - Single'),
         song(17, 'Hello', 'Lionel Richie')]


@pytest.mark.parametrize('query, results, expected', [
    # short titles
    ('up cardi b', UP, 2),
    ('up shania twain', UP, 1),
    # typos: one misspelt word is still a match
    ('bohemian rhapsdy queen', [song(3, 'Bohemian Rhapsody', 'Queen')], 3),
    ('shape of you ed sheran', [song(4, 'Shape of You', 'Ed Sheeran')], 4),
    # multiple versions and remixes: the plain recording unless the request names the version
    ('blinding lights the weeknd', BLINDING, 6),
    ('blinding lights remix the weeknd', BLINDING, 5),
    ('blinding lights live the weeknd', BLINDING, 7),
    ('live your life t.i.', [song(9, 'Live Your Life (feat. Rihanna)', 'T.I.')], 9),     # "live" is in the title
    ('lightning crashes live', [song(30, 'Lightning Crashes', 'LIVE', 'Throwing Copper')], 30),   # the band
    ('wonderwall acoustic oasis', [song(31, 'Wonderwall', 'Oasis', 'Acoustic Sessions')], 31),  # the album
    # punctuation and diacritics
    ('beyonce amen', [song(20, 'AMEN', 'Beyoncé')], 20),
    ('mo final song', [song(21, 'Final Song', 'MØ')], 21),
    ('yes and ariana grande', [song(22, 'yes, and?', 'Ariana Grande')], 22),
    # non-Latin
    ('紅蓮華 lisa', [song(10, '紅蓮華', 'LiSA'), song(11, '紅蓮華 (Instrumental)', 'LiSA')], 10),
    ('кукла колдуна король и шут', [song(13, 'Кукла колдуна', 'Король и Шут')], 13),
    ('봄날 bts', [song(14, '봄날', 'BTS')], 14),
    # artist ambiguity resolved by naming the artist
    ('hello lionel richie', HELLO, 17),
    ('hello adele', HELLO, 15),
])
def test_apple_matches(query, results, expected):
    assert apple(query, results).track_id == str(expected)


@pytest.mark.parametrize('query, results, says', [
    ('up', UP, 'Several songs matched'),                                     # short title, two artists
    ('hello', HELLO, 'Several songs matched'),       # a second copy of Adele's no longer hides Lionel Richie
    ('bohemin rapsody', [song(3, 'Bohemian Rhapsody', 'Queen')], 'could not confidently match'),
    ('the killers', [song(18, 'Mr. Brightside', 'The Killers'), song(19, 'The Man', 'The Killers')],
     'could not confidently match'),                                         # the artist only
    ('ghost song', [song(23, 'Ghost Song', None)], 'could not confidently match'),       # no artist
    ('ghost artist', [song(24, None, 'Ghost Artist')], 'could not confidently match'),   # no title
    ('paper comets lanterns', [song(26, 'Comet', 'Paper Kites')], 'could not confidently match'),
    ('nothing here', [], 'could not find that song'),                        # nothing in the catalog
    ('blinding lights acoustic the weeknd', [song(6, 'Blinding Lights', 'The Weeknd', 'After Hours')],
     'not an acoustic version'),
    ('kill bill live sza', [song(8, 'Kill Bill', 'SZA', 'SOS', exp='explicit')], 'not a live version'),
])
def test_apple_uncertain_requests_are_refused_not_guessed(query, results, says):
    with pytest.raises(CatalogError, match=says) as caught:
        apple(query, results)
    assert len(str(caught.value)) <= CHAT_LIMIT


def test_a_missing_version_reply_says_how_to_get_the_recording_found():
    with pytest.raises(CatalogError) as caught:
        apple('kill bill live sza', [song(8, 'Kill Bill', 'SZA', 'SOS', exp='explicit')])
    assert str(caught.value) == ('I found Kill Bill — SZA, but not a live version. Leave out "live" for that '
                                 'recording, or use an Apple Music song link.')


def test_exact_ties_prefer_a_plausible_length_then_catalog_order():
    no_length = song(25, 'Hello', 'Adele', 'Hello - Single', ms=0)
    normal = song(15, 'Hello', 'Adele', '25', ms=295000)
    assert apple('hello adele', [no_length, normal]).track_id == '15'
    # Same length: the catalog's order decides, every time.
    first, second = song(40, 'Hello', 'Adele', 'A'), song(41, 'Hello', 'Adele', 'B')
    assert {apple('hello adele', [first, second]).track_id for _ in range(5)} == {'40'}
    assert apple('hello adele', [second, first]).track_id == '41'


def test_rank_is_deterministic_and_scores_first():
    tracks = [Track('Hello', 'Adele', duration_ms=0), Track('Hello', 'Adele', duration_ms=200000),
              Track('Hello', 'Lionel Richie', duration_ms=200000)]
    ranked = matching.rank('hello adele', tracks)
    assert [t for _, t in ranked][:2] == [tracks[1], tracks[0]]
    assert ranked == matching.rank('hello adele', tracks)


def test_a_long_title_reply_stays_chat_sized():
    long = 'Song ' + 'word ' * 120
    with pytest.raises(CatalogError) as caught:
        apple('song word live band', [song(50, long, 'Band')])
    assert len(str(caught.value)) <= CHAT_LIMIT


def test_an_apple_link_is_an_exact_id_never_a_search():
    fetch = Fetch([song(1234567, 'Kill Bill', 'SZA', exp='explicit'), song(7654321, 'Kill Bill', 'SZA', exp='cleaned')])
    track = Catalog(fetch=fetch).best('https://music.apple.com/us/song/kill-bill/1234567', prefer_clean=True)
    assert track.track_id == '1234567'
    assert fetch.urls and all('/lookup?' in url for url in fetch.urls)


# ------------------------------------------------------------------ B4: Spotify (synthetic)

def test_spotify_no_longer_takes_the_first_result_blindly():
    results = [spot(1, 'Hello', ['Lionel Richie']), spot(2, 'Hello', ['Adele'])]
    assert spotify('hello adele', results).title == 'Hello' and spotify('hello adele', results).artist == 'Adele'
    with pytest.raises(CatalogError, match='Several songs matched'):
        spotify('hello', results)


def test_spotify_prefers_the_original_over_a_remix_ranked_first():
    results = [spot(8, 'Copper Rain (Remix)', ['The Lanterns', 'DJ X']), spot(9, 'Copper Rain', ['The Lanterns'])]
    assert spotify('copper rain', results).track_id == spot(9, 'x', ['y']).ref.native_id
    assert spotify('copper rain remix', results).track_id == spot(8, 'x', ['y']).ref.native_id


@pytest.mark.parametrize('query, results, says', [
    ('mira vale', [spot(4, 'Harbour Lights', ['Mira Vale']), spot(3, 'Glass Harbour', ['Mira Vale'])],
     'Add the artist or use a Spotify song link'),
    ('nothing', [], 'could not find that song'),
    ('tin moon', [spot(10, 'Tin Moon', ['Juniper', 'Ash'], playable=False)], 'cannot be played on Spotify'),
])
def test_spotify_uncertain_or_unavailable_requests_are_refused(query, results, says):
    with pytest.raises(CatalogError, match=says):
        spotify(query, results)


def test_spotify_typos_and_non_latin_still_match():
    assert spotify('coper rain lanterns', [spot(9, 'Copper Rain', ['The Lanterns'])]).title == 'Copper Rain'
    assert spotify('紅蓮華', [spot(11, '紅蓮華', ['LiSA'])]).artist == 'LiSA'


def test_spotify_skips_an_unplayable_copy_of_the_same_recording():
    results = [spot(10, 'Tin Moon', ['Juniper', 'Ash'], playable=False), spot(12, 'Tin Moon', ['Juniper', 'Ash'])]
    assert spotify('tin moon', results).track_id == spot(12, 'x', ['y']).ref.native_id


def test_spotify_clean_request_never_uses_another_artists_song_of_the_same_name():
    results = [spot(5, 'Static Bloom', ['North Arcade'], explicit=True), spot(6, 'Static Bloom', ['Cover Band'])]
    track = spotify('static bloom north arcade', results, prefer_clean=True)
    assert (track.artist, track.explicitness) == ('North Arcade', 'explicit')
    same = results + [spot(7, 'Static Bloom', ['North Arcade'])]
    assert spotify('static bloom north arcade', same, prefer_clean=True).track_id == spot(7, 'x', ['y']).ref.native_id


def test_a_spotify_link_is_resolved_exactly_and_never_searched():
    linked = spot(3, 'Glass Harbour', ['Mira Vale'])
    provider = FakeSpotify([spot(1, 'Something Else', ['Other'])], linked=linked)
    track = SpotifyCatalog(provider).best(f'https://open.spotify.com/track/{linked.ref.native_id}')
    assert track.track_id == linked.ref.native_id and provider.searches == []


# ------------------------------------------------------------------ B2: classification and policy

@pytest.mark.parametrize('flag, kind', [
    ('explicit', EXPLICIT), ('cleaned', CLEAN), ('notExplicit', CLEAN), ('', UNKNOWN), (None, UNKNOWN),
    ('Explicit', UNKNOWN), ('clean', UNKNOWN), ('notexplicit', UNKNOWN), (1, UNKNOWN), ({'x': 1}, UNKNOWN),
])
def test_explicit_clean_and_unknown_are_distinct_and_malformed_flags_are_unknown(flag, kind):
    assert content_class(flag) == kind


class Bare:
    pass


@pytest.mark.parametrize('values, policy', [
    ({}, ALLOW),                                        # a Settings without the switch: today's behaviour
    ({'allow_explicit': True}, ALLOW),
    ({'allow_explicit': False}, NO_EXPLICIT),
    ({'allow_explicit': 'false'}, NO_EXPLICIT), ({'allow_explicit': 'true'}, ALLOW),
    ({'allow_explicit': 0}, NO_EXPLICIT), ({'allow_explicit': 1}, ALLOW),
    ({'allow_explicit': 'maybe'}, NO_EXPLICIT),         # malformed: fails closed
    ({'allow_explicit': None}, NO_EXPLICIT), ({'allow_explicit': 7}, NO_EXPLICIT),
    ({'allow_explicit': True, 'explicit_policy': CLEAN_ONLY}, CLEAN_ONLY),
    ({'allow_explicit': False, 'explicit_policy': 'nonsense'}, NO_EXPLICIT),
])
def test_policy_from_settings(values, policy):
    settings = Bare()
    settings.__dict__.update(values)
    assert explicit_policy(settings) == policy


def test_the_default_settings_allow_explicit_songs():
    assert explicit_policy(Settings()) == ALLOW


@pytest.mark.parametrize('flag, provider, policy, admitted', [
    ('explicit', 'apple_music', ALLOW, True),
    ('', 'apple_music', ALLOW, True),
    ('explicit', 'apple_music', NO_EXPLICIT, False),
    ('cleaned', 'apple_music', NO_EXPLICIT, True),
    ('notExplicit', 'apple_music', NO_EXPLICIT, True),
    ('', 'apple_music', NO_EXPLICIT, False),            # Apple always flags songs: a missing flag is not clean
    ('explicit', 'spotify', NO_EXPLICIT, False),
    ('', 'spotify', NO_EXPLICIT, True),                 # Spotify only flags explicit songs
    ('', 'spotify', CLEAN_ONLY, False),
    ('cleaned', 'apple_music', CLEAN_ONLY, True),
    ('', 'apple_music', CLEAN_ONLY, False),
    ('bogus', 'apple_music', NO_EXPLICIT, False),
])
def test_admission_by_policy(flag, provider, policy, admitted):
    track = Track('Song', 'Artist', explicitness=flag, provider=provider)
    refusal = admission_refusal(track, policy, provider, 'Spotify' if provider == 'spotify' else 'Apple Music')
    assert (refusal is None) == admitted
    assert refusal is None or len(refusal) <= CHAT_LIMIT


# ------------------------------------------------------------------ B2: Apple Music requests end to end

KB_EXPLICIT = song(222, 'Kill Bill', 'SZA', 'SOS', exp='explicit')
KB_CLEAN = song(111, 'Kill Bill', 'SZA', 'SOS', exp='cleaned')
SNOOZE = song(333, 'Snooze', 'SZA', 'SOS', exp='notExplicit')


@pytest.fixture
def chat(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    settings = Settings(cooldown_seconds=0, max_per_viewer=10)
    fetch = Fetch([])
    engine = CommandEngine(store, Catalog(fetch=fetch), settings)

    def say(text, results, user='fan', **kw):
        fetch.results = results
        return engine.handle(user, user, text, **kw)
    say.store, say.settings, say.fetch = store, settings, fetch
    yield say
    store.close()


def test_default_behaviour_is_unchanged(chat):
    chat('!sr Kill Bill SZA', [KB_CLEAN, KB_EXPLICIT])
    request = chat.store.pending()[0]
    assert (request.track_id, request.explicitness, request.clean_requested) == ('222', 'explicit', False)


def test_filter_prefers_the_clean_edition_of_the_same_song_and_delivers_it_as_clean(chat):
    chat.settings.allow_explicit = False
    reply = chat('!sr Kill Bill SZA', [KB_EXPLICIT, KB_CLEAN])
    assert 'Kill Bill' in reply and 'explicit' not in reply
    request = chat.store.pending()[0]
    # clean_requested makes Apple Music's delivery pick the clean row, not the explicit one.
    assert (request.track_id, request.explicitness, request.clean_requested) == ('111', 'cleaned', True)


def test_filter_refuses_when_only_the_explicit_version_is_found(chat):
    chat.settings.allow_explicit = False
    reply = chat('!sr Kill Bill SZA', [KB_EXPLICIT, song(9, 'Kill Bill', 'Other Artist', exp='cleaned')])
    assert reply == ('Kill Bill — SZA is marked explicit in Apple Music, and explicit songs are off on this '
                     'channel. Try another song.')
    assert chat.store.pending() == []                   # and no other artist's clean song instead


def test_filter_admits_a_song_with_no_explicit_version(chat):
    chat.settings.allow_explicit = False
    chat('!sr Snooze SZA', [SNOOZE])
    request = chat.store.pending()[0]
    assert (request.explicitness, request.clean_requested) == ('notExplicit', False)


@pytest.mark.parametrize('flag', ['', 'Explicit', None])
def test_filter_refuses_unknown_and_malformed_flags_on_apple_music(chat, flag):
    chat.settings.allow_explicit = False
    item = song(444, 'Saturn', 'SZA')
    if flag is None:
        del item['trackExplicitness']
    else:
        item['trackExplicitness'] = flag
    reply = chat('!sr Saturn SZA', [item])
    assert 'does not say whether Saturn — SZA is explicit' in reply
    assert chat.store.pending() == []


def test_filter_refuses_a_link_to_an_explicit_recording_without_searching(chat):
    chat.settings.allow_explicit = False
    linked = song(2222222, 'Kill Bill', 'SZA', 'SOS', exp='explicit')
    reply = chat('!sr https://music.apple.com/us/song/kill-bill/2222222', [linked, KB_CLEAN])
    assert 'marked explicit' in reply and chat.store.pending() == []
    assert all('/lookup?' in url for url in chat.fetch.urls)


def test_filter_applies_to_the_broadcaster_too(chat):
    chat.settings.allow_explicit = False
    assert 'marked explicit' in chat('!sr Kill Bill SZA', [KB_EXPLICIT], is_broadcaster=True)


def test_clean_marker_keeps_working_with_the_filter_off(chat):
    chat('!sr Kill Bill SZA (clean)', [KB_EXPLICIT, KB_CLEAN])
    request = chat.store.pending()[0]
    assert (request.track_id, request.clean_requested) == ('111', True)


def test_clean_marker_with_only_explicit_found_keeps_the_apple_review_path(chat):
    # Unchanged: Apple Music's delivery looks for the clean row itself and, if there is none, stops with
    # "did not show an exact clean match" for the streamer to review; it never adds the explicit row.
    chat('!sr Kill Bill SZA (clean)', [KB_EXPLICIT])
    request = chat.store.pending()[0]
    assert (request.explicitness, request.clean_requested) == ('explicit', True)


def test_clean_only_policy(chat):
    chat.settings.explicit_policy = CLEAN_ONLY
    assert 'marked explicit' in chat('!sr Kill Bill SZA', [KB_EXPLICIT])
    chat('!sr Snooze SZA', [SNOOZE])
    assert [r.track_id for r in chat.store.pending()] == ['333']


def test_turning_the_filter_on_leaves_pending_requests_alone_and_refuses_new_ones(chat):
    chat('!sr Kill Bill SZA', [KB_EXPLICIT], user='early')
    before = chat.store.pending()
    assert [(r.track_id, r.explicitness, r.status) for r in before] == [('222', 'explicit', 'pending')]

    chat.settings.allow_explicit = False                # the streamer switches the filter on
    assert 'marked explicit' in chat('!sr Kill Bill SZA', [KB_EXPLICIT], user='late')
    assert chat.store.pending() == before               # the accepted request is not changed or dropped

    chat.settings.allow_explicit = True                 # and off again
    chat('!sr Saturn SZA', [song(444, 'Saturn', 'SZA', exp='explicit')], user='later')
    assert [r.viewer_id for r in chat.store.pending()] == ['early', 'later']


def test_unsupported_catalog_data_is_refused_not_admitted(chat):
    chat.settings.allow_explicit = False
    odd = [{'kind': 'music-video', 'trackId': 1, 'trackName': 'Kill Bill', 'artistName': 'SZA'},
           {'kind': 'song', 'trackName': 'Kill Bill', 'artistName': 'SZA', 'trackExplicitness': 'cleaned'},
           {'kind': 'song', 'trackId': 2, 'trackName': ['Kill Bill'], 'artistName': 'SZA'},
           {'kind': 'song', 'trackId': 3, 'trackName': 'Kill Bill', 'artistName': 'SZA', 'trackTimeMillis': 'long'},
           'not an object', None]
    reply = chat('!sr Kill Bill SZA', odd)
    assert 'could not find that song' in reply and chat.store.pending() == []


@pytest.mark.parametrize('payload', [[], 'text', {'results': 'none'}, {'results': None}])
def test_an_unreadable_catalog_answer_is_unavailable_not_a_crash(tmp_path, payload):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        engine = CommandEngine(store, Catalog(fetch=lambda url: payload), Settings(cooldown_seconds=0))
        assert 'could not read' in engine.handle('fan', 'fan', '!sr Kill Bill SZA')
        assert store.pending() == []
    finally:
        store.close()


# ------------------------------------------------------------------ B2: Spotify requests end to end

@pytest.fixture
def spotify_chat(tmp_path):
    acct, api = spotify_sim.account()
    acct._sign_in(__import__('threading').Event())
    assert acct.connection() == 'connected'
    store = QueueStore(tmp_path / 'requests.db')
    settings = Settings(cooldown_seconds=0, max_per_viewer=10)
    engine = CommandEngine(store, None, settings, provider_session=ProviderSession.spotify(acct))

    def say(text, user='fan'):
        return engine.handle(user, user, text)
    say.store, say.settings, say.api = store, settings, api
    yield say
    store.close()
    acct.close()


def test_spotify_filter_refuses_explicit_and_admits_unflagged(spotify_chat):
    spotify_chat.settings.allow_explicit = False
    reply = spotify_chat('!sr static bloom')
    assert reply == ('Static Bloom — North Arcade is marked explicit in Spotify, and explicit songs are off on '
                     'this channel. Try another song.')
    spotify_chat('!sr glass harbour')
    assert [(r.title, r.explicitness) for r in spotify_chat.store.pending()] == [('Glass Harbour', '')]


def test_spotify_filter_uses_an_unflagged_copy_of_the_same_song(spotify_chat):
    api = spotify_chat.api
    copy = dict(api.tracks[spotify_sim.track_id(3)], id='synth90000000000000001', explicit=False)
    api.tracks[copy['id']] = copy
    spotify_chat.settings.allow_explicit = False
    spotify_chat('!sr static bloom')
    assert [r.track_id for r in spotify_chat.store.pending()] == [copy['id']]


def test_spotify_clean_only_refuses_everything_and_says_why(spotify_chat):
    spotify_chat.settings.explicit_policy = CLEAN_ONLY
    assert 'Spotify does not mark songs as clean' in spotify_chat('!sr glass harbour')
    assert spotify_chat.store.pending() == []


def test_spotify_clean_request_with_only_explicit_found_is_refused_honestly(spotify_chat):
    reply = spotify_chat('!sr static bloom (clean)')
    assert reply.startswith('Only an explicit version of Static Bloom — North Arcade turned up in Spotify')
    assert spotify_chat.store.pending() == []
    # Without the marker it is requested as before.
    spotify_chat('!sr static bloom')
    assert [r.explicitness for r in spotify_chat.store.pending()] == ['explicit']
