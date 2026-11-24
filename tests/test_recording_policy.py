"""Explicit-first recording policy with an opt-in clean request."""
from spindle.catalog import Catalog, prefer_variant, split_clean_request, track_from_api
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
