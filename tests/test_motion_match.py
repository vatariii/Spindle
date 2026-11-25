"""Animated artwork is only ever shown for the exact release that is playing.

Album titles here are real Apple Music releases, the same cases Tonearm's
method is checked against, so the independent implementation agrees with it.
"""
from spindle.motion import match as m


def test_names_normalize_case_accents_apostrophes_and_ampersands():
    assert m.normalize_name('Beyoncé') == 'beyonce'
    assert m.normalize_name('Sigur Rós') == 'sigur ros'
    assert m.normalize_name('Don’t Stop  Me Now!') == 'dont stop me now'
    assert m.normalize_name('Simon & Garfunkel') == 'simon and garfunkel'
    assert m.normalize_name('  AC/DC ') == 'ac dc'
    assert m.normalize_name('Motörhead') == 'motorhead'
    assert m.normalize_name('Łona') == 'lona'
    assert m.normalize_name('Beyoncé') == 'beyonce'          # decomposed accent
    assert m.normalize_name('宇多田ヒカル') == '宇多田ヒカル'          # other scripts are kept
    assert m.normalize_name('ガ') == 'ガ'                              # and are not decomposed


def test_album_keys_split_base_title_and_edition():
    rumours = m.album_key('Rumours (Super Deluxe)')
    assert rumours.base == 'rumours' and rumours.edition == {'super', 'deluxe'}
    assert m.album_key('Kyoto - Single').edition == {'single'}
    assert m.album_key('Kyoto – Single').base == 'kyoto'
    assert '2019' in m.album_key('Abbey Road (2019 Mix)').edition
    assert m.album_key('OK Computer OKNOTOK 1997 2017').edition == frozenset()
    glory = m.album_key("(What's the Story) Morning Glory?")
    assert glory.base == 'whats the story morning glory' and not glory.edition
    assert m.album_key('Midnights (Deluxe Edition)') == m.album_key('Midnights [Deluxe]')
    assert m.album_key("Red (Taylor's Version)").edition == {'taylors'}
    assert m.album_key('Wish You Were Here - 2011 Remastered Version').edition == {'2011', 'remaster'}
    assert m.album_key('HIT ME HARD AND SOFT').base == 'hit me hard and soft'


def test_only_compatible_editions_share_an_animated_cover():
    assert m.compatible_album_title('Doo-Wops & Hooligans (Deluxe)', 'Doo-Wops & Hooligans')
    assert m.compatible_album_title('The Diary of Alicia Keys', 'The Diary of Alicia Keys (20th Anniversary)')
    assert m.compatible_album_title('eternal sunshine deluxe: brighter days ahead', 'eternal sunshine')
    assert m.compatible_album_title("B'Day (20th Anniversary Deluxe Edition)", "B'Day")
    assert m.compatible_album_title('SOS', 'SOS')
    assert not m.compatible_album_title('Midnights (3am Edition)', 'Midnights (Deluxe Edition)')
    assert not m.compatible_album_title('Wicked: For Good - The Soundtrack', 'Wicked: The Soundtrack')
    assert not m.compatible_album_title('The Diary of Alicia Keys', 'The Diary of Alicia Keys II')
    assert not m.compatible_album_title('', 'The Diary of Alicia Keys')


def test_edition_fallback_query_keeps_the_album_identity():
    assert m.base_album_query('Doo-Wops & Hooligans (Deluxe)') == 'Doo-Wops & Hooligans'
    assert m.base_album_query('eternal sunshine deluxe: brighter days ahead') == 'eternal sunshine'
    assert m.base_album_query('The Diary of Alicia Keys') == ''
    assert m.base_album_query('Wicked: For Good - The Soundtrack') == ''


def test_artist_keys_offer_the_full_credit_then_the_lead():
    assert m.artist_keys('Ariana Grande & Mariah Carey') == ['ariana grande and mariah carey', 'ariana grande']
    assert m.artist_keys('Daydream') == ['daydream']
    assert m.artist_keys('') == []


def test_official_credit_must_contain_the_complete_playing_name():
    album_artist = ''
    assert m.catalog_artist_matches('Ariana Grande', album_artist, 'Wicked Movie Cast, Cynthia Erivo & Ariana Grande')
    assert m.catalog_artist_matches('Ariana Grande', album_artist, 'Wicked Movie Cast, Cynthia Erivo and Ariana Grande')
    assert not m.catalog_artist_matches('Cynthia Erivo', album_artist, 'Wicked Movie Cast, Ariana Grande')
    assert not m.catalog_artist_matches('Erivo', album_artist, 'Wicked Movie Cast, Cynthia Erivo & Ariana Grande')
    assert m.catalog_artist_matches('Track Artist', 'Various Artists', 'Various Artists')   # compilation
    assert not m.catalog_artist_matches('', '', 'SZA')
    assert not m.catalog_artist_matches('SZA', '', '')


def test_soundtrack_performer_needs_the_exact_track_on_the_exact_edition():
    album = 'The Little Mermaid (Original Motion Picture Soundtrack)'
    composers = 'Alan Menken, Lin-Manuel Miranda & Various Artists'
    args = dict(title='Part of Your World', artist='Halle', album=album, official_artist=composers,
                official_album=album, official_id=1684317222, motion_artist=composers, motion_album=album)
    assert m.verified_soundtrack_track(**args, track_artist='Halle', track_title='Part of Your World')
    assert not m.verified_soundtrack_track(**args, track_artist='Melissa McCarthy', track_title='Part of Your World')
    assert not m.verified_soundtrack_track(**args, track_artist='Halle', track_title='Under the Sea')
    assert not m.verified_soundtrack_track(**{**args, 'motion_artist': 'Tim Mountain'},
                                           track_artist='Halle', track_title='Part of Your World')
    assert not m.verified_soundtrack_track(**{**args, 'motion_album': 'The Little Mermaid (Original Broadway Cast Recording)'},
                                           track_artist='Halle', track_title='Part of Your World')
    assert not m.verified_soundtrack_track(**{**args, 'official_album': album + ' [Deluxe Edition]'},
                                           track_artist='Halle', track_title='Part of Your World')
    assert not m.verified_soundtrack_track(**{**args, 'album': 'Daydream'},
                                           track_artist='Halle', track_title='Part of Your World')


def test_release_key_ignores_spelling_but_not_edition_or_quality():
    a = m.release_key('Ariana Grande', '', 'eternal sunshine (Deluxe)', 'balanced')
    assert a == m.release_key('ARIANA GRANDE', '', 'Eternal Sunshine [Deluxe]', 'balanced')
    assert a != m.release_key('Ariana Grande', '', 'eternal sunshine', 'balanced')
    assert a != m.release_key('Ariana Grande', '', 'eternal sunshine (Deluxe)', 'maximum')



def test_a_different_recording_never_shares_a_cover():
    for wanted, returned in (("1989 (Taylor's Version)", '1989'), ('Speak Now', "Speak Now (Taylor's Version)"),
                             ('Folklore (Live)', 'Folklore'), ('After Hours', 'After Hours (Remixes)'),
                             ('After Hours', 'After Hours (Instrumental)'), ('Abbey Road (2019 Mix)', 'Abbey Road')):
        assert not m.compatible_album_title(wanted, returned), (wanted, returned)
    assert m.compatible_album_title('Rumours (Super Deluxe)', 'Rumours')        # packaging only
    assert m.compatible_album_title('SOS', 'SOS Deluxe: Lana')


def test_a_title_that_merely_contains_deluxe_keeps_its_name():
    assert m.base_album_query('Love Deluxe') == ''                              # an album title, not an edition
    assert not m.compatible_album_title('Love Deluxe', 'Love')
    assert not m.compatible_album_title('The Deluxe Life', 'The')
