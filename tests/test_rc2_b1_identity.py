"""B1: song identity for titles in every script (RC2).

`catalog.norm` kept only a-z and 0-9, so a Japanese, Korean, Cyrillic or Greek
title normalised to an empty string. Every song by an artist then had the same
identity, and `!sr 夜に駆ける YOASOBI` could queue a different YOASOBI song.
"""
import re
import unicodedata
from pathlib import Path

import pytest

from spindle.catalog import Catalog, CatalogError, norm, relevance
from spindle.models import Track
from spindle.native_queue import played_track_match, queue_track_match, strict_track_match

TESTS = Path(__file__).resolve().parent


def _legacy_norm(text: str) -> str:
    """The 0.7.0rc1 implementation, kept here as the reference for ASCII and accented Latin."""
    s = ''.join(c for c in unicodedata.normalize('NFKD', text.lower()) if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[a-z0-9]+', s))


# Latin letters with no decomposition that the old rule silently dropped ("Mø" -> "m").
_DROPPED_LATIN = set('øØßæÆœŒłŁđĐðÐþÞıħĦŋŊŧŦĸ')


def _ascii_and_latin_corpus():
    corpus = {
        'AMEN', 'Beyoncé', 'COWBOY CARTER', 'needy', 'thank u, next', "we can't be friends (wait for your love)",
        'Kill Bill', 'SOS', 'P!nk', 'AC/DC', 'Ke$ha', '$uicideboy$', 'M83', 'blink-182', 'Sigur Rós', 'Motörhead',
        'Déjà Vu', 'Señorita', 'Ça plane pour moi', 'Ōkami', 'Café del Mar', 'Crème Brûlée', 'Für Elise',
        'Hold On, We\'re Going Home', 'Don’t Start Now', '“Slut!” (Taylor\'s Version) [From The Vault]',
        'Symphony No. 9 in D Minor, Op. 125 "Choral": IV. Presto', 'yes, and? (Remix)', 'A Cappella', 'a capella',
        'ＡＭＥＮ', 'Ⅳ', '½ Full', '2²', 'snake_case_title', '  spaced   out  ', '', '---', 'Tú Me Dejaste De Querer',
        'Ariana Grande & Mariah Carey', 'Cynthia Erivo, Ariana Grande & Wicked Movie Cast', 'Lady Gaga, Bruno Mars',
    }
    for path in TESTS.glob('test_*.py'):
        if path.name.startswith('test_rc2_b1'):
            continue
        for literal in re.findall(r"'([^'\\\n]{1,120})'|\"([^\"\\\n]{1,120})\"", path.read_text(encoding='utf-8')):
            corpus.add(literal[0] or literal[1])
    return sorted(s for s in corpus if all(
        ord(c) < 0x250 or unicodedata.category(c)[0] not in 'LM' for c in s) and not _DROPPED_LATIN & set(s))


def test_ascii_and_accented_latin_keys_are_unchanged():
    corpus = _ascii_and_latin_corpus()
    assert len(corpus) > 300            # every string literal in the existing tests, plus the list above
    changed = [s for s in corpus if norm(s) != _legacy_norm(s)]
    assert changed == []


def test_ascii_relevance_scores_are_unchanged_for_the_corpus(monkeypatch):
    import spindle.catalog as catalog
    words = [s for s in _ascii_and_latin_corpus() if norm(s)]
    queries, titles, artists = words[:40], words[40:80], words[80:120]
    pairs = [(q, Track(t, a)) for q in queries for t, a in zip(titles, artists)]
    pairs += [('AMEN Beyonce', Track('AMEN', 'Beyoncé')), ('yes and ariana grande mariah carey',
              Track('yes, and? (Remix)', 'Ariana Grande & Mariah Carey')), ('kill bill', Track('Kill Bill (Live)', 'SZA'))]
    new = [relevance(q, t) for q, t in pairs]
    monkeypatch.setattr(catalog, 'norm', _legacy_norm)
    assert [relevance(q, t) for q, t in pairs] == new


@pytest.mark.parametrize('title, artist', [
    ('夜に駆ける', 'YOASOBI'), ('アイドル', 'YOASOBI'), ('봄날', 'BTS'), ('Кукла колдуна', 'Король и Шут'),
    ('Καλημέρα', 'Νίκος Πορτοκάλογλου'), ('Gurenge (紅蓮華)', 'LiSA'), ('ばか', 'x'), ('はか', 'x'),
    ('हमें तुमसे प्यार कितना', 'किशोर कुमार'), ('أحبك', 'نانسي عجرم'), ('שלום', 'עידן רייכל'),
])
def test_non_latin_titles_have_a_non_empty_identity(title, artist):
    assert norm(title) and norm(artist)


def test_distinct_non_latin_titles_never_share_a_key():
    titles = ['夜に駆ける', 'アイドル', '群青', '怪物', 'ばか', 'はか', 'パン', 'バン', 'ハン', '봄날', '봄 날',
              'Кукла колдуна', 'мой', 'мои', 'Ελλάδα', 'हमें', 'हम', 'أحبك', 'أحب']
    keys = [norm(t) for t in titles]
    assert all(keys)
    # '봄날' and '봄 날' differ only by a space, which norm treats as a word boundary: that pair may share
    # tokens but not a key. Every other pair must differ.
    assert len(set(keys)) == len(keys)


def test_case_width_and_latin_greek_accents_still_fold():
    assert norm('ＹＯＡＳＯＢＩ') == norm('yoasobi') == 'yoasobi'
    assert norm('Beyoncé') == 'beyonce'
    assert norm('Καλημέρα') == norm('ΚΑΛΗΜΕΡΑ') == norm('καλημερα')
    assert norm('ｱｲﾄﾞﾙ') == norm('アイドル')                  # half-width katakana
    assert norm('Mø') == 'mo' and norm('Straße') == 'strasse' and norm('Kırmızı') == 'kirmizi'


def test_modifier_apostrophes_split_words_as_they_always_did():
    for text in ('Hawaiʻi', 'Donʼt Start Now', 'Kaʻau Crater Boys'):
        assert norm(text) == _legacy_norm(text)


def test_punctuation_and_mixed_scripts_split_into_words():
    assert norm('Gurenge (紅蓮華)') == 'gurenge 紅蓮華'
    assert norm('夜に駆ける — YOASOBI') == '夜に駆ける yoasobi'
    assert norm('🔥🔥🔥') == ''                                  # no letters at all: still empty


def _yoasobi_catalog(*titles):
    items = [{'kind': 'song', 'trackName': t, 'artistName': 'YOASOBI', 'collectionName': 'THE BOOK',
              'trackTimeMillis': 200000, 'trackId': 1000 + i,
              'trackViewUrl': f'https://music.apple.com/jp/song/x/{1000 + i}'} for i, t in enumerate(titles)]
    return Catalog(fetch=lambda url: {'results': items})


def test_a_japanese_request_queues_the_named_song_not_the_artists_first_result():
    # Apple ranked アイドル first; with the old rule both titles normalised to '' and
    # the first result was queued.
    catalog = _yoasobi_catalog('アイドル', '夜に駆ける', '群青')
    assert catalog.best('夜に駆ける YOASOBI').title == '夜に駆ける'
    assert catalog.best('群青 yoasobi').title == '群青'


def test_an_artist_alone_is_not_enough_evidence_for_a_song():
    with pytest.raises(CatalogError):
        _yoasobi_catalog('アイドル', '夜に駆ける').best('YOASOBI')


def test_titles_with_no_letters_never_count_as_the_same_song():
    items = [{'kind': 'song', 'trackName': t, 'artistName': 'Artist', 'collectionName': 'A',
              'trackTimeMillis': 1, 'trackId': 50 + i, 'trackViewUrl': ''} for i, t in enumerate(('🔥', '💧'))]
    with pytest.raises(CatalogError):
        Catalog(fetch=lambda url: {'results': items}).best('Artist')


def test_verification_matches_use_the_same_identity_rules():
    song = Track('夜に駆ける', 'YOASOBI')
    assert strict_track_match('夜に駆ける', 'YOASOBI', song)
    assert not strict_track_match('アイドル', 'YOASOBI', song)
    assert played_track_match('夜に駆ける', 'YOASOBI', Track('夜に駆ける', 'YOASOBI', playing=True))
    assert not played_track_match('夜に駆ける', 'YOASOBI', Track('アイドル', 'YOASOBI', playing=True))
    assert queue_track_match('봄날', 'BTS — YOU NEVER WALK ALONE', Track('봄날', 'BTS'))
    assert not queue_track_match('Не моё', 'x', Track('Моё', 'x'))
    assert not strict_track_match('🔥', 'Artist', Track('💧', 'Artist'))
