"""A Spotify account that is done with is gone at once: with its locks, its cover thread and its connections,
and without waiting for Python's next full collection. Local simulator only."""
import gc
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.append(str(TOOLS))

import spotify_sim  # noqa: E402

from spindle.providers.session import ProviderSession  # noqa: E402

from test_v090_corrections import CLIENT_A, CLIENT_B, resign, window  # noqa: E402,F401  (fixture)


@pytest.fixture
def no_collection():
    was = gc.isenabled()                    # off for the whole test process: see conftest
    gc.collect()
    gc.disable()
    yield
    if was:
        gc.enable()


def until(true, seconds=5.0):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.01)
    return true()


def in_use():
    """An account as the app leaves it: signed in, and its cover thread has fetched one."""
    account, api = spotify_sim.account()
    account._sign_in(threading.Event())
    account.provider.search('slow orbit')
    account.covers.remember('x', 'https://i.scdn.co/image/sim0001')
    assert until(lambda: account.covers.get('x'))
    return account, api


def test_a_closed_account_is_gone_without_a_collection(no_collection):
    account, _api = in_use()
    session = ProviderSession.spotify(account)
    gone, worker = weakref.ref(account), account.covers._thread
    account.disconnect()
    account.close()
    worker.join(5)
    del session, account
    assert gone() is None


def test_the_account_of_an_earlier_client_id_is_gone_without_a_collection(window, no_collection):  # noqa: F811
    """The playback reader remembers whom it read for last, so the old one goes with the next sign-in's first
    read."""
    build, _close, made, _forgets, pump = window
    w = build()
    assert w.music.set_client_id(CLIENT_A).startswith('Saved.')
    resign(made['accounts'][-1])
    gone = weakref.ref(made['accounts'].pop())
    assert w.music.switch_to('spotify')[0] and w.music.switch_to('apple_music')[0]
    assert w.music.set_client_id(CLIENT_B).startswith('Saved.')
    assert w.music.account.client_id == CLIENT_B and w.music.account.connection() == 'signed_out'
    resign(made['accounts'][-1])
    assert w.music.switch_to('spotify')[0]
    assert until(lambda: pump() or gone() is None)
    assert w.music.account.connection() == 'connected'


def test_the_account_lives_as_long_as_its_session():
    session = ProviderSession.spotify(in_use()[0])
    gc.collect()
    assert session.account.connection() == session.provider.connection() == 'connected'
    session.account.disconnect()
    assert session.account.connection() == session.provider.connection() == 'signed_out'
    session.account._sign_in(threading.Event())
    assert session.provider.connection() == 'connected'
    session.account.close()


def test_a_provider_whose_account_is_gone_says_signed_out(no_collection):
    account, _api = in_use()
    provider = account.provider
    account.disconnect()
    account.close()
    del account
    assert provider.connection() == 'signed_out'


def test_a_cover_still_waits_as_long_as_spotify_asked():
    account, _api = in_use()
    account.client.pause.extend(900, 'rate')                # longer than a failed cover waits by itself
    account.covers.remember('y', 'https://i.scdn.co/image/sim0002')
    assert account.covers.get('y') is None and until(lambda: 'y' in account.covers._failed)
    assert account.covers._failed['y'] - account.covers.clock() > 890
    account.close()
