"""A wait Spotify asks for holds every call that has not been sent yet, also one that was past the first look
at it, and the simulator tells such a call from one that was already on its way when the answer came."""
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import spotify_sim as sim  # noqa: E402

from spindle.providers.spotify.errors import RateLimited  # noqa: E402

SONG = 'spotify:track:' + sim.track_id(1)


@pytest.fixture
def signed_in():
    account, api = sim.account()
    account._sign_in(threading.Event())
    assert account.connection() == 'connected'
    return account.client, api


@pytest.mark.parametrize('call', ['read', 'add'])
def test_a_wait_that_begins_while_the_sign_in_is_fetched_holds_the_call(signed_in, call):
    client, api = signed_in
    fetch = client.auth.access_token

    def slow(*args):
        token = fetch(*args)
        client.auth.access_token = fetch
        api.fail_next('rate_limited')
        with pytest.raises(RateLimited):                # another thread's add is told to wait
            client.add_to_queue(SONG)
        return token
    client.auth.access_token = slow
    arrived = sum(api.requests.values())
    with pytest.raises(RateLimited) as held:
        client._call('GET', '/me/player', 'player') if call == 'read' else client.add_to_queue(SONG)
    assert held.value.local                             # refused here: known not to have been sent
    assert sum(api.requests.values()) == arrived + 1    # only the one that was told to wait
    assert api.adds == 0 and api.early_calls == 0 and api.crossed_calls == 0


def ask(api, name='me'):
    """One call as it arrives at the service, on a thread of its own unless ``name`` is 'me'."""
    def go():
        api.handler('GET', 'https://api.spotify.com/v1/me/player', {'Authorization': f'Bearer {api.access}'})
    if name == 'me':
        return go()
    thread = threading.Thread(target=go)
    thread.start()
    thread.join()


@pytest.fixture
def told():
    now = [100.0]
    api = sim.FakeSpotifyAPI(clock=lambda: now[0])
    api.access = 'token'
    api.fail_next('rate_limited')
    ask(api)
    return api, now


def test_sending_again_at_once_is_never_taken_for_a_crossing(told):
    api, now = told
    ask(api)
    assert (api.early_calls, api.crossed_calls) == (1, 0)


def test_a_call_on_its_way_when_the_answer_came_is_counted_apart(told):
    api, now = told
    now[0] += sim.CROSSING_SECONDS / 2
    ask(api, 'other')
    assert (api.early_calls, api.crossed_calls) == (0, 1)


def test_a_later_call_during_the_wait_counts_from_any_thread(told):
    api, now = told
    now[0] += sim.CROSSING_SECONDS * 2
    ask(api, 'other')
    assert (api.early_calls, api.crossed_calls) == (1, 0)
    now[0] += 3
    ask(api, 'other')                                   # the wait is over
    assert (api.early_calls, api.crossed_calls) == (1, 0)
