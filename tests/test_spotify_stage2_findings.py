"""Stage 1 review findings B to E, closed in Stage 2 (mock transport only; no network).

A (observation is not causation) is covered in test_providers.py and test_synthetic_engine.py.
"""
from __future__ import annotations

import math
import threading
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import pytest

from experiments.spotify_personal import limits
from experiments.spotify_personal.api import SpotifyClient
from experiments.spotify_personal.auth import Auth
from experiments.spotify_personal.callback import CallbackResult
from experiments.spotify_personal.errors import (AppConfigError, AuthRequired, Forbidden, Malformed, QuotaExceeded,
                                                 RateLimited, Uncertain)
from experiments.spotify_personal.mock import MockSpotify, _fake_id
from experiments.spotify_personal.provider import SpotifyProvider
from experiments.spotify_personal.session import Session
from experiments.spotify_personal.tokens import Cleared, MemoryTokenStore, StoreFailure
from experiments.spotify_personal.unresolved import MAX_AGE_SECONDS, UnresolvedNote
from experiments.spotify_personal import parse
from spindle.providers.contracts import Capability, Outcome, TrackRef

CLIENT = 'a' * 32
REDIRECT = 'http://127.0.0.1:43827/callback'


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def no_jitter(low, high):
    return 0.0


def signed_in(store=None, mock=None, clock=None):
    mock = mock or MockSpotify()
    clock = clock or Clock()
    auth = Auth(CLIENT, REDIRECT, mock.transport, store=store or MemoryTokenStore(), clock=clock,
                open_browser=lambda url: True, pause=limits.Pause(clock, rng=no_jitter))
    auth.login(43827, '/callback', wait=lambda p, path, s, t, c, ready: (ready(), CallbackResult(code='c'))[1])
    client = SpotifyClient(auth, mock.transport, clock=clock, sleep=lambda s: None,
                           pause=limits.Pause(clock, rng=no_jitter))
    ticks = iter(range(1, 10 ** 6))
    provider = SpotifyProvider(client, clock=lambda: float(next(ticks)))
    return mock, auth, client, provider, clock


def ref(title):
    return TrackRef(parse.SPOTIFY, _fake_id(title))


def posts(mock):
    return [c for c in mock.transport.calls if c[0] == 'POST' and c[1] == '/v1/me/player/queue']


# B: an unresolved add survives a restart ------------------------------------------------------

def test_an_uncertain_add_is_remembered_by_the_next_run(tmp_path):
    path = tmp_path / 'unresolved.json'
    mock, auth, client, provider, clock = signed_in()
    first = Session(provider, mode='live', note=UnresolvedNote(path))
    first.find('harbour')
    mock.fail_next('/v1/me/player/queue', 'timeout_after_write', 'POST')
    first.add(first.choose('1'), confirmed=True)
    assert first.blocked and path.exists()
    note = path.read_text(encoding='utf-8')
    assert 'Glass' not in note and set(__import__('json').loads(note)) == {'track_id', 'outcome', 'at'}

    second = Session(provider, mode='live', note=UnresolvedNote(path))        # "the next run"
    assert second.blocked
    second.find('lanterns')
    assert 'check' in second.add(second.choose('1'), confirmed=True)[0]
    assert len(posts(mock)) == 1                                                # nothing new was sent
    second.forget()
    assert not path.exists() and not Session(provider, note=UnresolvedNote(path)).blocked


def test_the_note_expires_and_ignores_damage(tmp_path):
    path = tmp_path / 'unresolved.json'
    now = [10_000.0]
    note = UnresolvedNote(path, clock=lambda: now[0])
    note.save('abc', 'uncertain')
    assert note.load()['track_id'] == 'abc'
    now[0] += MAX_AGE_SECONDS + 1
    assert note.load() is None and not path.exists()             # expired notes are deleted
    path.write_text('{not json', encoding='utf-8')
    assert note.load() is None
    path.write_text('{"track_id": 5, "at": 1}', encoding='utf-8')
    assert note.load() is None


def test_mock_mode_keeps_the_note_in_memory_only(tmp_path):
    note = UnresolvedNote()
    note.save('abc', 'uncertain')
    assert note.load()['track_id'] == 'abc' and not list(tmp_path.iterdir())


def test_quitting_with_an_unresolved_add_warns():
    from experiments.spotify_personal.__main__ import build_mock
    out = []
    h = build_mock(ask=lambda prompt: 'yes', say=out.append)
    h.run_command('login')
    h.run_command('find harbour')
    h.mock.fail_next('/v1/me/player/queue', 'timeout_after_write', 'POST')
    h.run_command('add 1')
    assert h.exit_warning() and 'unresolved' in h.exit_warning()[0]


# C: credentials and unlink --------------------------------------------------------------------

class StubStore:
    persistent = True

    def __init__(self, cleared=Cleared.DELETED, fail_save=False, value='mock-refresh-1'):
        self.cleared, self.fail_save, self.value = cleared, fail_save, value
        self.saved, self.clears = [], 0

    def load_refresh(self):
        return self.value

    def save_refresh(self, token):
        if self.fail_save:
            raise StoreFailure('Windows Credential Manager refused to save the sign-in.')
        self.saved.append(token)
        self.value = token

    def clear(self):
        self.clears += 1
        self.value = None if self.cleared is not Cleared.FAILED else self.value
        return self.cleared


@pytest.mark.parametrize('cleared,words', [(Cleared.DELETED, 'removed the saved sign-in'),
                                           (Cleared.ABSENT, 'No sign-in was saved'),
                                           (Cleared.FAILED, 'could not be removed')])
def test_unlink_says_exactly_what_happened(cleared, words):
    store = StubStore(cleared)
    mock, auth, client, provider, clock = signed_in(store=store)
    result = auth.unlink()
    assert result.stored is cleared and words in result.message
    assert 'spotify.com/account/apps' in result.message
    assert not auth.signed_in
    with pytest.raises(AuthRequired):
        auth.access_token()                     # never refreshes from a token unlink could not delete


def test_a_sign_in_that_finishes_after_unlink_is_dropped():
    mock = MockSpotify()
    auth = Auth(CLIENT, REDIRECT, mock.transport, open_browser=lambda url: True)

    def wait(port, path, state, timeout, cancel, ready):
        ready()
        auth.unlink()                           # the person unlinks while the browser is open
        return CallbackResult(code='c')
    with pytest.raises(AuthRequired, match='unlinked while signing in'):
        auth.login(43827, '/callback', wait=wait)
    assert not auth.signed_in


def test_a_store_that_stops_saving_falls_back_to_memory_and_says_so():
    store = StubStore()
    mock, auth, client, provider, clock = signed_in(store=store)
    store.fail_save = True
    clock.advance(4000)                         # access token expired: refresh rotates the refresh token
    assert auth.access_token().startswith('mock-access-')
    assert not auth.store.persistent and store.clears == 1
    assert 'kept in memory' in auth.storage_warning
    clock.advance(4000)
    assert auth.access_token().startswith('mock-access-')      # keeps working from memory


def test_invalid_grant_forgets_the_token_but_invalid_client_keeps_it():
    store = StubStore()
    mock, auth, client, provider, clock = signed_in(store=store)
    mock.fail_next('/api/token', 'invalid_client')
    clock.advance(4000)
    with pytest.raises(AppConfigError, match='Client ID'):
        auth.access_token()
    assert store.clears == 0 and store.value                    # the app setting is wrong, not the token
    mock.issued += 5                                            # the stored token is now revoked
    with pytest.raises(AuthRequired, match='no longer accepts'):
        auth.access_token()
    assert store.clears == 1 and store.value is None


def test_a_throttled_token_endpoint_pauses_sign_in_calls():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/api/token', '429')
    clock.advance(4000)
    with pytest.raises(RateLimited):
        auth.access_token()
    calls = mock.token_calls
    with pytest.raises(RateLimited):
        auth.access_token()                     # refused locally while paused: nothing sent
    assert mock.token_calls == calls
    clock.advance(8)
    assert auth.access_token().startswith('mock-access-')


# D: rate limits and quota ---------------------------------------------------------------------

def test_retry_after_is_honoured_as_given_and_falls_back_conservatively():
    wall = lambda: 1_000_000.0  # noqa: E731
    assert limits.retry_after({'retry-after': '12'}) == 12.0
    assert limits.retry_after({'retry-after': '0.2'}) == limits.MIN_WAIT_SECONDS        # never below a second
    when = datetime.fromtimestamp(1_000_000.0, timezone.utc) + timedelta(seconds=90)
    assert limits.retry_after({'retry-after': format_datetime(when, usegmt=True)}, wall=wall) == pytest.approx(90)
    for bad in ('soon', 'nan', 'inf', '-5', '', 'Tue, 99 Foo 2026'):
        assert limits.retry_after({'retry-after': bad}) == limits.RATE_FALLBACK_SECONDS, bad
        assert limits.retry_after({'retry-after': bad}, quota=True) == limits.QUOTA_FALLBACK_SECONDS, bad
    assert limits.retry_after({}) == limits.RATE_FALLBACK_SECONDS
    assert limits.retry_after(None, quota=True) == limits.QUOTA_FALLBACK_SECONDS
    assert math.isfinite(limits.retry_after({'retry-after': '1e400'}))


def test_a_pause_only_lengthens_keeps_quota_and_adds_bounded_jitter():
    clock = Clock()
    high = limits.Pause(clock, rng=lambda low, top: top)
    assert high.extend(100, 'rate') == pytest.approx(110)       # 10 % jitter on top, never less
    assert high.extend(5, 'quota') == pytest.approx(110) and high.quota      # shorter: kept, but now quota
    huge = limits.Pause(clock, rng=lambda low, top: top)
    assert huge.extend(3600, 'quota') == pytest.approx(3600 + limits.MAX_JITTER_SECONDS)
    clock.advance(200)
    assert high.remaining() == 0 and not high.quota


def test_one_pause_covers_every_thread():
    clock = Clock()
    pause = limits.Pause(clock, rng=no_jitter)
    seconds = [float(n) for n in range(1, 41)]
    threads = [threading.Thread(target=pause.extend, args=(s, 'rate')) for s in seconds]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert pause.remaining() == pytest.approx(max(seconds))


def test_a_quota_signal_from_any_call_stops_the_add_without_sending():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/search', 'quota')
    with pytest.raises(QuotaExceeded):
        provider.search('lanterns')
    r = provider.submit(ref('Copper Rain'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.NOT_SENT and not posts(mock)


# E: robustness --------------------------------------------------------------------------------

@pytest.mark.parametrize('fault', ['302', '503', 'timeout_after_write', 'timeout'])
def test_any_unclear_answer_to_the_add_is_uncertain_and_never_resent(fault):
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/me/player/queue', fault, 'POST')
    r = provider.submit(ref('Copper Rain'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.UNCERTAIN and not r.safe_to_retry
    assert len(posts(mock)) == 1


def test_the_client_raises_uncertain_for_a_redirected_write():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/me/player/queue', '302', 'POST')
    with pytest.raises(Uncertain):
        client.add_to_queue('spotify:track:' + _fake_id('Copper Rain'))


def test_a_queue_answer_of_the_wrong_shape_is_refused():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/me/player/queue', 'bad_queue', 'GET')
    with pytest.raises(Malformed):
        client.queue()


def test_a_restricted_device_is_named():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/me/player/devices', 'restricted')
    with pytest.raises(Forbidden, match='restricted'):
        client.devices()


def test_errors_never_carry_the_request_url_or_token():
    mock, auth, client, provider, clock = signed_in()
    mock.fail_next('/v1/search', 'connect')
    mock.fail_next('/v1/search', 'connect')
    mock.fail_next('/v1/search', 'connect')
    with pytest.raises(Exception) as info:
        client.search_tracks('lanterns')
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert 'mock-access' not in str(info.value) and 'api.spotify.com' not in str(info.value)
