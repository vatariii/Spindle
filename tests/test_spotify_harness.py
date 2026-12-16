"""The private Spotify harness, fully mocked. No test here reaches the network.

Spotify answers come from MockSpotify (experiments/spotify_personal/mock.py) or a scripted
transport. The loopback sign-in listener is exercised on a free local port only.
"""
from __future__ import annotations

import ast
import http.client
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from experiments.spotify_personal import limits

from experiments.spotify_personal import auth as auth_mod, config, links, parse, pkce
from experiments.spotify_personal.api import SpotifyClient
from experiments.spotify_personal.auth import SCOPES, Auth
from experiments.spotify_personal.callback import CallbackResult, PortBusy, wait_for_code
from experiments.spotify_personal.errors import (AuthRequired, Forbidden, Malformed, NotFound, QuotaExceeded,
                                                 RateLimited, Unreachable)
from experiments.spotify_personal.mock import MockSpotify, _fake_id
from experiments.spotify_personal.provider import SpotifyProvider
from experiments.spotify_personal.session import Session
from experiments.spotify_personal.tokens import (KEYRING_SERVICE, KeyringTokenStore, MemoryTokenStore,
                                                 StoreUnavailable, Tokens, open_store, redact)
from experiments.spotify_personal.transport import NotAllowed, Response, ScriptedTransport, TransportError, \
    check_allowed
from spindle.providers.contracts import (SYNTHETIC, Availability, Capability, Outcome, ProviderMismatch, Rating,
                                         TrackRef, Unsupported, submit)
from spindle.providers.fake import FakeProvider

ROOT = Path(__file__).resolve().parents[1]
REDIRECT = 'http://127.0.0.1:43827/callback'
CLIENT = '0123456789abcdef0123456789abcdef'


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Any attempt to use the real HTTP stack fails the test."""
    import requests

    def refuse(*a, **k):
        raise AssertionError('a test tried to reach the network')
    monkeypatch.setattr(requests.Session, 'request', refuse)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def NO_JITTER(low, high):
    return 0.0


def signed_in(mock=None, clock=None, store=None):
    """A mock Spotify, an Auth signed in to it, a client and a provider."""
    mock = mock or MockSpotify()
    clock = clock or Clock()
    auth = Auth(CLIENT, REDIRECT, mock.transport, store=store or MemoryTokenStore(), clock=clock,
                open_browser=lambda url: True, pause=limits.Pause(clock, rng=NO_JITTER))
    auth.login(43827, '/callback', wait=lambda p, path, s, t, c, ready: (ready(), CallbackResult(code='c'))[1])
    sleeps = []
    client = SpotifyClient(auth, mock.transport, clock=clock, sleep=sleeps.append,
                           pause=limits.Pause(clock, rng=NO_JITTER))
    ticks = iter(range(1, 10 ** 6))
    provider = SpotifyProvider(client, clock=lambda: float(next(ticks)))   # each snapshot is newer
    return mock, auth, client, provider, clock, sleeps


def song(mock, title):
    return mock.tracks[_fake_id(title)]


def ref_for(mock, title):
    return TrackRef(parse.SPOTIFY, _fake_id(title))


def posts(mock):
    return [c for c in mock.transport.calls if c == ('POST', '/v1/me/player/queue')]


# PKCE and the authorize URL ------------------------------------------------------------------

def test_pkce_challenge_matches_the_rfc_example():
    # RFC 7636 appendix B
    assert pkce.challenge_for('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk') == \
        'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'


def test_pkce_pairs_are_fresh_long_and_never_printed():
    a, b = pkce.new_pair(), pkce.new_pair()
    assert 43 <= len(a.verifier) <= 128 and a.verifier != b.verifier and a.state != b.state
    assert a.challenge == pkce.challenge_for(a.verifier)
    assert a.verifier not in repr(a) and a.state not in repr(a)
    with pytest.raises(ValueError):
        pkce.challenge_for('too-short')


def test_authorize_url_asks_for_three_scopes_with_s256_and_the_exact_redirect():
    from urllib.parse import parse_qs, urlsplit
    a = Auth(CLIENT, REDIRECT, ScriptedTransport(lambda *x: Response(500)))
    pair = pkce.new_pair()
    url = a.authorize_url(pair)
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith('https://accounts.spotify.com/authorize?')
    assert q['code_challenge_method'] == 'S256' and q['code_challenge'] == pair.challenge
    assert q['redirect_uri'] == REDIRECT and q['state'] == pair.state
    assert set(q['scope'].split()) == {'user-read-playback-state', 'user-read-currently-playing',
                                       'user-modify-playback-state'}
    assert 'client_secret' not in url and pair.verifier not in url
    assert not any('playlist' in s or 'library' in s for s in SCOPES)


def test_redirect_uri_is_loopback_ip_never_localhost():
    cfg = config.Config(CLIENT)
    assert cfg.redirect_uri == REDIRECT
    assert 'localhost' not in cfg.redirect_uri


# Loopback callback ---------------------------------------------------------------------------

def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def run_callback(port, state, requests_to_send, timeout=5.0, cancel=None):
    """Run the listener; once it is bound, send each (path, host) request and collect statuses."""
    statuses, result = [], {}

    def send():
        for path, host in requests_to_send:
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            c.putrequest('GET', path, skip_host=True)
            c.putheader('Host', host)
            c.endheaders()
            statuses.append(c.getresponse().status)
            c.close()

    sender = threading.Thread(target=send)
    result['r'] = wait_for_code(port, '/callback', state, timeout, cancel, on_ready=sender.start)
    sender.join(5)
    return result['r'], statuses


def test_callback_returns_the_code_for_the_matching_state():
    port = free_port()
    host = f'127.0.0.1:{port}'
    r, statuses = run_callback(port, 'S' * 32, [(f'/callback?code=abc&state={"S" * 32}', host)])
    assert r.code == 'abc' and not r.error and statuses == [200]
    assert 'abc' not in repr(r)


def test_callback_rejects_a_wrong_state_and_keeps_waiting_for_the_real_one():
    port = free_port()
    host = f'127.0.0.1:{port}'
    r, statuses = run_callback(port, 'good-state', [('/callback?code=evil&state=forged', host),
                                                    ('/callback?code=real&state=good-state', host)])
    assert statuses == [400, 200] and r.code == 'real'


def test_callback_ignores_other_paths_and_hosts_then_times_out():
    port = free_port()
    r, statuses = run_callback(port, 'st', [('/other?code=x&state=st', f'127.0.0.1:{port}'),
                                            ('/callback?code=x&state=st', f'localhost:{port}'),
                                            ('/callback?code=x&state=st', 'evil.example')], timeout=1.0)
    assert statuses == [404, 404, 404] and r.error == 'timeout' and not r.code


def test_callback_reports_access_denied():
    port = free_port()
    r, _ = run_callback(port, 'st', [('/callback?error=access_denied&state=st', f'127.0.0.1:{port}')])
    assert r.error == 'access_denied' and not r.code


def test_callback_can_be_cancelled():
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    r, _ = run_callback(free_port(), 'st', [], timeout=10.0, cancel=cancel)
    assert r.error == 'cancelled'


def test_a_busy_port_is_reported_not_shared():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        s.listen(1)
        port = s.getsockname()[1]
        with pytest.raises(PortBusy):
            wait_for_code(port, '/callback', 'st', 1.0)


# Tokens and refresh --------------------------------------------------------------------------

def test_login_keeps_the_refresh_token_in_the_store_and_tokens_are_redacted():
    store = MemoryTokenStore()
    mock, auth, *_ = signed_in(store=store)
    assert store.load_refresh() == 'mock-refresh-1' and auth.signed_in
    assert 'mock-access' not in repr(auth._tokens) and 'mock-refresh' not in str(auth._tokens)


def test_concurrent_callers_share_one_refresh():
    mock = MockSpotify()
    mock, auth, client, provider, clock, _ = signed_in(mock)
    clock.advance(3600)                                 # the access token has expired
    inner = mock.transport.handler

    def slow(method, url, headers, data, params):
        if url.endswith('/api/token'):
            time.sleep(0.05)
        return inner(method, url, headers, data, params)
    mock.transport.handler = slow
    before = mock.token_calls
    tokens = []
    threads = [threading.Thread(target=lambda: tokens.append(auth.access_token())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert mock.token_calls - before == 1 and auth.refreshes == 1 and len(set(tokens)) == 1


def test_a_rotated_refresh_token_replaces_the_old_one_at_once():
    store = MemoryTokenStore()
    mock, auth, client, provider, clock, _ = signed_in(store=store)
    clock.advance(3600)
    auth.access_token()
    assert store.load_refresh() == 'mock-refresh-2'
    # The old one is refused by Spotify; the harness never sends it again.
    assert mock._token({'grant_type': 'refresh_token', 'refresh_token': 'mock-refresh-1'}).status == 400


def test_a_refresh_without_a_new_refresh_token_keeps_the_old_one():
    store = MemoryTokenStore()
    mock = MockSpotify()
    mock.rotate_refresh = False
    mock, auth, client, provider, clock, _ = signed_in(mock, store=store)
    clock.advance(3600)
    auth.access_token()
    assert store.load_refresh() == 'mock-refresh-1' and auth.refreshes == 1


def test_a_revoked_refresh_token_signs_out_and_clears_the_store():
    store = MemoryTokenStore()
    mock, auth, client, provider, clock, _ = signed_in(store=store)
    mock.issued += 5                                    # Spotify revoked what we hold
    clock.advance(3600)
    with pytest.raises(AuthRequired):
        auth.access_token()
    assert store.load_refresh() is None and not auth.signed_in


def test_a_network_failure_during_refresh_keeps_the_sign_in():
    store = MemoryTokenStore()
    mock, auth, client, provider, clock, _ = signed_in(store=store)
    clock.advance(3600)
    mock.fail_next('/api/token', 'connect')
    with pytest.raises(Unreachable):
        auth.access_token()
    assert store.load_refresh() == 'mock-refresh-1'
    assert auth.access_token().startswith('mock-access-')      # works once the network is back


def test_missing_scopes_are_refused():
    t = Tokens.from_response({'access_token': 'a' * 10, 'refresh_token': 'r' * 10, 'expires_in': 3600,
                              'scope': 'user-read-playback-state'}, 0)
    a = Auth(CLIENT, REDIRECT, ScriptedTransport(lambda *x: Response(500)))
    with pytest.raises(AuthRequired), a._lock:
        a._accept_locked({'access_token': t.access_token, 'refresh_token': t.refresh_token, 'expires_in': 3600,
                          'scope': 'user-read-playback-state'}, '')


def test_token_lifetime_is_capped_and_redaction_removes_secrets():
    t = Tokens.from_response({'access_token': 'x' * 20, 'refresh_token': 'y' * 20, 'expires_in': 10 ** 9}, 0)
    assert t.expires_at == 24 * 3600
    assert redact(f'failed with {"x" * 20}', 'x' * 20) == 'failed with <redacted>'


# Credential Manager --------------------------------------------------------------------------

class WinVaultKeyring:
    pass


class FakeKeyring:
    def __init__(self, backend_class=WinVaultKeyring):
        self.values = {}
        self.backend_class = backend_class

    def get_keyring(self):
        return self.backend_class()

    def set_password(self, service, account, value):
        self.values[(service, account)] = value

    def get_password(self, service, account):
        return self.values.get((service, account))

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


def test_credential_manager_store_round_trips_only_the_refresh_token():
    kr = FakeKeyring()
    store = KeyringTokenStore(CLIENT, kr)
    store.validate()
    store.save_refresh('refresh-value')
    assert store.load_refresh() == 'refresh-value'
    assert list(kr.values) == [(KEYRING_SERVICE, f'refresh:{CLIENT}')]       # the probe was removed
    assert json.loads(kr.values[(KEYRING_SERVICE, f'refresh:{CLIENT}')]) == {'refresh_token': 'refresh-value'}
    store.clear()
    assert store.load_refresh() is None
    assert KEYRING_SERVICE != 'Spindle Twitch'


def test_an_unconfirmed_credential_store_falls_back_to_memory():
    class PlaintextKeyring:
        pass
    with pytest.raises(StoreUnavailable):
        KeyringTokenStore(CLIENT, FakeKeyring(PlaintextKeyring)).validate()
    assert isinstance(open_store(CLIENT, FakeKeyring(PlaintextKeyring)), MemoryTokenStore)
    assert isinstance(open_store(CLIENT, FakeKeyring()), KeyringTokenStore)


# Reads: errors, retries and limits -----------------------------------------------------------

def test_a_401_refreshes_once_and_retries():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/me/player/devices', '401')
    assert provider.devices()[0].name == 'This PC (mock)'
    assert auth.refreshes == 1


def test_premium_and_allow_list_refusals_say_what_to_fix():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/me/player', 'premium')
    with pytest.raises(Forbidden, match='Premium'):
        provider.playback()
    mock.fail_next('/v1/me/player', '403')
    with pytest.raises(Forbidden, match='User Management'):
        provider.playback()


def test_an_unknown_track_link_is_not_found():
    mock, auth, client, provider, clock, _ = signed_in()
    with pytest.raises(NotFound):
        provider.resolve('https://open.spotify.com/track/' + 'A' * 22)
    assert provider.resolve(song(mock, 'Copper Rain')['uri']).title == 'Copper Rain'


def test_a_short_429_on_a_read_waits_then_retries():
    mock, auth, client, provider, clock, sleeps = signed_in()
    mock.fail_next('/v1/search', '429')
    real_sleep = client.sleep
    client.sleep = lambda s: (real_sleep(s), clock.advance(s))
    assert provider.search('lanterns')
    assert sleeps == [2.0]


def test_a_429_on_the_add_pauses_every_call_without_sending():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/me/player/queue', '429', 'POST')
    r = provider.submit(ref_for(mock, 'Copper Rain'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.REJECTED and r.retry_after == 2.0 and r.safe_to_retry
    sent = len(mock.transport.calls)
    with pytest.raises(RateLimited):
        provider.queue()
    assert len(mock.transport.calls) == sent
    clock.advance(2.1)
    provider.queue()
    assert len(mock.transport.calls) == sent + 1


def test_quota_exceeded_is_its_own_long_pause():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/search', 'quota')
    with pytest.raises(QuotaExceeded):
        provider.search('lanterns')                     # never waited out inline
    assert client.pause.kind == 'quota' and client.pause.quota
    sent = len(mock.transport.calls)
    with pytest.raises(QuotaExceeded):
        provider.devices()
    assert len(mock.transport.calls) == sent
    clock.advance(3601)
    assert provider.devices()


def test_server_errors_on_reads_are_retried_with_backoff():
    mock, auth, client, provider, clock, sleeps = signed_in()
    mock.fail_next('/v1/search', '503')
    mock.fail_next('/v1/search', 'timeout')
    assert provider.search('harbour')
    assert len([c for c in mock.transport.calls if c[1] == '/v1/search']) == 3 and len(sleeps) == 2


def test_malformed_answers_are_refused():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/search', 'malformed')
    with pytest.raises(Malformed):
        provider.search('harbour')


def test_search_never_asks_for_more_than_ten():
    mock, auth, client, provider, clock, _ = signed_in()
    provider.search('a', 50)                            # the mock answers 400 above 10
    seen = {}
    inner = mock.transport.handler
    mock.transport.handler = lambda m, u, h, d, p: (seen.update(p or {}), inner(m, u, h, d, p))[1]
    provider.search('lanterns', 50)
    assert seen['limit'] == 10 and 'market' not in seen


def test_search_sends_no_market_that_needs_a_scope_the_harness_does_not_ask_for():
    # Stage 4 live run: market=from_token on /search got 403 "Insufficient client scope".
    mock, auth, client, provider, clock, _ = signed_in()
    seen = {}
    inner = mock.transport.handler
    mock.transport.handler = lambda m, u, h, d, p: (seen.update(p or {}), inner(m, u, h, d, p))[1]
    assert provider.search('harbour')
    assert 'market' not in seen and 'user-read-private' not in SCOPES


def test_the_meter_records_operations_never_queries_or_tokens():
    mock, auth, client, provider, clock, _ = signed_in()
    provider.search('my private words')
    text = repr(client.meter.summary())
    assert 'search' in text and 'private' not in text and 'mock-access' not in text


# The one write -------------------------------------------------------------------------------

def test_a_lost_answer_after_the_add_is_uncertain_and_never_resent():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/me/player/queue', 'timeout_after_write', 'POST')
    r = provider.submit(ref_for(mock, 'Glass Harbour'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.UNCERTAIN and r.may_have_added and not r.safe_to_retry
    assert mock.adds == 1 and len(posts(mock)) == 1


@pytest.mark.parametrize('fault', ['503', '500', 'timeout'])
def test_server_errors_and_timeouts_on_the_add_are_uncertain_not_retried(fault):
    mock, auth, client, provider, clock, sleeps = signed_in()
    mock.fail_next('/v1/me/player/queue', fault, 'POST')
    r = provider.submit(ref_for(mock, 'Glass Harbour'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.UNCERTAIN and len(posts(mock)) == 1 and not sleeps


def test_an_add_that_never_left_the_pc_is_not_sent_and_safe_to_retry():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.fail_next('/v1/me/player/queue', 'connect', 'POST')
    r = provider.submit(ref_for(mock, 'Glass Harbour'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.NOT_SENT and r.safe_to_retry and mock.adds == 0


def test_no_active_device_is_refused_and_nothing_is_woken():
    mock, auth, client, provider, clock, _ = signed_in()
    mock.devices[0]['is_active'] = False
    assert provider.playback() is None
    r = provider.submit(ref_for(mock, 'Glass Harbour'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.REJECTED and r.detail == 'no_active_device'
    assert not any(c[1] in ('/v1/me/player/play', '/v1/me/player') and c[0] != 'GET' for c in mock.transport.calls)


def test_spotify_offers_add_to_queue_not_play_next():
    mock, auth, client, provider, clock, _ = signed_in()
    assert Capability.PLAY_NEXT not in provider.capabilities
    with pytest.raises(Unsupported):
        provider.submit(ref_for(mock, 'Glass Harbour'), Capability.PLAY_NEXT)
    assert not posts(mock)


def test_songs_from_other_providers_never_reach_spotify_and_vice_versa():
    mock, auth, client, provider, clock, _ = signed_in()
    r = provider.submit(TrackRef(SYNTHETIC, 'syn0002'), Capability.ADD_TO_QUEUE)
    assert r.outcome is Outcome.NOT_SENT and r.detail == 'provider_mismatch' and not posts(mock)
    with pytest.raises(ProviderMismatch):
        submit(FakeProvider(), ref_for(mock, 'Glass Harbour'), Capability.ADD_TO_QUEUE)
    with pytest.raises(ProviderMismatch):
        submit(provider, TrackRef(SYNTHETIC, 'syn0002'), Capability.ADD_TO_QUEUE)


# The session: a person confirms and resolves -------------------------------------------------

def test_declining_the_confirmation_sends_nothing():
    mock, auth, client, provider, clock, _ = signed_in()
    s = Session(provider)
    s.find('lanterns')
    assert s.add(s.choose('2'), confirmed=False) == ['Not added.'] and not posts(mock)


def _reads_fail_after_the_add(mock, failures):
    """The add's answer is lost, and the next queue reads fail too."""
    inner, state = mock.transport.handler, {'fail': 0}

    def handler(method, url, headers, data, params):
        if url.endswith('/v1/me/player/queue'):
            if method == 'POST':
                state['fail'] = failures
            elif state['fail']:
                state['fail'] -= 1
                raise TransportError('down', sent=False)
        return inner(method, url, headers, data, params)
    mock.transport.handler = handler
    mock.fail_next('/v1/me/player/queue', 'timeout_after_write', 'POST')


def test_an_uncertain_add_blocks_the_next_until_a_person_resolves_it():
    mock, auth, client, provider, clock, _ = signed_in()
    s = Session(provider)
    s.find('harbour')
    _reads_fail_after_the_add(mock, failures=3)
    lines = s.add(s.choose('1'), confirmed=True)
    assert lines[0].startswith('Unknown') and any('Could not read the queue' in l for l in lines)
    assert s.pending and s.pending.result.outcome is Outcome.UNCERTAIN
    assert 'check' in s.add(s.choose('2'), confirmed=True)[0]
    assert len(posts(mock)) == 1
    # Finding A: seeing it is not proof it was this add. Check only reads; it never clears or resends.
    assert s.check()[0].startswith('Glass Harbour is in your queue or playing')
    assert s.pending is not None and s.blocked and len(posts(mock)) == 1 and mock.adds == 1
    assert 'Stopped tracking' in s.forget()[0] and s.pending is None and not s.blocked
    assert len(posts(mock)) == 1


def test_forget_clears_an_unresolved_add_without_sending_anything():
    mock, auth, client, provider, clock, _ = signed_in()
    s = Session(provider)
    s.find('harbour')
    _reads_fail_after_the_add(mock, failures=6)
    s.add(s.choose('1'), confirmed=True)
    s.check()                                   # the queue still cannot be read
    assert s.pending is not None
    lines = s.forget()
    assert lines[0].startswith('Stopped tracking') and 'cannot undo or confirm' in lines[0]
    assert s.pending is None and len(posts(mock)) == 1


def test_unplayable_songs_are_not_sent():
    mock, auth, client, provider, clock, _ = signed_in()
    s = Session(provider)
    s.find('region locked')
    assert s.results[0].availability is Availability.UNAVAILABLE
    assert 'not playable' in s.add(s.results[0], confirmed=True)[0] and not posts(mock)


def test_the_demo_runs_entirely_against_the_mock():
    from experiments.spotify_personal.__main__ import demo
    out = []
    h = demo(say=out.append)
    text = '\n'.join(out)
    assert 'Unknown: it may or may not have been added' in text and 'quota' in text
    assert 'Stopped tracking the earlier add' in text and 'quota for this developer app is used up' in text
    # Two adds landed (the lost-answer one included); the blocked one and the quota refusal did not.
    assert h.mock is not None and h.mock.adds == 2


# Parsing and links ---------------------------------------------------------------------------

def test_explicit_false_is_unknown_not_clean():
    mock = MockSpotify()
    t = dict(song(mock, 'Copper Rain'))
    assert parse.track(t).rating is Rating.UNKNOWN
    assert parse.track({**t, 'explicit': True}).rating is Rating.EXPLICIT
    assert parse.track({k: v for k, v in t.items() if k != 'is_playable'}).availability is Availability.UNKNOWN


def test_non_tracks_and_bad_shapes():
    mock = MockSpotify()
    t = song(mock, 'Copper Rain')
    assert parse.track({'type': 'episode', 'id': 'x'}) is None
    assert parse.track({**t, 'id': None, 'is_local': True}) is None
    with pytest.raises(Malformed):
        parse.track({**t, 'id': 'short'})
    with pytest.raises(Malformed):
        parse.track({**t, 'artists': []})


@pytest.mark.parametrize('text', ['4uLU6hMCjMI75M1A2tKUQC', 'spotify:track:4uLU6hMCjMI75M1A2tKUQC',
                                  'https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC?si=abc',
                                  'https://open.spotify.com/intl-de/track/4uLU6hMCjMI75M1A2tKUQC',
                                  'open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC'])
def test_track_links_are_read_locally(text):
    assert links.track_id(text) == '4uLU6hMCjMI75M1A2tKUQC'


@pytest.mark.parametrize('text', ['https://open.spotify.com/album/4uLU6hMCjMI75M1A2tKUQC',
                                  'https://open.spotify.com/playlist/4uLU6hMCjMI75M1A2tKUQC',
                                  'http://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC',
                                  'https://open.spotify.com.evil.example/track/4uLU6hMCjMI75M1A2tKUQC',
                                  'https://spotify.link/abc', 'spotify:track:short', 'x' * 3000])
def test_other_links_are_refused(text):
    with pytest.raises(links.LinkError):
        links.track_id(text)


# Endpoint allow-list -------------------------------------------------------------------------

@pytest.mark.parametrize('method,url', [
    ('GET', 'https://api.spotify.com/v1/search'),
    ('GET', 'https://api.spotify.com/v1/tracks/4uLU6hMCjMI75M1A2tKUQC'),
    ('GET', 'https://api.spotify.com/v1/me/player'),
    ('GET', 'https://api.spotify.com/v1/me/player/devices'),
    ('GET', 'https://api.spotify.com/v1/me/player/queue'),
    ('POST', 'https://api.spotify.com/v1/me/player/queue'),
    ('POST', 'https://accounts.spotify.com/api/token')])
def test_allowed_endpoints(method, url):
    check_allowed(method, url)


@pytest.mark.parametrize('method,url', [
    ('PUT', 'https://api.spotify.com/v1/me/player/play'),           # start playback
    ('POST', 'https://api.spotify.com/v1/me/player/next'),          # skip
    ('PUT', 'https://api.spotify.com/v1/me/player'),                # transfer device
    ('PUT', 'https://api.spotify.com/v1/me/player/pause'),
    ('GET', 'https://api.spotify.com/v1/me/playlists'),
    ('GET', 'https://api.spotify.com/v1/tracks'),                   # batch lookups
    ('GET', 'https://api.spotify.com/v1/tracks/abc/extra'),
    ('POST', 'https://api.spotify.com/v1/search'),
    ('GET', 'http://api.spotify.com/v1/search'),
    ('GET', 'https://api.spotify.com:8443/v1/search'),
    ('GET', 'https://user@api.spotify.com/v1/search'),
    ('GET', 'https://open.spotify.com/embed/track/x'),              # no page scraping
    ('GET', 'https://api.spotify.com.evil.example/v1/search')])
def test_everything_else_is_refused_before_sending(method, url):
    with pytest.raises(NotAllowed):
        check_allowed(method, url)
    t = ScriptedTransport(lambda *a: Response(200))
    with pytest.raises(TransportError):
        t.request(method, url, {})
    assert t.calls == []


# Configuration -------------------------------------------------------------------------------

def test_config_lives_outside_the_repo_and_spindles_data(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.delenv(config.ENV_CLIENT_ID, raising=False)
    assert config.load().client_id == ''
    path = config.save_client_id(CLIENT.upper())
    assert path == tmp_path / 'SpindleExperiments' / 'spotify_personal' / 'config.json'
    assert json.loads(path.read_text()) == {'client_id': CLIENT, 'port': 43827}
    with pytest.raises(ValueError):
        config.save_client_id('not-an-id')
    monkeypatch.setenv(config.ENV_CLIENT_ID, 'f' * 32)
    assert config.load().client_id == 'f' * 32


# Isolation from the released app -------------------------------------------------------------

def _production_files():
    files = [ROOT / 'app.py', *sorted((ROOT / 'spindle').rglob('*.py'))]
    assert len(files) > 20
    return files


def test_the_released_app_never_imports_the_harness():
    # 0.9.0 ships Spotify (spindle/providers/spotify), but never this experimental harness.
    for path in _production_files():
        source = path.read_text(encoding='utf-8')
        for node in ast.walk(ast.parse(source)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
            assert not any(n == 'experiments' or n.startswith('experiments.') for n in names), path


def test_the_build_does_not_collect_the_harness():
    build = (ROOT / 'tools' / 'build_candidate.py').read_text(encoding='utf-8')
    assert 'experiments' not in build and 'spotify' not in build.lower()
    assert "EXCLUDE = ['spindle.providers.fake']" in build and "'--exclude-module'" in build


def test_importing_spindle_loads_no_harness_module():
    code = ('import sys, app, spindle.providers, spindle.providers.fake, spindle.providers.apple;'
            'print(any(m == "experiments" or m.startswith("experiments.") for m in sys.modules))')
    out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == 'False'


def test_auth_module_constants_point_only_at_spotify_accounts():
    assert auth_mod.AUTHORIZE_URL == 'https://accounts.spotify.com/authorize'
    assert auth_mod.TOKEN_URL == 'https://accounts.spotify.com/api/token'
