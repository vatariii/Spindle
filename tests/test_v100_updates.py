"""1.0.0: the update notice (spindle.updates, spindle.gui.update_notice).

Every answer is made here. Nothing contacts GitHub: conftest refuses the only function that opens a
connection (``updates._connect``), and fails any test that reaches it.
"""
import json
import os
import socket
import sys
import threading
import time

import pytest
from PySide6.QtCore import QEvent

from spindle import updates
from spindle.settings import Settings
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)

REAL_CONNECT = updates._connect          # collected before conftest's guard; only ever used with a fake socket module
DAY = 24 * 3600
NOW = 1_800_000_000.0
NEWER = '9.0.1'         # for a whole window, which compares with the version that is really installed


def release(tag='v1.0.1', **more):
    return json.dumps({'tag_name': tag, 'draft': False, 'prerelease': False, **more}).encode()


class FakeTransport:
    """Answers with ``body`` and counts the calls. ``hold`` (an Event) keeps an answer back."""

    def __init__(self, body=None, status=200, error=None, hold=None):
        self.body, self.status, self.error, self.hold = release() if body is None else body, status, error, hold
        self.calls = []
        self.entered = threading.Event()

    def __call__(self, headers, deadline, limit):
        self.calls.append(dict(headers))
        self.entered.set()
        if self.hold is not None:
            assert self.hold.wait(10)
        if self.error is not None:
            raise self.error
        return updates.Response(self.status, self.body)


def make_checker(folder, transport, *, found=None, version='1.0.0', now=NOW, enabled=lambda: True, **more):
    return updates.UpdateChecker(folder, enabled, (found if found is not None else []).append, version=version,
                                 transport=transport, wall=now if callable(now) else (lambda: now), **more)


def run(checker):
    """Start and wait for the worker to finish (bounded)."""
    assert checker.start()
    checker.thread.join(10)
    assert not checker.thread.is_alive()


@pytest.fixture
def packaged(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)


# ------------------------------------------------------------------------------------- versions

@pytest.mark.parametrize('tag, expected', [
    ('v1.0.1', (1, 0, 1)), ('v0.9.0', (0, 9, 0)), ('v10.20.30', (10, 20, 30)),
    ('1.0.1', None), ('V1.0.1', None), ('v1.0', None), ('v1.0.1.0', None), ('v1.0.1-rc1', None), ('v1.0.1rc1', None),
    ('v01.0.1', None), ('v1.0.01', None), (' v1.0.1', None), ('v1.0.1\n', None), ('v1.0.1+build', None),
    ('v1.0.\u0661', None), ('v1.0.1/../../evil', None), ('v1.0.' + '9' * 5000, None), ('', None), (None, None),
    (101, None), (['v1.0.1'], None)])
def test_only_canonical_release_tags_are_read(tag, expected):
    assert updates.parse_tag(tag) == expected


@pytest.mark.parametrize('offered, running, newer', [
    ((1, 0, 1), '1.0.0', True), ((1, 0, 0), '1.0.0', False), ((0, 9, 0), '1.0.0', False),
    ((1, 0, 10), '1.0.9', True), ((1, 10, 0), '1.9.9', True), ((1, 9, 9), '1.10.0', False),       # by number, not by letter
    ((1, 0, 0), '1.0.0.dev2', True), ((1, 0, 0), '1.0.0rc1', True), ((0, 9, 1), '1.0.0.dev2', False),
    ((0, 9, 1), '1.0.0rc1', False), ((1, 0, 0), '1.0.0-alpha.1', True), ((1, 0, 0), '1.0.1.dev0', False),
    ((9, 9, 9), 'unknown', False), ((9, 9, 9), '', False), ((9, 9, 9), None, False), ((9, 9, 9), '1.0', False)])
def test_versions_compare_as_numbers_and_a_development_build_is_older_than_its_release(offered, running, newer):
    assert updates.is_newer(offered, running) is newer


def test_the_release_address_is_built_here_from_the_checked_numbers():
    assert updates.release_url('1.0.1') == 'https://github.com/vatariii/Spindle/releases/tag/v1.0.1'
    for bad in ('1.0.1/../..', 'v1.0.1', '1.0', '', None):
        assert updates.release_url(bad) == ''


@pytest.mark.parametrize('body', [
    b'', b'not json', b'[]', b'"v1.0.1"', b'null', b'{}', b'\xff\xfe\x00', b'[' * 100_000,
    release(draft=True), release(prerelease=True), release(draft=None), release(prerelease=0), release(draft='false'),
    json.dumps({'tag_name': 'v1.0.1', 'prerelease': False}).encode(),
    json.dumps({'tag_name': 'v1.0.1', 'draft': False}).encode(),
    release(tag='v1.0.1-rc1'), release(tag=None), release(tag='latest'), release()[:-1]])
def test_a_malformed_draft_or_prerelease_answer_is_no_answer(body):
    assert updates.parse_release(body) is None


def test_a_stable_answer_gives_its_numbers_only():
    body = release(html_url='https://evil.example/', assets=[{'browser_download_url': 'https://evil.example/x.exe'}])
    assert updates.parse_release(body) == (1, 0, 1)


# ------------------------------------------------------------------------------------- one request a day

def test_a_newer_release_is_found_with_a_version_only_header(tmp_path):
    transport, found = FakeTransport(), []
    run(make_checker(tmp_path, transport, found=found))
    assert found == ['1.0.1']
    assert transport.calls == [{'User-Agent': 'Spindle/1.0.0', 'Accept': 'application/vnd.github+json'}]
    assert updates.remembered(tmp_path, '1.0.0') == '1.0.1'          # shown again after a restart, without asking
    assert updates.remembered(tmp_path, '1.0.1') == ''               # and gone once it is installed


@pytest.mark.parametrize('answer', [
    dict(error=OSError('offline')), dict(error=TimeoutError()), dict(error=RuntimeError('odd')), dict(status=403),
    dict(status=429), dict(status=500), dict(status=404), dict(status=301), dict(status=302), dict(status=304),
    dict(body=b'junk'), dict(body=release() + b' ' * updates.MAX_BODY_BYTES)])
def test_failures_are_silent_and_still_use_up_the_day(tmp_path, answer, capfd):
    first, found = FakeTransport(**answer), []
    run(make_checker(tmp_path, first, found=found))
    assert len(first.calls) == 1 and found == []
    again = FakeTransport()
    run(make_checker(tmp_path, again, found=found, now=NOW + DAY - 1))
    assert again.calls == [] and found == []
    run(make_checker(tmp_path, again, found=found, now=NOW + DAY))
    assert len(again.calls) == 1 and found == ['1.0.1']
    assert capfd.readouterr().err == ''


def test_the_attempt_is_on_disk_before_the_request_leaves(tmp_path):
    seen = []

    def transport(headers, deadline, limit):
        seen.append(json.loads((tmp_path / updates.STATE_FILE).read_text(encoding='utf-8'))['attempted_at'])
        raise OSError('gone')
    run(make_checker(tmp_path, transport))
    assert seen == [NOW]


def test_an_attempt_that_cannot_be_recorded_is_not_made(tmp_path, monkeypatch):
    def refuse(path, text):
        raise PermissionError('held')
    monkeypatch.setattr(updates, 'write_atomically', refuse)
    transport = FakeTransport()
    run(make_checker(tmp_path, transport))
    assert transport.calls == []


def test_a_clock_set_back_neither_asks_again_nor_blocks_checks_for_good(tmp_path):
    transport = FakeTransport()
    run(make_checker(tmp_path, transport, now=NOW + 400 * DAY))        # the clock was more than a year ahead
    assert len(transport.calls) == 1
    run(make_checker(tmp_path, transport, now=NOW))                    # put right: no request, the day starts here
    run(make_checker(tmp_path, transport, now=NOW + DAY - 1))
    assert len(transport.calls) == 1
    run(make_checker(tmp_path, transport, now=NOW + DAY))
    assert len(transport.calls) == 2


def test_a_clock_set_forward_costs_one_request_not_one_per_start(tmp_path):
    transport = FakeTransport()
    run(make_checker(tmp_path, transport))
    for _ in range(3):
        run(make_checker(tmp_path, transport, now=NOW + 5 * DAY))
    assert len(transport.calls) == 2


@pytest.mark.parametrize('damaged', ['', '{', '[]', '{"attempted_at": "yesterday"}', '{"attempted_at": NaN}',
                                     '{"attempted_at": true}', '{"attempted_at": -5}', '{"latest": "9.9.9"}',
                                     '{"attempted_at": 1e999}', '{"attempted_at": 1' + '0' * 400 + '}',
                                     '{"attempted_at": 1' + '0' * 5000 + '}'],
                         ids=lambda text: text[:30])
def test_a_damaged_record_waits_a_day_instead_of_asking(tmp_path, damaged):
    (tmp_path / updates.STATE_FILE).write_text(damaged, encoding='utf-8')
    assert updates.attempted(tmp_path) is True and updates.remembered(tmp_path, '1.0.0') == ''    # read at every start
    transport = FakeTransport()
    run(make_checker(tmp_path, transport))
    assert transport.calls == []
    run(make_checker(tmp_path, transport, now=NOW + DAY))
    assert len(transport.calls) == 1


def test_starts_at_the_same_moment_make_one_request(tmp_path):
    for attempt in range(10):
        folder = tmp_path / str(attempt)
        folder.mkdir()
        together, transport = threading.Barrier(4), FakeTransport()

        def wall():
            together.wait(10)              # every worker reaches the claim together
            return NOW
        checkers = [make_checker(folder, transport, now=wall) for _ in range(4)]
        assert all([c.start() for c in checkers])
        for c in checkers:
            c.thread.join(10)
            assert not c.thread.is_alive()
        assert len(transport.calls) == 1


def test_another_spindle_holding_the_claim_means_no_request(tmp_path):
    transport = FakeTransport()
    with updates._claim_lock(tmp_path) as held:
        assert held
        run(make_checker(tmp_path, transport))
    assert transport.calls == []


def test_one_start_per_run(tmp_path):
    transport = FakeTransport()
    checker = make_checker(tmp_path, transport)
    run(checker)
    assert checker.start() is False
    assert make_checker(tmp_path, transport, version='unknown').start() is False     # nothing to compare: do not ask
    assert make_checker(tmp_path, transport, enabled=lambda: False).start() is False


def test_an_answer_that_is_not_newer_clears_what_was_remembered(tmp_path):
    run(make_checker(tmp_path, FakeTransport()))
    found = []
    run(make_checker(tmp_path, FakeTransport(release('v1.0.0')), found=found, now=NOW + DAY))     # 1.0.1 was withdrawn
    assert found == [''] and updates.remembered(tmp_path, '1.0.0') == ''


def test_a_failed_check_keeps_what_was_remembered(tmp_path):
    run(make_checker(tmp_path, FakeTransport()))
    run(make_checker(tmp_path, FakeTransport(error=OSError()), now=NOW + DAY))
    assert updates.remembered(tmp_path, '1.0.0') == '1.0.1'


@pytest.mark.parametrize('latest', ['v1.0.1', '1.0.1-rc1', 'https://evil.example', 9, None, '1.0.1\n'])
def test_a_remembered_version_is_checked_again_when_read(tmp_path, latest):
    (tmp_path / updates.STATE_FILE).write_text(json.dumps({'attempted_at': NOW, 'latest': latest}), encoding='utf-8')
    assert updates.remembered(tmp_path, '1.0.0') == ''


# ------------------------------------------------------------------------------------- stopping

def test_turning_it_off_or_closing_while_waiting_drops_the_answer_at_once(tmp_path):
    release_answer, found = threading.Event(), []
    transport = FakeTransport(hold=release_answer)
    checker = make_checker(tmp_path, transport, found=found)
    assert checker.start()
    assert transport.entered.wait(10)
    began = time.perf_counter()
    checker.stop()                              # returns while the answer is still being held back
    checker.stop()                              # and may be called again
    assert time.perf_counter() - began < 1 and checker.thread.is_alive()
    release_answer.set()
    checker.thread.join(10)
    assert found == [] and updates.remembered(tmp_path, '1.0.0') == ''
    assert checker.thread.daemon                # never keeps Spindle's process alive


def test_a_stop_before_the_request_sends_nothing(tmp_path):
    transport = FakeTransport()
    checker = None

    def wall():
        checker.stop()                          # closed while the attempt was being recorded
        return NOW
    checker = make_checker(tmp_path, transport, now=wall)
    run(checker)
    assert transport.calls == [] and checker.start() is False


def test_the_setting_is_read_again_after_the_answer(tmp_path):
    on, found = [True], []

    def transport(headers, deadline, limit):
        on[0] = False
        return updates.Response(200, release())
    run(make_checker(tmp_path, transport, found=found, enabled=lambda: on[0]))
    assert found == [] and updates.remembered(tmp_path, '1.0.0') == ''


# ------------------------------------------------------------------------------------- the real transport, on fake sockets

class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class FakeSocket:
    """A server's answer, ``step`` bytes at a time, each piece taking ``delay`` seconds of the fake clock."""

    def __init__(self, answer, clock, step=65536, delay=0.0):
        self.answer, self.clock, self.step, self.delay = answer, clock, step, delay
        self.sent, self.timeouts, self.closed, self.timeout = b'', [], 0, None

    def settimeout(self, seconds):
        assert seconds > 0
        self.timeout = seconds
        self.timeouts.append(seconds)

    def sendall(self, data):
        self.sent += data

    def recv_into(self, buffer):
        if self.delay > self.timeout:
            self.clock.now += self.timeout
            raise TimeoutError('timed out')
        self.clock.now += self.delay
        piece, self.answer = self.answer[:min(self.step, len(buffer))], self.answer[min(self.step, len(buffer)):]
        buffer[:len(piece)] = piece
        return len(piece)

    def close(self):
        self.closed += 1


def http(body, status='200 OK', *headers, length=True):
    lines = [f'HTTP/1.1 {status}', *headers]
    if length:
        lines.append(f'Content-Length: {len(body)}')
    return ('\r\n'.join(lines) + '\r\n\r\n').encode() + body


def real_transport(monkeypatch, sock):
    opened = []

    def connect(deadline):
        deadline.remaining()
        opened.append(sock)
        return sock
    monkeypatch.setattr(updates, '_connect', connect)
    return updates.GitHubTransport(), opened


def check_over(monkeypatch, tmp_path, answer, **timing):
    clock, found = Clock(), []
    sock = FakeSocket(answer, clock, **timing)
    transport, opened = real_transport(monkeypatch, sock)
    run(make_checker(tmp_path, transport, found=found, clock=clock))
    return sock, opened, found, clock.now - 100.0


def test_exactly_one_plain_get_is_sent(monkeypatch, tmp_path):
    sock, opened, found, _took = check_over(monkeypatch, tmp_path, http(release()))
    assert sock.sent == (b'GET /repos/vatariii/Spindle/releases/latest HTTP/1.1\r\nHost: api.github.com\r\n'
                         b'Accept-Encoding: identity\r\nUser-Agent: Spindle/1.0.0\r\n'
                         b'Accept: application/vnd.github+json\r\nConnection: close\r\n\r\n')
    assert found == ['1.0.1'] and len(opened) == 1 and sock.closed


def test_a_redirect_is_not_followed_and_cookies_are_not_kept(monkeypatch, tmp_path):
    sock, opened, found, _took = check_over(monkeypatch, tmp_path, http(
        release(), '301 Moved Permanently', 'Location: https://evil.example/latest', 'Set-Cookie: a=b'))
    assert found == [] and len(opened) == 1 and sock.sent.count(b'GET ') == 1


@pytest.mark.parametrize('part', ['headers', 'body', 'endless'])
def test_a_slow_drip_ends_at_five_seconds_in_all(monkeypatch, tmp_path, part):
    """One byte a second never trips a per-read timeout; the whole check still ends after 5 s."""
    if part == 'headers':
        answer, timing = http(release()), dict(step=1, delay=1.0)
    elif part == 'body':
        head = http(b'', length=False)
        answer, timing = head + release() * 50, dict(step=len(head), delay=1.0)
    else:
        answer, timing = b'HTTP/1.1 100 Continue\r\n\r\n' * 100_000, dict(step=25, delay=0.01)
    sock, _opened, found, took = check_over(monkeypatch, tmp_path, answer, **timing)
    assert found == [] and took <= updates.DEADLINE_SECONDS + 0.001 and sock.closed
    assert sock.timeouts == sorted(sock.timeouts, reverse=True)      # each wait gets only what is left
    assert max(sock.timeouts) <= updates.DEADLINE_SECONDS


def test_an_endless_body_stops_at_the_size_limit(monkeypatch, tmp_path):
    answer = http(b'', length=False) + release() + b' ' * (4 * updates.MAX_BODY_BYTES)
    sock, _opened, found, _took = check_over(monkeypatch, tmp_path, answer)
    assert found == [] and len(sock.answer) > 2 * updates.MAX_BODY_BYTES


def test_an_answer_after_the_deadline_is_late_even_if_the_transport_returns_it(tmp_path):
    clock, found = Clock(), []

    def transport(headers, deadline, limit):
        clock.now += updates.DEADLINE_SECONDS
        return updates.Response(200, release())
    run(make_checker(tmp_path, transport, found=found, clock=clock))
    assert found == []


@pytest.mark.parametrize('why', ['late', 'stopped'])
def test_a_slow_name_lookup_never_leads_to_a_late_connection(monkeypatch, why):
    """Windows' name lookup cannot be interrupted: when it returns too late, nothing is opened."""
    clock, stopped, made = Clock(), threading.Event(), []

    def lookup(*args, **kwargs):
        if why == 'late':
            clock.now += 30
        else:
            stopped.set()
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.0.2.1', 443))] * 3
    monkeypatch.setattr(socket, 'getaddrinfo', lookup)
    monkeypatch.setattr(socket, 'socket', lambda *a, **k: made.append(a))
    with pytest.raises(OSError):
        REAL_CONNECT(updates.Deadline(5, clock, stopped))
    assert made == []


def test_connecting_and_the_handshake_share_the_deadline_and_check_the_certificate(monkeypatch):
    clock, log = Clock(), []

    class Plain:
        def __init__(self, *a):
            pass

        def settimeout(self, seconds):
            log.append(('timeout', round(seconds, 3)))

        def connect(self, address):
            log.append(('connect', address))
            clock.now += 2
            if address[0] == '192.0.2.1':
                raise TimeoutError()

        def close(self):
            log.append(('close',))
    real_context = updates.ssl.create_default_context

    def context():
        made = real_context()
        assert made.check_hostname and made.verify_mode == updates.ssl.CERT_REQUIRED

        class Context:
            def wrap_socket(self, sock, server_hostname):
                log.append(('tls', server_hostname))
                return 'wrapped'
        return Context()
    monkeypatch.setattr(updates.ssl, 'create_default_context', context)
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, port, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)) for ip in ('192.0.2.1', '192.0.2.2')])
    monkeypatch.setattr(socket, 'socket', Plain)
    assert REAL_CONNECT(updates.Deadline(5, clock)) == 'wrapped'
    assert log == [('timeout', 2.0), ('connect', ('192.0.2.1', 443)), ('close',),
                   ('timeout', 2.0), ('connect', ('192.0.2.2', 443)), ('timeout', 1.0), ('tls', 'api.github.com')]


# ------------------------------------------------------------------------------------- settings

def test_the_setting_defaults_to_on_but_unseen_for_new_upgraded_and_damaged_profiles(tmp_path):
    for content in (None, '{"twitch_client_id": "", "auto_queue_v2_initialized": true}', '{ damaged'):
        if content is not None:
            (tmp_path / 'settings.json').write_text(content, encoding='utf-8')
        settings = Settings.load(tmp_path)
        assert settings.update_check_enabled is True and settings.update_notice_seen is False


# ------------------------------------------------------------------------------------- the notice in Settings

def build(ctx_window, transport=None, monkeypatch=None):
    section = ctx_window.settings_page.updates
    if transport is not None:
        monkeypatch.setattr(updates, 'GitHubTransport', lambda: transport)
    return section


def wait_for(qapp, condition):
    end = time.monotonic() + 10
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
    assert condition()


def saved(tmp_path):
    return json.loads((tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8'))


def show_support(qapp, win):
    win.resize(1800, 1000)                            # the test machine's fallback font is very wide
    win.settings_page.updates.dwell.setInterval(0)
    win.show_page('settings')
    pump(qapp)
    win.settings_page.scroll_to('diagnostics')
    bar = win.settings_page.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())


def test_the_notice_says_what_is_sent_beside_its_switch(window):
    section = window.settings_page.updates
    words = section.row.title_label.text() + ' ' + section.row.description_label.text()
    for part in ('Check for updates', 'GitHub', 'at most once a day', 'IP address', 'Spindle version',
                 'nothing is downloaded', 'started Spindle again'):
        assert part in words
    assert section.switch.isChecked() and section.switch.accessibleName() == 'Check for updates'
    assert section.row in window.settings_page.groups['diagnostics'].rows
    assert section.found_row.isHidden()


def test_no_check_before_the_notice_has_been_on_screen(qapp, window, monkeypatch, packaged, tmp_path):
    transport = FakeTransport()
    section = build(window, transport, monkeypatch)
    assert section.start() is False
    window.show_page('settings')                      # Settings opens at the top: Support is far below
    section.dwell.setInterval(0)
    pump(qapp)
    assert window.settings.update_notice_seen is False
    show_support(qapp, window)
    wait_for(qapp, lambda: window.settings.update_notice_seen)
    assert saved(tmp_path)['update_notice_seen'] is True
    assert transport.calls == [] and section.checker.thread is None      # seeing it never starts a check in the same run
    assert 'next time Spindle starts' in section.row.detail_label.text()


def test_nothing_has_been_sent_is_not_said_once_a_request_may_have_left(qapp, window, monkeypatch, packaged):
    transport = FakeTransport(status=403, hold=threading.Event())
    section = build(window, transport, monkeypatch)
    window.settings.update_notice_seen = True         # seen in an earlier run; no check was ever made
    section._show('')
    assert 'Nothing has been sent yet' in section.row.detail_label.text()
    assert section.start() is True
    assert transport.entered.wait(10)
    assert 'Nothing has been sent yet' not in section.row.detail_label.text()       # it is on its way
    transport.hold.set()
    section.checker.thread.join(10)
    pump(qapp)
    assert 'Nothing has been sent yet' not in section.row.detail_label.text()       # and GitHub refused it


def test_a_notice_scrolled_past_is_not_counted_as_seen(qapp, window):
    section = window.settings_page.updates
    show_support(qapp, window)
    section.dwell.setInterval(60_000)
    section.settings.update_notice_seen = False
    section.row.update()
    pump(qapp)
    assert section.dwell.isActive()
    window.settings_page.scroll.verticalScrollBar().setValue(0)
    section.dwell.timeout.emit()
    assert window.settings.update_notice_seen is False


def test_turning_it_off_before_the_first_check_means_no_check_ever(qapp, window, monkeypatch, packaged, tmp_path):
    transport = FakeTransport()
    section = build(window, transport, monkeypatch)
    section.switch.setChecked(False)
    assert saved(tmp_path)['update_check_enabled'] is False
    window.settings.update_notice_seen = True
    assert section.start() is False and transport.calls == []
    assert not (tmp_path / 'Spindle' / updates.STATE_FILE).exists()


def test_a_choice_the_disk_refused_is_said_and_saved_when_closing(window, monkeypatch, packaged, tmp_path):
    section = window.settings_page.updates
    real = Settings.save

    def held(self, directory=None):
        raise PermissionError('held')
    monkeypatch.setattr(Settings, 'save', held)
    section.switch.setChecked(False)
    assert 'Could not save' in section.row.detail_label.text() and section._allowed() is False
    monkeypatch.setattr(Settings, 'save', real)
    section.stop()
    assert saved(tmp_path)['update_check_enabled'] is False


def test_a_newer_release_appears_quietly_and_its_button_opens_only_our_address(qapp, window, monkeypatch, packaged):
    transport = FakeTransport(release('v' + NEWER, html_url='https://evil.example/'))
    section = build(window, transport, monkeypatch)
    window.settings.update_notice_seen = True
    log_before, page_before = list(window.entries), window.stack.currentWidget()
    assert section.start()
    wait_for(qapp, lambda: not section.found_row.suppressed)
    window.show_page('settings')
    pump(qapp)
    assert not section.found_row.isHidden()
    assert section.found_row.title_label.text() == f'Spindle {NEWER} is available'
    assert updates.__version__ in section.found_row.description_label.text()
    assert window.entries == log_before and page_before is window.now_page      # nowhere else, no interruption
    opened = []
    section.open_url = opened.append
    section.open_button.click()
    assert opened == [f'https://github.com/vatariii/Spindle/releases/tag/v{NEWER}']
    window.settings_page.search.setText('blocklist')
    assert section.found_row.isHidden()
    window.settings_page.search.setText('')
    assert not section.found_row.isHidden()
    section.switch.setChecked(False)                                              # off: the notice goes too
    assert section.found_row.isHidden()


def test_turning_it_off_mid_flight_keeps_the_answer_out_even_when_turned_on_again(qapp, window, monkeypatch, packaged):
    hold = threading.Event()
    transport = FakeTransport(release('v' + NEWER), hold=hold)
    section = build(window, transport, monkeypatch)
    window.settings.update_notice_seen = True
    assert section.start() and transport.entered.wait(10)
    section.switch.setChecked(False)
    section.switch.setChecked(True)
    hold.set()
    section.checker.thread.join(10)
    pump(qapp)
    assert section.found_row.suppressed and section.start() is False


def test_an_answer_already_on_its_way_to_the_window_is_ignored_once_off(qapp, window, monkeypatch, packaged):
    section = build(window, FakeTransport(release('v' + NEWER)), monkeypatch)
    window.settings.update_notice_seen = True
    assert section.start()
    section.checker.thread.join(10)              # delivered to the event loop, not handled yet
    section.switch.setChecked(False)
    section.switch.setChecked(True)
    pump(qapp)
    assert section.found_row.suppressed


def test_closing_does_not_wait_for_a_check_and_a_late_answer_touches_nothing(qapp, window, monkeypatch, packaged):
    hold = threading.Event()
    transport = FakeTransport(release('v' + NEWER), hold=hold)
    section = build(window, transport, monkeypatch)
    window.settings.update_notice_seen = True
    arrived = []
    section._arrived.connect(arrived.append)
    assert section.start() and transport.entered.wait(10)
    checker = section.checker
    monkeypatch.setattr(type(qapp), 'quit', lambda *a: None)
    window.close()
    assert checker.thread.is_alive()             # closed while the answer was still outstanding
    window.settings_page.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    hold.set()
    checker.thread.join(10)
    pump(qapp)
    assert not checker.thread.is_alive() and arrived == []


def test_a_release_found_yesterday_is_shown_at_the_next_start_without_asking(qapp, tmp_path, monkeypatch):
    from spindle.ui import SpindleWindow
    folder = tmp_path / 'Spindle'
    folder.mkdir()
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    (folder / updates.STATE_FILE).write_text(json.dumps({'attempted_at': 1.0, 'latest': '9.0.0'}), encoding='utf-8')
    win = SpindleWindow(start_services=False)
    try:
        assert win.settings_page.updates.found_row.title_label.text() == 'Spindle 9.0.0 is available'
        assert not win.settings_page.updates.found_row.suppressed
    finally:
        win.deleteLater()
        pump(qapp)


def test_running_from_source_never_checks_and_says_so(window, monkeypatch):
    transport = FakeTransport()
    section = build(window, transport, monkeypatch)
    window.settings.update_notice_seen = True
    assert not getattr(sys, 'frozen', False)
    assert section.start() is False and transport.calls == []
    assert 'runs from source' in section.row.detail_label.text()


def test_the_window_starts_and_stops_the_check(qapp, tmp_path, monkeypatch):
    """Only a window with its services on asks, and closing stops it."""
    from spindle.gui import update_notice
    from spindle.ui import SpindleWindow
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    calls = []
    monkeypatch.setattr(update_notice.UpdateSection, 'start', lambda self: calls.append('start'))
    monkeypatch.setattr(update_notice.UpdateSection, 'stop', lambda self: calls.append('stop'))
    monkeypatch.setattr(SpindleWindow, 'start_monitor', lambda self: None)
    monkeypatch.setattr('spindle.auto_queue.AutoQueueService.start', lambda self: None)
    monkeypatch.setattr(type(qapp), 'quit', lambda *a: None)
    for services in (False, True):
        win = SpindleWindow(start_services=services)
        win.close()
        win.deleteLater()
        pump(qapp)
    assert calls == ['stop', 'start', 'stop']


def test_conftest_refuses_a_real_connection(_no_real_update_check):
    with pytest.raises(AssertionError, match='GitHub'):
        updates.GitHubTransport()({}, updates.Deadline(5), 10)
    assert _no_real_update_check == ['reached']
    _no_real_update_check.clear()                # expected here; anywhere else it fails the test
