"""1.0.0: leaving during a sign-in. Fakes only: the Helix session and the browser."""
import threading

from spindle import twitch
from spindle.twitch import TwitchClient
from tests.test_stage1_rewards import FakeHTTP, Response
from tests.test_v100_twitch_lifecycle import in_thread


def test_stopping_during_a_sign_in_ends_its_wait_at_once(monkeypatch):
    asked = []

    def handler(method, url, kwargs):
        if url.endswith('/oauth2/device'):
            return Response(200, {'user_code': 'ABCD', 'verification_uri': 'https://www.twitch.tv/activate',
                                  'device_code': 'dev', 'interval': 5, 'expires_in': 1800})
        asked.append(url)
        return Response(400, {'message': 'authorization_pending'})
    monkeypatch.setattr(twitch.requests, 'Session', lambda: FakeHTTP(handler))
    monkeypatch.setattr(twitch.webbrowser, 'open', lambda url: shown.set())
    shown = threading.Event()
    client = TwitchClient('client-id', None, lambda m: None, lambda m: None)
    client.running = True
    ended = []

    def sign_in():
        try:
            client.authorize()
        except twitch.TwitchError as exc:
            ended.append(str(exc))
    thread = in_thread(sign_in)
    assert shown.wait(5)
    client.stop()
    thread.join(1)
    assert not thread.is_alive() and 'canceled' in ended[0] and asked == []
