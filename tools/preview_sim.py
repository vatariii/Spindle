"""The simulated world behind the developer preview (tools/provider_preview.py).

Everything here is invented and local: songs, covers, chat, a simulated Apple Music player and
an append-only synthetic provider. Nothing reaches the network, Twitch, Apple Music, any music
service or any account. The real Spindle store, request engine, delivery worker, provider
runtime and window run on top of it, unchanged.

Import this module only after LOCALAPPDATA points at a throwaway folder (the preview does that
first); it refuses to load in a packaged build.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

if getattr(sys, 'frozen', False):
    raise ImportError('The development preview never runs in a packaged build.')

from spindle.catalog import CatalogError
from spindle.models import Track
from spindle.native_queue import Delivery, played_track_match
from spindle.providers.contracts import (Availability, Device, NotSubmitted, Outcome, PlaybackSnapshot,
                                         ProviderError, ProviderTrack, Provenance, Rating, SubmitResult, TrackRef)
from spindle.providers.fake import FakeProvider
from spindle.providers.session import ProviderCatalog, ProviderSession, ensure_usable

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
from synthetic_provider_demo import synthetic_profile  # noqa: E402  (tools/, same folder)

PREVIEW_LABEL = 'Development preview — simulated provider'
PREVIEW_SHORT = 'Preview'

# Songs only the preview adds to the synthetic catalog: no cover, an unknown length, long text.
EXTRA_SONGS = (
    ('syn0009', 'Untitled Sketch', ('Paper Lantern Club',), 'Demos', 0, Rating.UNKNOWN),
    ('syn0010', 'The Long Way Round the Lighthouse (Extended Harbour Mix with the Night Ferry Strings)',
     ('Juniper & Ash', 'Mira Vale', 'The Lanterns Collective'),
     'Coastal Recordings, Volume Two: Songs for Late Departures and Early Arrivals', 412000, Rating.EXPLICIT),
    ('syn0011', 'Weather Vane', ('Oro Lane',), 'Coastal', 176000, Rating.CLEAN),
)
NO_ART = {'synthetic:syn0009', 'apple_music:9100000009'}

# The simulated Apple Music catalog: invented songs with catalog-style numeric IDs. No links, so
# nothing ever opens a real Apple page.
APPLE_SONGS = (
    ('9100000001', 'Amber Tram', 'Sable Rooms', 'City Lights at Low Tide', 214000, 'notExplicit'),
    ('9100000002', 'Porchlight', 'Vale & Harbor', 'Porchlight', 192000, 'notExplicit'),
    ('9100000003', 'Northbound', 'Kite Season', 'Funfair', 236000, 'explicit'),
    ('9100000004', 'Velvet Static', 'North Arcade', 'Signals', 201000, ''),
    ('9100000005', 'Harbour Lights', 'Mira Vale', 'Tidelines', 188000, 'notExplicit'),
    ('9100000006', 'Orchard Hours', 'Juniper & Ash', 'Satellites', 247000, 'notExplicit'),
    ('9100000007', 'Second Ferry', 'The Lanterns', 'Night Ferry', 205000, 'notExplicit'),
    ('9100000009', 'Room Tone', 'Paper Lantern Club', 'Demos', 0, ''),
)

ACCESS_REASONS = {
    'signed_out': 'Not connected. Connect the provider first.',
    'pending': 'Waiting for you to approve access (simulated).',
    'expired': 'Access expired. Reconnect to continue.',
    'denied': 'Permission was refused. Reconnect and approve access.',
}
# The panel's older words for the connection states (FakeProvider's own words on the right).
LEGACY_ACCESS = {'connecting': 'pending', 'refused': 'denied'}
SHOWN_ACCESS = {v: k for k, v in LEGACY_ACCESS.items()}


class PreviewClock:
    """Real time, plus whatever the developer skipped ahead with "Advance clock"."""

    def __init__(self):
        self.offset = 0.0
        self._last = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> float:
        # Strictly increasing, so two reads of the simulated queue taken a moment apart are never
        # stamped with the same time (Windows' monotonic clock ticks in about 16 ms steps; a real
        # provider's answers are always further apart than that).
        with self._lock:
            self._last = max(time.monotonic() + self.offset, self._last + 1e-6)
            return self._last

    def advance(self, seconds: float) -> None:
        self.offset += max(0.0, float(seconds))


# --------------------------------------------------------------------------- synthetic provider

class PreviewProvider(FakeProvider):
    """The synthetic provider, made safe to drive from the panel while the delivery worker runs
    on its own thread, with a connection state, pausable playback and a few more songs."""

    def __init__(self, clock):
        super().__init__(clock=clock)
        self.lock = threading.RLock()
        for native_id, title, artists, album, ms, rating in EXTRA_SONGS:
            ref = TrackRef(self.id, native_id)
            self.catalog[native_id] = ProviderTrack(ref, title, artists, album, ms, rating, Availability.AVAILABLE,
                                                    f'https://example.invalid/track/{native_id}',
                                                    Provenance.SYNTHETIC)
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.connection_state = 'connected'
            self.devices_list = [Device('dev-desk', 'Desk speakers', 'computer', active=True)]
            self.current = self.catalog['syn0002']
            self.upcoming = []
            self.paused = False
            self.started = time.time()
            self.position_ms = 0
            self._faults.clear()

    # Panel controls -------------------------------------------------------------------------
    # The connection is FakeProvider's own (connection() / set_connection()), so the window's
    # diagnostics read the same state the provider refuses with. ``access`` keeps the panel's words.
    @property
    def access(self) -> str:
        return SHOWN_ACCESS.get(self.connection_state, self.connection_state)

    def set_access(self, state: str) -> None:
        with self.lock:
            self.set_connection(LEGACY_ACCESS.get(state, state))

    def set_device(self, state: str) -> None:
        """'active', 'none' (no active device) or 'restricted'."""
        with self.lock:
            self.devices_list = [Device('dev-desk', 'Desk speakers', 'computer', active=state != 'none',
                                        restricted=state == 'restricted')]

    def device_state(self) -> str:
        with self.lock:
            d = self.devices_list[0]
            return 'none' if not d.active else 'restricted' if d.restricted else 'active'

    def play(self, native_id: str | None) -> None:
        with self.lock:
            self.current = self.catalog[native_id] if native_id else None
            self.started = time.time()
            self.position_ms = 0
            self.paused = False

    def toggle_pause(self) -> None:
        with self.lock:
            if self.paused:
                self.started = time.time() - self.position_ms / 1000
                self.paused = False
            else:
                self.position_ms = self.elapsed_ms()
                self.paused = True

    def elapsed_ms(self) -> int:
        with self.lock:
            if self.paused:
                return self.position_ms
            return int((time.time() - self.started) * 1000)

    def fail_next(self, fault):
        with self.lock:
            super().fail_next(fault)

    def external_add(self, native_id):
        with self.lock:
            super().external_add(native_id)

    def advance(self):
        with self.lock:
            super().advance()
            self.started = time.time()
            self.position_ms = 0
            self.paused = False

    # Provider surface -------------------------------------------------------------------------
    def search(self, query, limit=10):
        with self.lock:
            if self.connection_state != 'connected':
                raise ProviderError(ACCESS_REASONS.get(self.connection_state, 'Not connected.'))
            return super().search(query, limit)

    def resolve(self, link):
        with self.lock:
            if self.connection_state != 'connected':
                raise ProviderError(ACCESS_REASONS.get(self.connection_state, 'Not connected.'))
            return super().resolve(link)

    def playback(self):
        """The worker's read: refused without a connection, and it takes an armed read fault
        (a rate limit, or a failed read)."""
        with self.lock:
            if self.connection_state != 'connected':
                raise ProviderError(ACCESS_REASONS.get(self.connection_state, 'Not connected.'))
            self._read_fault(('read_rate_limited', 'read_failed'))
            return self.peek()

    def peek(self):
        """What the simulated player is doing, for the preview's own media monitor. It never takes a
        fault meant for the worker's reads."""
        with self.lock:
            if self.connection_state != 'connected':
                return None
            active = next((d for d in self.devices_list if d.active), None)
            if active is None:
                return None
            playing = self.current is not None and not self.paused
            return PlaybackSnapshot(self.id, self.clock(), self.current, playing, self.elapsed_ms(), active)

    def devices(self):
        with self.lock:
            return super().devices()

    def queue(self):
        with self.lock:
            return super().queue()          # refuses without a connection; takes armed read faults

    def submit(self, ref, capability):
        with self.lock:
            # Without a connection FakeProvider refuses before sending (NOT_SENT, 'signed_out' or
            # 'access_expired'): provably nothing was added. A restricted device is refused too.
            return super().submit(ref, capability)


# --------------------------------------------------------------------------- simulated Apple Music

class PreviewAppleCatalog:
    """Apple Music search with invented songs only (never Apple's catalog)."""

    def __init__(self):
        self.songs = {sid: Track(title, artist, album, ms, sid, '', explicitness=rating)
                      for sid, title, artist, album, ms, rating in APPLE_SONGS}

    def search(self, query: str) -> list:
        words = query.lower().split()
        return [t for t in self.songs.values() if words and all(w in f'{t.title} {t.artist}'.lower() for w in words)]

    def best(self, query: str, prefer_clean: bool = False) -> Track:
        found = self.search(query)
        if not found:
            raise CatalogError('I could not find that song. Try including the artist or pasting a song link.')
        return found[0]


class PreviewAppleBridge:
    """Stands in for the Apple Music app: Play Next into its own Playing Next list, read-only checks,
    and a player that advances when told. Gives Delivery results exactly like the real bridge."""

    allow_focus_handoff = False
    protect_foreground = True
    background_alpha = False

    def __init__(self, catalog: PreviewAppleCatalog):
        self.catalog = catalog
        self.lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.playing_next: list = []
            self.library = [t for t in self.catalog.songs.values() if t.track_id in ('9100000005', '9100000006',
                                                                                    '9100000007')]
            self.current = self.catalog.songs['9100000002']
            self.paused = False
            self.started = time.time()
            self.position_ms = 0
            self.faults: list = []
            self.adds = 0

    def fail_next(self, fault: str) -> None:
        """'lost' (added, answer lost) or 'missing' (Apple Music could not find it)."""
        with self.lock:
            self.faults.append(fault)

    def enqueue(self, track, first_request: bool = False) -> Delivery:
        with self.lock:
            fault = self.faults.pop(0) if self.faults else ''
            if fault == 'missing':
                return Delivery(False, 'Apple Music showed no exact match for this song.', permanent=True)
            self.adds += 1
            self.playing_next.append(track)
            if fault == 'lost':
                return Delivery(False, 'Apple Music did not answer after Add to Queue.', uncertain=True)
            return Delivery(True, 'Seen in Playing Next.')

    def check_present(self, track) -> Delivery:
        with self.lock:
            present = any(played_track_match(t.title, t.artist, track) for t in self.playing_next)
            return Delivery(present, 'Seen in Playing Next.' if present else 'Not in Playing Next.')

    def diagnose(self) -> dict:
        return {'simulated': True, 'note': 'The development preview has no Apple Music controls to inspect.'}

    def shutdown(self) -> None:
        pass

    def play(self, track_id: str | None) -> None:
        with self.lock:
            self.current = self.catalog.songs.get(track_id) if track_id else None
            self.started, self.position_ms, self.paused = time.time(), 0, False

    def advance(self) -> None:
        with self.lock:
            if self.playing_next:
                self.current = self.playing_next.pop(0)
            elif self.library:
                self.current = self.library.pop(0)
                self.library.append(self.current)
            else:
                self.current = None
            self.started, self.position_ms, self.paused = time.time(), 0, False

    def toggle_pause(self) -> None:
        with self.lock:
            if self.paused:
                self.started = time.time() - self.position_ms / 1000
                self.paused = False
            else:
                self.position_ms = self.elapsed_ms()
                self.paused = True

    def elapsed_ms(self) -> int:
        with self.lock:
            return self.position_ms if self.paused else int((time.time() - self.started) * 1000)


# --------------------------------------------------------------------------- invented covers

# Cover families: each album gets one, so the window's album colours change from song to song.
# Built around the brand's obsidian, ivory and copper with one hue each.
COVER_FAMILIES = (
    ((38, 52, 74), (224, 174, 141), (244, 239, 230)),     # harbour blue, copper, ivory
    ((74, 40, 58), (233, 160, 120), (250, 226, 200)),     # plum, apricot
    ((30, 62, 56), (174, 214, 180), (230, 240, 222)),     # deep sage
    ((56, 44, 96), (185, 165, 239), (238, 232, 250)),     # indigo, lavender
    ((88, 52, 30), (240, 196, 124), (252, 236, 206)),     # ember, honey
    ((20, 19, 24), (224, 174, 141), (244, 239, 230)),     # obsidian, copper
)


class CoverArt:
    """Draws invented covers for provider-scoped keys ('synthetic:syn0001', 'apple_music:9100000001').
    Gradients and simple shapes only: never real artwork, never fetched. Keys listed in NO_ART
    have no cover, so the window's own placeholder shows."""

    SIDE = 384

    def __init__(self, albums: dict):
        self.albums = albums            # key -> album name (one look per album)
        self._lock = threading.Lock()
        self._images = {}
        self._png = {}
        self.missing = set(NO_ART)

    def __call__(self, key: str):
        return self.image(key)

    def image(self, key: str):
        if not key or key in self.missing or ':' not in key:
            return None
        with self._lock:
            if key not in self._images:
                self._images[key] = self._draw(key)
            return self._images[key]

    def png(self, key: str) -> bytes | None:
        """The cover as PNG bytes, as a player's media session would report it."""
        image = self.image(key)
        if image is None:
            return None
        with self._lock:
            if key not in self._png:
                from PySide6.QtCore import QBuffer, QByteArray, QIODevice
                data = QByteArray()
                buffer = QBuffer(data)
                buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                image.save(buffer, 'PNG')
                self._png[key] = bytes(data)
            return self._png[key]

    def _draw(self, key: str):
        from PySide6.QtCore import QPointF, QRectF, Qt
        from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QRadialGradient
        album = self.albums.get(key, key)
        seed = int(hashlib.sha256(album.encode('utf-8')).hexdigest()[:8], 16)
        dark, mid, light = (QColor(*c) for c in COVER_FAMILIES[seed % len(COVER_FAMILIES)])
        side = self.SIDE
        img = QImage(side, side, QImage.Format.Format_RGB32)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = QLinearGradient(0, 0, side, side)
        g.setColorAt(0, dark.lighter(130))
        g.setColorAt(1, dark.darker(160))
        p.fillRect(0, 0, side, side, g)
        style = (seed >> 4) % 3
        cx, cy = side * (0.3 + ((seed >> 8) % 40) / 100), side * (0.35 + ((seed >> 12) % 30) / 100)
        if style == 0:          # a low sun over bands
            sun = QRadialGradient(QPointF(cx, cy), side * 0.32)
            sun.setColorAt(0, mid)
            sun.setColorAt(1, QColor(mid.red(), mid.green(), mid.blue(), 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(sun)
            p.drawEllipse(QPointF(cx, cy), side * 0.32, side * 0.32)
            for i in range(5):
                c = QColor(light)
                c.setAlphaF(0.10 + 0.05 * i)
                p.fillRect(QRectF(0, side * (0.62 + i * 0.075), side, side * 0.035), c)
        elif style == 1:        # concentric grooves, like a record seen from above
            for i in range(9, 0, -1):
                c = QColor(mid if i % 2 else light)
                c.setAlphaF(0.12 + 0.07 * (9 - i) / 9)
                p.setPen(QPen(c, side * 0.012))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), side * 0.05 * i, side * 0.05 * i)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(mid)
            p.drawEllipse(QPointF(cx, cy), side * 0.06, side * 0.06)
        else:                   # overlapping panes of colour
            for i in range(4):
                c = QColor(mid if i % 2 == 0 else light)
                c.setAlphaF(0.22 + 0.12 * i)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c)
                w = side * (0.55 - i * 0.1)
                p.drawRoundedRect(QRectF(cx - w / 2 + i * side * 0.06, cy - w / 2 + i * side * 0.05, w, w),
                                  side * 0.03, side * 0.03)
        p.end()
        return img


# --------------------------------------------------------------------------- media monitor

class PreviewMonitor:
    """The window's media monitor for the preview: reports what the active simulated player is
    playing, through the same callbacks as Spindle's Windows media monitor. It does not poll:
    the preview calls publish() whenever playback changes."""

    def __init__(self, world: 'PreviewWorld', on_track, on_status, on_details=None):
        self.world = world
        self.on_track = on_track
        self.on_status = on_status
        self.on_details = on_details
        self.session = world.apple_session
        self.running = False
        self._loop = None
        self._stop = None
        self._last = object()
        self._lock = threading.RLock()

    async def run(self):
        self.running = True
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self.on_status(f'Watching {self.session.profile.display_name} playback (simulated)')
        self.publish()
        await self._stop.wait()

    def stop(self):
        self.running = False
        if self._loop is not None and self._stop is not None:
            try:
                self._loop.call_soon_threadsafe(self._stop.set)
            except RuntimeError:
                pass

    def follow(self, session) -> None:
        with self._lock:
            self.session = session
            self._last = object()
        self.publish()

    def current(self, session=None):
        """(Track or None, position ms, art key) for the active simulated player."""
        w = self.world
        if (session or self.session).is_apple:
            with w.apple_bridge.lock:
                t = w.apple_bridge.current
                if t is None:
                    return None, 0, ''
                return (replace(t, playing=not w.apple_bridge.paused, source='Apple Music (simulated)'),
                        w.apple_bridge.elapsed_ms(), f'apple_music:{t.track_id}')
        snap = w.provider.peek()
        if snap is None or snap.item is None:
            return None, 0, ''
        item = snap.item
        track = Track(item.title, item.artist_line, item.album, item.duration_ms, item.ref.native_id, '',
                      playing=snap.is_playing, source=w.synthetic_session.profile.display_name,
                      explicitness={Rating.EXPLICIT: 'explicit', Rating.CLEAN: 'notExplicit'}.get(item.rating, ''),
                      provider='synthetic')
        return track, snap.progress_ms or 0, f'synthetic:{item.ref.native_id}'

    def publish(self) -> None:
        with self._lock:
            # Everything published says which session it was read from; the window drops what was
            # read from a session that is no longer active (a reconnect, a switch) where it applies it.
            session = self.session
            track, position, key = self.current(session)
            if track != self._last:
                self._last = track
                self.on_track(track, session=session)
            if self.on_details is None:
                return
            if track is None:
                self.on_details(None, session=session)
                return
            thumb = self.world.art.png(key)
            details = {'key': (track.title, track.artist, track.album), 'album_artist': '',
                       'position_ms': position, 'duration_ms': track.duration_ms, 'updated': time.time(),
                       'playing': track.playing, 'thumbnail': thumb}
            # A player without a cover answers the same way a few times; the window then stops
            # waiting for one and shows its placeholder.
            for _ in range(1 if thumb else 3):
                self.on_details(details, session=session)


# --------------------------------------------------------------------------- the world

@dataclass
class PreviewWorld:
    folder: Path
    clock: PreviewClock
    provider: PreviewProvider
    synthetic_session: ProviderSession
    apple_catalog: PreviewAppleCatalog
    apple_bridge: PreviewAppleBridge
    apple_session: ProviderSession
    store: object
    settings: object
    art: CoverArt
    monitor: PreviewMonitor | None = None
    window: object = None
    replies: list = field(default_factory=list)

    # SpindleWindow reads these (services) ------------------------------------------------------
    preview_label = PREVIEW_LABEL
    preview_short = PREVIEW_SHORT
    network = False
    twitch = False

    @property
    def native_queue(self):
        return self.apple_bridge

    @property
    def alternate_session(self):
        return self.synthetic_session

    def artwork(self, key):
        return self.art.image(key)

    def make_monitor(self, on_track, on_status, on_details=None):
        self.monitor = PreviewMonitor(self, on_track, on_status, on_details)
        return self.monitor

    # Convenience ------------------------------------------------------------------------------
    @property
    def runtime(self):
        return self.window.runtime

    @property
    def engine(self):
        return self.window.engine

    @property
    def worker(self):
        return self.window.auto_queue

    def active(self):
        return self.runtime.session

    def chat(self, user: str, message: str) -> str:
        """A scripted chat line, through the real command engine (no Twitch)."""
        self.window.on_status(f'Received from @{user}: {message}')
        reply = self.engine.handle(user.lower(), user, message) or '(no reply)'
        self.window.on_status(f'Replied to @{user}: {reply}')
        self.replies.insert(0, (user, message, reply))
        del self.replies[50:]
        return reply

    def publish(self):
        if self.monitor is not None:
            self.monitor.publish()

    def new_session(self) -> ProviderSession:
        """A new session for the same simulated provider, as a renewed sign-in would make."""
        profile = self.synthetic_session.profile
        session = ProviderSession.synthetic(profile, ProviderCatalog(self.provider, profile.display_name),
                                            self.provider, allow_synthetic=True)
        return ensure_usable(session)

    def reconnect(self):
        """Connect again with a new session. While the provider is active this goes through the
        runtime as a reconnect: never blocked by its unresolved requests, and any wait it asked for
        still applies. Returns the switch summary, or None when it is not the active provider."""
        old = self.synthetic_session
        session = self.new_session()
        with self.provider.lock:
            self.provider.set_connection('connected')
        if self.runtime.session is old:
            summary = self.window.switch_provider(session)      # raises ProviderSwitchBlocked if refused
            self.synthetic_session = session
            return summary
        session.inherit_pause(old)
        self.synthetic_session = session
        return None


def write_profile(folder: Path) -> None:
    """Preview preferences in the throwaway profile: no animated-cover lookups, no first-run
    artwork notice, short request limits for scripted chat."""
    folder = Path(folder)
    spindle = folder / 'Spindle'
    spindle.mkdir(parents=True, exist_ok=True)
    (spindle / 'ui.json').write_text(json.dumps({'animated_artwork': False, 'artwork_notice_seen': True}),
                                     encoding='utf-8')
    (spindle / 'settings.json').write_text(json.dumps({'cooldown_seconds': 0, 'max_per_viewer': 5,
                                                       'max_queue': 30, 'native_queue_enabled': True,
                                                       'background_delivery_alpha': False}), encoding='utf-8')


def build_world(folder: Path) -> PreviewWorld:
    """The simulated players and the real store, for one throwaway profile (LOCALAPPDATA)."""
    if getattr(sys, 'frozen', False):
        raise SystemExit('The development preview never runs in a packaged build.')
    from spindle.queue_store import QueueStore
    from spindle.settings import Settings, data_dir
    clock = PreviewClock()
    provider = PreviewProvider(clock)
    profile = synthetic_profile()
    synthetic = ProviderSession.synthetic(profile, ProviderCatalog(provider, profile.display_name), provider,
                                          allow_synthetic=True)
    ensure_usable(synthetic)
    catalog = PreviewAppleCatalog()
    bridge = PreviewAppleBridge(catalog)
    apple = ProviderSession.apple(catalog, bridge)
    store = QueueStore(data_dir() / 'requests.db', providers={'apple_music', 'synthetic'})
    settings = Settings.load()
    albums = {f'synthetic:{nid}': t.album for nid, t in provider.catalog.items()}
    albums.update({f'apple_music:{t.track_id}': t.album for t in catalog.songs.values()})
    return PreviewWorld(Path(folder), clock, provider, synthetic, catalog, bridge, apple, store, settings,
                        CoverArt(albums))


# --------------------------------------------------------------------------- building the preview

def build_preview(folder: Path, *, start_services: bool = False, prefs_dir: Path | None = None):
    """The real Spindle window over the simulated world. ``start_services`` starts the delivery
    worker and the media monitor threads (the interactive preview); tests drive the worker with
    run_once() instead."""
    from spindle.ui import SpindleWindow
    write_profile(folder)
    world = build_world(folder)
    window = SpindleWindow(start_services=start_services, prefs_dir=prefs_dir, services=world)
    world.window = window
    if not start_services:
        # No monitor thread: report the current song once, as the monitor would on start.
        world.publish()
    return world


def shutdown(world: PreviewWorld) -> None:
    """Stop the worker and the monitor and close every database handle, so the throwaway
    profile can be deleted (Windows keeps open files)."""
    window = world.window
    if window is not None:
        window.auto_queue.stop()
        window.history.close()
        window.thumbs.stop()
        window.session.shutdown()
    if world.monitor is not None:
        world.monitor.stop()
    try:
        world.store.close()
    except Exception:
        pass


def remove_profile(folder: Path, attempts: int = 10) -> bool:
    """Delete a throwaway profile, waiting briefly for handles that are still closing."""
    import gc
    import shutil
    folder = Path(folder)
    for _ in range(attempts):
        gc.collect()
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        time.sleep(0.2)
    return False


# --------------------------------------------------------------------------- scenarios

def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Seeder:
    """Puts requests into the real store in a given state, through the store's own API (the same
    calls the delivery worker makes), so the window shows them exactly as it would in a stream."""

    def __init__(self, world: PreviewWorld):
        self.w = world
        self.store = world.store

    def _viewer(self, name):
        # One invented user ID per invented name, as Twitch gives each viewer one: Stats counts
        # and ranks requesters by this ID, so a fresh ID per row would list one name twice.
        return f'viewer-{name}', name

    def track(self, provider: str, native_id: str) -> Track:
        if provider == 'apple_music':
            return self.w.apple_catalog.songs[native_id]
        from spindle.providers.session import track_from_provider
        return track_from_provider(self.w.provider.catalog[native_id], self.w.synthetic_session.profile.display_name)

    def pending(self, provider: str, native_id: str, viewer: str) -> int:
        vid, name = self._viewer(viewer)
        rid, _ = self.store.add(self.track(provider, native_id), vid, name, max_queue=99, max_per_viewer=99,
                                cooldown_seconds=0)
        return rid

    def accepted(self, native_id: str, viewer: str, *, observed_playing: bool = False) -> int:
        rid = self.pending('synthetic', native_id, viewer)
        token = self.store.claim(rid, 'synthetic', owner='preview-seed')
        self.store.mark_add_in_flight(rid, token, {})
        self.store.record_acceptance(rid, token, {'observation': 'matching_change', 'when': 'after_add',
                                                  'at': _now_iso()})
        if observed_playing:
            self.store.record_observation(rid, {'observation': 'matching_track_playing', 'when': 'playback',
                                                'at': _now_iso()})
        else:
            with self.w.provider.lock:
                self.w.provider.upcoming.append(self.w.provider.catalog[native_id])
        return rid

    def uncertain(self, native_id: str, viewer: str, *, quarantined: bool = False) -> int:
        rid = self.pending('synthetic', native_id, viewer)
        token = self.store.claim(rid, 'synthetic', owner='preview-seed')
        self.store.mark_add_in_flight(rid, token, {})
        self.store.mark_uncertain(rid, token, 'No answer from the provider. It may or may not have been added.')
        if quarantined:
            self.store.quarantine(rid, 'Could not tell whether it was added. The same song was already in the queue '
                                       'or playing, so a new copy cannot be told apart.')
        return rid

    def apple_queued(self, native_id: str, viewer: str) -> int:
        rid = self.pending('apple_music', native_id, viewer)
        self.store.claim(rid, 'legacy', owner='preview-seed')
        self.store.mark_queued(rid)
        with self.w.apple_bridge.lock:
            self.w.apple_bridge.playing_next.append(self.w.apple_catalog.songs[native_id])
        return rid

    def past(self, provider: str, native_id: str, viewer: str, how: str) -> int:
        """A finished request: 'played' (by Spindle or you), 'resolved', 'observed', 'expired' or 'removed'."""
        if how in ('observed', 'expired'):
            rid = self.accepted(native_id, viewer)
            self.store.retire_observed(rid, 'Seeded by the preview.',
                                       'observed_retired' if how == 'observed' else 'expired_unobserved')
            with self.w.provider.lock:
                self.w.provider.upcoming = [t for t in self.w.provider.upcoming if t.ref.native_id != native_id]
            return rid
        if how == 'resolved':
            rid = self.uncertain(native_id, viewer, quarantined=True)
            self.store.owner_resolve(rid, display_name_of(self.w, provider))
            return rid
        rid = self.pending(provider, native_id, viewer)
        if how == 'played_owner':
            self.store.owner_mark_played(rid)
        else:
            self.store.change(rid, 'played' if how == 'played' else 'removed')
        return rid


def display_name_of(world: PreviewWorld, provider: str) -> str:
    return 'Apple Music' if provider == 'apple_music' else world.synthetic_session.profile.display_name


SCENARIOS = {
    'first_launch': ('First launch',
                     'A fresh profile: Apple Music selected, nothing playing, no requests. Provider onboarding opens.'),
    'connected': ('Connected playback',
                  'The synthetic provider is connected and playing. A few requests are accepted or waiting; history '
                  'shows each way a request can end.'),
    'accepted': ('Accepted add',
                 'One request was accepted by the provider and a matching track is now playing (not proof it was '
                 'this copy). Another is accepted and waiting.'),
    'unknown': ('Unknown result',
                'An add got no answer. Spindle checked and could not tell, so it needs a look: check the queue, mark '
                'it played or resolved, or retry anyway (with a warning).'),
    'held': ('Held queue',
             'The synthetic provider is active; Apple Music requests from before the switch are held, not lost.'),
    'rate_limited': ('Rate limited',
                     'The provider asked Spindle to wait 30 s. Requests stay in line; nothing is sent until then.'),
    'no_device': ('No device',
                  'No active playback device. The provider refuses adds, which proves nothing was added; Spindle '
                  'retries later.'),
    'reconnect': ('Reconnect needed',
                  'Access expired. Adds are refused before anything is sent. Reconnect from the panel: a new '
                  'session for the same provider, and every request stays where it is.'),
    'signed_out': ('Signed out',
                   'Not connected. Requests wait in line and nothing is sent. Connect from the panel.'),
    'connection_pending': ('Connection pending',
                           'Spindle is waiting for you to approve access. Approve or deny it from the panel.'),
    'consent_denied': ('Consent denied',
                       'Access was denied. Nothing is connected or sent. Reconnect and approve from the panel.'),
    'restricted_device': ('Restricted device',
                          'Connected, but the device does not take remote requests. Adds are refused (nothing was '
                          'added). Choose an active device in the panel.'),
    'quota_read': ('Quota pause (read)',
                   'Connected. The next playback read answers "too many requests", so Spindle pauses 30 s and sends '
                   'nothing meanwhile.'),
    'uncertain': ('Uncertain adds',
                  'One add is being checked and another needs a look. The compact players list both, with Check '
                  'queue, Mark played, Mark resolved and (once Spindle stopped checking) Retry anyway.'),
    'missing_art': ('Missing art',
                    'The playing song has no cover and no known length; requests without covers too.'),
    'long_titles': ('Long titles',
                    'Very long song, artist and album names in every window.'),
    'apple': ('Apple Music (simulated)',
              'Apple Music is the provider: Play Next into a simulated Apple Music, confirmed rows, waiting rows.'),
}


def apply_scenario(world: PreviewWorld, key: str) -> None:
    """Reset the preview in place and set up ``key``. The window stays open (closing it ends the
    app), so everything is reset through the same calls the app itself uses."""
    if key not in SCENARIOS:
        raise KeyError(key)
    window, store, worker = world.window, world.store, world.window.auto_queue
    settings = world.settings
    enabled = settings.native_queue_enabled
    settings.native_queue_enabled = False          # the worker sends nothing while this runs
    target = world.apple_session if key in ('first_launch', 'apple') else world.synthetic_session
    with worker._attempt_lock:
        with store.lock:
            store.conn.execute('DELETE FROM song_requests')
            store.conn.commit()
        world.provider.reset()
        world.apple_bridge.reset()
        for session in (world.apple_session, world.synthetic_session):
            with session.lock:
                session.paused_until, session.pause_reason = 0.0, ''
    if world.runtime.session is not target:
        window.switch_provider(target)     # nothing is unresolved now, so this never blocks
    seed = Seeder(world)
    with worker._attempt_lock:
        _seed(world, seed, key)
        worker._install(world.runtime.session)  # forget every in-memory retry and check time
    settings.native_queue_enabled = enabled
    window.engine.set_current(None)
    world.publish()
    window.refresh_queue()
    window.studio_page.refresh()
    window.log(f'Preview scenario: {SCENARIOS[key][0]}.')
    worker.wake()


def _seed(world: PreviewWorld, seed: Seeder, key: str) -> None:
    p, bridge = world.provider, world.apple_bridge
    if key == 'first_launch':
        bridge.play(None)
        return
    if key == 'apple':
        bridge.play('9100000002')
        seed.past('apple_music', '9100000006', 'quietfox', 'played')
        seed.past('apple_music', '9100000007', 'marlowe', 'removed')
        seed.apple_queued('9100000001', 'quietfox')
        seed.apple_queued('9100000003', 'harbourlight')
        seed.pending('apple_music', '9100000004', 'tinsel_and_tape')
        seed.pending('apple_music', '9100000005', 'marlowe')
        return
    if key == 'connected':
        p.play('syn0002')
        seed.past('synthetic', 'syn0007', 'quietfox', 'observed')
        seed.past('synthetic', 'syn0005', 'marlowe', 'expired')
        seed.past('synthetic', 'syn0008', 'harbourlight', 'played_owner')
        seed.past('synthetic', 'syn0011', 'tinsel_and_tape', 'resolved')
        seed.accepted('syn0004', 'quietfox')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        return
    if key == 'accepted':
        p.play('syn0004')
        seed.past('synthetic', 'syn0007', 'harbourlight', 'observed')
        seed.accepted('syn0004', 'quietfox', observed_playing=True)
        seed.accepted('syn0001', 'marlowe')
        seed.pending('synthetic', 'syn0003', 'tinsel_and_tape')
        return
    if key == 'unknown':
        p.play('syn0002')
        p.external_add('syn0005')      # the song may or may not be in the queue twice
        seed.uncertain('syn0005', 'quietfox', quarantined=True)
        seed.pending('synthetic', 'syn0004', 'marlowe')
        seed.pending('synthetic', 'syn0011', 'harbourlight')
        return
    if key == 'held':
        p.play('syn0002')
        seed.pending('apple_music', '9100000001', 'quietfox')
        seed.pending('apple_music', '9100000003', 'harbourlight')
        seed.pending('apple_music', '9100000005', 'tinsel_and_tape')
        seed.accepted('syn0004', 'marlowe')
        seed.pending('synthetic', 'syn0007', 'quietfox')
        return
    if key == 'rate_limited':
        p.play('syn0002')
        world.synthetic_session.pause(30, 'Too many requests.', world.clock)
        seed.accepted('syn0004', 'quietfox')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        seed.pending('synthetic', 'syn0007', 'harbourlight')
        return
    if key == 'no_device':
        p.play('syn0002')
        p.set_device('none')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        seed.pending('synthetic', 'syn0007', 'harbourlight')
        return
    if key == 'reconnect':
        p.play('syn0002')
        p.set_access('expired')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        return
    if key in ('signed_out', 'connection_pending', 'consent_denied'):
        p.play('syn0002')
        p.set_connection({'signed_out': 'signed_out', 'connection_pending': 'pending',
                          'consent_denied': 'denied'}[key])
        seed.pending('synthetic', 'syn0003', 'marlowe')
        seed.pending('synthetic', 'syn0007', 'harbourlight')
        return
    if key == 'restricted_device':
        p.play('syn0002')
        p.set_device('restricted')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        return
    if key == 'quota_read':
        p.play('syn0002')
        seed.accepted('syn0004', 'quietfox')
        seed.pending('synthetic', 'syn0003', 'marlowe')
        p.fail_next('read_rate_limited')        # the worker's next playback read
        return
    if key == 'uncertain':
        p.play('syn0002')
        p.external_add('syn0005')
        seed.uncertain('syn0005', 'quietfox', quarantined=True)
        seed.uncertain('syn0010', 'a_viewer_with_an_exceptionally_long_twitch_name')
        seed.pending('synthetic', 'syn0004', 'marlowe')
        return
    if key == 'missing_art':
        p.play('syn0009')
        seed.accepted('syn0009', 'quietfox', observed_playing=True)
        seed.pending('synthetic', 'syn0006', 'marlowe')      # unavailable in this provider
        seed.pending('synthetic', 'syn0011', 'harbourlight')
        return
    if key == 'long_titles':
        p.play('syn0010')
        seed.past('synthetic', 'syn0010', 'a_viewer_with_an_exceptionally_long_twitch_name', 'observed')
        seed.accepted('syn0010', 'a_viewer_with_an_exceptionally_long_twitch_name', observed_playing=True)
        seed.pending('synthetic', 'syn0003', 'another_rather_long_display_name_2026')
        return
