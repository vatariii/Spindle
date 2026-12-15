"""Stage 4: the private Spotify harness, offline. One pause for sign-in and API calls, a refresh that is
actually proven on relaunch, and a sanitized report. Mock Spotify only; no network, no real account."""
from __future__ import annotations

import pytest

from experiments.spotify_personal import limits
from experiments.spotify_personal.__main__ import Harness, build_mock
from experiments.spotify_personal.api import SpotifyClient
from experiments.spotify_personal.auth import Auth
from experiments.spotify_personal.callback import CallbackResult
from experiments.spotify_personal.errors import RateLimited
from experiments.spotify_personal.mock import MockSpotify
from experiments.spotify_personal.tokens import MemoryTokenStore
from test_spotify_harness import CLIENT, NO_JITTER, REDIRECT, Clock


def _login(auth):
    auth.login(43827, '/callback', wait=lambda p, path, s, t, c, ready: (ready(), CallbackResult(code='c'))[1])


def _harness(mock, store, clock):
    pause = limits.Pause(clock, rng=NO_JITTER)
    auth = Auth(CLIENT, REDIRECT, mock.transport, store=store, clock=clock, open_browser=lambda url: True,
                pause=pause)
    client = SpotifyClient(auth, mock.transport, clock=clock, sleep=lambda s: None, pause=pause)
    out = []
    return Harness('mock', auth, client, mock, say=out.append, ask=lambda prompt: 'yes'), out


def test_a_rate_limited_token_endpoint_stops_api_calls_too():
    h = build_mock(say=lambda s: None)
    assert h.auth.pause is h.client.pause                        # one pause for both
    clock = Clock()
    mock = MockSpotify()
    h, _ = _harness(mock, MemoryTokenStore(), clock)
    _login(h.auth)
    clock.advance(3600)                                          # the access token expired
    mock.fail_next('/api/token', '429')
    with pytest.raises(RateLimited):
        h.client.devices()
    calls = len(mock.transport.calls)
    with pytest.raises(RateLimited):
        h.client.devices()                                       # refused here: nothing sent at all
    assert len(mock.transport.calls) == calls


def test_relaunch_status_is_honest_until_a_refresh_is_proven():
    clock, mock, store = Clock(), MockSpotify(), MemoryTokenStore()
    first, _ = _harness(mock, store, clock)
    _login(first.auth)
    relaunched, out = _harness(mock, store, clock)               # a new run with the saved sign-in
    relaunched.run_command('status')
    assert 'has not been used this run' in out[1]
    before = mock.token_calls
    relaunched.run_command('refresh')
    assert mock.token_calls == before + 1                        # a real refresh call, not a flag
    assert out[-1].startswith('Refresh worked') and 'replaced the refresh token' in out[-1]
    assert store.load_refresh() == f'mock-refresh-{mock.issued}'
    assert relaunched.auth.refresh_checked
    relaunched.run_command('status')
    assert any('yes (used this run)' in line for line in out[-3:])


def test_a_revoked_sign_in_fails_the_refresh_and_is_forgotten():
    clock, mock, store = Clock(), MockSpotify(), MemoryTokenStore()
    first, _ = _harness(mock, store, clock)
    _login(first.auth)
    mock.issued += 5                                             # revoked at Spotify
    relaunched, out = _harness(mock, store, clock)
    relaunched.run_command('refresh')
    assert 'no longer accepts' in out[-1] and store.load_refresh() is None
    assert not relaunched.auth.refresh_checked


def test_the_report_holds_categories_and_counts_only():
    clock, mock, store = Clock(), MockSpotify(), MemoryTokenStore()
    h, out = _harness(mock, store, clock)
    _login(h.auth)
    for line in ('devices', 'now', 'find harbour', 'add 1', 'queue', 'refresh', 'report'):
        h.run_command(line)
    report = out[out.index(next(l for l in out if l.startswith('Sanitized report'))):]
    text = '\n'.join(report)
    assert 'add outcomes: accepted 1' in text and 'refresh proven this run: yes' in text
    assert 'scopes granted: user-modify-playback-state, user-read-currently-playing, user-read-playback-state' in text
    for private in ('Harbour', 'This PC', 'mock-access', 'mock-refresh', 'spotify:track', CLIENT):
        assert private not in text
