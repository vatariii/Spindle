"""Explicit-first recording policy with an opt-in clean request."""
from spindle.catalog import (Catalog, prefer_standard_edition, prefer_variant, split_clean_request,
                             track_from_api)
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.queue_store import QueueStore
from spindle.settings import Settings


def item(track_id, name, artist, explicitness, collection='SOS'):
    return {'kind': 'song', 'trackId': track_id, 'trackName': name, 'artistName': artist,
            'collectionName': collection, 'trackTimeMillis': 153000,
            'trackViewUrl': f'https://music.apple.com/us/song/x/{track_id}',
            'trackExplicitness': explicitness}


CLEAN = item(111, 'Kill Bill', 'SZA', 'cleaned')
EXPLICIT = item(222, 'Kill Bill', 'SZA', 'explicit')
LIVE = item(333, 'Kill Bill (Live)', 'SZA', 'explicit')


def test_explicitness_captured_from_catalog():
    assert track_from_api(EXPLICIT).explicitness == 'explicit'
    assert track_from_api({'trackId': 1}).explicitness == ''


def test_clean_marker_requires_explicit_syntax():
    assert split_clean_request('Kill Bill SZA (clean)') == ('Kill Bill SZA', True)
    assert split_clean_request('Kill Bill SZA [Clean]') == ('Kill Bill SZA', True)
    assert split_clean_request('Kill Bill SZA clean version') == ('Kill Bill SZA', True)
    # A song titled "Clean" must not be read as a clean request.
    assert split_clean_request('Clean Taylor Swift') == ('Clean Taylor Swift', False)
    assert split_clean_request('Taylor Swift Clean') == ('Taylor Swift Clean', False)


def test_explicit_preferred_over_clean_top_result():
    catalog = Catalog(fetch=lambda url: {'results': [CLEAN, EXPLICIT, LIVE]})
    assert catalog.best('Kill Bill SZA').track_id == '222'


def test_clean_request_selects_clean_variant():
    catalog = Catalog(fetch=lambda url: {'results': [EXPLICIT, CLEAN, LIVE]})
    assert catalog.best('Kill Bill SZA', prefer_clean=True).track_id == '111'


def test_never_substitutes_live_or_remix_for_missing_variant():
    chosen = track_from_api(CLEAN)
    live_only = [track_from_api(LIVE)]
    assert prefer_variant(chosen, live_only, prefer_clean=False) is chosen


def test_tied_results_prefer_the_standard_edition_over_alternate_albums():
    # Same order Apple's search returned for "imperfect for you Ariana Grande".
    albums = ['eternal sunshine deluxe: brighter days ahead (a cappella version)',
              'eternal sunshine deluxe: brighter days ahead (instrumental version)',
              'eternal sunshine',
              'eternal sunshine (slightly deluxe and also live)',
              'eternal sunshine deluxe: brighter days ahead',
              'eternal sunshine (slightly deluxe)']
    results = [item(1806212732 + i, 'imperfect for you', 'Ariana Grande', 'cleaned', album)
               for i, album in enumerate(albums)]
    chosen = Catalog(fetch=lambda url: {'results': results}).best('imperfect for you Ariana Grande')
    assert chosen.album == 'eternal sunshine'


def test_alternate_album_is_kept_when_the_requester_asks_for_it():
    acappella = track_from_api(item(2, 'imperfect for you', 'Ariana Grande', 'cleaned',
                                    'eternal sunshine deluxe: brighter days ahead (a cappella version)'))
    standard = track_from_api(item(1, 'imperfect for you', 'Ariana Grande', 'cleaned', 'eternal sunshine'))
    chosen = prefer_standard_edition(acappella, [acappella, standard],
                                     'imperfect for you Ariana Grande a cappella')
    assert chosen is acappella


def test_only_exact_title_and_artist_ties_are_reconsidered():
    acappella = track_from_api(item(2, 'imperfect for you', 'Ariana Grande', 'cleaned',
                                    'eternal sunshine (a cappella version)'))
    other = track_from_api(item(3, 'imperfect for you (acoustic)', 'Ariana Grande', 'cleaned',
                                'eternal sunshine'))
    assert prefer_standard_edition(acappella, [acappella, other], 'imperfect for you Ariana Grande') is acappella


def test_not_explicit_track_is_kept():
    plain = Track('Snooze', 'SZA', 'SOS', 1, '5', explicitness='notExplicit')
    assert prefer_variant(plain, [], prefer_clean=False) is plain


def _engine(tmp_path, catalog):
    store = QueueStore(tmp_path / 'requests.db')
    return store, CommandEngine(store, catalog, Settings(cooldown_seconds=0))


def test_chat_clean_request_is_persisted(tmp_path):
    catalog = Catalog(fetch=lambda url: {'results': [EXPLICIT, CLEAN]})
    store, engine = _engine(tmp_path, catalog)
    try:
        reply = engine.handle('1', 'fan', '!sr Kill Bill SZA (clean)')
        assert 'Kill Bill' in reply
        request = store.pending()[0]
        assert request.track_id == '111'
        assert request.clean_requested is True
    finally:
        store.close()


def test_chat_default_request_is_explicit(tmp_path):
    catalog = Catalog(fetch=lambda url: {'results': [CLEAN, EXPLICIT]})
    store, engine = _engine(tmp_path, catalog)
    try:
        engine.handle('1', 'fan', '!sr Kill Bill SZA')
        request = store.pending()[0]
        assert request.track_id == '222'
        assert request.clean_requested is False
        assert request.explicitness == 'explicit'
    finally:
        store.close()


def test_direct_link_to_clean_recording_counts_as_clean_request(tmp_path):
    linked = item(1111111, 'Kill Bill', 'SZA', 'cleaned')
    catalog = Catalog(fetch=lambda url: {'results': [linked]})
    store, engine = _engine(tmp_path, catalog)
    try:
        engine.handle('1', 'fan', '!sr https://music.apple.com/us/song/kill-bill/1111111')
        assert store.pending()[0].clean_requested is True
    finally:
        store.close()


# ---------------------------------------------- versions named by the request
# Live catalog results on Nov 24, 2026, in Apple's order.

BREAK_FREE = [
    item(1, 'Break Free (feat. Zedd)', 'Ariana Grande', 'notExplicit', 'My Everything (Bonus Tracks Edition)'),
    item(2, 'Break Free (A Capella)', 'Ariana Grande', 'notExplicit', 'Break Free (feat. Zedd) - Single'),
    item(3, 'Break Free (feat. Zedd)', 'Ariana Grande', 'notExplicit', 'My Everything (Tenth Anniversary Edition)'),
    item(4, 'Break Free (feat. Zedd)', 'Ariana Grande', 'notExplicit', 'Break Free (feat. Zedd) - Single'),
    item(5, 'Break Free (feat. Zedd)', 'Ariana Grande', 'notExplicit', 'My Everything'),
    item(6, 'Break Free (feat. Zedd) [Instrumental]', 'Ariana Grande', 'notExplicit',
         'Break Free (feat. Zedd) - Single'),
    item(7, 'break free (live)', 'Ariana Grande', 'notExplicit', 'k bye for now (swt live)'),
    item(8, 'Break Free', 'Dave Matthews Band', 'notExplicit', 'Walk Around The Moon'),
]

YES_AND = [
    item(11, 'yes, and?', 'Ariana Grande', 'cleaned', 'yes, and? - Single'),
    item(12, 'yes, and?', 'Ariana Grande', 'cleaned', 'eternal sunshine (slightly deluxe and also live)'),
    item(13, 'yes, and? (Remix)', 'Ariana Grande & Mariah Carey', 'cleaned', 'yes, and? (Remix) - Single'),
    item(14, 'yes, and? (Remix)', 'Ariana Grande & Mariah Carey', 'cleaned',
         'eternal sunshine (slightly deluxe and also live)'),
    item(15, 'yes, and? (Remix)', 'Ariana Grande & Mariah Carey', 'cleaned', 'eternal sunshine (slightly deluxe)'),
    item(16, 'Oh Santa! (feat. Ariana Grande & Jennifer Hudson)', 'Mariah Carey', 'notExplicit', 'Magical Christmas'),
    item(17, 'yes, and? (a cappella)', 'Ariana Grande', 'cleaned', 'yes, and? - Single'),
    item(18, 'yes, and? (instrumental)', 'Ariana Grande', 'notExplicit', 'yes, and?'),
]


def best(results, query):
    return Catalog(fetch=lambda url: {'results': results}).best(query)


def test_a_cappella_and_instrumental_titles_do_not_tie_with_the_song():
    # Was refused as "Several songs matched" because the A Capella title tied.
    chosen = best(BREAK_FREE, 'break free ariana grande')
    assert chosen.title == 'Break Free (feat. Zedd)'


def test_a_cappella_is_used_when_asked_for_in_either_spelling():
    assert best(BREAK_FREE, 'break free ariana grande a cappella').title == 'Break Free (A Capella)'
    assert best(BREAK_FREE, 'break free ariana grande acapella').title == 'Break Free (A Capella)'


def test_naming_the_featured_artist_does_not_pick_the_instrumental():
    assert best(BREAK_FREE, 'break free ariana grande zedd').title == 'Break Free (feat. Zedd)'


def test_naming_a_guest_artist_picks_the_version_they_are_on():
    chosen = best(YES_AND, 'yes and ariana grande mariah carey')
    assert (chosen.title, chosen.artist) == ('yes, and? (Remix)', 'Ariana Grande & Mariah Carey')
    chosen = best(YES_AND, 'yes and mariah carey')
    assert chosen.title == 'yes, and? (Remix)'


def test_without_the_guest_artist_the_original_is_kept():
    chosen = best(YES_AND, 'yes and ariana grande')
    assert (chosen.title, chosen.artist) == ('yes, and?', 'Ariana Grande')


def test_alternate_album_spelled_a_capella_is_avoided_on_a_tie():
    chosen = track_from_api(item(21, 'needy', 'Ariana Grande', 'explicit', 'thank u, next (A Capella)'))
    standard = track_from_api(item(22, 'needy', 'Ariana Grande', 'explicit', 'thank u, next'))
    assert prefer_standard_edition(chosen, [chosen, standard], 'needy ariana grande') is standard
