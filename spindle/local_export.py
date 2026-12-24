"""Local file export for OBS text sources and other local apps (docs/LOCAL_EXPORT.md).

Off unless the streamer turns it on. Apple Music only: while any other provider is active nothing
but a blank, "suspended" picture is written, and no song from another provider ever reaches this
module's output (the exporter checks the provider of the session and of every item itself, not
only the interface). Writes go to a dedicated child folder, "Spindle export", inside the folder the
streamer chose, with a small manifest naming the files Spindle made there. Spindle never replaces a
file it did not make, never follows a link or junction, never deletes anything but its own files
and never empties a folder.

Each file is written to a temporary file beside it, flushed, then swapped in with os.replace, so a
reader sees the old file or the new one, never half of either. The folder and the file being replaced
are looked at again at that moment, so one swapped for a link meanwhile is left alone. state.json is the authoritative
file; the text files are best-effort companions. Nothing promises the files change together.

One writer thread does all file work. The interface hands it the latest picture (one slot: newer
pictures replace older ones that were not written yet), so the interface never waits for a disk.
A generation number guards every write: a provider switch, a disconnect, turning export off or
choosing another folder raises it, and a write prepared under an older generation is dropped at
the moment it would replace the file (checked under the same lock that raises the generation).

No network, no ports, no images. Only song title, artist, optionally album and timing, the
request list's titles, artists and statuses, and (only when the streamer opts in) viewers'
display names are ever written.
"""
from __future__ import annotations

import errno
import json
import os
import re
import stat
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from .temp_files import create_temp

SCHEMA_VERSION = 1
CHILD_FOLDER = 'Spindle export'
MANIFEST = '.spindle-export.json'
NOW_PLAYING = 'now_playing.txt'
REQUESTER = 'requester.txt'
QUEUE = 'queue.txt'
STATE = 'state.json'
OUTPUT_FILES = (STATE, NOW_PLAYING, REQUESTER, QUEUE)     # state.json first: it is authoritative
TEMP_PREFIX = '.spindle-'
TEMP_SUFFIX = '.tmp'

MAX_QUEUE = 25
MAX_TITLE = 200
MAX_ARTIST = 200
MAX_ALBUM = 200
MAX_REQUESTER = 64
POSITION_INTERVAL = 1.0           # seconds between writes that only move the playing position
HEARTBEAT_SECONDS = 30            # state.json is rewritten at least this often while export runs
RETRY_DELAYS = (2.0, 5.0, 10.0, 30.0)
REPLACE_TRIES = 5
PLAIN_FOLDER = 'C:\\SpindleExport'          # an example the streamer can create; Spindle never does
APPLE = 'apple_music'

# Request statuses as the interface names them (spindle.gui.data.RequestView.key) -> exported status.
QUEUE_STATUS = {
    'next': 'confirmed',          # Spindle saw it in Apple Music's Playing Next
    'placing': 'sending',         # being placed with Play Next now
    'checking': 'checking',       # sent; Spindle is confirming it without sending it again
    'line': 'waiting',            # in Spindle's line, not sent yet
    'off': 'waiting',             # waiting: automatic sending is off
    'look': 'needs_attention',    # the streamer has to decide; it will not play on its own
}
# Shown in queue.txt (what will actually play); state.json lists needs_attention too.
QUEUE_TEXT_STATUSES = ('confirmed', 'sending', 'checking', 'waiting')

SAMPLE_NOW = {'title': 'Lanterns Over Harbour Street', 'artist': 'The Paper Orchard',
              'album': 'Sample Album (invented)', 'duration_ms': 214000, 'position_ms': 61000}
SAMPLE_QUEUE = (('Copper Morning', 'Ivy Calder', 'confirmed', 'sample_viewer_one'),
                ('Slow Static', 'North of Nowhere', 'waiting', 'sample_viewer_two'),
                ('Velvet Hours', 'Juno Park', 'waiting', None))
SAMPLE_REQUESTER = 'sample_viewer_one'

_CONTROL = re.compile('[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069\ufeff]')
_SPACES = re.compile(r'\s+')


class ExportError(Exception):
    """A problem the streamer can act on, said in a sentence. Never holds a path or a song."""


class _Stale(Exception):
    """The generation moved on while this write was being prepared: drop it."""


@dataclass(frozen=True)
class ExportConfig:
    enabled: bool = False
    folder: str = ''                   # the folder the streamer chose; files go in its "Spindle export" child
    rights_confirmed: bool = False     # the streamer confirmed they checked their right to show this data
    now_playing: bool = True           # title and artist (now_playing.txt and state.json)
    album: bool = False
    progress: bool = False             # duration and position
    queue: bool = True
    queue_lines: int = 5               # lines in queue.txt (state.json always lists up to 25)
    requesters: bool = False           # viewers' display names; separate opt-in, off by default

    @classmethod
    def from_prefs(cls, prefs) -> 'ExportConfig':
        def flag(name, default):
            value = getattr(prefs, name, default)
            return value if isinstance(value, bool) else default
        lines = getattr(prefs, 'export_queue_lines', 5)
        if not isinstance(lines, int) or isinstance(lines, bool):
            lines = 5
        folder = getattr(prefs, 'export_folder', '')
        return cls(enabled=flag('export_enabled', False), folder=folder if isinstance(folder, str) else '',
                   rights_confirmed=flag('export_rights_confirmed', False),
                   now_playing=flag('export_now_playing', True), album=flag('export_album', False),
                   progress=flag('export_progress', False), queue=flag('export_queue', True),
                   queue_lines=max(1, min(MAX_QUEUE, lines)), requesters=flag('export_requesters', False))


# ------------------------------------------------------------------ text and the picture to write

def clean_text(value, limit: int) -> str:
    """One line of plain text: control and bidirectional-override characters removed, runs of
    white space (newlines and tabs included) made one space, at most ``limit`` characters (the last
    one an ellipsis when cut). Anything that is not text becomes ''."""
    if not isinstance(value, str):
        return ''
    value = value.encode('utf-8', 'replace').decode('utf-8')      # lone surrogates cannot be written
    value = _SPACES.sub(' ', _CONTROL.sub(' ', value)).strip()
    if len(value) > limit:
        value = value[:limit - 1].rstrip() + '…'
    return value


def _optional_text(value, limit):
    value = clean_text(value, limit)
    return value or None


def _optional_ms(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return None
    return int(min(value, 24 * 3600 * 1000))


def _provider_of(item) -> str:
    """The provider an item names; one that is there but empty is unknown, never taken for Apple Music."""
    return getattr(item, 'provider', APPLE) or ''


def blank_state(status: str, reason: str | None = None) -> dict:
    """A picture with no song in it: suspended, stopped or idle."""
    return {'status': status, 'suspended_reason': reason, 'provider': APPLE if status == 'idle' else None,
            'playing': None if status != 'idle' else False, 'now_playing': None, 'queue_total': None, 'queue': None}


def build_state(*, provider, track, details, requests, attribution, config: ExportConfig, now=None) -> dict:
    """The exported picture (without its revision and times) from what the window shows.

    Every rule is applied here, whatever the caller passes: another provider gives a blank,
    suspended picture; items of another provider are left out; requester names appear only with the
    streamer's opt-in; no identifier, link, path or image is ever copied."""
    if provider != APPLE:
        return blank_state('suspended', 'provider_not_supported')
    if not config.rights_confirmed:
        return blank_state('suspended', 'permission_not_confirmed')
    now = time.time() if now is None else now
    state = blank_state('idle')
    track_ok = track is not None and _provider_of(track) == APPLE and clean_text(getattr(track, 'title', ''), 1)
    playing = False
    credit = getattr(attribution, 'kind', 'none') if _provider_of(attribution) == APPLE else 'none'
    if track_ok:
        details = details if isinstance(details, dict) and details.get('provider', APPLE) == APPLE else None
        key = (track.title, track.artist, track.album)
        if details is not None and details.get('key') not in (None, key):
            details = None          # details of an earlier song, not this one
        playing = bool(details.get('playing')) if details is not None else bool(getattr(track, 'playing', False))
        state['status'] = 'playing' if playing else 'paused'
        state['playing'] = playing
        if config.now_playing:
            entry = {'title': clean_text(track.title, MAX_TITLE), 'artist': clean_text(track.artist, MAX_ARTIST),
                     'album': _optional_text(track.album, MAX_ALBUM) if config.album else None,
                     'duration_ms': None, 'position_ms': None,
                     'is_request': credit in ('viewer', 'you'),
                     'requester': None}
            if config.progress:
                duration = _optional_ms((details or {}).get('duration_ms')) or _optional_ms(
                    getattr(track, 'duration_ms', 0)) or None
                position = _optional_ms((details or {}).get('position_ms')) if details is not None else None
                if position is not None and playing and isinstance(details.get('updated'), (int, float)):
                    position += int(max(0.0, now - details['updated']) * 1000)
                if position is not None and duration:
                    position = min(position, duration)
                entry['duration_ms'], entry['position_ms'] = duration, position
            if config.requesters and credit == 'viewer':
                entry['requester'] = _optional_text(str(getattr(attribution, 'who', '')).lstrip('@'), MAX_REQUESTER)
            state['now_playing'] = entry
    if config.queue:
        items = []
        for view in requests or ():
            if _provider_of(view) != APPLE:
                continue                  # never another provider's request, not even a held one
            status = QUEUE_STATUS.get(getattr(view, 'key', ''))
            if status is None:
                continue
            title = clean_text(getattr(view, 'title', ''), MAX_TITLE)
            if not title:
                continue
            requester = None
            if config.requesters and getattr(view, 'who', '') not in ('', 'you'):
                requester = _optional_text(getattr(view, 'viewer', ''), MAX_REQUESTER)
            items.append({'title': title, 'artist': clean_text(getattr(view, 'artist', ''), MAX_ARTIST),
                          'status': status, 'requester': requester})
        state['queue_total'] = len(items)
        state['queue'] = [dict(item, position=n) for n, item in enumerate(items[:MAX_QUEUE], 1)]
    return state


def sample_state(config: ExportConfig) -> dict:
    """Invented data for the "Write sample" button, shaped exactly like real data."""
    now = dict(SAMPLE_NOW, is_request=True, requester=SAMPLE_REQUESTER if config.requesters else None)
    if not config.album:
        now['album'] = None
    if not config.progress:
        now['duration_ms'] = now['position_ms'] = None
    queue = [{'title': t, 'artist': a, 'status': s, 'requester': r if config.requesters else None, 'position': n}
             for n, (t, a, s, r) in enumerate(SAMPLE_QUEUE, 1)]
    return {'status': 'sample', 'suspended_reason': None, 'provider': None, 'playing': True,
            'now_playing': now if config.now_playing else None,
            'queue_total': len(queue) if config.queue else None, 'queue': queue if config.queue else None}


STATUSES = ('playing', 'paused', 'idle', 'suspended', 'stopped', 'sample')
SUSPENDED_REASONS = ('provider_not_supported', 'provider_changed', 'permission_not_confirmed')


def restrict(state: dict, config: ExportConfig) -> dict:
    """The exporter's own last check of a picture before it is written: only known fields, every
    text cleaned and capped again, at most MAX_QUEUE entries, and nothing the choices leave out (no
    album, timing, queue or viewer name the streamer did not choose; no song at all without the
    rights confirmation). It only ever removes information."""
    status = state.get('status') if isinstance(state, dict) else None
    if status not in STATUSES:
        return blank_state('suspended', 'provider_not_supported')
    if status in ('suspended', 'stopped'):
        reason = state.get('suspended_reason') if status == 'suspended' else None
        return blank_state(status, reason if reason in SUSPENDED_REASONS else
                           ('provider_not_supported' if status == 'suspended' else None))
    if status != 'sample' and not config.rights_confirmed:
        return blank_state('suspended', 'permission_not_confirmed')
    playing = state.get('playing')
    result = {'status': status, 'suspended_reason': None,
              'provider': APPLE if status != 'sample' else None,
              'playing': playing if isinstance(playing, bool) else None,
              'now_playing': None, 'queue_total': None, 'queue': None}
    now = state.get('now_playing')
    if config.now_playing and isinstance(now, dict) and clean_text(now.get('title'), MAX_TITLE):
        result['now_playing'] = {
            'title': clean_text(now.get('title'), MAX_TITLE), 'artist': clean_text(now.get('artist'), MAX_ARTIST),
            'album': _optional_text(now.get('album'), MAX_ALBUM) if config.album else None,
            'duration_ms': _optional_ms(now.get('duration_ms')) if config.progress else None,
            'position_ms': _optional_ms(now.get('position_ms')) if config.progress else None,
            'is_request': now.get('is_request') is True,
            'requester': _optional_text(now.get('requester'), MAX_REQUESTER) if config.requesters else None}
    queue = state.get('queue')
    if config.queue and isinstance(queue, list):
        items = []
        for item in queue:
            if not isinstance(item, dict) or item.get('status') not in QUEUE_STATUS.values():
                continue
            title = clean_text(item.get('title'), MAX_TITLE)
            if not title:
                continue
            items.append({'position': len(items) + 1, 'title': title,
                          'artist': clean_text(item.get('artist'), MAX_ARTIST), 'status': item['status'],
                          'requester': _optional_text(item.get('requester'), MAX_REQUESTER)
                          if config.requesters else None})
            if len(items) >= MAX_QUEUE:
                break
        total = state.get('queue_total')
        result['queue'] = items
        result['queue_total'] = max(total, len(items)) if isinstance(total, int) and not isinstance(total, bool) \
            else len(items)
    return result


def _ordered_now(entry):
    if entry is None:
        return None
    return {k: entry.get(k) for k in ('title', 'artist', 'album', 'duration_ms', 'position_ms', 'is_request',
                                      'requester')}


def _ordered_queue(items):
    if items is None:
        return None
    return [{k: item.get(k) for k in ('position', 'title', 'artist', 'status', 'requester')} for item in items]


def render_files(state: dict, config: ExportConfig, envelope: dict) -> dict:
    """File name -> bytes to write, or None for a file that should not exist with these choices."""
    document = dict(envelope)
    document.update({'status': state['status'], 'suspended_reason': state['suspended_reason'],
                     'provider': state['provider'], 'playing': state['playing'],
                     'now_playing': _ordered_now(state['now_playing']), 'queue_total': state['queue_total'],
                     'queue': _ordered_queue(state['queue'])})
    files = {STATE: (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode('utf-8')}
    now = state['now_playing']
    files[NOW_PLAYING] = (f'{now["title"]} — {now["artist"]}' if now and now['artist']
                          else (now['title'] if now else '')).encode('utf-8') if config.now_playing else None
    files[REQUESTER] = ((now or {}).get('requester') or '').encode('utf-8') if config.requesters else None
    if config.queue:
        lines = []
        for item in state['queue'] or ():
            if item['status'] not in QUEUE_TEXT_STATUSES:
                continue
            line = f'{len(lines) + 1}. {item["title"]}' + (f' — {item["artist"]}' if item['artist'] else '')
            if item.get('requester'):
                line += f' (requested by {item["requester"]})'
            lines.append(line)
            if len(lines) >= config.queue_lines:
                break
        files[QUEUE] = '\n'.join(lines).encode('utf-8')
    else:
        files[QUEUE] = None
    return files


def _without_position(state):
    if state is None or not state.get('now_playing'):
        return state
    return dict(state, now_playing=dict(state['now_playing'], position_ms=None))


def utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + f'{moment.microsecond // 1000:03d}Z'


# ------------------------------------------------------------------ folder safety

def _is_link(st) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def is_link(path) -> bool:
    """A symbolic link, junction or any other reparse point (never followed). Missing: False."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return os.path.islink(path) or _is_link(st)


def _remote_drive(path: str) -> bool:
    if sys.platform != 'win32':
        return False
    drive = os.path.splitdrive(path)[0]
    if not drive or drive.startswith('\\\\'):
        return bool(drive)
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive + '\\') == 4        # DRIVE_REMOTE
    except Exception:
        return False


def _inside(path: str, parent: str) -> bool:
    path, parent = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(parent))
    return path == parent or path.startswith(parent.rstrip('\\/') + os.sep)


def _cloud_synced(path, st) -> bool:
    """A reparse point that belongs to a cloud-synced folder (OneDrive and others use the same family of
    tags, IO_REPARSE_TAG_CLOUD*). An unknown tag counts where Windows says OneDrive keeps its files."""
    tag = getattr(st, 'st_reparse_tag', 0)
    if tag & 0xFFFF0FFF == 0x9000001A:
        return True
    if stat.S_ISLNK(st.st_mode) or tag in (0xA0000003, 0xA000000C):        # a junction or symbolic link
        return False
    roots = (os.environ.get(name) for name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'))
    return any(root and _inside(str(path), root) for root in roots)


def folder_problem(folder: str, private_dirs=()) -> str:
    """'' when Spindle may write a "Spindle export" folder inside ``folder``; else the reason."""
    if not isinstance(folder, str) or not folder.strip():
        return 'Choose a folder for the files.'
    if folder.startswith('\\\\') or folder.startswith('//'):
        return 'Choose a folder on this PC. Network folders are not used.'
    if not os.path.isabs(folder):
        return 'Choose a complete folder location.'
    folder = os.path.abspath(folder)
    if _remote_drive(folder):
        return 'Choose a folder on this PC. Network drives are not used.'
    for private in private_dirs:
        if private and _inside(folder, str(private)):
            return "Choose a folder outside Spindle's own data folder."
    drive, below = os.path.splitdrive(folder)       # as text, not a Path: see LocalExport._open_folder
    current = drive + os.sep
    for part in filter(None, below.split(os.sep)):
        current = os.path.join(current, part)
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return 'The folder is no longer there. Choose it again, or create it first.'
        except OSError:
            return 'Windows would not let Spindle look at that folder.'
        if os.path.islink(current) or _is_link(st):
            if _cloud_synced(current, st):
                return ('That folder is, or is inside, a cloud-synced folder such as OneDrive, which Spindle does '
                        f'not write to. Choose or create a plain folder that is not synced, such as {PLAIN_FOLDER}.')
            return ('That folder is, or is inside, a link or junction. Choose a plain folder on this PC, such as '
                    f'{PLAIN_FOLDER}.')
    if not os.path.isdir(folder):
        return 'That is not a folder.'
    return ''


def _describe(exc: BaseException, name: str = '', again: bool = False) -> str:
    """The problem in a sentence or two, with what to do about it. ``again``: Spindle will retry it."""
    what = f' {name}' if name else ''
    later = ' Spindle tries again on its own.' if again else ''
    if isinstance(exc, ExportError):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return 'The export folder is no longer there. Choose it again, or create it first.'
    if isinstance(exc, PermissionError) and name:
        return f'Windows refused access to{what}. It may be open in another program, or read-only.{later}'
    if isinstance(exc, PermissionError):
        return ('Windows refused access to the export folder. Choose or create a plain folder on this PC you can '
                f'write to, such as {PLAIN_FOLDER}.')
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return f'The disk is full, so{what or " the export files"} could not be written. Free some space.{later}'
    if isinstance(exc, OSError):
        return f'Could not write{what or " the files"} (Windows error {exc.errno or "unknown"}).'
    return f'Could not write{what or " the files"} ({type(exc).__name__}).'


# ------------------------------------------------------------------ the writer

@dataclass(frozen=True)
class _Job:
    kind: str                  # 'publish' | 'sample' | 'stop'
    generation: int
    config: ExportConfig
    state: dict
    not_before: float = 0.0


@dataclass(frozen=True)
class ExportStatus:
    last_update: datetime | None     # the last successful write of state.json (UTC)
    last_status: str                 # the status that write carried ('' before the first)
    last_error: str                  # '' when the last attempt worked
    cleanup_error: str               # '' when no folder holds files that could not be removed or blanked
    note: str                        # something worth saying that is not a failure
    left: tuple = ()                 # the folders those files are in, oldest first


class _FolderRefused(ExportError):
    """The folder takes no new files at all, or is no longer the one this began with, so no other file
    would fare better."""


def _full(folder: str) -> str:
    return os.path.abspath(folder) if os.path.isabs(folder) else folder


def _drive_missing(folder: str) -> bool:
    return not os.path.exists(os.path.splitdrive(folder)[0] + os.sep)


def _gone(folder: str) -> bool:
    """Known to be gone, with what was in it: not on a drive that is unplugged, nor kept from view."""
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return not _drive_missing(folder)
    except OSError:
        pass
    return False


def _same(folder: str) -> str:
    """One folder is one key, however it is written."""
    return os.path.normcase(_full(folder))


class LocalExport:
    """The exporter. Every public method is safe to call from any thread and returns at once
    (``invalidate`` and the others that move the generation may wait for one file swap already
    under way, never for a retry or a slow disk)."""

    def __init__(self, *, private_dirs=(), on_change=None, clock=time.monotonic, wall=None, threaded=True,
                 sleep=time.sleep):
        self._private = tuple(str(p) for p in private_dirs)
        self._on_change = on_change
        self._clock = clock
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep
        self._threaded = threaded
        self._lock = threading.Condition()
        self._commit_lock = threading.Lock()
        self._generation = 1
        self._config = ExportConfig()
        self._provider = APPLE
        self._slot: _Job | None = None
        self._cleanups: list[str] = []          # folders whose owned files are to be removed, oldest first
        self._stopping = False
        self._thread = None
        # Writer state. Fields read by the interface side are changed under the lock.
        self._started_at = None
        self._revision = 0
        self._opened: set = set()               # folders whose leftover temporary files were cleared
        self._child_id = None                   # which folder "Spindle export" was when this work began
        self._last_files: dict = {}             # (folder key, name) -> bytes last written
        self._last_state = None                 # the state last written to state.json
        self._last_state_generation = None
        self._last_state_at = None              # clock() of that write
        self._last_job: _Job | None = None      # the publish the heartbeat repeats
        self._failures = 0
        self._last_update = None
        self._last_status = ''
        self._last_error = ''
        self._left: dict[str, tuple[str, str, str]] = {}    # folder key -> (folder, what failed, why)
        self._note = ''
        self.writes: dict[str, int] = {}        # file name -> successful swaps (tests, stress tool)
        self.dropped_stale = 0                  # pictures dropped because the generation moved on
        self.before_commit = None               # test hook: called (name, generation) just before a swap

    # -------------------------------------------------------------- interface side

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def config(self) -> ExportConfig:
        return self._config

    @property
    def provider(self) -> str:
        return self._provider

    def folder(self, config: ExportConfig | None = None) -> Path | None:
        """The "Spindle export" folder files go to (None without a usable chosen folder)."""
        config = config or self._config
        if folder_problem(config.folder, self._private):
            return None
        return Path(os.path.abspath(config.folder)) / CHILD_FOLDER

    def folder_problem(self, folder: str) -> str:
        return folder_problem(folder, self._private)

    def configure(self, config: ExportConfig) -> None:
        """New choices. Every write prepared under the old choices is dropped. Turning export off
        or choosing another folder removes Spindle's own files from the folder used until now; a
        field turned off or the rights confirmation withdrawn is applied to the files at once, by
        the exporter itself, before the interface publishes again."""
        with self._lock:
            old = self._config
            if config == old:
                return
            self._config = config
            moved = os.path.normcase(old.folder) != os.path.normcase(config.folder)
            if old.enabled and old.folder and (not config.enabled or moved):
                self._queue_cleanup(old.folder)
            if config.enabled and config.folder:
                self._unqueue_cleanup(config.folder)
                self._left.pop(_same(config.folder), None)      # in use again: written over, not removed
            reference = self._slot.state if self._slot is not None else self._last_state
            self._bump()
            self._slot = None
            if config.enabled and reference is not None and reference.get('status') != 'sample':
                self._slot = _Job('publish', self._generation, config, restrict(reference, config))
            self._lock.notify_all()
        self._ensure_thread()

    def set_provider(self, name: str) -> None:
        """The active provider changed: anything but Apple Music suspends export at once."""
        with self._lock:
            if name == self._provider:
                return
            self._provider = name
        self.invalidate('provider_changed' if name == APPLE else 'provider_not_supported')

    def invalidate(self, reason: str = 'provider_changed') -> None:
        """Drop every write not done yet and blank the files now; the next publish fills them again
        when it may. Safe from any thread: a provider switch calls it first, from the thread that
        switched, before the window hears about the switch."""
        with self._lock:
            self._bump()
            self._slot = None
            if self._config.enabled:
                self._slot = _Job('publish', self._generation, self._config, blank_state('suspended', reason))
            self._lock.notify_all()
        self._ensure_thread()

    def publish(self, state: dict, generation: int) -> bool:
        """Hand over the latest picture, built while ``generation`` was current. Returns False when
        it was dropped (export off, or the generation moved on since it was built)."""
        with self._lock:
            config = self._config
            if not config.enabled:
                return False
            if generation != self._generation:
                self.dropped_stale += 1
                return False
            if self._provider != APPLE or state.get('provider') not in (APPLE, None):
                state = blank_state('suspended', 'provider_not_supported')
            state = restrict(state, config)
            not_before = 0.0
            pending = self._slot.state if self._slot is not None else None
            reference = pending if pending is not None else self._last_state
            if (reference is not None and state != reference
                    and _without_position(state) == _without_position(reference)):
                # Only the playing position moved: at most one such write per POSITION_INTERVAL.
                since = self._last_state_at if self._last_state_at is not None else -POSITION_INTERVAL
                not_before = since + POSITION_INTERVAL
            self._slot = _Job('publish', generation, config, state, not_before)
            self._lock.notify_all()
        self._ensure_thread()
        return True

    def write_sample(self) -> str:
        """Write invented data once, on the streamer's click (export on or off, any provider).
        Returns '' or the reason it cannot."""
        with self._lock:
            config = self._config
            problem = folder_problem(config.folder, self._private)
            if problem:
                return problem
            self._unqueue_cleanup(config.folder)
            self._bump()
            self._slot = _Job('sample', self._generation, config, sample_state(config))
            self._lock.notify_all()
        self._ensure_thread()
        return ''

    def remove_files(self) -> bool:
        """Remove Spindle's own files from the chosen folder now (a sample, or old output), and from every
        folder an earlier removal could not finish in. While export runs and there is such a folder, the
        click is about that one alone: the files in use stay. Returns whether they do."""
        with self._lock:
            current = self._config.folder
            others = [folder for key, (folder, _what, _why) in self._left.items()
                      if not current or key != _same(current)]
            for folder in others:
                self._queue_cleanup(folder)
            spared = bool(others and self._config.enabled)
            if not spared:
                self._bump()
                self._slot = None
                self._last_job = None
                if current:
                    self._queue_cleanup(current)
            self._lock.notify_all()
        self._ensure_thread()
        return spared

    def shutdown(self, timeout: float = 1.5) -> None:
        """Spindle is closing: blank the files with status "stopped", then stop the writer."""
        with self._lock:
            self._bump()
            self._slot = None
            if self._config.enabled:
                self._slot = _Job('stop', self._generation, self._config, blank_state('stopped'))
            self._stopping = True
            self._lock.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        elif not self._threaded:
            self.run_pending()

    def status(self) -> ExportStatus:
        with self._lock:
            current = _same(self._config.folder) if self._config.folder else ''
            # The folder is named when it is not the one Settings shows.
            left = ' '.join(f'{what}{"" if key == current else " in " + folder}: {why}'
                            for key, (folder, what, why) in self._left.items())
            return ExportStatus(self._last_update, self._last_status, self._last_error, left, self._note,
                                tuple(folder for folder, _what, _why in self._left.values()))

    def idle(self) -> bool:
        """Nothing waiting to be written (a retry or a capped position update counts as waiting)."""
        with self._lock:
            return self._slot is None and not self._cleanups

    # -------------------------------------------------------------- helpers (lock held)

    def _bump(self):
        with self._commit_lock:           # never while a swap is half-way: it completes first
            self._generation += 1

    def _queue_cleanup(self, folder):
        # Each folder once, and each was chosen by hand: none is dropped, it may hold a viewer's name.
        if _same(folder) not in map(_same, self._cleanups):
            self._cleanups.append(_full(folder))

    def _unqueue_cleanup(self, folder):
        self._cleanups = [other for other in self._cleanups if _same(other) != _same(folder)]

    def _ensure_thread(self):
        if not self._threaded:
            return
        with self._lock:
            if self._thread is not None or self._stopping or (self._slot is None and not self._cleanups):
                return                    # no thread at all until there is something to write
            self._thread = threading.Thread(target=self._run, name='Spindle local export', daemon=True)
            self._thread.start()

    # -------------------------------------------------------------- writer side

    def _next(self, block: bool):
        """The next piece of work: ('cleanup', folder), ('job', job), ('heartbeat', job) or None."""
        with self._lock:
            while True:
                if self._cleanups:
                    return 'cleanup', self._cleanups.pop(0)
                now = self._clock()
                wait = None
                if self._slot is not None:
                    if self._slot.not_before <= now:
                        job, self._slot = self._slot, None
                        return 'job', job
                    wait = self._slot.not_before - now
                elif (self._last_job is not None and self._last_job.generation == self._generation
                      and self._config.enabled and not self._stopping and self._last_state_at is not None):
                    due = self._last_state_at + HEARTBEAT_SECONDS
                    if due <= now:
                        return 'heartbeat', self._last_job
                    wait = due - now
                if self._stopping and self._slot is None:
                    return None
                if not block:
                    return None
                self._lock.wait(wait)

    def run_pending(self) -> int:
        """Do every piece of work that is due now, on this thread (tests and threadless use)."""
        done = 0
        while True:
            item = self._next(block=False)
            if item is None:
                return done
            self._do(*item)
            done += 1

    def _run(self):
        while True:
            item = self._next(block=True)
            if item is None:
                return
            self._do(*item)

    def _do(self, kind, value):
        try:
            if kind == 'cleanup':
                self._cleanup(value)
            else:
                self._write_job(value, heartbeat=(kind == 'heartbeat'))
        except Exception as exc:           # never let the writer stop: say so and carry on
            self._set(last_error=_describe(exc))
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:
                pass

    def _set(self, **values):
        with self._lock:
            for name, value in values.items():
                setattr(self, '_' + name, value)

    # -------------------------------------------------------------- folder and manifest

    def _open_folder(self, folder: str) -> tuple[str, dict]:
        problem = folder_problem(folder, self._private)
        if problem:
            raise ExportError(problem)
        # Text here and in every step of a write, which comes up to once a second all day: a Path enters each
        # of its names in Python's table of shared strings every time, until the table doubles, for good.
        child = os.path.join(os.path.abspath(folder), CHILD_FOLDER)
        try:
            st = os.lstat(child)
        except FileNotFoundError:
            os.mkdir(child)                 # only Spindle's own child; the chosen folder is never made
            st = os.lstat(child)
        if os.path.islink(child) or _is_link(st) or not stat.S_ISDIR(st.st_mode):
            raise ExportError('"Spindle export" in that folder is a link or not a folder; Spindle will not use it.')
        self._child_id = (st.st_dev, st.st_ino)
        manifest = self._read_manifest(child)
        if manifest is None:
            if any(True for _ in os.scandir(child)):
                raise ExportError('A "Spindle export" folder is already there and Spindle did not make it. '
                                  'Choose another folder.')
            manifest = {'files': []}
            self._write_manifest(child, manifest)
        key = os.path.normcase(child)
        if key not in self._opened:
            self._clear_stale_temps(child)
            self._opened.add(key)
        return child, manifest

    @staticmethod
    def _read_manifest(child: str):
        path = os.path.join(child, MANIFEST)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return None
        if os.path.islink(path) or _is_link(st) or not stat.S_ISREG(st.st_mode):
            raise ExportError('The export folder holds a link where Spindle keeps its list of files; '
                              'Spindle will not use it.')
        try:
            with open(path, encoding='utf-8') as file:
                raw = json.load(file)
        except ValueError:
            raw = None                      # a list Windows would not open just now is not a foreign one
        if not isinstance(raw, dict) or raw.get('app') != 'Spindle' or not isinstance(raw.get('files'), list):
            raise ExportError("The export folder's list of files is not one Spindle wrote; Spindle will not "
                              'use that folder. Choose another folder.')
        return {'files': [n for n in raw['files'] if n in OUTPUT_FILES]}

    def _write_manifest(self, child: str, manifest: dict):
        body = json.dumps({'app': 'Spindle', 'purpose': 'Local export. Spindle writes and removes only the files '
                           'listed here.', 'schema_version': SCHEMA_VERSION,
                           'files': sorted(set(manifest['files']))}, indent=2) + '\n'
        self._swap(child, MANIFEST, body.encode('utf-8'), generation=None)

    @staticmethod
    def _clear_stale_temps(child: str):
        """Temporary files an earlier Spindle left mid-write (only Spindle's own temporary names)."""
        try:
            entries = list(os.scandir(child))
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith(TEMP_PREFIX) and entry.name.endswith(TEMP_SUFFIX):
                try:
                    if entry.is_file(follow_symlinks=False) and not _is_link(entry.stat(follow_symlinks=False)):
                        os.remove(entry.path)
                except OSError:
                    pass

    def _check_folder(self, child: str):
        """``child`` is still the very folder this work began with (_open_folder looked at the whole path).
        By identity, so a folder above it swapped for a link to somewhere else shows here too, and
        the interface, which may be waiting for the commit lock, waits for one look and not for all."""
        st = os.lstat(child)
        if (st.st_dev, st.st_ino) == self._child_id and stat.S_ISDIR(st.st_mode) and not _is_link(st):
            return
        raise _FolderRefused(folder_problem(os.path.dirname(child), self._private)
                             or 'The "Spindle export" folder changed or became a link while Spindle was using it, so '
                                'Spindle left it alone.')

    @staticmethod
    def _check_target(child: str, name: str, listed: bool = True):
        """``name`` may be replaced: nothing there, or a plain file on Spindle's list."""
        target = os.path.join(child, name)
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            return
        if os.path.islink(target) or _is_link(st) or not stat.S_ISREG(st.st_mode):
            raise ExportError(f'{name} in the export folder is a link or a folder; Spindle leaves it alone.')
        if not listed:
            raise ExportError(f'{name} in the export folder was not written by Spindle; Spindle leaves it alone '
                              'and writes nothing over it.')

    def _swap(self, child: str, name: str, data: bytes, generation, listed: bool = True):
        """Write ``data`` to a temporary file beside ``name``, then swap it in. With a generation,
        the swap happens only while that generation is current, checked under the commit lock. The
        folder and the target are checked there too, before every try. Not ``listed``: Spindle has
        never written this file, so one that has appeared since is the streamer's and stays."""
        target = os.path.join(child, name)
        if generation is not None and generation != self._generation:
            raise _Stale()
        try:
            fd, tmp = create_temp(child, TEMP_PREFIX, TEMP_SUFFIX)
        except PermissionError as exc:
            raise _FolderRefused(_describe(exc)) from None      # the folder, not this file
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if self.before_commit is not None:
                self.before_commit(name, generation)
            for attempt in range(REPLACE_TRIES):
                with self._commit_lock:
                    if generation is not None and generation != self._generation:
                        raise _Stale()
                    self._check_folder(child)
                    self._check_target(child, name, listed)
                    try:
                        os.replace(tmp, target)
                        return
                    except PermissionError:
                        if attempt == REPLACE_TRIES - 1:
                            raise
                self._sleep(0.05 * (attempt + 1))       # a reader holds it for a moment: wait outside the lock
        finally:
            try:
                if os.path.lexists(tmp):
                    os.remove(tmp)
            except OSError:
                self._opened.discard(os.path.normcase(child))      # cleared when the folder is next opened

    def _remove_owned(self, child: str, manifest: dict, name: str):
        """Remove one of Spindle's own files (a field the streamer turned off)."""
        if name not in manifest['files']:
            return
        self._remove_with_retries(child, name)
        self._unlist(child, manifest, name)
        self._last_files.pop((os.path.normcase(child), name), None)

    def _unlist(self, child: str, manifest: dict, name: str):
        manifest['files'].remove(name)
        self._write_manifest(child, manifest)

    def _remove_with_retries(self, child: str, name: str):
        for attempt in range(REPLACE_TRIES):
            self._check_folder(child)
            target = os.path.join(child, name)
            try:
                st = os.lstat(target)
                if os.path.islink(target) or _is_link(st) or not stat.S_ISREG(st.st_mode):
                    raise ExportError(f'{name} is now a link or a folder and was left alone.')
                os.remove(target)
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise
                self._sleep(0.05 * (attempt + 1))

    # -------------------------------------------------------------- jobs

    def _write_job(self, job: _Job, heartbeat: bool = False):
        if job.generation != self._generation:
            self.dropped_stale += 1
            return
        config = job.config
        try:
            child, manifest = self._open_folder(config.folder)
        except Exception as exc:
            self._failed(job, exc)
            return
        state = job.state
        now = self._wall()
        if self._started_at is None:
            self._started_at = now
        key = os.path.normcase(child)
        state_changed = (heartbeat or state != self._last_state or job.generation != self._last_state_generation
                         or (key, STATE) not in self._last_files
                         # A text file that is tried again and again must not hold up the heartbeat.
                         or self._clock() - self._last_state_at >= HEARTBEAT_SECONDS)
        envelope = {'schema_version': SCHEMA_VERSION, 'revision': self._revision + 1,
                    'generation': job.generation, 'started_at': utc_text(self._started_at),
                    'generated_at': utc_text(now), 'heartbeat_seconds': HEARTBEAT_SECONDS}
        files = render_files(state, config, envelope)
        if not state_changed:
            files[STATE] = self._last_files[(key, STATE)]
        failure = None
        for name in OUTPUT_FILES:
            try:
                data = files.get(name)
                if data is None:
                    self._remove_owned(child, manifest, name)
                    continue
                if self._last_files.get((key, name)) == data and os.path.lexists(os.path.join(child, name)):
                    continue                          # unchanged since Spindle last wrote it
                self._write_one(child, manifest, name, data, job.generation)
                self._last_files[(key, name)] = data
                self.writes[name] = self.writes.get(name, 0) + 1
                if name == STATE:
                    self._revision += 1
                    with self._lock:
                        self._last_state = state
                        self._last_state_generation = job.generation
                        self._last_state_at = self._clock()
                        self._last_update = now
                        self._last_status = state['status']
            except _Stale:
                self.dropped_stale += 1
                return
            except Exception as exc:
                failure = failure or (exc, name)
                if isinstance(exc, _FolderRefused) and not state_is_blank(state):
                    break
                # The rest goes on: one file held open must not keep a song or a name in the others.
        if failure is not None:
            self._failed(job, *failure)
            return
        with self._lock:
            self._failures = 0
            self._last_error = ''
            self._last_job = job if job.kind == 'publish' else None
            self._left.pop(_same(config.folder), None)     # every file there was written, blanked or removed
            if job.kind == 'sample':
                self._note = 'Sample written with invented songs. Real data replaces it at the next change.' \
                    if config.enabled else 'Sample written with invented songs. Remove files takes it away.'
            elif job.kind == 'publish':
                self._note = ''

    def _write_one(self, child: str, manifest: dict, name: str, data: bytes, generation):
        listed = name in manifest['files']
        self._check_target(child, name, listed)
        if listed:
            self._swap(child, name, data, generation)
            return
        manifest['files'].append(name)        # listed before it exists: never an unlisted file of ours
        try:
            self._write_manifest(child, manifest)
        except Exception:
            manifest['files'].remove(name)    # the next file writes the same list, and this one is not there
            raise
        try:
            self._swap(child, name, data, generation, listed=False)
        except Exception:
            try:
                self._unlist(child, manifest, name)     # not written after all: not Spindle's to replace later
            except Exception:
                pass
            raise

    def _failed(self, job: _Job, exc: Exception, name: str = ''):
        with self._lock:
            if job.generation != self._generation:
                self.dropped_stale += 1       # export was switched, turned off or changed meanwhile
                return
            message = _describe(exc, name, again=job.kind != 'stop')
            self._failures += 1
            self._last_error = message
            self._last_job = None
            if job.kind == 'stop' or state_is_blank(job.state):
                folder = _full(job.config.folder)
                self._left[_same(folder)] = (folder, 'Could not blank the export files', message)
            if self._slot is None and job.kind != 'stop' and not self._stopping:
                # Try again later, unless something newer arrives first.
                delay = RETRY_DELAYS[min(self._failures, len(RETRY_DELAYS)) - 1]
                if name in (NOW_PLAYING, REQUESTER, QUEUE):
                    # state.json was written: no later than its next heartbeat.
                    delay = min(delay, self._last_state_at + HEARTBEAT_SECONDS - self._clock())
                self._slot = replace(job, not_before=self._clock() + delay)

    def _cleanup(self, folder: str):
        """Remove Spindle's own files from a folder: export turned off, another folder chosen, or
        Remove files. Only names in Spindle's list; the "Spindle export" folder only when empty."""
        problem = folder_problem(folder, self._private)
        child = os.path.join(os.path.abspath(folder), CHILD_FOLDER)
        note = ''
        try:
            if problem:
                if _gone(folder):
                    self._forget_left(folder)       # the folder is gone, and Spindle's files with it
                    return
                if os.path.isabs(folder) and _drive_missing(folder):
                    raise ExportError('Its drive is not connected, so nothing was removed. Connect it, then choose '
                                      'Remove files.')
                raise ExportError(problem + ' Nothing was removed.')
            try:
                st = os.lstat(child)
            except FileNotFoundError:
                self._forget_left(folder)
                return
            if os.path.islink(child) or _is_link(st) or not stat.S_ISDIR(st.st_mode):
                raise ExportError('"Spindle export" there is a link or not a folder; nothing was removed.')
            self._child_id = (st.st_dev, st.st_ino)
            manifest = self._read_manifest(child)
            if manifest is None:
                self._forget_left(folder)    # nothing of Spindle's there
                return
            problems = []
            for name in list(manifest['files']):
                try:
                    self._remove_with_retries(child, name)
                except (OSError, ExportError) as exc:
                    words = _describe(exc, name)
                    if isinstance(exc, PermissionError):
                        words += ' Close it there, then choose Remove files.'
                    if words not in problems:
                        problems.append(words)
            key = os.path.normcase(child)
            for entry in [k for k in self._last_files if k[0] == key]:
                del self._last_files[entry]
            if problems:
                raise ExportError(' '.join(problems))
            self._check_folder(child)
            self._clear_stale_temps(child)
            self._remove_with_retries(child, MANIFEST)
            try:
                os.rmdir(child)              # only ever an empty folder
            except OSError:
                note = 'The "Spindle export" folder was kept because it holds other files.'
        except Exception as exc:
            with self._lock:
                self._left[_same(folder)] = (_full(folder), 'Could not remove the export files', _describe(exc))
            return
        self._forget_left(folder)
        with self._lock:
            self._note = note
            self._opened.discard(os.path.normcase(child))
            if self._last_job is not None and _same(self._last_job.config.folder) == _same(folder):
                self._last_job = None

    def _forget_left(self, folder: str):
        with self._lock:
            self._left.pop(_same(folder), None)


def state_is_blank(state) -> bool:
    return isinstance(state, dict) and state.get('status') in ('suspended', 'stopped')
