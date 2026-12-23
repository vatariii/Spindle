"""1.0.0 Stage 3, after the trial long run: a switch of music service, and "Disconnect and delete", redraw
the window once; the provider diagnostics are built ahead of the first switch; and what only shows the
Spotify connection follows once per pass of the event loop.

Offscreen, in a throwaway data folder, with invented songs and the Spotify stand-in of
tools/spotify_sim.py. Redraws are counted, not timed. Each path is also checked for what it must leave
behind: no title of Spotify's in a view, on screen or hidden.
"""
from __future__ import annotations

import threading
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_v091_privacy import spotify_window  # noqa: F401  (a fixture)
from test_v100_identity import (apple_plays, assert_credit, drain, flush, on_spotify, players,  # noqa: F401
                                playing_on_spotify, spotify_request, window)

import spotify_sim

from spindle.models import Track

HOME = Track('Home Again', 'The Kites', 'Low Tide', 200000, '9100000007',
             'https://music.apple.com/us/song/x/9100000007')
HOME_PLAYING = Track('Home Again', 'The Kites', 'Low Tide', 200000, playing=True)      # Windows names no ID
PLAYING, WAITING, PLAYED = 'Paper Comets', 'Slow Orbit', 'Copper Rain'      # songs 1, 4 and 5 of the stand-in


@pytest.fixture
def drawn(monkeypatch):
    """How often the queue was redrawn in full, and Studio refreshed. Asked for before the window, whose
    timers keep the method they were given."""
    from spindle.gui.studio import StudioPage
    from spindle.ui import SpindleWindow
    seen = Counter()

    def count(owner, name, key):
        original = getattr(owner, name)

        def counted(self, *args, **kwargs):
            seen[key] += 1
            return original(self, *args, **kwargs)
        monkeypatch.setattr(owner, name, counted)
    count(SpindleWindow, 'refresh_queue', 'queue')
    count(StudioPage, 'refresh', 'studio')
    return seen


def apple_waits(w):
    w.store.mark_queued(w.store.add(HOME, 'anya', 'anya', cooldown_seconds=0)[0])
    w.refresh_queue()


def to_spotify(w):
    assert w.music.switch_to('spotify')[0]


def to_apple(w):
    assert w.music.switch_to('apple_music')[0]


def delete(w):
    assert 'Signed out of Spotify' in w.music.disconnect_and_delete()


def ready(w, act, waiting=True):
    """The window as it is before ``act``: signed in, and on Spotify with a request unless it goes there."""
    account, _api, gate = w.start_spotify()
    gate.let_go()
    apple_waits(w)
    if act is not to_spotify:
        to_spotify(w)
        assert drain(lambda: playing_on_spotify(w))
        if waiting:
            spotify_request(w, account, 'bea', n=4)
    flush(w)
    return account


def said(*roots) -> str:
    """Every word these widgets hold, shown or not: labels, buttons, names for screen readers, tooltips and
    the rows of their lists."""
    from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QLabel, QWidget
    out = []
    for root in roots:
        for widget in (root, *root.findChildren(QWidget)):
            out += [widget.accessibleName(), widget.accessibleDescription(), widget.toolTip()]
            out += [v for v in (getattr(widget, name, None) for name in ('full', '_full')) if isinstance(v, str)]
            if isinstance(widget, (QLabel, QAbstractButton)):
                out.append(widget.text())
            out.append(getattr(getattr(widget, 'view', None), 'title', ''))
            if isinstance(widget, QAbstractItemView) and widget.model() is not None:
                out += [v.title for v in getattr(widget.model(), 'views', ())]
                out += [str(entry) for entry in getattr(widget.model(), 'entries', ())]
    return ' | '.join(words for words in out if isinstance(words, str) and words)


def surfaces(w) -> dict:
    return {'Now': w.now_page, 'Studio': w.studio_page, 'Activity': w.activity_page, 'Mini': w.mini_window,
            'Micro': w.micro_window}


def assert_unsaid(w, *titles):
    for name, root in surfaces(w).items():
        words = said(root)
        for title in titles:
            assert title not in words, (name, title)


# ------------------------------------------------------------------ one redraw

@pytest.mark.parametrize('page', ('now', 'studio', 'activity', 'settings'))
@pytest.mark.parametrize('act', (to_spotify, to_apple, delete), ids=lambda act: act.__name__)
def test_a_switch_and_a_deletion_redraw_the_window_once(drawn, window, act, page):  # noqa: F811
    w = window
    ready(w, act)
    w.show_page(page)
    flush(w)
    drawn.clear()
    act(w)
    # On the way back: Studio once as well, whether it is the page on screen or hidden behind another.
    assert dict(drawn) == {'queue': 1, 'studio': 1}
    assert w.active_provider() == ('spotify' if act is to_spotify else 'apple_music')
    assert [v.title for v in w.request_views() if v.key != 'held'] == ([] if act is to_spotify else ['Home Again'])
    flush(w)
    assert drawn['queue'] == 1                  # and the news of the change that follows adds none
    # The line that says so is there, although it came after the redraw.
    assert f'Requests now go to {w.player_name()}' in said(w.now_page)


def test_the_way_back_shows_apple_musics_song_and_who_asked_for_it(drawn, window):  # noqa: F811
    """Apple Music's monitor says what it last saw after the window has been redrawn."""
    w = window
    account, _api, gate = w.start_spotify()
    gate.let_go()
    apple_waits(w)
    players(w)
    apple_plays(w, song=HOME_PLAYING)
    assert_credit(w, '@anya')
    to_spotify(w)
    assert drain(lambda: playing_on_spotify(w))
    spotify_request(w, account, 'bea', n=4)
    flush(w)
    drawn.clear()
    to_apple(w)
    assert drawn['queue'] == 1
    assert (w.track.title, w.track.provider) == ('Home Again', 'apple_music')
    assert w.attribution_now.who == '@anya' and 'Home Again' in said(w.now_page.hero)
    assert [v.who for v in w.now_page.thread.model_.views] == ['@anya']
    flush(w)
    assert drawn['queue'] == 1
    assert_credit(w, '@anya')
    assert_unsaid(w, PLAYING, WAITING)


def test_telling_the_window_again_redraws_it_and_studio_once(drawn, window):  # noqa: F811
    """Refresh, after a part of the window failed: the provider is the same, so nothing else redraws it."""
    w = window
    account = ready(w, to_apple)
    w.show_page('studio')
    flush(w)
    w.store.add(Track(PLAYED, 'The Lanterns', 'Night Ferry', 195000, spotify_sim.track_id(5), provider='spotify'),
                'cleo', 'cleo', cooldown_seconds=0, sign_in_id=account.sign_in_id)
    drawn.clear()
    assert w.refresh_provider_view() == ()
    assert dict(drawn) == {'queue': 1, 'studio': 1}
    assert PLAYED in said(w.studio_page.table)


# ------------------------------------------------------------------ nothing of Spotify's is left

@pytest.mark.parametrize('act', (to_apple, delete), ids=lambda act: act.__name__)
def test_no_title_of_spotifys_is_left_in_a_hidden_view(on_spotify, act):  # noqa: F811
    """Settings is on screen, the players are closed. A request that waits for Spotify is still listed under
    Studio's Held after a switch; after a deletion there is none."""
    w, account, _api, gate = on_spotify
    gate.let_go()
    if act is delete:
        spotify_request(w, account, 'cleo', n=5, played=True)
    spotify_request(w, account, 'bea', n=4)
    w._refresh_compact_now()
    w.show_page('activity')
    w.show_page('studio')                       # its Inspector shows the request
    flush(w)
    for name, root in surfaces(w).items():      # each of them has something to lose
        assert name == 'Activity' or PLAYING in said(root), name
    assert WAITING in said(w.studio_page.inspector) and WAITING in said(w.now_page)
    for player in (w.listen_window, w.mini_window, w.micro_window):
        player.close()
    w.show_page('settings')
    flush(w)
    assert not any(root.isVisible() for root in surfaces(w).values())
    act(w)
    assert_unsaid(w, PLAYING, WAITING, *([PLAYED] if act is delete else []))        # at once,
    flush(w)
    assert_unsaid(w, PLAYING, WAITING, *([PLAYED] if act is delete else []))        # and still
    assert w.track is None and w.details is None
    if act is delete:
        assert w.request_views() == [] == w.past_views()


def test_a_deletion_without_a_switch_is_still_drawn_at_once(drawn, window):  # noqa: F811
    w = window
    account, _api, gate = w.start_spotify()
    gate.let_go()
    flush(w)
    spotify_request(w, account, 'bea', n=4)                 # taken while Spotify was in use, earlier
    assert w.active_provider() == 'apple_music' and len(w.request_views()) == 1
    drawn.clear()
    delete(w)
    assert drawn['queue'] == 1 and w.request_views() == []


def test_a_deletion_whose_switch_back_is_blocked_is_still_drawn_at_once(drawn, window, monkeypatch):  # noqa: F811
    from spindle.providers.session import ProviderSwitchBlocked
    w = window
    ready(w, delete)
    exclusive = w.runtime.exclusive

    def blocked(action, *, fallback=None, wait=5.0):
        exclusive(action)
        raise ProviderSwitchBlocked('A request is being sent.')
    monkeypatch.setattr(w.runtime, 'exclusive', blocked)
    w.show_page('settings')
    flush(w)
    drawn.clear()
    delete(w)
    assert w.active_provider() == 'spotify'
    assert drawn['queue'] == 1 and WAITING not in said(w.now_page)
    assert [v.title for v in w.request_views()] == ['Home Again']


def test_a_deletion_is_still_drawn_when_the_window_could_not_follow_the_switch(drawn, window, monkeypatch):  # noqa: F811
    """The window's own listener fails before its redraw: the deletion draws, and the news of the change
    lets go of the rest."""
    w = window
    ready(w, delete)
    w.show_page('settings')
    flush(w)
    forget, failed = w._forget_spotify_artwork, []

    def fails_once():
        if not failed:
            failed.append(1)
            raise RuntimeError('not today')
        forget()
    monkeypatch.setattr(w, '_forget_spotify_artwork', fails_once)
    drawn.clear()
    delete(w)
    assert failed and drawn['queue'] == 1 and w.provider_refresh_needed
    assert [v.title for v in w.request_views()] == ['Home Again'] and WAITING not in said(w.now_page)
    flush(w)
    assert WAITING not in said(w.studio_page) and PLAYING not in said(w.now_page, w.studio_page)
    assert w.session.still() is None


# ------------------------------------------------------------------ the diagnostics panels

def test_the_panels_are_built_one_at_a_time_and_stay_hidden_until_the_switch(window):  # noqa: F811
    w = window
    w.start_spotify()
    assert w.provider_panels == []
    w.show_page('activity')
    for n in (1, 2, 3, 3):
        w._build_panels_ahead()
        assert len(w.provider_panels) == n
    panels = list(w.provider_panels)
    flush(w)
    assert w.provider_panels == panels                      # the news of the sign-in builds no more
    assert all(p.isHidden() and p.window() is w for p in panels)
    assert w.settings_page.provider_row.isHidden() and not w.settings_page.inspect_row.isHidden()
    to_spotify(w)
    assert w.provider_panels == panels and all(p.report is not None and not p.isHidden() for p in panels)
    assert not w.settings_page.provider_row.isHidden() and w.settings_page.inspect_row.isHidden()
    for page, panel in zip((w.studio_page, w.activity_page, w.settings_page), panels):
        assert page.isAncestorOf(panel)
    to_apple(w)
    assert all(p.isHidden() for p in panels) and w.settings_page.provider_row.isHidden()


def test_a_sign_in_is_enough_to_have_the_panels_built(window):  # noqa: F811
    w = window
    w.start_spotify()
    assert drain(lambda: len(w.provider_panels) == 3)
    assert w.active_provider() == 'apple_music'


def test_a_switch_that_comes_first_builds_the_panels_that_are_missing(window):  # noqa: F811
    w = window
    w.start_spotify()
    w._build_panels_ahead()
    first = w.provider_panels[0]
    to_spotify(w)
    assert len(w.provider_panels) == 3 and w.provider_panels[0] is first
    assert all(p.report is not None and not p.isHidden() for p in w.provider_panels)
    assert not w.settings_page.provider_row.isHidden()
    flush(w)
    assert len(w.provider_panels) == 3


def test_without_a_spotify_sign_in_no_panel_is_built(window):  # noqa: F811
    w = window
    w._music_changed()                                      # nothing set up
    flush(w)
    assert w.provider_panels == []
    w.music.set_client_id('0123456789abcdef0123456789abcdef')
    flush(w)
    assert w.music.account.connection() == 'signed_out' and w.provider_panels == []


def test_a_window_that_closes_in_between_builds_no_more(window, qapp):  # noqa: F811
    w = window
    w.start_spotify()
    w._build_panels_ahead()
    assert w._panels_ahead.isActive()
    w.shutdown()
    for _ in range(5):
        qapp.processEvents()
    w._build_panels_ahead()
    assert len(w.provider_panels) == 1


def test_a_sign_in_of_an_earlier_run_has_its_panels_built_once_the_window_is_up(qapp, monkeypatch):
    from spindle.ui import SpindleWindow
    monkeypatch.setattr(SpindleWindow, 'start_monitor', lambda self: None)
    monkeypatch.setattr('spindle.auto_queue.AutoQueueService.start', lambda self: None)
    account, _api = spotify_sim.account()
    account._sign_in(threading.Event())
    w = SpindleWindow(start_services=True, services=SimpleNamespace(spotify_account=account, network=False))
    w.show()
    assert w.provider_panels == []
    assert drain(lambda: len(w.provider_panels) == 3)
    assert all(p.isHidden() for p in w.provider_panels) and w.active_provider() == 'apple_music'


# ------------------------------------------------------------------ nothing twice

def test_a_panel_told_the_same_again_does_nothing(qapp, window, monkeypatch):  # noqa: F811
    from spindle.gui.provider_health import ProviderHealth, ProviderHealthPanel
    panel = ProviderHealthPanel(window.tokens)
    updates = []
    monkeypatch.setattr(panel.dot, 'set', updates.append)
    report = ProviderHealth('Spotify', 'connected', True, '', 'Nothing to do.', 'Ready', (('Connection', 'Connected'),),
                            'ok')
    panel.show_report(report)
    panel.show_report(replace(report))                      # an equal report, as each redraw makes a new one
    assert updates == ['ok']
    panel.show_report(report, True)                         # the same report, but part of the window failed
    panel.show_report(report, True)
    assert updates == ['ok'] * 2 and not panel.refresh_row.isHidden()
    panel.show_report(report)
    assert updates == ['ok'] * 3 and panel.refresh_row.isHidden()
    panel.show_report(replace(report, tone='wait', remedy='Wait a moment.'))
    assert updates[-1] == 'wait' and panel.remedy.text() == 'Wait a moment.'
    panel.deleteLater()


def test_news_of_the_connection_that_arrives_together_is_shown_once(window, monkeypatch):  # noqa: F811
    w = window
    flush(w)
    shown = []
    monkeypatch.setattr(w.export_feed, 'music_changed', lambda: shown.append('export'))
    monkeypatch.setattr(w.settings_page, 'refresh_music', lambda: shown.append('settings'))
    for _ in range(3):
        w.music.changed.emit()
    assert drain(lambda: shown)
    flush(w)
    assert shown == ['export', 'settings']


def test_the_earlier_sign_in_is_let_go_before_the_rest_is_shown(on_spotify, monkeypatch):  # noqa: F811
    """Only showing the change waits for the next pass: the song, its timing and the session do not."""
    w, account, _api, gate = on_spotify
    gate.let_go()
    w.monitor.stop()
    flush(w)
    assert playing_on_spotify(w)
    shown = []
    refresh = w.settings_page.refresh_music
    monkeypatch.setattr(w.settings_page, 'refresh_music', lambda: (shown.append(1), refresh()))
    account._sign_in(threading.Event())
    w.alternate_session = None
    w._music_changed()
    assert w.track is None and w.details is None and w.engine.get_current() is None
    assert w.session.still() is None and w.alternate_session is w.music.session
    assert shown == []
    flush(w)
    assert shown
