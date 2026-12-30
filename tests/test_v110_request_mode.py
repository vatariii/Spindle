"""1.1.0: how viewers may request songs (chat, Channel Points or both), as the command engine applies it.

Fakes only: no Twitch, no catalog, a throwaway database.
"""
import json
import types

import pytest

from spindle import request_mode as rm
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.queue_store import QueueStore
from spindle.settings import Settings


class Catalog:
    def best(self, query, prefer_clean=False):
        return Track(query.title(), 'Synthetic Artist', 'Album', 180000, f'id-{query}'.replace(' ', '-'),
                     'https://music.apple.com/us/song/x/1')


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, 'save', lambda self, directory=None: None)
    stores = []

    def build(mode=rm.POINTS, **more):
        s = Settings(cooldown_seconds=0, channel_points_reward_id='r', channel_points_reward_title='Play my song', **more)
        rm.set_request_mode(s, mode)
        store = QueueStore(tmp_path / f'q{len(stores)}.db')
        stores.append(store)
        engine = CommandEngine(store, Catalog(), s)
        engine.deferred_native_delivery = True
        return engine
    yield build
    for store in stores:
        store.close()


@pytest.mark.parametrize('enabled,only,mode', [(False, False, 'chat'), (False, True, 'chat'), (True, False, 'both'),
                                               (True, True, 'points'), (True, 'yes', 'both')])
def test_the_mode_comes_from_the_two_settings(enabled, only, mode):
    assert rm.request_mode(Settings(channel_points_enabled=enabled, channel_points_only=only)) == mode


def test_a_100_profile_keeps_what_it_had(tmp_path):
    for enabled, mode in ((False, 'chat'), (True, 'both')):
        (tmp_path / 'settings.json').write_text(json.dumps({
            'channel_points_enabled': enabled, 'auto_queue_v2_initialized': True,
            'strict_focus_guard_v054_initialized': True, 'background_delivery_alpha': True}), encoding='utf-8')
        assert rm.request_mode(Settings.load(tmp_path)) == mode
    assert rm.request_mode(Settings()) == 'chat'


def test_an_unknown_mode_changes_nothing():
    s = Settings()
    with pytest.raises(ValueError):
        rm.set_request_mode(s, 'free')
    assert rm.request_mode(s) == 'chat'


@pytest.mark.parametrize('command', ['!sr synthetic song', '!request synthetic song', '!sr'])
def test_points_only_points_a_viewer_to_the_reward(make, command):
    engine = make()
    reply = engine.handle('v', 'fan', command)
    assert reply == 'Song requests use Channel Points here. Redeem "Play my song" and type your song.'
    assert engine.store.active() == []


def test_points_only_leaves_the_streamer_moderators_and_the_other_commands_alone(make):
    engine = make()
    assert engine.handle('m', 'mod', '!sr first song', is_moderator=True).request_id
    assert engine.handle('b', 'streamer', '!sr second song', is_moderator=True, is_broadcaster=True).request_id
    assert engine.handle('local', 'Streamer', '!sr third song', is_moderator=True, is_broadcaster=True).request_id
    assert '3 total' in engine.handle('v', 'fan', '!queue')
    assert 'no pending requests' in engine.handle('v', 'fan', '!unrequest')


def test_a_redeemed_request_is_taken_in_every_mode(make):
    for mode, _label in rm.MODES:
        reply = make(mode).handle('v', 'fan', '!sr synthetic song', redeemed=True)
        assert reply.request_id and reply.song == 'Synthetic Song — Synthetic Artist'
        assert reply.after == 'Spindle will add it to Apple Music automatically.'
        assert str(reply) == f'♫ Request #{reply.request_id} accepted: {reply.song}. {reply.after}'


@pytest.mark.parametrize('mode', [rm.CHAT, rm.BOTH])
def test_chat_and_both_take_chat_requests(make, mode):
    assert make(mode).handle('v', 'fan', '!sr synthetic song').request_id


def test_requests_off_closes_both_ways(make):
    engine = make(requests_enabled=False)
    for redeemed in (False, True):
        assert engine.handle('v', 'fan', '!sr synthetic song', redeemed=redeemed) == 'Song requests are currently closed.'


def test_points_only_says_so_when_points_cannot_be_taken(make):
    engine = make()
    engine.points_open = lambda: False
    closed = 'Song requests use Channel Points here, and they cannot be taken right now.'
    assert engine.handle('v', 'fan', '!sr synthetic song') == closed

    def broken():
        raise RuntimeError
    engine.points_open = broken
    assert engine.handle('v', 'fan', '!sr synthetic song') == closed
    engine.points_open = lambda: True
    assert 'Redeem "Play my song"' in engine.handle('v', 'fan', '!sr synthetic song')
    engine.settings.channel_points_reward_title = ''
    assert 'Redeem the song request reward' in engine.handle('v', 'fan', '!sr synthetic song')


def test_the_words_for_each_mode():
    s = types.SimpleNamespace(channel_points_enabled=False, channel_points_only=False, channel_points_reward_id='r',
                              channel_points_reward_title='Play my song')
    assert '!sr' in rm.how_viewers_request(s) and 'redeem' not in rm.how_viewers_request(s).lower()
    rm.set_request_mode(s, rm.POINTS)
    assert '"Play my song"' in rm.how_viewers_request(s) and '!sr' not in rm.how_viewers_request(s)
    assert rm.about_chat(s, 'Off. ' + rm.CHAT_WORKS) == 'Off. ' + rm.CHAT_CLOSED
    rm.set_request_mode(s, rm.BOTH)
    assert '!sr' in rm.how_viewers_request(s) and '"Play my song"' in rm.how_viewers_request(s)
    assert rm.about_chat(s, 'Off. ' + rm.CHAT_WORKS) == 'Off. ' + rm.CHAT_WORKS
