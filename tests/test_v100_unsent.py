"""1.0.0: "it was not sent", "it is not there" and "it is not running" are only said when that is known.

Invented songs only. Nothing here opens a connection, reaches Apple Music or Spotify, or shows a window:
the TLS failures are raised inside the real urllib3 and requests, on a connection that has no socket.
"""
import asyncio
import ssl
import sys
import time
import types

import pytest
import urllib3
from urllib3.connection import HTTPSConnection

from spindle import apple_media
from spindle import ui as ui_module
from spindle.media_monitor import PlaybackMonitor
from spindle.providers.contracts import SPOTIFY, Capability, Outcome, TrackRef
from spindle.providers.spotify.transport import RequestsTransport, TransportError
from spindle.uia2.bridge import Uia2Bridge
from tests.test_background_worker import SECOND, SONG, add, worker_for
from tests.test_gui_shell import window  # noqa: F401  (a fixture)
from tests.test_v090_spotify import env, request_id, signed_in  # noqa: F401  (a fixture)

ADD = 'https://api.spotify.com/v1/me/player/queue'
BAD_RECORD = ssl.SSLError(1, '[SSL: DECRYPTION_FAILED_OR_BAD_RECORD_MAC] decryption failed or bad record mac')
BAD_CERTIFICATE = ssl.SSLCertVerificationError(1, 'certificate verify failed: self-signed certificate')


# --------------------------------------------------------------------------- Spotify: a TLS failure

class Wire:
    """The connection under the real requests and urllib3. ``fails``: when, and with what."""

    def __init__(self, monkeypatch, where, error):
        self.where, self.error, self.written = where, error, 0
        wire = self

        def connect(conn):
            if wire.where == 'connect':
                raise wire.error
            conn.sock, conn.is_verified = types.SimpleNamespace(close=lambda: None), True

        def request(conn, *a, **k):
            wire.written += 1

        def getresponse(conn):
            if wire.where == 'answer':
                raise wire.error
            return urllib3.HTTPResponse(body=wire, status=200, headers={}, preload_content=False)
        monkeypatch.setattr(HTTPSConnection, 'connect', connect)
        monkeypatch.setattr(HTTPSConnection, 'request', request)
        monkeypatch.setattr(HTTPSConnection, 'getresponse', getresponse)

    closed = False                      # the body, as urllib3 reads it

    def read(self, *_a, **_k):
        raise self.error

    def close(self):
        pass


@pytest.mark.parametrize('where, error, sent, written', [
    ('answer', BAD_RECORD, None, 1),            # written, and the answer was lost: Spotify may have added it
    ('body', BAD_RECORD, None, 1),              # even after a 200
    ('body', BAD_CERTIFICATE, None, 1),         # whatever it says, an answer had already arrived
    ('connect', BAD_CERTIFICATE, False, 0),     # refused before a byte of the request
    ('connect', ssl.SSLError(1, '[SSL: WRONG_VERSION_NUMBER] wrong version number'), None, 0)])
def test_only_a_refused_certificate_says_an_add_was_never_sent(monkeypatch, where, error, sent, written):
    wire = Wire(monkeypatch, where, error)
    transport = RequestsTransport()
    try:
        with pytest.raises(TransportError) as caught:
            transport.request('POST', ADD, {}, params={'uri': 'spotify:track:x'})
    finally:
        transport.close()
    assert caught.value.sent is sent and wire.written == written
    assert ('certificate' in str(caught.value)) is (sent is False)


@pytest.mark.parametrize('where, error, outcome', [
    ('answer', BAD_RECORD, Outcome.UNCERTAIN), ('body', BAD_RECORD, Outcome.UNCERTAIN),
    ('connect', BAD_CERTIFICATE, Outcome.NOT_SENT)])
def test_a_broken_answer_to_an_add_is_uncertain(monkeypatch, where, error, outcome):
    acct, _api = signed_in()
    Wire(monkeypatch, where, error)
    acct.client.transport = RequestsTransport()
    try:
        result = acct.provider.submit(TrackRef(SPOTIFY, '4' * 22), Capability.ADD_TO_QUEUE)
    finally:
        acct.client.transport.close()
        acct.close()
    assert result.outcome is outcome


def test_an_add_whose_tls_answer_broke_is_never_sent_again(env, monkeypatch):  # noqa: F811
    """The add reached Spotify, then the TLS layer failed on the answer."""
    Wire(monkeypatch, 'answer', BAD_RECORD)
    simulated, real, broken = env.account.client.transport, RequestsTransport(), []

    class ThenBreaks:
        def request(self, method, url, headers, data=None, params=None):
            answer = simulated.request(method, url, headers, data, params)
            if method == 'POST' and not broken:
                broken.append(True)
                return real.request(method, url, headers, data, params)
            return answer
    monkeypatch.setattr(env.account.client, 'transport', ThenBreaks())
    rid = request_id(env.chat('ada', '!sr glass harbour'))
    for _ in range(6):
        env.worker.run_once()
        env.clock.advance(120)
    real.close()
    assert broken and env.api.adds == 1
    assert env.store.delivery_state(rid)['delivery_outcome'] == 'uncertain'


# --------------------------------------------------------------------------- Apple Music: a look that was not one

def _no_com():
    raise OSError('no COM')


class _InspectRaises:
    def inspect_queue(self, track, stop=None):
        raise RuntimeError('odd')

    def deliver(self, track, gate, stop=None, position='end'):
        raise RuntimeError('odd')


@pytest.mark.parametrize('factory', [_no_com, _InspectRaises])
def test_a_look_that_could_not_be_made_is_uncertain_and_nothing_else_is(factory):
    bridge = Uia2Bridge(backend_factory=factory)
    try:
        look = bridge.check_present(SONG)
        assert not look.verified and look.uncertain
        assert bridge.deliver(SONG, lambda before: True).uncertain is False     # the claim in the store decides
    finally:
        bridge.shutdown()


def test_a_request_in_playing_next_stays_when_the_background_worker_cannot_start(tmp_path):
    bridge = Uia2Bridge(backend_factory=_no_com)
    native = types.SimpleNamespace(check_present=bridge.check_present, enqueue_background=bridge.deliver)
    store, worker = worker_for(tmp_path, native)
    try:
        first, second = add(store), add(store, SECOND)
        token = store.claim(first, 'uia2')
        assert store.mark_add_in_flight(first, token, {'state': 'empty', 'rows': []}) and store.mark_queued(first)
        worker._deliver_one()                           # after a restart: is the first one still there?
        assert store.delivery_state(first)['status'] == 'queued'
        assert [r.id for r in store.pending()] == [second]
    finally:
        bridge.shutdown()
        store.close()


# --------------------------------------------------------------------------- the monitor: stop means stop

@pytest.mark.parametrize('through_playback', [False, True])
def test_a_monitor_stopped_before_its_thread_ran_never_starts(monkeypatch, through_playback):
    asked = []

    class Manager:
        @staticmethod
        def request_async():
            asked.append(True)
            raise OSError('no media session in tests')
    for name in ('winsdk', 'winsdk.windows', 'winsdk.windows.media', 'winsdk.windows.media.control'):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    module = sys.modules['winsdk.windows.media.control']
    module.GlobalSystemMediaTransportControlsSessionManager = Manager
    module.GlobalSystemMediaTransportControlsSessionPlaybackStatus = types.SimpleNamespace(PLAYING='PLAYING')
    monkeypatch.setattr(apple_media, 'MANAGER_RETRY_SECONDS', 0.01)
    said = []
    monitor = (PlaybackMonitor if through_playback else apple_media.AppleMusicMonitor)(said.append, said.append)
    monitor.stop()
    asyncio.run(asyncio.wait_for(monitor.run(), 1))
    assert asked == [] and said == []
    assert (monitor.apple if through_playback else monitor).running is False


# --------------------------------------------------------------------------- a second start

@pytest.fixture
def held(qapp, tmp_path, monkeypatch):
    """Spindle's lock, held by a Spindle that is on its way out and answers nobody."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(ui_module, 'INSTANCE_NAME', f'Vatari.Spindle.test.{tmp_path.name}')
    first = types.SimpleNamespace()
    assert ui_module._already_running(first) is False
    yield first._spindle_lock
    first._spindle_lock.unlock()


def test_a_second_start_waits_for_a_closing_spindle_and_then_opens(held, monkeypatch):
    waited = []

    def sleep(seconds):
        waited.append(seconds)
        if len(waited) == 3:
            held.unlock()                               # the old process has ended
    monkeypatch.setattr(ui_module.time, 'sleep', sleep)
    second = types.SimpleNamespace()
    assert ui_module._already_running(second) is False
    assert len(waited) == 3 and second._spindle_lock.isLocked()
    second._spindle_lock.unlock()


def test_a_second_start_nobody_answers_says_so_and_ends(held, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, 'information', lambda parent, title, words: said.append((title, words)))
    monkeypatch.setattr(ui_module, 'QApplication', lambda argv: types.SimpleNamespace())
    monkeypatch.setattr(ui_module, 'set_app_user_model_id', lambda: None)
    monkeypatch.setattr(ui_module, 'SECOND_START_SECONDS', 0.3)
    monkeypatch.setattr(ui_module, 'SpindleWindow', lambda: pytest.fail('two copies on one database'))
    started = time.monotonic()
    assert ui_module.launch() == 0
    assert 0.3 <= time.monotonic() - started < 5
    assert len(said) == 1 and 'closing' in said[0][1] and 'again' in said[0][1]


def test_a_closing_window_answers_no_second_start(held, window):  # noqa: F811
    ui_module._listen_for_second_launch(window)
    assert window._instance_server.isListening()
    window.shutdown()
    assert not window._instance_server.isListening()


def test_an_answered_second_start_ends_at_once_without_a_word(held, monkeypatch):
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, 'information', lambda *a: pytest.fail('it came forward: nothing to say'))
    monkeypatch.setattr(ui_module, 'QApplication', lambda argv: types.SimpleNamespace())
    monkeypatch.setattr(ui_module, 'set_app_user_model_id', lambda: None)
    monkeypatch.setattr(ui_module.time, 'sleep', lambda seconds: pytest.fail('it was answered: no waiting'))
    server = QLocalServer()
    assert server.listen(ui_module.INSTANCE_NAME)
    try:
        assert ui_module.launch() == 0
        assert server.waitForNewConnection(1000)[0]     # the running Spindle was asked to come forward
    finally:
        server.close()
