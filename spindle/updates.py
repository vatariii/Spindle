"""Is there a newer Spindle? A passive check that only ever leads to a line in Settings.

When Spindle starts, at most once in 24 hours, one GET asks GitHub for the newest published release of
this project and compares its version number with this one. Nothing is downloaded or run: the page
address shown is built here from the checked number, and only the streamer's click opens it.

What is sent: the request itself, with "Spindle/<version>" as its User-Agent. No cookies, no account,
no ids, and redirects are not followed. The moment of the attempt is written to ``updates.json``
before the request leaves, so an attempt that fails counts too. If it cannot be written, or the
record is damaged, nothing is asked.

Everything that goes wrong (offline, rate limits, answers that make no sense) is silent. The caller
decides whether checking is allowed at all: see ``automatic_checks_allowed`` and
``spindle.gui.update_notice``, which waits until the streamer has seen the notice and its switch.
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .settings import write_atomically

HOST = 'api.github.com'
PATH = '/repos/vatariii/Spindle/releases/latest'
RELEASE_PAGE = 'https://github.com/vatariii/Spindle/releases/tag/v'
INTERVAL_SECONDS = 24 * 3600
DEADLINE_SECONDS = 5.0          # the whole check: name lookup, connecting, handshake, headers and body
ADDRESS_SECONDS = 2.0           # one unreachable address must not use up the time of the next
MAX_BODY_BYTES = 512 * 1024     # release notes are at most 125,000 characters; the rest is a few KB
STATE_FILE = 'updates.json'
LOCK_FILE = 'updates.lock'
LATEST_TIME = 1e11              # no clock says this (the year 5138): a record that does is damaged

_NUMBER = r'(0|[1-9][0-9]{0,5})'
_STABLE = re.compile(rf'{_NUMBER}\.{_NUMBER}\.{_NUMBER}')
_RUNNING = re.compile(rf'{_NUMBER}\.{_NUMBER}\.{_NUMBER}([.-]?(?:dev|alpha|beta|a|b|rc)[.-]?[0-9]*)?')


def automatic_checks_allowed() -> bool:
    """Only the packaged app checks. A copy run from source is updated with git, its version is often
    one no release has, and tests and developer tools start many windows that must stay off the network."""
    return bool(getattr(sys, 'frozen', False))


# ================================================================== versions

def _stable(value) -> tuple[int, int, int] | None:
    match = _STABLE.fullmatch(value) if isinstance(value, str) else None
    return tuple(int(n) for n in match.groups()) if match else None


def parse_tag(tag) -> tuple[int, int, int] | None:
    """The numbers of a canonical release tag, vMAJOR.MINOR.PATCH. Anything else is None."""
    return _stable(tag[1:]) if isinstance(tag, str) and tag.startswith('v') else None


def is_newer(release: tuple[int, int, int], running) -> bool:
    """Compared as numbers. A development build or release candidate is older than the release it leads
    to. A running version that cannot be read is never older than anything."""
    match = _RUNNING.fullmatch(running) if isinstance(running, str) else None
    if match is None:
        return False
    mine = tuple(int(n) for n in match.groups()[:3])
    return release > mine or (release == mine and match.group(4) is not None)


def release_url(version) -> str:
    """The release's page, from a checked version number. '' for anything else."""
    return RELEASE_PAGE + version if _stable(version) else ''


def parse_release(body: bytes) -> tuple[int, int, int] | None:
    """The version of a published, stable release, from GitHub's answer. Nothing else in it is used."""
    try:
        data = json.loads(body.decode('utf-8'))
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        return None
    return parse_tag(data.get('tag_name'))


# ================================================================== the request

@dataclass(frozen=True)
class Response:
    status: int
    body: bytes = b''


class Deadline:
    """What is left of the check's time. ``remaining`` raises once it is over or the check was stopped,
    so no step after that starts."""

    def __init__(self, seconds: float, clock=time.monotonic, stopped: threading.Event | None = None):
        self._clock, self._end, self._stopped = clock, clock() + seconds, stopped

    def remaining(self) -> float:
        left = self._end - self._clock()
        if left <= 0 or (self._stopped is not None and self._stopped.is_set()):
            raise TimeoutError('The update check is over.')
        return left


class _TimedReader(io.RawIOBase):
    """Reads that each wait only for what is left of the deadline, so a slow drip cannot outlast it."""

    def __init__(self, sock, deadline: Deadline):
        self._sock, self._deadline = sock, deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self._sock.settimeout(self._deadline.remaining())
        return self._sock.recv_into(buffer)


class _TimedSocket:
    """The part of a socket http.client uses, on the deadline. The transport closes the real one."""

    def __init__(self, sock, deadline: Deadline):
        self._sock, self._deadline = sock, deadline

    def sendall(self, data):
        self._sock.settimeout(self._deadline.remaining())
        self._sock.sendall(data)

    def makefile(self, *_args, **_kwargs):
        return io.BufferedReader(_TimedReader(self._sock, self._deadline))

    def close(self):
        pass


def _connect(deadline: Deadline):
    """A verified TLS connection to GitHub's API. The only place that opens one: tests refuse it."""
    # A name lookup cannot be cut short; whoever waits for it stops waiting, and nothing is opened after it.
    addresses = socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
    deadline.remaining()
    context = ssl.create_default_context()
    problem = OSError('No address.')
    for family, kind, proto, _name, address in addresses:
        left = deadline.remaining()
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(min(left, ADDRESS_SECONDS))
            sock.connect(address)
            sock.settimeout(deadline.remaining())
            return context.wrap_socket(sock, server_hostname=HOST)
        except OSError as exc:
            sock.close()
            problem = exc
    raise problem


class GitHubTransport:
    """One GET of the one address above. No redirects, no cookies, no proxy or sign-in from the environment."""

    def __call__(self, headers: dict, deadline: Deadline, limit: int) -> Response:
        sock = _connect(deadline)
        try:
            connection = http.client.HTTPConnection(HOST)       # given its socket, it never opens its own
            connection.auto_open = 0
            connection.sock = _TimedSocket(sock, deadline)
            connection.request('GET', PATH, headers={**headers, 'Connection': 'close'})
            response = connection.getresponse()
            # One byte over the limit is enough to know the answer is too long.
            return Response(response.status, response.read(limit + 1) if response.status == 200 else b'')
        finally:
            sock.close()


# ================================================================== the record of the last attempt

def _read_state(folder: Path) -> dict | None:
    """What ``updates.json`` says; {} when there is none yet, None when it is damaged."""
    try:
        data = json.loads((folder / STATE_FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    at = data.get('attempted_at')
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at < LATEST_TIME:     # NaN is neither
        return None
    return data


def _write_state(folder: Path, attempted_at: float, latest: str) -> None:
    write_atomically(folder / STATE_FILE, json.dumps({'attempted_at': attempted_at, 'latest': latest}, indent=2))


def _latest(state: dict | None) -> str:
    latest = (state or {}).get('latest')
    return latest if _stable(latest) else ''


def remembered(folder: Path, running: str = __version__) -> str:
    """The newer version an earlier check found, or ''. It stays shown between checks without asking again."""
    try:
        latest = _latest(_read_state(Path(folder)))
    except OSError:
        return ''
    return latest if latest and is_newer(_stable(latest), running) else ''


def attempted(folder: Path) -> bool:
    """Whether a check was ever attempted from this profile (or the record can no longer say)."""
    try:
        return _read_state(Path(folder)) != {}
    except OSError:
        return True


@contextlib.contextmanager
def _claim_lock(folder: Path):
    """True for one holder at a time, in this process or another. Windows lets go of it if Spindle dies."""
    with open(folder / LOCK_FILE, 'a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def claim_attempt(folder: Path, now: float) -> bool:
    """Take the one attempt this 24 hours allows, on disk before anything is sent. False: do not ask."""
    with _claim_lock(folder) as held:
        if not held:
            return False                # another Spindle is taking it right now
        state = _read_state(folder)
        last = state.get('attempted_at') if state is not None else None
        if last is not None and 0 <= now - last < INTERVAL_SECONDS:
            return False
        _write_state(folder, now, _latest(state))
        # A time in the future means the clock was set back, and a damaged record hides when the last
        # attempt was. Neither may lead to a second request, nor block checks for good: 24 hours from now.
        return state is not None and (last is None or last <= now)


class UpdateChecker:
    """One check for one run of Spindle, on its own thread.

    ``enabled()`` is read before the request and again after the answer. ``on_found(version)`` is
    called on that thread with the newer version, or '' when the newest release is not newer; never
    after a failure, and never once ``stop`` has returned."""

    def __init__(self, folder: Path, enabled, on_found, *, version: str = __version__, transport=None,
                 wall=time.time, clock=time.monotonic):
        self.folder, self._enabled, self._on_found, self._version = Path(folder), enabled, on_found, version
        self._transport, self._wall, self._clock = transport, wall, clock
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self.thread: threading.Thread | None = None

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def start(self) -> bool:
        """Check in the background if a check is due. Once per run; a stopped checker never starts."""
        if self.stopped or self.thread is not None or not _RUNNING.fullmatch(self._version) or not self._enabled():
            return False
        # Daemonic: a check that is still waiting never holds up closing Spindle.
        self.thread = threading.Thread(target=self._run, daemon=True, name='SpindleUpdateCheck')
        self.thread.start()
        return True

    def stop(self) -> None:
        """No request starts after this and no answer is passed on. Does not wait for the thread."""
        self._stopped.set()
        with self._lock:                # held only while an answer is being handed over
            pass

    def _wanted(self) -> bool:
        return not self.stopped and bool(self._enabled())

    def _run(self) -> None:
        try:
            self._check()
        except Exception:
            pass                        # offline, refused, malformed, disk full: the next start may try again

    def _check(self) -> None:
        if not self._wanted() or not claim_attempt(self.folder, self._wall()) or not self._wanted():
            return
        deadline = Deadline(DEADLINE_SECONDS, self._clock, self._stopped)
        headers = {'User-Agent': f'Spindle/{self._version}', 'Accept': 'application/vnd.github+json'}
        response = (self._transport or GitHubTransport())(headers, deadline, MAX_BODY_BYTES)
        deadline.remaining()            # an answer that came too late is no answer
        if response.status != 200 or len(response.body) > MAX_BODY_BYTES:
            return
        release = parse_release(response.body)
        if release is None or not self._wanted():
            return
        found = '.'.join(map(str, release)) if is_newer(release, self._version) else ''
        with _claim_lock(self.folder) as held:
            state = _read_state(self.folder) if held else None
            if state:
                _write_state(self.folder, state['attempted_at'], found)
        with self._lock:
            if self._wanted():
                self._on_found(found)
