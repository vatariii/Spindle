"""A support bundle: a small zip of facts about this Spindle that the streamer may choose to share.

Nothing here sends anything anywhere. The streamer sees what the bundle holds, picks where it goes
and saves it; Spindle never uploads it, and there is no telemetry.

Redaction is by construction, not by searching text for secrets afterwards. Every value in the
bundle comes from a typed allowlist (``PAYLOAD_SPEC``): booleans, bounded numbers, strings chosen
from a fixed set of words, or short tokens (version numbers, error codes) whose characters cannot
form a path, a sentence or a URL. Settings are read key by key from an explicit list; anything
the list does not name (Client IDs, reward titles, window geometry with screen names) is never
read. Request and Channel Points data are counts grouped by state words; the words themselves are
checked against the known states, and anything else is counted as ``other``. Every section is
checked against the spec before it is kept: a value that does not fit is a bug, and that section
is left out (marked unavailable) rather than written.

Never included: song titles, artists, links or covers; viewer names or IDs; Twitch or Spotify
IDs, Client IDs, sign-ins or tokens; the request database or its backups; logs, exception
messages or tracebacks; Inspect Apple Music reports; environment variables; file paths; PC, user,
network or device names.

The archive is built in memory (never in Spindle's own folder), is bounded in size, carries a
``manifest.json`` (schema version, files, sizes and SHA-256 checksums) and a ``schema.json`` (the
JSON Schema of ``support.json``), and is written to the chosen place atomically: a temporary file
beside the destination, flushed, then swapped in, and removed again if anything fails. A swap that
Windows refuses because something holds the file for a moment (a virus scan, usually) is tried up to
five times in all, so ``write_bundle`` may take a second or two: call it from a worker thread.
"""
from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import platform
import re
import stat
import sys
import threading
import time
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .temp_files import create_temp

SCHEMA_VERSION = 1
BUNDLE_KIND = 'spindle-support-bundle'
MAX_ARCHIVE_BYTES = 512 * 1024          # the whole zip; a normal bundle is a few kilobytes
MAX_ENTRY_BYTES = 256 * 1024            # any one file inside it, before compression
MAX_COMMENT_CHARS = 2000
MAX_RECENT_ERRORS = 50
FILE_PREFIX = 'spindle-support-'
REPLACE_WAITS = (0.1, 0.2, 0.4, 0.8)    # seconds between the tries to put the file in place: five tries in all

# The files a bundle can hold, in the order they are written. Nothing else is ever added.
SUPPORT_FILE = 'support.json'
SCHEMA_FILE = 'schema.json'
README_FILE = 'README.txt'
COMMENT_FILE = 'comment.txt'
MANIFEST_FILE = 'manifest.json'

_TIMESTAMP = r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$'
_VERSION = r'^[0-9][0-9A-Za-z.+-]{0,31}$'
# An error code: an exception class name, '@', a spindle module and function, and a line number.
# No spaces, slashes, backslashes or quotes: it cannot carry a path, a message or a URL.
_CODE = r'^[A-Za-z0-9_.<>]{1,64}(@[A-Za-z0-9_.<>:]{1,120})?$'
CODE_RE = re.compile(_CODE)


class SchemaError(ValueError):
    """A collected value does not fit the allowlist: a bug in a collector, never written out."""


class BundleError(Exception):
    """The bundle could not be saved. ``kind`` is a short word; ``str()`` is a sentence for the streamer."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# ================================================================== the typed allowlist

@dataclass(frozen=True)
class Bool:
    pass


@dataclass(frozen=True)
class Int:
    lo: int = 0
    hi: int = 10 ** 9


@dataclass(frozen=True)
class Num:
    lo: float = 0.0
    hi: float = 10 ** 7


@dataclass(frozen=True)
class Enum:
    values: tuple


@dataclass(frozen=True)
class Token:
    pattern: str
    max_len: int = 64


@dataclass(frozen=True)
class Null:
    """The value, or null when it is not known."""
    inner: object


@dataclass(frozen=True)
class Obj:
    fields: tuple           # ((name, spec), ...): exactly these keys, all present


@dataclass(frozen=True)
class Section:
    """An object with ``available``; when collecting it failed, ``{"available": false}`` alone."""
    fields: tuple


@dataclass(frozen=True)
class ListOf:
    item: object
    max_items: int


@dataclass(frozen=True)
class Counts:
    """Counts keyed by state words: keys from ``keys`` only, values non-negative integers."""
    keys: tuple


def conform(value, spec, where: str = 'support'):
    """``value`` if it fits ``spec`` exactly, else SchemaError. Never alters or trims a value."""
    if isinstance(spec, Null):
        return None if value is None else conform(value, spec.inner, where)
    if isinstance(spec, Bool):
        if type(value) is not bool:
            raise SchemaError(f'{where}: expected a boolean')
        return value
    if isinstance(spec, Int):
        if type(value) is not int or not spec.lo <= value <= spec.hi:
            raise SchemaError(f'{where}: expected an integer in range')
        return value
    if isinstance(spec, Num):
        if type(value) not in (int, float) or value != value or not spec.lo <= value <= spec.hi:
            raise SchemaError(f'{where}: expected a number in range')
        return value
    if isinstance(spec, Enum):
        if type(value) is not str or value not in spec.values:
            raise SchemaError(f'{where}: not one of the allowed words')
        return value
    if isinstance(spec, Token):
        if type(value) is not str or len(value) > spec.max_len or not re.fullmatch(spec.pattern, value):
            raise SchemaError(f'{where}: not an allowed token')
        return value
    if isinstance(spec, (Obj, Section)):
        if type(value) is not dict:
            raise SchemaError(f'{where}: expected an object')
        if isinstance(spec, Section):
            if type(value.get('available')) is not bool:
                raise SchemaError(f'{where}: a section says whether it is available')
            if value['available'] is False:
                if set(value) != {'available'}:
                    raise SchemaError(f'{where}: an unavailable section holds nothing else')
                return value
            fields = (('available', Bool()),) + tuple(spec.fields)
        else:
            fields = tuple(spec.fields)
        names = [name for name, _s in fields]
        if set(value) != set(names):
            raise SchemaError(f'{where}: unexpected or missing keys')
        for name, inner in fields:
            conform(value[name], inner, f'{where}.{name}')
        return value
    if isinstance(spec, ListOf):
        if type(value) is not list or len(value) > spec.max_items:
            raise SchemaError(f'{where}: expected a bounded list')
        for n, item in enumerate(value):
            conform(item, spec.item, f'{where}[{n}]')
        return value
    if isinstance(spec, Counts):
        if type(value) is not dict:
            raise SchemaError(f'{where}: expected counts')
        for key, count in value.items():
            if key not in spec.keys:
                raise SchemaError(f'{where}: unexpected state word')
            conform(count, Int(0, 10 ** 9), f'{where}.{key}')
        return value
    raise SchemaError(f'{where}: unknown spec')


def json_schema(spec) -> dict:
    """The JSON Schema (2020-12) for a spec, written into each bundle as schema.json."""
    if isinstance(spec, Null):
        inner = json_schema(spec.inner)
        return {'anyOf': [inner, {'type': 'null'}]}
    if isinstance(spec, Bool):
        return {'type': 'boolean'}
    if isinstance(spec, Int):
        return {'type': 'integer', 'minimum': spec.lo, 'maximum': spec.hi}
    if isinstance(spec, Num):
        return {'type': 'number', 'minimum': spec.lo, 'maximum': spec.hi}
    if isinstance(spec, Enum):
        return {'type': 'string', 'enum': list(spec.values)}
    if isinstance(spec, Token):
        return {'type': 'string', 'pattern': spec.pattern, 'maxLength': spec.max_len}
    if isinstance(spec, Obj):
        return {'type': 'object', 'additionalProperties': False,
                'properties': {name: json_schema(s) for name, s in spec.fields},
                'required': [name for name, _s in spec.fields]}
    if isinstance(spec, Section):
        full = {'type': 'object', 'additionalProperties': False,
                'properties': {'available': {'const': True},
                               **{name: json_schema(s) for name, s in spec.fields}},
                'required': ['available'] + [name for name, _s in spec.fields]}
        empty = {'type': 'object', 'additionalProperties': False,
                 'properties': {'available': {'const': False}}, 'required': ['available']}
        return {'oneOf': [full, empty]}
    if isinstance(spec, ListOf):
        return {'type': 'array', 'maxItems': spec.max_items, 'items': json_schema(spec.item)}
    if isinstance(spec, Counts):
        return {'type': 'object', 'propertyNames': {'enum': list(spec.keys)},
                'additionalProperties': {'type': 'integer', 'minimum': 0}}
    raise SchemaError('unknown spec')


# ------------------------------------------------------------------ the state words

PROVIDERS = ('apple_music', 'spotify', 'other')
REQUEST_STATUS = ('pending', 'verifying', 'queued', 'played', 'removed', 'other')
REQUEST_PHASE = ('none', 'set_aside', 'claimed', 'add_in_flight', 'accepted', 'verified', 'quarantined',
                 'owner_played', 'owner_resolved', 'observed_retired', 'expired_unobserved', 'other')
REQUEST_OUTCOME = ('none', 'confirmed', 'accepted', 'uncertain', 'not_sent', 'rejected', 'unavailable',
                   'account_changed', 'other')
BUCKETS = ('0', '1', '2', '3_or_more')
POINTS_STATES = ('awaiting', 'fulfil_pending', 'fulfil_sending', 'fulfilled', 'refund_pending', 'refund_sending',
                 'refunded', 'refund_held', 'manual_review', 'external', 'left_to_streamer', 'other')
OUTBOX_STATES = ('fulfil_pending', 'fulfil_sending', 'refund_pending', 'refund_sending')
INTAKE_STATES = ('received', 'admitted', 'refused', 'other')
TWITCH_CHAT = ('offline', 'connecting', 'reconnecting', 'connected', 'other')
SPOTIFY_CONNECTION = ('not_set_up', 'connected', 'pending', 'signed_out', 'other')
PROVIDER_CONNECTION = ('connected', 'pending', 'signed_out', 'denied', 'expired', 'unknown', 'other')
DEVICE_STATES = ('active', 'none', 'restricted', 'unknown', 'other')
PROBLEMS = ('none', 'no_active_device', 'restricted_device', 'access_expired', 'signed_out', 'rate_limited',
            'quota_exceeded', 'read_failed', 'connect_failed', 'timeout', 'server_error', 'refused', 'unavailable',
            'no_answer', 'exception', 'not_submitted', 'provider_mismatch', 'uncertain', 'other')
OPERATIONS = ('submit', 'queue_read', 'playback_read')
TIMINGS = ('startup_seconds', 'last_inspection_seconds', 'last_bundle_collect_seconds')

# The core settings the bundle may carry, each with its type. Nothing else in settings.json is read.
SETTINGS_BOOLS = ('requests_enabled', 'allow_explicit', 'native_queue_enabled', 'allow_focus_handoff',
                  'protect_foreground', 'background_delivery_alpha', 'live_only', 'channel_points_enabled',
                  'channel_points_reward_managed', 'channel_points_auto_refund', 'compaction_pending')
SETTINGS_INTS = ('max_queue', 'max_per_viewer', 'cooldown_seconds', 'max_duration_minutes',
                 'subscriber_max_per_viewer', 'subscriber_cooldown_seconds', 'vip_max_per_viewer',
                 'vip_cooldown_seconds')
SETTINGS_ENUMS = {'music_service': ('apple_music', 'spotify', 'other'),
                  'explicit_policy': ('unset', 'allow', 'no_explicit', 'clean_only', 'other')}
# Settings that are text: only whether one is set is told, never what it is.
SETTINGS_PRESENCE = {'twitch_client_id_set': 'twitch_client_id', 'spotify_client_id_set': 'spotify_client_id',
                     'channel_points_reward_set': 'channel_points_reward_id'}
SETTINGS_LIST_COUNTS = {'spotify_undeleted_sign_ins_count': 'spotify_undeleted_sign_ins',
                        'twitch_undeleted_logins_count': 'twitch_undeleted_logins'}
PREFS_BOOLS = ('animated_artwork', 'compact_animation', 'artwork_notice_seen', 'mini_on_top', 'micro_on_top')
PREFS_ENUMS = {'motion_quality': ('smart', 'balanced', 'maximum', 'other'),
               'motion_when_paused': ('freeze', 'loop', 'other'),
               'atmosphere': ('off', 'static', 'subtle', 'cinematic', 'fluid', 'other'),
               'listen_atmosphere': ('off', 'static', 'subtle', 'cinematic', 'fluid', 'other'),
               'listen_layout': ('editorial', 'centered', 'other'),
               'reduce_motion': ('system', 'on', 'off', 'other')}
PREFS_INTS = ('motion_cache_mb',)
# Local export: four of its switches, and nothing else about it (never the folder).
EXPORT_BOOLS = ('export_enabled', 'export_rights_confirmed', 'export_progress', 'export_requesters')

_SETTING_INT = Int(-1, 10 ** 6)
_COUNT = Int(0, 10 ** 9)

APP_SPEC = Section((('version', Token(_VERSION, 32)), ('build', Token(r'^(unknown|[0-9a-f]{7,40})$', 40)),
                    ('frozen', Bool()), ('python', Token(_VERSION, 16))))
PLATFORM_SPEC = Section((
    ('os', Enum(('windows', 'macos', 'linux', 'other'))),
    ('os_release', Null(Int(0, 999))),
    ('os_build', Null(Int(0, 10 ** 6))),
    ('arch', Enum(('x64', 'arm64', 'x86', 'other'))),
    ('qt', Token(_VERSION, 16)),
    ('pyside', Token(_VERSION, 16)),
    ('screens', Int(0, 32)),
    ('scale_factors', ListOf(Num(0.1, 16.0), 8)),
))
PROVIDERS_SPEC = Section((
    ('active', Enum(PROVIDERS)),
    ('spotify', Obj((('set_up', Bool()), ('connection', Enum(SPOTIFY_CONNECTION)), ('active', Bool()),
                     ('remembers_sign_in', Bool())))),
    ('twitch', Obj((('chat', Enum(TWITCH_CHAT)), ('client_id_set', Bool()), ('login_saved', Bool())))),
    ('delivery', Obj((('connection', Enum(PROVIDER_CONNECTION)), ('device', Enum(DEVICE_STATES)),
                      ('last_problem', Enum(PROBLEMS)), ('paused', Bool()),
                      ('operations_succeeded', Counts(OPERATIONS))))),
))
SETTINGS_SPEC = Section(tuple((k, Bool()) for k in SETTINGS_BOOLS)
                        + tuple((k, _SETTING_INT) for k in SETTINGS_INTS)
                        + tuple((k, Enum(v)) for k, v in SETTINGS_ENUMS.items())
                        + tuple((k, Bool()) for k in SETTINGS_PRESENCE)
                        + tuple((k, _COUNT) for k in SETTINGS_LIST_COUNTS))
APPEARANCE_SPEC = Section(tuple((k, Bool()) for k in PREFS_BOOLS)
                          + tuple((k, Enum(v)) for k, v in PREFS_ENUMS.items())
                          + tuple((k, Int(0, 10 ** 6)) for k in PREFS_INTS))
LOCAL_EXPORT_SPEC = Section(tuple((k, Bool()) for k in EXPORT_BOOLS))
REQUEST_GROUP = Obj((('provider', Enum(PROVIDERS)), ('status', Enum(REQUEST_STATUS)),
                     ('phase', Enum(REQUEST_PHASE)), ('outcome', Enum(REQUEST_OUTCOME)), ('count', _COUNT)))
REQUESTS_SPEC = Section((('total', _COUNT), ('by_state', ListOf(REQUEST_GROUP, 400)),
                         ('attempts', Counts(BUCKETS)), ('checks', Counts(BUCKETS))))
POINTS_SPEC = Section((('ledger_present', Bool()), ('total', _COUNT), ('by_points', Counts(POINTS_STATES)),
                       ('by_intake', Counts(INTAKE_STATES)), ('outbox', Counts(OUTBOX_STATES)),
                       ('writes', Counts(BUCKETS))))
ERROR_ITEM = Obj((('code', Token(_CODE, 190)), ('first_at', Token(_TIMESTAMP, 20)),
                  ('last_at', Token(_TIMESTAMP, 20)), ('count', _COUNT)))
ERRORS_SPEC = Section((('recent', ListOf(ERROR_ITEM, MAX_RECENT_ERRORS)), ('dropped', _COUNT)))
DIAGNOSTICS_SPEC = Section((
    ('timings', Obj(tuple((name, Null(Num(0, 10 ** 6))) for name in TIMINGS))),
    ('last_inspection', Obj((('elements_visited', Null(_COUNT)), ('controls_recorded', Null(_COUNT)),
                             ('timed_out', Null(Bool())), ('max_elements_reached', Null(Bool()))))),
    ('inspection_reports_kept', _COUNT),
    ('inspection_keep_cap', _COUNT),
    ('other_reports', _COUNT),
    ('uptime_seconds', Null(_COUNT)),
))

SECTIONS = (('app', APP_SPEC), ('platform', PLATFORM_SPEC), ('providers', PROVIDERS_SPEC),
            ('settings', SETTINGS_SPEC), ('appearance', APPEARANCE_SPEC), ('local_export', LOCAL_EXPORT_SPEC),
            ('requests', REQUESTS_SPEC), ('channel_points', POINTS_SPEC), ('errors', ERRORS_SPEC),
            ('diagnostics', DIAGNOSTICS_SPEC))
PAYLOAD_SPEC = Obj((('schema_version', Int(SCHEMA_VERSION, SCHEMA_VERSION)), ('kind', Enum((BUNDLE_KIND,))),
                    ('created_at_utc', Token(_TIMESTAMP, 20))) + SECTIONS)


def schema_document() -> dict:
    doc = json_schema(PAYLOAD_SPEC)
    doc = {'$schema': 'https://json-schema.org/draft/2020-12/schema',
           'title': 'Spindle support bundle: support.json', 'x-schema-version': SCHEMA_VERSION, **doc}
    return doc


# ================================================================== error codes and timings

def _utc_stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


_IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
_FUNC = re.compile(r'[A-Za-z_<][A-Za-z0-9_<>]{0,63}')
_MODULE = re.compile(r'spindle(\.[A-Za-z_][A-Za-z0-9_]{0,40}){0,6}')


def error_code(exc_type, exc=None, tb=None) -> str:
    """A sanitized code for an exception: its class name and where in Spindle's code it happened,
    e.g. ``KeyError@spindle.gui.now:refresh:412``. Never the message, never a path, never a value:
    the class name and identifiers come from the code itself and are checked character by character.
    Outside Spindle's modules the place is ``external``."""
    name = getattr(exc_type, '__name__', '')
    name = name if isinstance(name, str) and _IDENT.fullmatch(name) else 'Exception'
    where = 'external'
    while tb is not None:
        frame = tb.tb_frame
        module = frame.f_globals.get('__name__', '')
        if isinstance(module, str) and _MODULE.fullmatch(module):
            func = frame.f_code.co_name
            func = func if isinstance(func, str) and _FUNC.fullmatch(func) else 'unknown'
            where = f'{module}:{func}:{int(tb.tb_lineno)}'
        tb = tb.tb_next
    code = f'{name}@{where}'
    return code if CODE_RE.fullmatch(code) and len(code) <= 190 else name


class RecentErrors:
    """The newest error codes this run, each with when it first and last happened and how often.
    Codes only: nothing else can be recorded. Bounded; the oldest code goes first."""

    def __init__(self, limit: int = MAX_RECENT_ERRORS):
        self._limit = limit
        self._lock = threading.Lock()
        self._items: OrderedDict[str, list] = OrderedDict()
        self.dropped = 0

    def record(self, code: str, when: datetime | None = None) -> str:
        if not isinstance(code, str) or len(code) > 190 or not CODE_RE.fullmatch(code):
            code = 'invalid_code'
        stamp = _utc_stamp(when)
        with self._lock:
            item = self._items.pop(code, None)
            if item is None:
                item = [stamp, stamp, 0]
            item[1] = stamp
            item[2] += 1
            self._items[code] = item
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
                self.dropped += 1
        return code

    def snapshot(self) -> list:
        with self._lock:
            return [{'code': code, 'first_at': first, 'last_at': last, 'count': count}
                    for code, (first, last, count) in reversed(self._items.items())]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.dropped = 0


RECENT_ERRORS = RecentErrors()


def record_error(code: str) -> str:
    """Remember an error code (see error_code) for the next support bundle. Returns the code kept."""
    return RECENT_ERRORS.record(code)


def record_exception(exc: BaseException, place: str = '') -> str:
    """Remember a handled exception by its class and place only (``place`` is a short code word)."""
    code = error_code(type(exc), exc, exc.__traceback__)
    if code.endswith('@external') and place and _IDENT.fullmatch(place.replace('.', '_')):
        code = code.split('@', 1)[0] + '@' + place
    return record_error(code)


_timings: dict = {}
_inspection: dict = {'elements_visited': None, 'controls_recorded': None, 'timed_out': None,
                     'max_elements_reached': None}
_state_lock = threading.Lock()


def record_timing(name: str, seconds: float) -> None:
    if name in TIMINGS and isinstance(seconds, (int, float)) and 0 <= seconds < 10 ** 6:
        with _state_lock:
            _timings[name] = round(float(seconds), 3)


def record_inspection(report) -> None:
    """Keep the numbers of an Apple Music inspection (how long, how much it read), never the report."""
    counts = report.get('counts') if isinstance(report, dict) else None
    if not isinstance(counts, dict):
        return
    seconds = counts.get('seconds')
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
        record_timing('last_inspection_seconds', seconds)
    with _state_lock:
        for key in ('elements_visited', 'controls_recorded'):
            value = counts.get(key)
            _inspection[key] = value if type(value) is int and 0 <= value <= 10 ** 9 else None
        for key in ('timed_out', 'max_elements_reached'):
            value = counts.get(key)
            _inspection[key] = value if type(value) is bool else None


def reset_recorded_state() -> None:
    """Forget recorded codes and timings (tests)."""
    RECENT_ERRORS.clear()
    with _state_lock:
        _timings.clear()
        for key in _inspection:
            _inspection[key] = None


# ================================================================== collecting

def _pick(value, allowed: tuple, empty: str | None = None) -> str:
    if value == '' and empty is not None:
        return empty
    return value if isinstance(value, str) and value in allowed else 'other'


def _int(value, lo=-1, hi=10 ** 6) -> int:
    if type(value) is not int:
        return lo
    return max(lo, min(hi, value))


def _bucket(n) -> str:
    n = n if type(n) is int else 0
    return BUCKETS[min(max(n, 0), 3)]


def _version(value) -> str:
    value = str(value or '')
    return value if re.fullmatch(_VERSION, value) and len(value) <= 16 else '0'


def collect_app() -> dict:
    from . import __version__
    try:
        from . import _build    # baked by a release build: BUILD_SHA = '<git sha>'
        build = getattr(_build, 'BUILD_SHA', '')
    except ImportError:
        build = ''
    build = build.lower() if isinstance(build, str) and re.fullmatch(r'[0-9a-fA-F]{7,40}', build) else 'unknown'
    version = __version__ if re.fullmatch(_VERSION, __version__ or '') else '0'
    return {'available': True, 'version': version, 'build': build, 'frozen': bool(getattr(sys, 'frozen', False)),
            'python': _version(platform.python_version())}


def collect_platform() -> dict:
    system = {'Windows': 'windows', 'Darwin': 'macos', 'Linux': 'linux'}.get(platform.system(), 'other')
    release = re.match(r'\d{1,3}', platform.release() or '')
    build = None
    if hasattr(sys, 'getwindowsversion'):
        build = _int(sys.getwindowsversion().build, 0, 10 ** 6)
    machine = (platform.machine() or '').lower()
    arch = {'amd64': 'x64', 'x86_64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64', 'x86': 'x86',
            'i386': 'x86', 'i686': 'x86'}.get(machine, 'other')
    import PySide6
    from PySide6.QtCore import qVersion
    screens, scales = 0, []
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is not None:
        found = QGuiApplication.screens()
        screens = min(len(found), 32)
        scales = [round(min(max(float(s.devicePixelRatio()), 0.1), 16.0), 2) for s in found[:8]]
    return {'available': True, 'os': system, 'os_release': int(release.group()) if release else None,
            'os_build': build, 'arch': arch, 'qt': _version(qVersion()), 'pyside': _version(PySide6.__version__),
            'screens': screens, 'scale_factors': scales}


def collect_providers(ctx) -> dict:
    session = ctx.provider_session
    active = _pick(getattr(session, 'name', ''), PROVIDERS)
    music = getattr(ctx, 'music', None)
    spotify = {'set_up': False, 'connection': 'not_set_up', 'active': False, 'remembers_sign_in': False}
    if music is not None:
        state = music.state()
        spotify = {'set_up': bool(state.set_up), 'connection': _pick(state.connection, SPOTIFY_CONNECTION),
                   'active': bool(state.active), 'remembers_sign_in': bool(state.remembers)}
    settings = ctx.settings
    twitch = {'chat': _pick(getattr(ctx, 'twitch_state', ''), TWITCH_CHAT),
              'client_id_set': bool(str(getattr(settings, 'twitch_client_id', '') or '').strip()),
              'login_saved': bool(ctx.twitch_has_login()) if hasattr(ctx, 'twitch_has_login') else False}
    health = ctx.auto_queue.health() if getattr(ctx, 'auto_queue', None) is not None else {}
    from .gui.provider_health import connection_state
    connection = connection_state(session.provider)        # 'unknown' for a provider with no sign-in (Apple Music)
    succeeded = health.get('last_success') if isinstance(health.get('last_success'), dict) else {}
    delivery = {'connection': _pick(connection, PROVIDER_CONNECTION),
                'device': _pick(health.get('device', 'unknown'), DEVICE_STATES),
                'last_problem': _pick(health.get('last_problem', ''), PROBLEMS, empty='none'),
                'paused': bool(isinstance(health.get('paused_for'), (int, float)) and health['paused_for'] > 0),
                'operations_succeeded': {op: 1 for op in OPERATIONS if succeeded.get(op)}}
    return {'available': True, 'active': active, 'spotify': spotify, 'twitch': twitch, 'delivery': delivery}


def collect_settings(settings) -> dict:
    out = {'available': True}
    for key in SETTINGS_BOOLS:
        out[key] = getattr(settings, key, False) is True
    for key in SETTINGS_INTS:
        out[key] = _int(getattr(settings, key, -1))
    out['music_service'] = _pick(getattr(settings, 'music_service', ''), SETTINGS_ENUMS['music_service'])
    out['explicit_policy'] = _pick(getattr(settings, 'explicit_policy', ''), SETTINGS_ENUMS['explicit_policy'],
                                   empty='unset')
    for key, source in SETTINGS_PRESENCE.items():
        out[key] = bool(str(getattr(settings, source, '') or '').strip())
    for key, source in SETTINGS_LIST_COUNTS.items():
        value = getattr(settings, source, [])
        out[key] = min(len(value), 10 ** 9) if isinstance(value, list) else 0
    return out


def collect_appearance(prefs) -> dict:
    out = {'available': True}
    for key in PREFS_BOOLS:
        out[key] = getattr(prefs, key, False) is True
    for key, allowed in PREFS_ENUMS.items():
        out[key] = _pick(getattr(prefs, key, ''), allowed)
    for key in PREFS_INTS:
        out[key] = _int(getattr(prefs, key, 0), 0, 10 ** 6)
    return out


def collect_local_export(prefs) -> dict:
    """The export switches exactly as they are: nothing is turned into a yes or no here, so one that is
    not a real boolean fails the check in _section and the whole section is left out."""
    return {'available': True, **{key: getattr(prefs, key) for key in EXPORT_BOOLS}}


def collect_requests(store) -> dict:
    """Counts only: how many requests are in each state, and how many writes and checks they took.
    Grouped in SQL by state columns; no row is ever read whole."""
    with store.lock:
        groups = store.conn.execute(
            'SELECT provider, status, delivery_phase, delivery_outcome, COUNT(*) FROM song_requests '
            'GROUP BY provider, status, delivery_phase, delivery_outcome').fetchall()
        attempts = store.conn.execute(
            'SELECT MIN(MAX(attempts, 0), 3), COUNT(*) FROM song_requests GROUP BY 1').fetchall()
        checks = store.conn.execute(
            'SELECT MIN(MAX(checks, 0), 3), COUNT(*) FROM song_requests GROUP BY 1').fetchall()
    merged: dict = {}
    for provider, status, phase, outcome, count in groups:
        key = (_pick(provider, PROVIDERS), _pick(status, REQUEST_STATUS), _pick(phase, REQUEST_PHASE, empty='none'),
               _pick(outcome, REQUEST_OUTCOME, empty='none'))
        merged[key] = merged.get(key, 0) + int(count)
    by_state = [{'provider': p, 'status': s, 'phase': ph, 'outcome': o, 'count': n}
                for (p, s, ph, o), n in sorted(merged.items())][:400]

    def buckets(rows):
        out = {}
        for n, count in rows:
            key = _bucket(n)
            out[key] = out.get(key, 0) + int(count)
        return out
    return {'available': True, 'total': sum(merged.values()), 'by_state': by_state,
            'attempts': buckets(attempts), 'checks': buckets(checks)}


def collect_channel_points(store) -> dict:
    with store.lock:
        present = store.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reward_redemptions'").fetchone() is not None
        if not present:
            return {'available': True, 'ledger_present': False, 'total': 0, 'by_points': {}, 'by_intake': {},
                    'outbox': {}, 'writes': {}}
        points = store.conn.execute('SELECT points, COUNT(*) FROM reward_redemptions GROUP BY points').fetchall()
        intake = store.conn.execute('SELECT intake, COUNT(*) FROM reward_redemptions GROUP BY intake').fetchall()
        writes = store.conn.execute(
            'SELECT MIN(MAX(writes, 0), 3), COUNT(*) FROM reward_redemptions GROUP BY 1').fetchall()

    def tally(rows, allowed):
        out = {}
        for value, count in rows:
            key = _pick(value, allowed)
            out[key] = out.get(key, 0) + int(count)
        return out
    by_points = tally(points, POINTS_STATES)
    wrote = {}
    for n, count in writes:
        wrote[_bucket(n)] = wrote.get(_bucket(n), 0) + int(count)
    return {'available': True, 'ledger_present': True, 'total': sum(by_points.values()), 'by_points': by_points,
            'by_intake': tally(intake, INTAKE_STATES),
            'outbox': {k: v for k, v in by_points.items() if k in OUTBOX_STATES}, 'writes': wrote}


def collect_errors() -> dict:
    return {'available': True, 'recent': RECENT_ERRORS.snapshot()[:MAX_RECENT_ERRORS],
            'dropped': min(RECENT_ERRORS.dropped, 10 ** 9)}


def _diagnostics_counts(folder: Path | None) -> tuple:
    """How many Inspect Apple Music reports are kept, and how many other reports (names only)."""
    if folder is None or not folder.is_dir():
        return 0, 0
    from .ui import _INSPECTION_NAME
    inspections = others = 0
    for n, entry in enumerate(os.scandir(folder)):
        if n >= 100_000:
            break
        if entry.is_file():
            if _INSPECTION_NAME.fullmatch(entry.name):
                inspections += 1
            else:
                others += 1
    return inspections, others


def collect_diagnostics(ctx, folder: Path | None) -> dict:
    from .ui import INSPECT_KEEP
    with _state_lock:
        timings = {name: _timings.get(name) for name in TIMINGS}
        inspection = dict(_inspection)
    kept, others = _diagnostics_counts(folder)
    uptime = None
    started = getattr(ctx, 'session_start', None) if ctx is not None else None
    if isinstance(started, datetime):
        uptime = _int(int((datetime.now(timezone.utc) - started).total_seconds()), 0, 10 ** 9)
    return {'available': True, 'timings': timings, 'last_inspection': inspection,
            'inspection_reports_kept': kept, 'inspection_keep_cap': INSPECT_KEEP, 'other_reports': others,
            'uptime_seconds': uptime}


def _section(name: str, spec, make) -> dict:
    """One section, checked against its spec. If collecting it fails (a closed database, a window
    being torn down after a crash) or what it made does not fit the allowlist, the section is left
    out as ``{"available": false}`` and the failure is recorded as an error code: the rest of the
    bundle is still useful, and nothing unchecked is ever written."""
    try:
        return conform(make(), spec, name)
    except Exception as exc:           # noqa: BLE001 - recorded, and the section is withheld
        record_error(f'{type(exc).__name__}@support.collect.{name}'
                     if _IDENT.fullmatch(type(exc).__name__) else f'Exception@support.collect.{name}')
        return {'available': False}


def collect(ctx=None, *, diagnostics_folder: Path | None = None, now: datetime | None = None) -> dict:
    """Everything the bundle holds, from the window (``ctx``) or, with None (Spindle failed while
    starting), only what does not need it. Every value is checked against PAYLOAD_SPEC."""
    started = time.perf_counter()
    if diagnostics_folder is None and ctx is not None:
        from .settings import data_dir
        diagnostics_folder = data_dir() / 'diagnostics'
    unavailable = {'available': False}
    payload = {'schema_version': SCHEMA_VERSION, 'kind': BUNDLE_KIND, 'created_at_utc': _utc_stamp(now)}
    payload['app'] = _section('app', APP_SPEC, collect_app)
    payload['platform'] = _section('platform', PLATFORM_SPEC, collect_platform)
    if ctx is not None:
        payload['providers'] = _section('providers', PROVIDERS_SPEC, lambda: collect_providers(ctx))
        payload['settings'] = _section('settings', SETTINGS_SPEC, lambda: collect_settings(ctx.settings))
        payload['appearance'] = _section('appearance', APPEARANCE_SPEC, lambda: collect_appearance(ctx.prefs))
        payload['local_export'] = _section('local_export', LOCAL_EXPORT_SPEC, lambda: collect_local_export(ctx.prefs))
        payload['requests'] = _section('requests', REQUESTS_SPEC, lambda: collect_requests(ctx.store))
        payload['channel_points'] = _section('channel_points', POINTS_SPEC, lambda: collect_channel_points(ctx.store))
    else:
        for name in ('providers', 'settings', 'appearance', 'local_export', 'requests', 'channel_points'):
            payload[name] = dict(unavailable)
    record_timing('last_bundle_collect_seconds', time.perf_counter() - started)
    payload['diagnostics'] = _section('diagnostics', DIAGNOSTICS_SPEC,
                                      lambda: collect_diagnostics(ctx, diagnostics_folder))
    # Errors last, so a section that could not be collected is listed among them.
    payload['errors'] = _section('errors', ERRORS_SPEC, collect_errors)
    ordered = {name: payload[name] for name, _s in PAYLOAD_SPEC.fields}
    return conform(ordered, PAYLOAD_SPEC)


def dumps(payload: dict) -> str:
    """support.json's text: the checked payload, pretty-printed (ASCII only)."""
    conform(payload, PAYLOAD_SPEC)
    return json.dumps(payload, indent=2, ensure_ascii=True)


# ================================================================== the archive

README_TEXT = """Spindle support bundle

You saved this file yourself. Spindle never sends it anywhere: attach it to a message only if you
want to.

support.json  facts about this Spindle: version and build, Windows and Qt versions, connection
              states, settings switches and numbers, four local export switches (on or off),
              counts of requests and Channel Points redemptions by state, recent error codes and
              diagnostic timings.
schema.json   the exact shape of support.json: every value is a yes/no, a number, a word from a
              fixed list, or a short code.
comment.txt   only if you wrote a comment: your own words, as you wrote them.
manifest.json the files in this bundle with their sizes and SHA-256 checksums.

Never included: song titles, artists, links or covers; viewer names or IDs; Twitch or Spotify
IDs, Client IDs, sign-ins or tokens; the request database or its backups; logs, error messages
and Inspect Apple Music reports; file paths; PC, user, network or device names.
"""


def clean_comment(comment: str | None) -> str:
    """The streamer's optional comment, kept as written, but bounded and without control characters."""
    if not comment:
        return ''
    text = ''.join(ch for ch in str(comment) if ch in '\n\t' or ord(ch) >= 32)
    return text.strip()[:MAX_COMMENT_CHARS]


def build_archive(payload: dict, comment: str = '') -> bytes:
    """The zip's bytes, built in memory. Raises BundleError('too_large') past the size bounds."""
    created = payload.get('created_at_utc', _utc_stamp())
    stamp = datetime.strptime(created, '%Y-%m-%dT%H:%M:%SZ').timetuple()[:6]
    entries = [(SUPPORT_FILE, dumps(payload)),
               (SCHEMA_FILE, json.dumps(schema_document(), indent=2, ensure_ascii=True)),
               (README_FILE, README_TEXT)]
    comment = clean_comment(comment)
    if comment:
        entries.append((COMMENT_FILE, comment + '\n'))
    files = []
    blobs = []
    for name, value in entries:
        data = value.encode('utf-8')
        if len(data) > MAX_ENTRY_BYTES:
            raise BundleError('too_large', 'The support bundle came out larger than expected, so it was not saved.')
        blobs.append((name, data))
        files.append({'name': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    manifest = {'schema_version': SCHEMA_VERSION, 'kind': BUNDLE_KIND, 'created_at_utc': created,
                'app_version': payload['app'].get('version', '0') if payload['app'].get('available') else '0',
                'includes_comment': bool(comment), 'files': files,
                'note': 'Saved on this PC by its user. Spindle never sends support bundles anywhere.'}
    blobs.append((MANIFEST_FILE, json.dumps(manifest, indent=2, ensure_ascii=True).encode('utf-8')))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in blobs:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    data = buffer.getvalue()
    if len(data) > MAX_ARCHIVE_BYTES:
        raise BundleError('too_large', 'The support bundle came out larger than expected, so it was not saved.')
    return data


def default_file_name(now: datetime | None = None) -> str:
    return FILE_PREFIX + (now or datetime.now()).strftime('%Y%m%d-%H%M%S') + '.zip'


def default_folder() -> Path:
    """Documents if there is one, else the Desktop, else the home folder: never Spindle's own folder."""
    home = Path.home()
    for candidate in (home / 'Documents', home / 'Desktop', home):
        if candidate.is_dir() and not inside_profile(candidate):
            return candidate
    return home


def inside_profile(path: Path) -> bool:
    """True for anywhere inside Spindle's own data folder (settings, the request database, backups)."""
    root = os.environ.get('LOCALAPPDATA')     # as settings.data_dir(), without creating the folder
    profile = (Path(root) / 'Spindle') if root else Path.home() / '.spindle'
    try:
        target = Path(path).resolve()
        live = profile.resolve()
    except OSError:
        return True
    return target == live or live in target.parents


def _failure(exc: OSError) -> BundleError:
    if isinstance(exc, FileNotFoundError):
        return BundleError('folder_missing', 'Spindle could not save the support bundle: that folder no longer '
                                             'exists. Nothing was saved. Choose another folder.')
    if isinstance(exc, (PermissionError, IsADirectoryError)):
        return BundleError('not_allowed', 'Spindle could not save the support bundle there: Windows did not allow '
                                          'it. Nothing was saved. Choose another folder, such as Documents.')
    if getattr(exc, 'errno', None) == errno.ENOSPC:
        return BundleError('disk_full', 'Spindle could not save the support bundle: the drive is full. Nothing was '
                                        'saved. Free some space or choose another drive.')
    return BundleError('write_failed', 'Spindle could not save the support bundle there. Nothing was saved. '
                                       'Choose another folder.')


def _in_the_way(path: Path) -> str:
    """What stops ``path`` from being replaced: 'folder', 'read_only', 'held' (another program has it open)
    or '' when nothing is there yet. Only the last two can clear on their own."""
    try:
        st = os.lstat(path)
    except OSError:
        return ''
    if stat.S_ISDIR(st.st_mode):
        return 'folder'
    if getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_READONLY', 1):
        return 'read_only'
    return 'held'


def _replace_failure(path: Path) -> BundleError:
    words = {'folder': 'a folder with that name is already there. Nothing was saved. Choose another name.',
             'read_only': 'the file already there is read-only. Nothing was saved. Choose another name.',
             'held': 'another program has that file open. Nothing was saved, and the file already there is '
                     'unchanged. Close it there, or save under another name.',
             '': 'another program, such as a virus scan, kept the new file open. Nothing was saved. Try again, '
                 'or choose another folder.'}
    return BundleError('not_allowed', 'Spindle could not save the support bundle: ' + words[_in_the_way(path)])


def _check_place(path: Path, completed: bool) -> None:
    """May ``path`` be written? Asked first, and again just before every try to put the file in place."""
    if inside_profile(path):
        raise BundleError('inside_profile', "Support bundles are not saved in Spindle's own data folder. Nothing "
                                            'was saved. Choose another folder, such as Documents.')
    if completed and os.path.lexists(path):
        raise BundleError('name_taken', 'A .zip file with that name is already there. Nothing was saved. Choose '
                                        'another name, or pick that file itself to replace it.')


def _put_in_place(tmp: str, path: Path, completed: bool, sleep, stopped) -> None:
    """Swap the finished temporary file in. Only a refusal (PermissionError) is tried again, and only when
    what caused it can go away by itself; the file already there stays whole until the swap works."""
    for wait in (*REPLACE_WAITS, None):
        if stopped():
            raise BundleError('stopped', 'Saving was stopped. Nothing was saved.')
        _check_place(path, completed)
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if wait is None or _in_the_way(path) in ('folder', 'read_only'):
                raise _replace_failure(path) from None
        sleep(wait)


def write_bundle(destination, payload: dict, comment: str = '', *, sleep=time.sleep, stopped=lambda: False) -> Path:
    """Save the bundle at ``destination`` (a .zip path the streamer chose) and return it.

    Refuses Spindle's own folder. Writes a temporary file beside the destination, flushes it, then
    replaces the destination in one step; on any failure the temporary file is removed and a
    BundleError says what happened, so a half-written bundle is never left behind. It may wait for
    a held file (REPLACE_WAITS), so the interface calls it from a worker thread; ``stopped`` is asked
    before each try, and once it says yes nothing is saved."""
    path = Path(destination)
    completed = path.suffix.lower() != '.zip'       # the Save dialog asked about the name without it
    if completed:
        path = path.with_name(path.name + '.zip')
    _check_place(path, completed)
    data = build_archive(payload, comment)
    if not path.parent.is_dir():
        raise _failure(FileNotFoundError())
    tmp = None
    try:
        fd, tmp = create_temp(path.parent, '.' + FILE_PREFIX, '.partial')
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _put_in_place(tmp, path, completed, sleep, stopped)
        tmp = None
    except BundleError as error:
        if error.kind != 'stopped':
            record_error(f'{error.kind}@support.write')
        raise
    except OSError as exc:
        error = _failure(exc)
        record_error(f'{error.kind}@support.write')
        raise error from None
    finally:
        if tmp is not None and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                record_error('cleanup_failed@support.write')
    return path


def verify_archive(data: bytes) -> dict:
    """Read a bundle back and check its manifest's sizes and checksums. Returns the manifest."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read(MANIFEST_FILE))
        listed = {f['name'] for f in manifest['files']}
        if set(archive.namelist()) != listed | {MANIFEST_FILE}:
            raise ValueError('the bundle holds files its manifest does not list')
        for item in manifest['files']:
            blob = archive.read(item['name'])
            if len(blob) != item['bytes'] or hashlib.sha256(blob).hexdigest() != item['sha256']:
                raise ValueError(f"{item['name']} does not match the manifest")
    return manifest
