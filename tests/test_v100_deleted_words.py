"""1.0.0 Stage 3: "Disconnect and delete Spotify data" also deletes what the window keeps in memory that can
name a song of Spotify's: Activity, the delivery steps, Spindle's replies in chat, the answer under the
request box and the tray's menus. A line that arrives after the deletion does not bring one back.

Offscreen, in a throwaway data folder, with invented songs and the Spotify stand-in of
tools/spotify_sim.py. The lines are real ones: from the delivery worker's own step, from the Twitch
client's handling of a chat message, and from the request box.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time

import pytest

from test_v091_privacy import spotify_window  # noqa: F401  (a fixture)
from test_v100_identity import drain, flush, players, playing_on_spotify, window  # noqa: F401
from test_v100_trial_switch import HOME, delete, said, surfaces, to_apple, to_spotify

import spotify_sim

# Every title and artist of the stand-in, and its links and IDs. "Ash" is left out: too short to look for.
SPOTIFYS = sorted({song[0] for song in spotify_sim._SONGS} | {a for song in spotify_sim._SONGS for a in song[1]}
                  - {'Ash'}) + ['open.spotify.com', spotify_sim.track_id(1)[:18]]
ACCEPTED = 'Spotify accepted request'
ADDED = 'Automatically added to Apple Music Up Next: Home Again'


# ------------------------------------------------------------------ helpers

def chat(w):
    """The Twitch client as the window has it, without a connection: what it would post is kept here."""
    from spindle.twitch import TwitchClient
    client = TwitchClient.__new__(TwitchClient)
    client.user_id, client._sent_id_set, client.engine = 'owner', set(), w.engine
    client.on_message, client.on_status = w.bus.chat.emit, lambda line: w.bus.twitch_status.emit(client, line)
    client.posted = []

    async def send(message):
        client.posted.append(str(message))
    client._send = send

    def says(viewer, text, moderator=False):
        asyncio.run(client._process_chat_event({
            'message': {'text': text}, 'message_id': f'm{len(client.posted)}', 'chatter_user_id': f'id-{viewer}',
            'chatter_user_name': viewer, 'badges': [{'set_id': 'moderator'}] if moderator else []}))
        return client.posted[-1]
    return says


def elsewhere(work, *args, **kwargs):
    """``work`` on a thread of its own, finished. What it told the window is still on its way: the event
    loop has not run since."""
    failed = []

    def run():
        try:
            work(*args, **kwargs)
        except BaseException as exc:            # noqa: BLE001  (shown by the test)
            failed.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(20)
    assert not thread.is_alive() and not failed, failed


def kept(w) -> dict:
    """Every place in memory that holds lines, as text."""
    found = {'entries': w.entries, 'delivery steps': w.delivery_log, 'activity': w.activity, 'chat': w.chat_log,
             'reasons': w.reasons.reasons, 'request box': w.local_feedback.text(),
             'chat lists': [vars(c.model_) for c in (w.studio_page.chat, w.studio_page.chat_full)],
             'Activity list': w.activity_page.model.entries}
    if w.tray is not None:
        menus = [w.tray.contextMenu(), w._tray_recovery, *(a.menu() for a in w._tray_recovery.actions() if a.menu())]
        found['tray'] = [w.tray.toolTip()] + [(a.text(), a.toolTip(), a.data()) for m in menus for a in m.actions()]
    return {name: str(words) for name, words in found.items()}


def everything(w) -> dict:
    roots = dict(surfaces(w))
    if w.listen_window is not None:
        roots['Listen'] = w.listen_window
    return {**kept(w), **{name: said(root) for name, root in roots.items()}}


def assert_nothing_of_spotifys(w):
    found = {(name, word) for name, words in everything(w).items() for word in SPOTIFYS if word in words}
    assert not found


def lines(w) -> str:
    return ' | '.join(message for _when, message, _kind in w.entries)


def replies(w) -> dict:
    """The latest reply to each viewer, by who and what they typed."""
    return {(e['who'], e['message']): e['reply'] for e in w.chat_log}


def apple_said(w, monkeypatch, says):
    """A request from chat for Apple Music, and the worker's line about it."""
    from spindle.native_queue import Delivery
    assert w.active_provider() == 'apple_music'
    monkeypatch.setattr(w.apple_session.catalog, 'best', lambda query, prefer_clean=False: HOME, raising=False)
    monkeypatch.setattr(w.auto_queue.apple, 'deliver_gated',
                        lambda track, gate, position: Delivery(gate(''), '', add_attempted=True))
    assert 'Home Again' in says('anya', '!sr home again')
    w.auto_queue.run_once()
    flush(w)
    assert ADDED in lines(w)


def spotify_said(w, says):
    """Requests from chat and from the request box for Spotify, the worker's lines about them, and the
    other commands whose answer names a song."""
    assert 'Slow Orbit' in says('bea', '!sr slow orbit')
    w.auto_queue.run_once()
    assert 'Paper Comets' in says('cleo', '!song')
    assert 'Glass Harbour' in says('dana', '!sr glass harbour')
    assert 'Glass Harbour' in says('dana', '!queue')
    assert 'Copper Rain' in says('eli', '!sr copper rain')
    says('eli', '!remove 3')
    assert 'Paper Comets' in says('mo', '!block song', moderator=True)
    w.query.setText('lighthouse radio')
    w.add_local()
    assert drain(lambda: not w._local_busy)
    w.auto_queue.run_once()
    flush(w)
    assert ACCEPTED in lines(w) and 'Lighthouse Radio' in w.local_feedback.text()


def look_everywhere(w):
    """Each page once on screen, and the tray's menu once open, so each has something to lose."""
    for page in ('activity', 'studio', 'now'):
        w.show_page(page)
        flush(w)
    w.studio_page.refresh()
    if w.tray is not None:
        w._fill_tray_song()
        w._fill_tray_recovery()


@pytest.fixture
def both(window, monkeypatch):  # noqa: F811
    """Lines about Apple Music's requests, then about Spotify's, with every window open."""
    w = window
    w.says = chat(w)
    account, w.api, gate = w.start_spotify()
    gate.let_go()
    w.account = account
    apple_said(w, monkeypatch, w.says)
    to_spotify(w)
    assert drain(lambda: playing_on_spotify(w))
    players(w)
    spotify_said(w, w.says)
    look_everywhere(w)
    return w


# ------------------------------------------------------------------ the deletion

@pytest.mark.parametrize('page', ('now', 'studio', 'activity', 'settings'))
def test_no_line_in_memory_or_on_a_page_names_a_song_of_spotifys(both, page):
    w = both
    before = everything(w)
    for place in ('entries', 'delivery steps', 'activity', 'chat', 'request box', 'chat lists', 'Activity list',
                  'Now', 'Studio', 'Activity', 'Mini', 'Micro', 'Listen'):
        assert any(word in before[place] for word in SPOTIFYS), place       # each had one to lose
    w.show_page(page)
    flush(w)
    delete(w)
    assert_nothing_of_spotifys(w)               # at once
    flush(w)
    w.studio_page.refresh()
    look_everywhere(w)
    assert_nothing_of_spotifys(w)               # and after every page was drawn again


def test_what_is_not_spotifys_is_still_there(both):
    w = both
    w.says('mo', '!sr off', moderator=True)
    w.says('mo', '!sr on', moderator=True)
    w.says('mo', '!block artist Some Band', moderator=True)
    w.on_status('Connected to Twitch chat as owner.')
    w.log('Settings saved.')
    w.log('Request #1 marked played.')
    flush(w)
    asked = replies(w)
    delete(w)
    flush(w)
    look_everywhere(w)
    assert ADDED in lines(w) and ADDED in str(w.delivery_log) and ADDED in said(w.activity_page)
    for line in ('Connected to Twitch chat as owner.', 'Settings saved.', 'Request #1 marked played.',
                 'Requests now go to Spotify.'):
        assert line in lines(w), line
    now = replies(w)
    assert list(now) == list(asked)             # what viewers typed: all of it, in the same order
    for key in (('anya', '!sr home again'), ('mo', '!sr off'), ('mo', '!sr on'), ('mo', '!block artist Some Band')):
        assert now[key] and now[key] == asked[key], key
    for key in (('bea', '!sr slow orbit'), ('cleo', '!song'), ('dana', '!queue'), ('mo', '!block song')):
        assert asked[key] and not now[key], key
    assert 'Home Again' in said(w.studio_page.chat) and '!sr slow orbit' in said(w.studio_page.chat)


def test_the_same_after_a_switch_away_which_itself_keeps_the_lines(both):
    w = both
    to_apple(w)
    flush(w)
    assert ACCEPTED in lines(w) and 'Slow Orbit' in replies(w)['bea', '!sr slow orbit']
    assert 'Slow Orbit' in str(w.delivery_log)
    delete(w)
    flush(w)
    look_everywhere(w)
    assert_nothing_of_spotifys(w)
    assert ADDED in lines(w)


def test_a_deletion_that_failed_keeps_the_lines(both, monkeypatch):
    w = both
    before = lines(w), replies(w)

    def fails(_name, before=None):
        raise sqlite3.OperationalError('disk I/O error')
    monkeypatch.setattr(w.store, 'delete_provider', fails)
    assert 'Nothing was changed' in w.music.disconnect_and_delete()
    flush(w)
    assert (lines(w), replies(w)) == before


def test_lines_after_signing_in_again_are_kept(both):
    w = both
    delete(w)
    flush(w)
    w.start_spotify()[2].let_go()
    to_spotify(w)
    assert 'Tin Moon' in w.says('fay', '!sr tin moon')
    w.auto_queue.run_once()
    flush(w)
    assert ACCEPTED in lines(w) and 'Tin Moon' in lines(w)
    assert 'Tin Moon' in replies(w)['fay', '!sr tin moon'] and 'Slow Orbit' not in str(kept(w))


@pytest.mark.parametrize('switched', (False, True))
def test_the_stats_page_keeps_no_artist_of_spotifys(both, switched):
    """It counts artists, and is only counted again when it is opened: hidden, it kept their names."""
    w = both
    w.show_page('stats')
    flush(w)
    assert 'The Lanterns' in str(w.stats_page.artists.items) + w.stats_page.artists.accessibleName()
    w.show_page('now')
    if switched:
        to_apple(w)
        flush(w)
    delete(w)
    flush(w)
    left = str(w.stats_page.artists.items) + said(w.stats_page)
    assert [word for word in SPOTIFYS if word in left] == []
    w.show_page('stats')
    flush(w)
    assert HOME.artist in str(w.stats_page.artists.items)       # Apple Music's are counted as before


def test_the_trays_menu_keeps_no_request_of_spotifys(both, monkeypatch):
    """Each request that needs the owner has a menu of its own there, which clearing its parent leaves alive."""
    from PySide6.QtWidgets import QMenu, QSystemTrayIcon
    w = both
    monkeypatch.setattr(QSystemTrayIcon, 'isSystemTrayAvailable', staticmethod(lambda: True))
    w._build_tray()
    row = next(r for r in w.store.active() if r.provider == 'spotify')
    w.store.conn.execute("UPDATE song_requests SET status='verifying', delivery_phase='quarantined' WHERE id=?",
                         (row.id,))
    w.store.conn.commit()
    w.refresh_queue()
    flush(w)

    def menus():
        found = [m for m in w._tray_menu.findChildren(QMenu) if m is not w._tray_recovery]
        return [' '.join((m.title(), m.accessibleName(), m.menuAction().toolTip())) for m in found]
    for _ in range(3):
        w._fill_tray_recovery()
        flush(w)
        assert len(menus()) == 1 and row.title in menus()[0]        # one, however often it is opened
    w.store.conn.execute("UPDATE song_requests SET status='played', delivery_phase='' WHERE id=?", (row.id,))
    w.store.conn.commit()                       # the owner settled it since
    delete(w)
    flush(w)
    assert menus() == []
    assert_nothing_of_spotifys(w)


# ------------------------------------------------------------------ late lines

def test_a_late_line_from_the_delivery_worker_is_dropped(both):
    w = both
    assert 'Tin Moon' in w.says('fay', '!sr tin moon')
    while 'Tin Moon' in str([r.title for r in w.store.deliverable('spotify')]):
        elsewhere(w.auto_queue.run_once)
    assert 'Tin Moon' not in lines(w)           # said, and not yet heard
    delete(w)
    flush(w)
    look_everywhere(w)
    assert_nothing_of_spotifys(w)


def test_a_late_reply_in_chat_is_dropped_and_what_was_typed_stays(both):
    w = both
    elsewhere(w.says, 'fay', '!sr tin moon')
    assert ('fay', '!sr tin moon') not in replies(w)
    delete(w)
    flush(w)
    assert replies(w)['fay', '!sr tin moon'] == ''
    look_everywhere(w)
    assert_nothing_of_spotifys(w)


def test_a_search_that_ends_after_the_deletion_names_nothing(both, monkeypatch):
    """The viewer's search is answered by Spotify, then the data is deleted, then the answer is given."""
    w = both
    found, go_on = threading.Event(), threading.Event()
    best = w.engine.catalog.best

    def slow(query, **more):
        track = best(query, **more)
        found.set()
        assert go_on.wait(20)
        return track
    monkeypatch.setattr(w.engine.catalog, 'best', slow)
    thread = threading.Thread(target=w.says, args=('fay', '!sr tin moon'))
    thread.start()
    assert found.wait(10)
    try:
        delete(w)
    finally:
        go_on.set()
    thread.join(20)
    assert not thread.is_alive()
    flush(w)
    look_everywhere(w)
    assert_nothing_of_spotifys(w)
    assert w.store.active() == [r for r in w.store.active() if r.provider == 'apple_music']


def test_a_late_answer_to_the_request_box_is_replaced(both, monkeypatch):
    w = both
    answered = threading.Event()
    handle = w.engine.handle

    def told(*args, **kwargs):
        try:
            return handle(*args, **kwargs)
        finally:
            answered.set()
    monkeypatch.setattr(w.engine, 'handle', told)
    w.query.setText('tin moon')
    w.add_local()
    assert answered.wait(10)
    delete(w)
    assert drain(lambda: not w._local_busy)
    flush(w)
    look_everywhere(w)
    assert_nothing_of_spotifys(w)
    assert 'send your request again' in w.local_feedback.text() and w.query.text() == 'tin moon'


def test_playback_seen_before_the_deletion_is_not_kept(both):
    w = both
    feed = w.music.session.feed
    assert drain(lambda: 'Paper Comets' in str(list(feed._pending)))        # read since the worker's last step
    delete(w)
    assert 'Paper Comets' not in str(list(feed._pending))


# ------------------------------------------------------------------ the five days

def test_lines_older_than_the_retention_of_requests_go_with_them(both, monkeypatch):
    from spindle.queue_store import SPOTIFY_RETENTION_DAYS
    w = both
    w._prune_spotify()
    assert ACCEPTED in lines(w)                 # not old yet
    real = time.perf_counter
    monkeypatch.setattr(time, 'perf_counter', lambda: real() + SPOTIFY_RETENTION_DAYS * 86400 + 60)
    assert 'Tin Moon' in w.says('fay', '!sr tin moon')
    flush(w)
    w._prune_spotify()
    flush(w)
    asked = replies(w)
    assert not asked['bea', '!sr slow orbit'] and 'Tin Moon' in asked['fay', '!sr tin moon']
    assert ACCEPTED not in lines(w) and ADDED in lines(w)
    assert 'Slow Orbit' not in said(w.activity_page) + str(w.delivery_log)


def test_stats_forget_the_artists_of_requests_pruned(both):
    w = both
    w.show_page('stats')
    w.stats_page.window_choice.set('All time')
    w.stats_page.refresh()
    assert 'The Lanterns' in str(w.stats_page.artists.items)
    w.show_page('now')
    w.store.conn.execute("UPDATE song_requests SET status='played', updated_at='2020-01-01T00:00:00+00:00' "
                         "WHERE provider='spotify'")
    w.store.conn.commit()
    w._prune_spotify()
    flush(w)
    assert 'The Lanterns' not in str(w.stats_page.artists.items) + said(w.stats_page)
