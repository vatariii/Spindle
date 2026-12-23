"""D-15: a closed window is really gone. Nothing process-wide may keep one, closing twice is the same
as closing once, and an answer that comes while Spindle closes or after it changes nothing.

Every service here is a fake with invented data: no Apple Music window, Twitch, Spotify or network."""
import asyncio
import ctypes
import gc
import json
import logging
import sqlite3
import subprocess
import sys
import threading
import time
import types
import weakref
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import test_stage1_rewards as rewards
from spindle import twitch, ui, updates
from spindle.gui import system
from spindle.media_monitor import PlaybackMonitor
from spindle.models import Track
from spindle.native_queue import Delivery, NativeQueueBridge
from spindle.providers.session import ProviderSession
from spindle.queue_store import QueueStore
from spindle.uia2.bridge import Uia2Bridge
from tools import spotify_sim

CLIENT_ID = '0123456789abcdef0123456789abcdef'


def _deliver_deletes(qapp):
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    qapp.processEvents()


def _open_and_tear_down(qapp, compact):
    window = ui.SpindleWindow(start_services=False)
    window.resize(1000, 700)
    window.show()
    if compact:
        window.open_mini()
        window.open_micro()
        window.open_listen()
    for _ in range(5):
        qapp.processEvents()
    assert window.shutdown() is True
    window.hide()
    window.deleteLater()
    _deliver_deletes(qapp)
    return weakref.ref(window)


def test_closing_over_an_open_listen_asks_the_gone_window_nothing(qapp, capfd):
    """Listen's closing asks the dashboard to look again a moment later; by then there may be no dashboard."""
    gone = _open_and_tear_down(qapp, compact=True)
    for _ in range(5):
        qapp.processEvents()
    gc.collect()
    assert 'already deleted' not in capfd.readouterr().err
    assert gone() is None


def test_a_closed_window_is_freed(qapp):
    plain = _open_and_tear_down(qapp, compact=False)
    with_compact_views = _open_and_tear_down(qapp, compact=True)
    gc.collect()        # the window's own parts refer to each other; only a reference from outside could keep it
    assert plain() is None
    assert with_compact_views() is None


def test_watching_the_system_theme_makes_no_new_class_per_window(qapp):
    # Qt for Python keeps every QObject class until the process ends, with whatever its methods close over.
    from PySide6.QtWidgets import QWidget
    first, second = QWidget(), QWidget()
    assert type(system.watch_appearance(first, lambda: None)) is type(system.watch_appearance(second, lambda: None))


# ------------------------------------------------------------------------------- a window with every service on

class Held:
    """A call that stops where a test wants it: ``entered`` says it is there, ``release`` lets it go on."""

    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()

    def __call__(self):
        self.entered.set()
        assert self.release.wait(20)


class HeldCatalog(rewards.Catalog):
    hold = None

    def best(self, query, prefer_clean=False):
        if self.hold is not None:
            self.hold()
        return super().best(query, prefer_clean)


class AppleQueue:
    """Apple Music's side of delivery. Every call is written down; ``hold`` keeps the first one in progress."""

    def __init__(self, hold=None):
        self.hold, self.calls = hold, []

    def deliver(self, track, gate=None, stop=None, position='next', first_request=False):
        self.calls.append(track.title)
        if self.hold is not None:
            hold, self.hold = self.hold, None
            hold()
        if gate is not None and not gate([]):
            return Delivery(False, 'changed meanwhile')
        return Delivery(True, 'in Playing Next')

    def verify_present(self, track):
        return Delivery(False, 'not there')

    def inspect_queue(self, track, stop):
        return Delivery(False, 'not there')

    def inspect_diagnostics(self):
        return {}


class AppleMonitor:
    def __init__(self, on_track=None, on_status=None, on_details=None):
        self.running, self.on_track = True, on_track

    async def run(self):
        self.on_track(Track('Paper Comets', 'The Lanterns', '', 1000, 'id-now', ''))
        while self.running:
            await asyncio.sleep(0.01)

    def stop(self):
        self.running = False


class Live:
    """Builds windows with chat, Channel Points, both players, delivery and updates running on fakes."""

    def __init__(self, qapp, monkeypatch):
        self.qapp, self.monkeypatch, self.windows = qapp, monkeypatch, []
        self.twitch = rewards.Twitch()
        self.http_hold = {}             # end of an address -> Held
        self.opened = []
        self.catalog = HeldCatalog()
        self.apple = AppleQueue()
        monkeypatch.setattr(QApplication, 'quit', staticmethod(lambda: None))       # the test run goes on
        monkeypatch.setattr(twitch.requests, 'Session', lambda: rewards.FakeHTTP(self._http))
        monkeypatch.setattr(twitch.websockets, 'connect', self._socket)
        monkeypatch.setattr(twitch.webbrowser, 'open', self.opened.append)
        self.sockets = []
        self.before = set(threading.enumerate())    # threads other tests left are not this one's

    def named(self, name):
        return [t for t in threading.enumerate() if t.name == name and t not in self.before]

    def join(self, *names):
        for name in names:
            for thread in self.named(name):
                thread.join(15)
                assert not thread.is_alive()

    def _http(self, method, url, kwargs):
        for end, hold in list(self.http_hold.items()):
            if url.endswith(end):
                hold()
        if url.endswith('/oauth2/validate'):
            scopes = (twitch.SCOPES + ' ' + rewards.cp.MANAGE_SCOPE).split()
            return rewards.Response(200, {'client_id': 'client-id', 'scopes': scopes})
        if url.endswith('/oauth2/device'):
            return rewards.Response(200, {'user_code': 'ABCD', 'verification_uri': 'https://www.twitch.tv/activate',
                                          'device_code': 'dev', 'interval': 5, 'expires_in': 1800})
        return self.twitch.handler(method, url, kwargs)

    def _socket(self, url, **kwargs):
        socket = rewards.FakeSocket()
        socket.loop = asyncio.get_running_loop()
        socket.feed(rewards.welcome())
        self.sockets.append(socket)
        return socket

    def login(self):
        import keyring
        keyring.set_password(twitch.KEYRING_SERVICE, 'client-id', json.dumps(
            {'access_token': 'fake', 'refresh_token': 'fake', 'expires_at': 9e12}))

    def build(self, **services):
        prefs = rewards.settings(twitch_client_id='client-id', spotify_client_id=CLIENT_ID, native_queue_enabled=True)
        bridge = NativeQueueBridge(backend_factory=lambda: self.apple,
                                   background_factory=lambda: Uia2Bridge(backend_factory=lambda: self.apple))
        given = dict(
            settings=prefs, native_queue=bridge, network=False,
            apple_session=ProviderSession.apple(self.catalog, bridge),
            spotify_account_factory=lambda client_id, on_change: spotify_sim.account(client_id=client_id,
                                                                                     on_change=on_change)[0],
            make_monitor=lambda on_track, on_status, on_details=None: PlaybackMonitor(
                on_track, on_status, on_details, apple_factory=AppleMonitor))
        w = ui.SpindleWindow(services=types.SimpleNamespace(**{**given, **services}))
        self.windows.append(w)
        w.resize(1100, 700)
        w.show()
        self.until(lambda: self.named('AppleMedia'))    # the player is watched once the window is up
        return w

    def connected(self, **services):
        self.login()
        w = self.build(**services)
        w.connect_twitch()
        self.until(lambda: w.twitch_state == 'connected')
        return w

    def until(self, condition, seconds=15):
        end = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < end, 'condition not reached in time'
            self.qapp.processEvents()
            time.sleep(0.001)           # between looks only: what ends the wait is the condition

    def say(self, w, *messages):
        """Twitch sends these to the window's client."""
        socket = self.sockets[-1]
        socket.loop.call_soon_threadsafe(socket.feed, *messages)


@pytest.fixture
def live(qapp, monkeypatch):
    world = Live(qapp, monkeypatch)
    yield world
    for w in world.windows:
        w.shutdown()
        w.hide()
        w.deleteLater()
    world.windows.clear()
    _join(world.before)


def _join(before):
    """Every thread started since ``before`` ends by itself (none is left waiting for ever)."""
    end = time.monotonic() + 15
    while left := set(threading.enumerate()) - before:      # one may only just be starting: it cannot be joined yet
        assert time.monotonic() < end, f'{sorted(t.name for t in left)} never ended'
        time.sleep(0.005)


def _running(root):
    """The timers still running under ``root``: whose each is, and what it is."""
    return [(type(t.parent()).__name__, t.parent().objectName(), type(t).__name__, t.interval(), t.isSingleShot(),
             [k for k, v in vars(t.parent()).items() if v is t])
            for t in root.findChildren(QTimer) if t.isActive()]


@pytest.fixture
def redraws(monkeypatch):
    """Counts what a late answer would make the window do again."""
    seen = []
    for name in ('refresh_queue', 'on_status', 'log', 'update_track', 'update_details', 'show_code'):
        original = getattr(ui.SpindleWindow, name)

        def counted(self, *args, _name=name, _original=original, **kwargs):
            seen.append(_name)
            return _original(self, *args, **kwargs)
        monkeypatch.setattr(ui.SpindleWindow, name, counted)
    return seen


def _quiet_after(qapp, w, redraws, act):
    """``act`` (late answers) is delivered and changes nothing in the window."""
    redraws.clear()
    act()
    for _ in range(5):
        qapp.processEvents()
    assert redraws == []
    assert _running(w) == []


# ------------------------------------------------------------------------------- shutting down

def test_shutting_down_twice_stops_each_part_once_and_in_order(live, caplog):
    w = live.connected()
    w.open_mini()
    w.open_listen()
    order = []

    def note(owner, method, name):
        original = getattr(owner, method)

        def noted(*args, **kwargs):
            order.append(name)
            return original(*args, **kwargs)
        setattr(owner, method, noted)
    for owner, method, name in (
            (w.settings_page, 'flush', 'settings'), (w.settings_page.updates, 'stop', 'updates'),
            (w.engine, 'close', 'intake'), (w.export_feed, 'shutdown', 'export'), (w.twitch, 'stop', 'twitch'),
            (w.monitor, 'stop', 'monitor'), (w.music, 'close', 'music'), (w.native_queue, 'shutdown', 'calls'),
            (w.auto_queue, 'stop', 'worker'), (w.mini_window, 'close', 'mini'), (w.listen_window, 'close', 'listen'),
            (w.thumbs, 'stop', 'thumbs'), (w.session, 'shutdown', 'artwork'), (w.history, 'close', 'history')):
        note(owner, method, name)
    w.shutdown()
    w.shutdown()
    w.close()
    assert order == ['settings', 'updates', 'intake', 'export', 'twitch', 'monitor', 'music', 'calls', 'worker',
                     'listen', 'mini', 'thumbs', 'artwork', 'history']
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith('spindle')]


def test_only_closing_the_window_quits_the_application(live, monkeypatch):
    quits = []
    monkeypatch.setattr(QApplication, 'quit', staticmethod(lambda: quits.append(1)))
    w = live.build()
    w.shutdown()
    assert quits == []
    w.close()
    assert quits == [1]


def test_the_compact_players_hide_the_dashboard_and_stop_nothing(live):
    """The dashboard goes out of sight for Mini and Micro without being closed: everything keeps running."""
    w = live.connected()
    w.open_mini()
    assert not w.isVisible() and w.mini_window.isVisible()
    w.open_micro()
    w.micro_window.close()
    assert w.twitch.running and w.auto_queue.thread.is_alive() and not w.engine.closed
    assert live.named('AppleMedia')
    w.show_dashboard()
    assert w.isVisible()
    assert 'accepted' in w.engine.handle('ada', 'ada', '!sr glass harbour')


def test_one_part_that_fails_does_not_keep_the_others_running(live, caplog):
    w = live.connected()

    def broken():
        raise OSError('invented')
    w.export_feed.shutdown = broken
    client, worker = w.twitch, w.auto_queue
    w.shutdown()
    assert not client.running and worker.stop_event.is_set() and w.monitor._stopped
    assert 'local export did not stop cleanly' in caplog.text


@pytest.mark.parametrize('fails_at', ['MusicService', 'build_ui', '_retry_undeleted_twitch_logins'])
def test_a_window_that_could_not_be_built_leaves_nothing_behind(live, monkeypatch, caplog, fails_at):
    stores, parts = [], []

    class Store(QueueStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            stores.append(self)

    def fail(self, *args, **kwargs):
        parts.append(weakref.ref(self if isinstance(self, ui.SpindleWindow) else args[0]))
        raise RuntimeError('invented')
    monkeypatch.setattr(ui, 'QueueStore', Store)
    if fails_at == 'MusicService':
        monkeypatch.setattr('spindle.music_service.MusicService.__init__', fail)
    else:
        monkeypatch.setattr(ui.SpindleWindow, fails_at, fail)
    with pytest.raises(RuntimeError, match='invented') as caught:
        live.build()
    del caught
    _deliver_deletes(live.qapp)
    assert 'cleanly' not in caplog.text
    with pytest.raises(sqlite3.ProgrammingError):
        stores[0].conn.execute('SELECT 1')
    gc.collect()                        # an exception and its frames refer to each other
    assert parts[0]() is None


def test_the_database_stays_open_until_the_last_worker_is_done(live, caplog):
    caplog.set_level(logging.INFO, 'spindle.ui')
    w = live.build()
    live.catalog.hold = hold = Held()
    w.query.setText('slow orbit')
    w.add_local()
    assert hold.entered.wait(15)
    assert w.shutdown() is False
    assert 'left open: ' in caplog.text and 'Request box' in caplog.text
    assert w.store.active() == []       # still readable: the search is not over
    hold.release.set()
    live.join('Request box', 'AppleMedia', 'SpindleAutoQueue', 'SpindleBackgroundUIA')
    assert w.shutdown() is True
    with pytest.raises(sqlite3.ProgrammingError):
        w.store.conn.execute('SELECT 1')


def test_a_database_given_to_the_window_is_left_to_its_owner(live, tmp_path):
    store = QueueStore(tmp_path / 'given.db')
    w = live.build(store=store)
    w.shutdown()
    live.join('AppleMedia', 'SpindleAutoQueue')
    assert w.shutdown() is True
    assert store.active() == []
    store.close()


def test_closing_the_database_again_does_nothing(tmp_path, caplog):
    store = QueueStore(tmp_path / 'q.db')
    first = store.close()
    assert first is True and store.close() is True
    assert caplog.text == ''            # a second close used to say the log could not be written back


def test_another_program_reading_the_database_does_not_hold_the_closing_window(tmp_path, caplog):
    store = QueueStore(tmp_path / 'q.db')
    reader = sqlite3.connect(tmp_path / 'q.db')
    reader.execute('BEGIN')
    reader.execute('SELECT COUNT(*) FROM song_requests').fetchone()
    store.add(Track('Slow Orbit', 'The Lanterns', '', 1000, 'so', ''), 'ada', 'ada', max_queue=5, max_per_viewer=5,
              cooldown_seconds=0)               # written after what the other program is looking at
    began = time.monotonic()
    assert store.close() is False
    assert time.monotonic() - began < 3         # it was the lock timeout, 5 s, on the interface thread
    assert 'replayed at the next start' in caplog.text
    reader.close()
    again = QueueStore(tmp_path / 'q.db')
    assert [r.title for r in again.active()] == ['Slow Orbit'] and again.close() is True


def test_a_list_that_cannot_let_go_does_not_keep_the_rest_running(live, caplog):
    w = live.connected()
    w.open_listen()

    class Broken(list):
        def remove(self, _item):
            raise RuntimeError('invented')
    w.blocklist.listeners = Broken(w.blocklist.listeners)
    history, closed = w.history, []
    history.close = lambda: closed.append(1)
    w.shutdown()
    assert w.listen_window is None and closed == [1] and w.session._closed
    assert 'did not stop cleanly' in caplog.text


def test_the_long_runs_can_still_read_their_database_after_the_window_closed(tmp_path):
    """Qt closes the window as part of quit(), so what a soak checks at its end is read after that."""
    root = Path(__file__).resolve().parent.parent
    out = tmp_path / 'soak'
    done = subprocess.run([sys.executable, '-m', 'tools.stage3_soak', str(out), '--minutes', '60',
                           '--fast', '600', '--rules', '10'], cwd=root, capture_output=True, text=True, timeout=180)
    crash = out / 'crash.txt'
    assert not crash.exists(), crash.read_text(encoding='utf-8')
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    assert summary['requests_by_state'] and not summary['exceptions'], done.stdout
    assert summary['started_as'] == 'module'            # started by its path, it would count its own parsed text


def test_settings_that_could_not_be_saved_are_not_written_after_the_window_closed(live, monkeypatch):
    w = live.build()
    page, saves = w.settings_page, []

    def refuse(self):
        saves.append(1)
        raise OSError('held by another program')
    monkeypatch.setattr(type(w.settings), 'save', refuse)
    page._unsaved = True
    page._save()
    retry = [t for t in page.findChildren(QTimer) if t.isActive() and t.interval() == 5000]
    assert len(retry) == 1
    w.close()
    assert not retry[0].isActive()
    retry[0].start(0)
    before = len(saves)
    live.qapp.processEvents()
    assert len(saves) == before


# ------------------------------------------------------------------------------- answers that come too late

def test_a_chat_request_being_searched_as_spindle_closes_is_not_saved(live, qapp, redraws):
    w = live.connected()
    live.catalog.hold = hold = Held()
    live.say(w, rewards.chat('c1', '!sr slow orbit'))
    assert hold.entered.wait(15)
    w.close()

    def late():
        hold.release.set()
        live.join('Twitch')
        assert w.engine.handle('ada', 'ada', '!sr glass harbour') is None
        assert w.engine.handle('ada', 'ada', '!sr off', is_moderator=True) is None
    _quiet_after(qapp, w, redraws, late)
    with sqlite3.connect(w.store.path) as db:
        assert db.execute('SELECT COUNT(*) FROM song_requests').fetchone() == (0,)
    assert live.twitch.replies == [] and w.settings.requests_enabled


def test_a_paid_request_being_searched_as_spindle_closes_is_taken_at_the_next_start(live, qapp, redraws):
    w = live.connected()
    live.twitch.status['redemption-1'] = 'UNFULFILLED'
    live.catalog.hold = hold = Held()
    live.say(w, rewards.notification('n1', rewards.redemption()))
    assert hold.entered.wait(15)
    w.close()

    def late():
        hold.release.set()
        live.join('Twitch')
    _quiet_after(qapp, w, redraws, late)
    live.catalog.hold = None
    with sqlite3.connect(w.store.path) as db:
        assert db.execute('SELECT COUNT(*) FROM song_requests').fetchone() == (0,)
    assert live.twitch.status['redemption-1'] == 'UNFULFILLED'      # neither kept nor returned
    again = live.connected()
    live.until(lambda: again.points.ledger.get(rewards.key()).intake == 'admitted')
    assert [r.title for r in again.store.active()] == ['Synthetic Song']


def test_a_paid_request_that_comes_while_closing_is_not_refused(live):
    w = live.connected()
    w.engine.close()
    assert w.points.process(rewards.redemption(), 'n1', broadcaster_user_id=rewards.BROADCASTER) is None
    row = w.points.ledger.get(rewards.key())
    assert row.intake == 'received' and row.points == 'awaiting'


def test_a_delivery_that_ends_after_the_window_closed_is_recorded_and_shown_to_nobody(live, qapp, redraws, monkeypatch):
    live.apple.hold = hold = Held()
    w = live.build()
    monkeypatch.setattr(w.auto_queue.thread, 'join', lambda timeout=None: None)     # not waiting out the 2 s
    assert 'accepted' in w.engine.handle('ada', 'ada', '!sr slow orbit')
    assert hold.entered.wait(15)
    w.close()
    assert w.shutdown() is False        # the worker still has a result to write
    worker, joined = w.auto_queue.thread, threading.Thread.join

    def late():
        hold.release.set()
        joined(worker, 15)
        assert not worker.is_alive()
    _quiet_after(qapp, w, redraws, late)
    assert [r.title for r in w.store.queued()] == ['Slow Orbit'] and live.apple.calls == ['Slow Orbit']


@pytest.mark.parametrize('background', [True, False])
def test_a_call_that_never_started_is_cancelled_and_never_sent(background):
    hold = Held()
    apple = AppleQueue(hold)
    bridge = NativeQueueBridge(backend_factory=lambda: apple,
                               background_factory=lambda: Uia2Bridge(backend_factory=lambda: apple))
    results = {}

    def send(title):
        track = Track(title, 'Artist', '', 1000, title, '')
        results[title] = (bridge.enqueue_background(track, lambda before: True) if background
                          else bridge.enqueue(track))
    first = threading.Thread(target=send, args=('First',), daemon=True)
    first.start()
    assert hold.entered.wait(15)
    line = (bridge._background if background else bridge).tasks
    second = threading.Thread(target=send, args=('Second',), daemon=True)
    second.start()
    while line.empty():
        assert second.is_alive()
    workers = bridge.workers()
    assert len(workers) == 1
    bridge.shutdown()
    bridge.shutdown()
    second.join(15)
    assert not second.is_alive() and not results['Second'].verified and not results['Second'].uncertain
    assert 'nothing was sent' in results['Second'].reason
    hold.release.set()
    for thread in (first, *workers):
        thread.join(15)
        assert not thread.is_alive()        # the worker thread ends with the bridge
    assert results['First'].verified and apple.calls == ['First']
    send('Third')
    assert 'closing' in results['Third'].reason and apple.calls == ['First']


def test_nothing_starts_a_background_worker_for_a_closed_window(live):
    w = live.build()
    w.shutdown()
    track = Track('Late', 'Artist', '', 1000, 'late', '')
    w.native_queue.background_alpha = True
    assert not w.native_queue.enqueue_background(track, lambda before: True).verified
    assert w.native_queue.check_present(track).uncertain
    assert w.native_queue._background is None and live.apple.calls == []


def test_a_first_background_call_that_meets_the_close_sends_nothing(live):
    """The worker is past its last look at the switch when Spindle closes, and no background call was made before."""
    bridge = NativeQueueBridge(background_factory=lambda: Uia2Bridge(backend_factory=lambda: live.apple))
    make, track = bridge.background_bridge, Track('Late', 'Artist', '', 1000, 'late', '')

    def closes_first():
        bridge.shutdown()
        return make()
    bridge.background_bridge = closes_first
    answer = bridge.enqueue_background(track, lambda before: True)
    assert not answer.verified and not answer.uncertain and 'closing' in answer.reason
    assert live.apple.calls == [] and bridge.workers() == []


def test_covers_that_land_after_the_window_closed_are_not_drawn(live, qapp, redraws):
    w = live.build()
    go = threading.Event()
    drawn = []
    w.session.frameChanged.connect(lambda: drawn.append('frame'))
    w.session.statusChanged.connect(lambda _s: drawn.append('status'))
    w.thumbs.ready.connect(lambda: drawn.append('row covers'))

    def answers():
        assert go.wait(20)
        w.session._resolved.emit(w.session._serial, None, None)
        w.session._extracted.emit(w.session._still_serial, None)
        w.thumbs._landed.emit()
    # One set is already on its way to the interface thread as the window closes, one comes later.
    early, later = threading.Thread(target=answers), threading.Thread(target=answers)
    early.start()
    go.set()
    early.join(15)
    go.clear()
    w.close()
    later.start()

    def late():
        go.set()
        later.join(15)
    _quiet_after(qapp, w, redraws, late)
    assert drawn == []
    w.session.track = Track('Late', 'Artist', 'Album', 1000, 'late', '')
    w.session._request_motion()         # a cover that changes size as it goes away
    assert w.session._resolver is None


def test_an_update_answer_after_the_window_closed_is_not_shown(live, qapp, monkeypatch, redraws):
    from test_v100_updates import FakeTransport
    hold = threading.Event()
    transport = FakeTransport(hold=hold)
    monkeypatch.setattr(updates, 'GitHubTransport', lambda: transport)
    monkeypatch.setattr(updates, 'automatic_checks_allowed', lambda: True)
    prefs = rewards.settings(twitch_client_id='client-id', update_notice_seen=True, update_check_enabled=True)
    w = live.build(settings=prefs)
    assert transport.entered.wait(15)
    section = w.settings_page.updates
    w.close()

    def late():
        hold.set()
        live.join('SpindleUpdateCheck')
    _quiet_after(qapp, w, redraws, late)
    assert section.version == '' and section.found_row.suppressed


def test_a_device_code_that_comes_after_spindle_closed_opens_nothing(live, qapp, redraws):
    live.http_hold['/oauth2/device'] = hold = Held()
    w = live.build()                    # no saved login: Twitch is asked for a device code
    w.connect_twitch()
    assert hold.entered.wait(15)
    client = w.twitch
    w.close()

    def late():
        hold.release.set()
        live.join('Twitch')
    _quiet_after(qapp, w, redraws, late)
    assert live.opened == [] and client.token is None


def test_a_sign_in_nobody_waits_for_any_more_stores_no_login(live, monkeypatch):
    import keyring
    hold, asked = Held(), []
    live.http_hold['/oauth2/token'] = lambda: asked.append(1)
    w = live.build()
    monkeypatch.setattr(twitch.TwitchClient, '_wait_for_answer', lambda self, seconds: hold())
    w.connect_twitch()
    assert hold.entered.wait(15)        # between two looks for the streamer's answer in the browser
    monkeypatch.undo()
    w.shutdown()
    hold.release.set()
    live.join('Twitch')
    assert asked == [] and keyring.get_password(twitch.KEYRING_SERVICE, 'client-id') is None


def test_a_points_answer_after_the_window_closed_is_kept_quietly(live, qapp, redraws):
    w = live.connected()
    live.twitch.status['redemption-1'] = 'UNFULFILLED'
    live.http_hold['/custom_rewards/redemptions'] = hold = Held()
    live.monkeypatch.setattr(twitch, 'REWARDS_SYNC_SECONDS', 0.01)
    live.say(w, rewards.notification('n1', rewards.redemption(text='nothing like it')))     # refused, so refunded
    live.until(lambda: hold.entered.is_set(), 30)
    w.close()
    reloads = []
    w.points_feed.updated.connect(lambda: reloads.append(1))

    def late():
        hold.release.set()
        live.join('Twitch')
        w.points.ledger.changed()       # a choice saved by a thread of its own, for example
    _quiet_after(qapp, w, redraws, late)
    assert reloads == []
    assert w.points.ledger.get(rewards.key()).points != 'awaiting'      # the write is on record, sent or in doubt


def test_a_late_channel_points_choice_does_not_reconnect_twitch(live):
    w = live.connected()
    w.close()
    w.reconnect_twitch()
    w.connect_twitch()
    w.open_mini()
    w.open_micro()
    w.open_listen()
    w.show_dashboard()
    assert w.twitch is None and len(live.sockets) == 1
    assert (w.mini_window, w.micro_window, w.listen_window) == (None, None, None) and not w.isVisible()


def test_a_spotify_read_that_comes_after_the_window_closed_shows_nothing(live, qapp, redraws):
    w = live.build()
    account = w.music.account
    account._sign_in(threading.Event())
    assert w.music.switch_to('spotify')[0]
    live.until(lambda: getattr(w.track, 'provider', '') == 'spotify')
    hold, playback = Held(), w.provider_session.provider.playback

    def slow():
        answer = playback()
        hold()
        return answer
    w.provider_session.provider.playback = slow
    w.provider_session.feed.poke()
    assert hold.entered.wait(15)
    before = w.engine.get_current()
    w.close()

    def late():
        hold.release.set()
        live.join('SpotifyPlayback')
        w.on_media(Track('Late', 'Artist', '', 1000, 'late', ''))
        account._changed()
    _quiet_after(qapp, w, redraws, late)
    assert w.engine.get_current() is before


def test_lists_that_outlive_the_window_let_go_of_it(live):
    from spindle.policy import Blocklist
    account, _api = spotify_sim.account()
    session, blocklist = ProviderSession.spotify(account), Blocklist()
    w = live.build(alternate_session=session, blocklist=blocklist)
    w.switch_provider(session)
    live.until(lambda: session.feed.has_publisher and session.feed._listeners)
    w.shutdown()
    assert session.feed._listeners == [] and not session.feed.has_publisher
    assert blocklist.listeners == [] and w.runtime.listeners == [] and w.points.ledger._listeners == []
    account.close()


# ------------------------------------------------------------------------------- again and again in one process

def _handles():
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    count = ctypes.c_ulong()
    assert kernel.GetProcessHandleCount(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(count))
    return count.value


# What the offscreen platform itself says about any window that is raised or resized.
PLATFORM_NOTES = ('This plugin does not support', 'QFontDatabase: Cannot find font directory')


def test_closing_and_building_again_leaves_nothing_of_the_old_window(live, qapp):
    """Only what the window itself does on close, then its deletion: no helper cleans up after it."""
    said = []
    previous = qInstallMessageHandler(lambda _kind, _context, message: said.append(message))
    before, handles, left = set(threading.enumerate()), [], {}
    try:
        for round_ in range(6):
            w = live.connected()
            w.open_mini()
            w.open_micro()
            w.open_listen()
            assert w.native_queue.enqueue_background(Track('S', 'A', '', 1, 's', ''), lambda before: True).verified
            for name, part in {
                    'window': w, 'mini': w.mini_window, 'micro': w.micro_window, 'listen': w.listen_window,
                    'monitor': w.monitor, 'delivery': w.auto_queue, 'export': w.export_feed, 'artwork': w.session,
                    'points': w.points_feed, 'music': w.music, 'twitch': w.twitch, 'covers': w.thumbs,
                    'store': w.store, 'engine': w.engine}.items():
                left[f'{name} {round_}'] = weakref.ref(part)
            w.close()
            w.deleteLater()
            del w, part
            live.windows.clear()
            live.sockets.clear()
            _join(before)
            _deliver_deletes(qapp)
            gc.collect()                # a diagnostic: parts refer to each other, only an outside root keeps them
            handles.append(_handles() if sys.platform == 'win32' else 0)
    finally:
        qInstallMessageHandler(previous)
    assert {name for name, part in left.items() if part() is not None} == set()
    assert set(threading.enumerate()) <= before
    assert max(handles[1:]) - handles[1] <= 30, handles
    assert [m for m in said if not m.startswith(PLATFORM_NOTES)] == []


def test_the_tray_menu_does_not_keep_a_closed_window(qapp, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, 'isSystemTrayAvailable', staticmethod(lambda: True))
    window = ui.SpindleWindow(start_services=False)
    assert window.tray is not None
    window.shutdown()
    assert not window.tray.isVisible()
    window.deleteLater()
    gone = weakref.ref(window)
    del window
    _deliver_deletes(qapp)
    gc.collect()
    assert gone() is None


@pytest.mark.parametrize('which', ['listen', 'mini', 'micro'])
def test_opening_a_compact_view_again_adds_nothing(live, qapp, which):
    w = live.build()

    def cycle():
        {'listen': w.open_listen, 'mini': w.open_mini, 'micro': w.open_micro}[which]()
        qapp.processEvents()
        view = getattr(w, which + '_window')
        assert view.isVisible()
        view.close()
        w.show_dashboard()
        qapp.processEvents()
        _deliver_deletes(qapp)
        return view

    def count(view):
        found = w.findChildren(QObject) + view.findChildren(QObject)
        return len(found), sum(isinstance(o, QTimer) for o in found)
    first = cycle()
    cycle()
    objects, handles, threads = count(first), _handles() if sys.platform == 'win32' else 0, threading.active_count()
    for _ in range(20):
        assert cycle() is first         # one window, used again
    after = count(first)
    # Qt keeps one short-lived animation or timer now and then: a few, never one per opening.
    assert after[0] - objects[0] <= 5 and after[1] - objects[1] <= 2, (objects, after)
    assert threading.active_count() <= threads
    if sys.platform == 'win32':
        assert _handles() - handles <= 30
    assert [t for t in _running(first) if not t[4]] == []       # one-shot timers end by themselves
