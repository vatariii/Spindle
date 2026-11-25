"""B6 Twitch reconnects, B9 concurrent settings writes, B10 hung Windows media calls (RC2)."""
import asyncio
import json
import sys
import threading
import time
import types

import pytest

try:
    import keyring  # noqa: F401
except ImportError:
    sys.modules['keyring'] = types.SimpleNamespace(get_password=lambda *a: None, set_password=lambda *a: None)

from spindle import apple_media, settings as settings_module, twitch
from spindle.settings import Settings
from spindle.twitch import TwitchAuthError, TwitchClient, TwitchError


# ------------------------------------------------------------------------------- B6

class Socket:
    """One fake EventSub connection: yields the given messages, then closes or raises."""

    def __init__(self, messages=(), error=None):
        self.messages, self.error = list(messages), error

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        return json.dumps(self.messages.pop(0))


WELCOME = {'metadata': {'message_type': 'session_welcome'}, 'payload': {'session': {'id': 's1'}}}
REVOKED = {'metadata': {'message_type': 'revocation'}, 'payload': {}}


def client_with(sockets, monkeypatch, helix=None, limit=12):
    events, pauses, connects = [], [], []
    client = TwitchClient('client-id', engine=None, on_status=events.append, on_message=events.append)
    client.user_id, client.user_name, client.running = '1', 'streamer', True
    client.token = {'access_token': 'SECRET-ACCESS-TOKEN', 'refresh_token': 'SECRET-REFRESH', 'expires_at': 9e12}

    def connect(url, **kw):
        connects.append(url)
        if len(connects) >= limit:
            client.running = False
        return sockets.pop(0) if len(sockets) > 1 else sockets[0]

    async def pause(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(twitch.websockets, 'connect', connect)
    client._pause = pause
    client._helix = helix or (lambda *a, **k: {'data': []})
    return client, events, pauses, connects


def test_transient_failures_back_off_up_to_two_minutes(monkeypatch):
    client, events, pauses, connects = client_with([Socket(error=OSError('network down'))], monkeypatch)
    asyncio.run(client._listen())
    assert pauses[:7] == [5, 10, 20, 40, 80, 120, 120]
    assert max(pauses) == twitch.RECONNECT_MAX_SECONDS == 120
    assert all('Twitch disconnected' in e for e in events if 'network' in e)


def test_a_successful_connection_resets_the_backoff(monkeypatch):
    sockets = [Socket(error=OSError('x')), Socket(error=OSError('x')), Socket([WELCOME]),
               Socket(error=OSError('x'))]
    client, events, pauses, connects = client_with(sockets, monkeypatch, limit=6)
    asyncio.run(client._listen())
    assert pauses[:4] == [5, 10, 5, 10]         # after the welcome the waits start again from 5 s
    assert any('Connected to Twitch chat' in e for e in events)


def test_revoked_permission_stops_reconnecting_and_asks_for_a_new_login(monkeypatch):
    client, events, pauses, connects = client_with([Socket([WELCOME, REVOKED])], monkeypatch)
    asyncio.run(client._listen())
    assert len(connects) == 1 and pauses == [] and client.running is False
    assert 'connection failed' in events[-1].lower() and 'reconnect twitch' in events[-1].lower()


def test_an_invalid_login_at_subscription_time_stops_the_loop(monkeypatch):
    def helix(*a, **k):
        raise TwitchAuthError('Twitch returned HTTP 401: Invalid OAuth token')

    client, events, pauses, connects = client_with([Socket([WELCOME])], monkeypatch, helix=helix)
    asyncio.run(client._listen())
    assert len(connects) == 1 and client.running is False
    assert not any('SECRET' in e for e in events)                   # tokens never reach the log


def test_http_errors_are_classified(monkeypatch):
    class Response:
        def __init__(self, code, message):
            self.status_code, self._message, self.text = code, message, message

        def json(self):
            return {'message': self._message}

    def fake(code, message):
        monkeypatch.setattr(twitch.requests, 'request', lambda *a, **k: Response(code, message))

    for code, url, message, auth in ((401, 'https://api.twitch.tv/helix/users', 'Invalid OAuth token', True),
                                     (403, 'https://api.twitch.tv/helix/x', 'Missing scope', True),
                                     (400, 'https://id.twitch.tv/oauth2/token', 'Invalid refresh token', True),
                                     (400, 'https://id.twitch.tv/oauth2/token', 'authorization_pending', False),
                                     (429, 'https://api.twitch.tv/helix/x', 'Too Many Requests', False),
                                     (503, 'https://api.twitch.tv/helix/x', 'Unavailable', False)):
        fake(code, message)
        with pytest.raises(TwitchError) as info:
            TwitchClient._request('GET', url)
        assert isinstance(info.value, TwitchAuthError) is auth, (code, message)


def test_stop_cancels_a_pending_reconnect_promptly():
    client = TwitchClient('client-id', engine=None, on_status=lambda m: None, on_message=lambda m: None)
    client.running = True
    started = time.monotonic()
    timer = threading.Timer(0.2, client.stop)
    timer.start()
    asyncio.run(client._pause(120))
    assert time.monotonic() - started < 2


# ------------------------------------------------------------------------------- B9

def test_concurrent_saves_never_collide_or_corrupt_the_file(tmp_path):
    errors = []

    def writer(n):
        try:
            for i in range(25):
                Settings(max_queue=10 + n, cooldown_seconds=i).save(tmp_path)
        except Exception as exc:     # pragma: no cover - the assertion reports it
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert errors == []
    data = json.loads((tmp_path / 'settings.json').read_text(encoding='utf-8'))
    assert set(data) == set(Settings.__dataclass_fields__)
    assert list(tmp_path.glob('*.tmp')) == []


def test_a_failed_replace_is_retried_and_a_lasting_failure_keeps_the_old_file(tmp_path, monkeypatch):
    Settings(max_queue=11).save(tmp_path)
    real = settings_module.os.replace
    failures = [PermissionError('in use')] * 2

    def flaky(src, dst):
        if failures:
            raise failures.pop(0)
        return real(src, dst)

    monkeypatch.setattr(settings_module.os, 'replace', flaky)
    Settings(max_queue=22).save(tmp_path)
    assert Settings.load(tmp_path).max_queue == 22

    def broken(src, dst):
        raise PermissionError('locked')

    monkeypatch.setattr(settings_module.os, 'replace', broken)
    with pytest.raises(OSError):
        Settings(max_queue=33).save(tmp_path)
    assert Settings.load(tmp_path).max_queue == 22
    assert list(tmp_path.glob('*.tmp')) == []


def test_settings_survive_a_restart_and_never_hold_credentials(tmp_path):
    Settings(twitch_client_id='abc', requests_enabled=False, max_per_viewer=4).save(tmp_path)
    loaded = Settings.load(tmp_path)
    assert (loaded.twitch_client_id, loaded.requests_enabled, loaded.max_per_viewer) == ('abc', False, 4)
    text = (tmp_path / 'settings.json').read_text(encoding='utf-8').lower()
    assert 'token' not in text and 'secret' not in text and 'password' not in text


def test_an_edit_waiting_to_save_never_undoes_a_change_made_elsewhere(qapp):
    from spindle.gui.settings_form import CoreSettingsForm
    settings = Settings(max_queue=30, requests_enabled=True, background_delivery_alpha=True)
    form = CoreSettingsForm(settings)
    form.load(settings)
    form.max_queue.setValue(12)                      # the streamer is editing the queue size
    settings.requests_enabled = False                # meanwhile a moderator types !sr off
    settings.background_delivery_alpha = False       # and interference pauses background delivery
    assert form.differs_from(settings)
    form.apply_to(settings)
    assert settings.max_queue == 12
    assert settings.requests_enabled is False and settings.background_delivery_alpha is False
    form.mark_saved(settings)
    assert not form.enabled.isChecked() and not form.background_alpha.isChecked()
    assert not form.differs_from(settings)


def test_the_settings_page_saves_only_what_was_edited(qapp, tmp_path, monkeypatch):
    from tests.test_gui_shell import pump, window as _window  # noqa: F401
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    try:
        page = w.settings_page
        page.form.max_queue.setValue(17)
        w.engine.handle('m', 'mod', '!sr off', is_moderator=True)    # arrives while the edit waits
        page.flush()
        saved = Settings.load(tmp_path / 'Spindle')
        assert saved.max_queue == 17 and saved.requests_enabled is False
        assert w.settings.requests_enabled is False
    finally:
        w.session.shutdown()
        w.thumbs.stop()
        w.store.close()
        w.deleteLater()


# ------------------------------------------------------------------------------- B10

class Op:
    """A WinRT-style async operation: awaitable, cancellable, possibly never finishing."""
    cancelled = 0

    def __init__(self, value=None, hang=False, error=None):
        self.value, self.hang, self.error = value, hang, error

    def cancel(self):
        Op.cancelled += 1

    def __await__(self):
        if self.hang:
            yield from asyncio.sleep(3600).__await__()
        if self.error:
            raise self.error
        return self.value


class Props:
    def __init__(self, title):
        self.title, self.artist, self.album_title, self.album_artist, self.thumbnail = title, 'Artist', 'Album', '', None


class Session:
    source_app_user_model_id = 'AppleInc.AppleMusicWin_nzyj5cx40ttqa!App'

    def __init__(self, script):
        self.script = script

    def try_get_media_properties_async(self):
        return self.script.pop(0) if len(self.script) > 1 else self.script[0]

    def get_playback_info(self):
        return types.SimpleNamespace(playback_status='PLAYING')

    def get_timeline_properties(self):
        return None


def fake_winsdk(monkeypatch, manager_ops, session):
    class Manager:
        @staticmethod
        def request_async():
            return manager_ops.pop(0) if len(manager_ops) > 1 else manager_ops[0]

    manager = types.SimpleNamespace(get_sessions=lambda: [session])
    for op in manager_ops:
        if op.value is None and not op.hang and not op.error:
            op.value = manager
    module = types.SimpleNamespace(GlobalSystemMediaTransportControlsSessionManager=Manager,
                                   GlobalSystemMediaTransportControlsSessionPlaybackStatus=types.SimpleNamespace(
                                       PLAYING='PLAYING'))
    monkeypatch.setitem(sys.modules, 'winsdk', types.ModuleType('winsdk'))
    monkeypatch.setitem(sys.modules, 'winsdk.windows', types.ModuleType('winsdk.windows'))
    monkeypatch.setitem(sys.modules, 'winsdk.windows.media', types.ModuleType('winsdk.windows.media'))
    monkeypatch.setitem(sys.modules, 'winsdk.windows.media.control', module)
    monkeypatch.setattr(apple_media, 'MEDIA_TIMEOUT', 0.05)
    monkeypatch.setattr(apple_media, 'POLL_SECONDS', 0.01)
    monkeypatch.setattr(apple_media, 'MANAGER_RETRY_SECONDS', 0.01)


def run_monitor(monitor, until, seconds=3.0):
    async def main():
        task = asyncio.create_task(monitor.run())
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            await asyncio.sleep(0.01)
        monitor.stop()
        await asyncio.wait_for(task, 2)
    asyncio.run(main())


def test_a_hung_media_call_times_out_is_cancelled_and_reading_recovers(monkeypatch):
    Op.cancelled = 0
    session = Session([Op(hang=True)] * 6 + [Op(Props('Espresso'))])
    fake_winsdk(monkeypatch, [Op()], session)
    tracks, statuses = [], []
    monitor = apple_media.AppleMusicMonitor(tracks.append, statuses.append)
    threads = threading.active_count()
    run_monitor(monitor, lambda: tracks)
    assert tracks and tracks[0].title == 'Espresso'
    assert Op.cancelled >= 6                                   # each hung call was cancelled
    timeouts = [s for s in statuses if 'did not answer' in s]
    assert len(timeouts) == 1                                  # reported once, not every 2 s
    assert any('recovered' in s for s in statuses)
    assert threading.active_count() <= threads                 # no stranded worker threads


def test_repeated_errors_are_reported_once_and_new_errors_always_appear(monkeypatch):
    session = Session([Op(error=RuntimeError('A'))] * 3 + [Op(error=RuntimeError('B'))]
                      + [Op(error=RuntimeError('A'))] + [Op(Props('Song'))])
    fake_winsdk(monkeypatch, [Op()], session)
    tracks, statuses = [], []
    monitor = apple_media.AppleMusicMonitor(tracks.append, statuses.append)
    run_monitor(monitor, lambda: tracks)
    errors = [s for s in statuses if s.startswith('Could not read Apple Music playback')]
    assert [e.rsplit(' ', 1)[-1] for e in errors] == ['A', 'B', 'A']


def test_an_unavailable_media_session_is_retried_instead_of_giving_up(monkeypatch):
    session = Session([Op(Props('Song'))])
    fake_winsdk(monkeypatch, [Op(hang=True), Op(error=OSError('not ready')), Op()], session)
    tracks, statuses = [], []
    monitor = apple_media.AppleMusicMonitor(tracks.append, statuses.append)
    run_monitor(monitor, lambda: tracks)
    assert tracks and any('Windows media session unavailable' in s for s in statuses)


def test_stop_ends_the_monitor_even_during_a_hung_call(monkeypatch):
    session = Session([Op(hang=True)])
    fake_winsdk(monkeypatch, [Op()], session)
    monitor = apple_media.AppleMusicMonitor(lambda t: None, lambda s: None)
    started = time.monotonic()
    run_monitor(monitor, lambda: False, seconds=0.3)
    assert time.monotonic() - started < 3


def test_the_cover_read_keeps_its_own_three_second_limit():
    assert apple_media.THUMBNAIL_TIMEOUT == 3.0 and apple_media.MEDIA_TIMEOUT == 5.0
