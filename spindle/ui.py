"""Spindle's Qt desktop interface (Resonance).

All Windows/Twitch I/O runs outside Qt's UI thread. The backend objects and
every action handler below are the same as before the redesign: the new
interface only presents their state and calls the same handlers.
"""
from __future__ import annotations

import asyncio
import json
import linecache
import logging
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import (QAbstractAnimation, QCoreApplication, QEvent, QObject, QPointF, QRectF, QTimer, QUrl, Qt,
                            Signal)
from PySide6.QtGui import QDesktopServices, QKeySequence, QPixmapCache, QShortcut
from PySide6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QHBoxLayout, QMainWindow, QMenu,
                               QStackedWidget, QSystemTrayIcon, QWidget)

from .apple_media import AppleMusicMonitor
from .media_monitor import PlaybackMonitor
from .auto_queue import AutoQueueService
from .catalog import Catalog
from .channel_points import external_note
from .commands import CommandEngine
from .models import Said
from .native_queue import NativeQueueBridge
from .providers.session import ProviderSession, ensure_usable
from .request_mode import BOTH, CHAT, MODES, POINTS, how_viewers_request, request_mode
from .queue_store import SPOTIFY_RETENTION_DAYS, QueueStore, StoreMigrationError, never_added
from .settings import Settings, data_dir
from . import support_bundle
from .policy import Blocklist
from .twitch import TwitchClient
from .gui import anim, brand, data as views, fonts, theme
from .gui.anim import MOTION
from .gui.artwork import ArtworkSession
from .gui.atmosphere import Atmosphere, Field
from .gui.covers import Thumbs
from .gui.dialogs import AboutDialog, ConfirmDialog, DeviceCodeDialog, SettingsDialog  # noqa: F401  (SettingsDialog is public)
from .gui.modes import ListenWindow, MicroWindow, MiniWindow, Rail
from .gui.now import NowPage, classify
from .gui.pages import ActivityPage, StatsPage
from .gui.part_styles import PartStyles, PartWatcher
from .gui.prefs import UiPrefs
from .gui.settings_page import SettingsPage
from .gui.studio import StudioPage
from .gui.system import dark_title_bar, set_app_user_model_id
from .gui.widgets import stylesheet

# Run from source, PySide6 looks at the text of every file imported, and Python keeps them all: 11 MB. A
# traceback reads the file it needs again. Spindle.exe has no source files, so there it changes nothing.
linecache.clearcache()

log = logging.getLogger(__name__)

DELIVERY_WORDS = ('playing next', 'play next', 'apple music', 'request #', 'queue', 'delivery', 'search')

# Lines about the Twitch connection itself (on_status follows them).
TWITCH_CONNECTION_WORDS = ('connected to twitch chat', 'connecting to twitch', 'authorize twitch in your browser',
                           'twitch disconnected', 'connection failed')


class Bus(QObject):
    # Updates that cross threads carry what they were read from or told about, and are checked where
    # the window applies them: a provider switch's generation, and the provider session a song or
    # its details were read from (None in a normal Apple Music run, where nothing ever switches).
    provider = Signal(object, object)       # (session, generation)
    status = Signal(object)                 # a line of text (models.Said when it is about a Spotify request)
    track = Signal(object, object)          # (track, session it was read from)
    details = Signal(object, object)        # (details, session they were read from)
    health = Signal(object)                 # the delivery worker's diagnostics changed (session concerned)
    queue_changed = Signal()
    chat = Signal(object)                   # the same, from chat
    twitch_status = Signal(object, str)     # (the Twitch client it is from, its line)
    device_code = Signal(object, str, str)  # (the Twitch client that asks, code, address)
    local_result = Signal(object, str)     # (the engine's reply, the text that was submitted)
    diagnostics_finished = Signal(str)


# Worker threads run Python too (palette extraction at each song change, chat, media updates).
# A thread that needs the interpreter while a worker holds it waits one switch interval before
# asking for it. On Windows that wait is counted in whole milliseconds and can stretch to the
# 15.6 ms system timer tick, so with the default 5 ms (or 1 ms) each interface callback (every
# paint, slot and timer) could wait about that long, and a window restore makes dozens of them.
# Under 1 ms the wait rounds down to nothing and the interface gets the interpreter at once.
# It costs nothing when no other thread is waiting.
INTERFACE_SWITCH_INTERVAL = 0.0005

STYLED = 'spindleStyled'        # the property of a dialog or menu that has Spindle's colours
LOOK_AGAIN = -1                 # as a part's _album_style: something was added to it since it was styled


# How each state reads when an owner's action finds the request changed meanwhile.
_STATE_WORDS = {
    ('pending', 'set_aside'): 'set aside', ('verifying', 'claimed'): 'being sent',
    ('verifying', 'add_in_flight'): 'being checked', ('verifying', 'quarantined'): 'needs a look',
    ('played', 'owner_played'): 'marked played', ('removed', 'owner_resolved'): 'marked resolved',
    ('played', 'observed_retired'): 'no longer tracked', ('played', 'expired_unobserved'): 'no longer tracked',
}
_STATUS_WORDS = {'pending': 'waiting in line', 'verifying': 'being checked', 'queued': 'in the player',
                 'played': 'played', 'removed': 'removed'}


# Inspect Apple Music keeps its newest reports only. Only files it named itself are ever removed:
# anything else in the folder (a copy the owner renamed, kept or put there) is left alone.
INSPECT_KEEP = 20
_INSPECTION_NAME = re.compile(r'apple-music-controls-\d{8}-\d{6}-\d{6}\.json')


def keep_newest_inspections(folder: Path, keep: int = INSPECT_KEEP) -> int:
    """Delete all but the newest ``keep`` reports Inspect Apple Music saved; returns how many went."""
    ours = sorted(p for p in Path(folder).iterdir() if p.is_file() and _INSPECTION_NAME.fullmatch(p.name))
    removed = 0
    for old in ours[:-keep] if keep > 0 else ours:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


TWITCH_CLIENT_ID_NEEDED = 'Twitch needs your Client ID first: paste it above, then click Connect Twitch.'


class SpindleWindow(QMainWindow):
    """The Spindle window.

    ``services`` is for tests and developer tools only; a normal run passes nothing and gets Apple
    Music exactly as before. It is any object whose attributes, all optional, replace one piece:
    ``store``, ``settings``, ``native_queue``, ``apple_session``, ``alternate_session``,
    ``make_monitor(on_track, on_status, on_details)``, ``artwork(key) -> QImage | None`` (covers
    for provider-scoped keys), ``network`` (False: no cover or animated-cover lookups),
    ``twitch`` (False: no chat connection), ``clock`` (the delivery worker's), ``make_runtime``
    (a ProviderRuntime factory), ``preview_label`` and ``preview_short``. Every session passes
    ``ensure_usable``, which refuses anything but Apple Music in a packaged build.
    """

    def __init__(self, *, start_services: bool = True, prefs_dir: Path | None = None, services=None):
        super().__init__()
        self._shut_down = False
        self._workers: list[threading.Thread] = []      # threads that may use the request database
        self._owns_store = False
        try:
            self._construct(start_services, prefs_dir, services)
        except BaseException:
            self.shutdown()         # what was already started or opened does not outlive the failure
            self.deleteLater()
            raise

    def _construct(self, start_services, prefs_dir, services):
        self._services = services
        self.preview_label = getattr(services, 'preview_label', None) or None
        self.preview_short = getattr(services, 'preview_short', None) or None
        if sys.getswitchinterval() > INTERFACE_SWITCH_INTERVAL:
            sys.setswitchinterval(INTERFACE_SWITCH_INTERVAL)
        # 2 MB, not 10: small pictures are still kept, but not one of the whole page (4 MB) for every step of
        # its fade, which the next step cannot use.
        QPixmapCache.setCacheLimit(2048)
        # Album colours are applied one page or window per pass of the event loop (_style_soon).
        self._style_queue = []
        self._style_timer = QTimer(self, singleShot=True, interval=0)
        self._style_timer.timeout.connect(self._style_next)
        self._part_watcher = PartWatcher(self._part_grew, self)
        self.setWindowTitle('Spindle')
        self.setWindowIcon(brand.app_icon())
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)
        self.bus = Bus()
        given = (lambda name: getattr(services, name, None)) if services is not None else (lambda name: None)
        self.settings = given('settings') or Settings.load()
        self.store = given('store')
        if self.store is None:
            self.store = QueueStore(data_dir() / 'requests.db')
            self._owns_store = True
        self.native_queue = given('native_queue') or NativeQueueBridge()
        self.native_queue.allow_focus_handoff = self.settings.effective_focus_handoff
        self.native_queue.protect_foreground = self.settings.protect_foreground
        self.native_queue.background_alpha = self.settings.effective_background_alpha
        self.syncing_ids: set[int] = set()
        self.sync_lock = threading.Lock()
        # Apple Music: the catalog, the native bridge and the media session behind one provider adapter.
        self.apple_session = ensure_usable(given('apple_session') or ProviderSession.apple(Catalog(), self.native_queue))
        if not self.apple_session.is_apple:
            raise ValueError('apple_session must be an Apple Music session.')
        alternate = given('alternate_session')
        self.alternate_session = ensure_usable(alternate) if alternate is not None else None
        self.provider_session = self.apple_session
        # Spotify, through the streamer's own Spotify app, once a Client ID is saved in Settings.
        # Tests and developer tools that bring their own second provider get no Spotify account.
        self.music = None
        self.runtime = None
        self.engine = CommandEngine(self.store, self.provider_session.catalog, self.settings,
                                    self.bus.queue_changed.emit, native_queue=self.native_queue,
                                    on_status=self.bus.status.emit, provider_session=self.provider_session)
        # No per-request approval: Twitch commands enter the durable queue
        # immediately, and the background worker delivers in FIFO order.
        self.auto_queue = AutoQueueService(
            self.store, self.native_queue,
            lambda: self.settings.native_queue_enabled,
            on_status=self._delivery_line,
            on_change=self.bus.queue_changed.emit,
            on_health=self.bus.health.emit,
            alpha_enabled=lambda: self.settings.effective_background_alpha,
            now_playing=self.engine.get_current,
            provider_session=self.provider_session,
            clock=given('clock'),
        )
        self.provider_session.provider.now_playing = self.engine.get_current
        self.engine.deferred_native_delivery = True
        self.engine.on_request_accepted = self.auto_queue.wake
        # The streamer's blocklist: one for chat, the request box and Channel Points, checked again
        # just before a waiting request is sent.
        self.blocklist = given('blocklist') or Blocklist()
        self.engine.policy = self.blocklist
        self.auto_queue.policy_check = self.engine.request_block_reason
        # Called with the ids of requests removed by Clear Pending (Channel Points refunds listen here).
        self.cleared_listeners = []
        # Channel Points song requests (spindle.channel_points): the ledger lives in the request
        # database; Twitch is only asked about rewards when the streamer turned them on.
        from .channel_points import ChannelPoints
        self.points = given('points') or ChannelPoints(self.store, self.engine, self.settings,
                                                       on_status=self.bus.status.emit)
        self.cleared_listeners.append(self.points.requests_changed)
        self.engine.points_open = getattr(self.points, 'open_to_viewers', None)
        self.engine.points_closed = getattr(self.points, 'reward_closed', None)
        # Studio's attention list and the Inspector's points line read a snapshot of the ledger,
        # reloaded (coalesced) when the ledger changes; never while painting.
        from .gui.points_attention import PointsFeed
        self.points_feed = PointsFeed(self.points, self)
        self._allow_points = False      # the next sign-in asks for the Channel Points permission
        make_monitor = given('make_monitor') or (lambda on_track, on_status, on_details=None: PlaybackMonitor(
            on_track, on_status, on_details, apple_factory=AppleMusicMonitor))
        self.monitor = make_monitor(self.on_media, self.bus.status.emit, on_details=self.on_media_details)
        # One switch for intake, delivery and this window together, once there is a second provider
        # (Spotify set up in Settings, or one a test supplies).
        self._make_runtime = given('make_runtime')
        if self.alternate_session is None:
            from .music_service import MusicService
            self.music = MusicService(self, given('spotify_account'), given('spotify_account_factory'),
                                      given('spotify_forget'))
            self.music.changed.connect(self._music_changed, Qt.ConnectionType.QueuedConnection)
            self.alternate_session = self.music.session
        if self.alternate_session is not None:
            self._ensure_runtime()
        self.bus.provider.connect(self._provider_switched)
        self.twitch: TwitchClient | None = None
        self.activity = []

        # ---- presentation state (read-only views of the backend)
        self.prefs_dir = prefs_dir
        self.prefs = UiPrefs.load(prefs_dir)
        MOTION.set_preference(self.prefs.reduce_motion)
        self.session_start = datetime.now(timezone.utc)
        self.history = views.History(Path(self.store.path))
        self.reasons = views.ReasonTracker()
        self.entries: list[tuple[str, str, str]] = []      # (HH:MM, message, kind), newest first
        self.chat_log: list[dict] = []
        self.delivery_log: list[tuple[str, str, str]] = []
        self._spotify_words_gone = float('-inf')    # see forget_spotify_words
        self.twitch_state = 'offline'
        self.twitch_connected_at = None
        self.track = None
        self.attribution_now = views.Attribution('none')
        self._views: list = []
        self._past: list = []
        self.details = None
        self._seen_cover_generation = self._spotify_cover_generation()   # see _forget_spotify_artwork
        self._read_contrast()           # a contrast theme already on: its colours from the first paint
        self.atmosphere = Atmosphere(self.prefs.atmosphere, self.prefs.listen_atmosphere, self)
        network = given('network') is not False
        self.session = ArtworkSession(self.prefs, parent=self, network=network)
        self.session.generation_now = self._spotify_cover_generation
        self._given_artwork = given('artwork')
        self.thumbs = Thumbs(data_dir() / 'MotionCache', self, network=network, local=self._local_cover)
        self.thumbs.enabled = self.prefs.artwork_notice_seen
        self.listen_window = None
        self.mini_window = None
        self.micro_window = None
        self.inspect_buttons = []
        self.provider_panels = []           # built once Spotify is connected or another provider active, never before
        self.provider_refresh_needed = False
        self.actions = {
            'Open Now': lambda: self.show_page('now'), 'Open Studio': lambda: self.show_page('studio'),
            'Open Activity': lambda: self.show_page('activity'), 'Open Stats': lambda: self.show_page('stats'),
            'Open Settings': lambda: self.show_page('settings'), 'Listen (full window)': self.open_listen,
            'Mini player': self.open_mini, 'Micro player': self.open_micro, 'Connect Twitch': self.connect_twitch,
            'Inspect Apple Music': self.save_diagnostics, 'Needs a look': lambda: self.show_studio_tab('look'),
            'Save a support bundle': self.save_support_bundle,
            'Setup guide': self.show_setup_guide, 'About Spindle': self._about,
            'Keyboard shortcuts': self.show_shortcuts,
        }
        # Local export for OBS and other local apps (off by default, Apple Music only; docs/LOCAL_EXPORT.md).
        from .gui.export_settings import ExportFeed
        self.export_feed = ExportFeed(self)
        self.build_ui()
        if self.preview_label:
            self.setWindowTitle('Spindle · ' + self.preview_label)
        self.bus.status.connect(self.on_status)
        self.bus.track.connect(self._apply_track)
        self.bus.details.connect(self._apply_details)
        # Chat and delivery announce each queue change from their own threads. Changes that arrive
        # together are drawn once, in the next pass of the event loop, not once each.
        self._queue_redraw = QTimer(self, singleShot=True, interval=0)
        self._queue_redraw.timeout.connect(self.refresh_queue)
        self.bus.queue_changed.connect(self._queue_redraw.start)
        # The delivery worker says when its diagnostics change (a pause, a problem, a recovery): the
        # provider panels follow once per pass of the event loop, on this thread. Nothing polls.
        self._panels_redraw = QTimer(self, singleShot=True, interval=0)
        self._panels_redraw.timeout.connect(self._update_provider_panels)
        self.bus.health.connect(self._health_changed)
        # A sign-in, a switch and a deletion each announce a change of the Spotify connection, some of
        # them twice: what only shows it follows once per pass (see _music_changed).
        self._music_redraw = QTimer(self, singleShot=True, interval=0)
        self._music_redraw.timeout.connect(self._show_music_change)
        self._panels_ahead = QTimer(self, singleShot=True, interval=0)
        self._panels_ahead.timeout.connect(self._build_panels_ahead)
        # Listen and the compact players follow the song, the queue and status lines; updates that
        # arrive together refresh them once.
        self._compact_redraw = QTimer(self, singleShot=True, interval=0)
        self._compact_redraw.timeout.connect(self._refresh_compact_now)
        # Under chat load every chat line and status line used to redraw the page on screen and
        # re-read the status strip and numbers at once. They are marked pending instead and drawn
        # once in the next pass of the event loop. Only drawing waits: the engine has already
        # admitted, refused or settled the request before its line arrives here.
        self._page_redraw = QTimer(self, singleShot=True, interval=0)
        self._page_redraw.timeout.connect(self._refresh_page_now)
        self._status_redraw = QTimer(self, singleShot=True, interval=0)
        self._status_redraw.timeout.connect(self._refresh_status_now)
        # Passes actually drawn (tests and stress notes); 'now': drawn on return, after changes nobody saw.
        self.redraw_counts = {'page': 0, 'status': 0, 'now': 0}
        self.bus.chat.connect(self.log)
        self.bus.local_result.connect(self.local_done)
        self.bus.diagnostics_finished.connect(self.diagnostics_done)
        self.bus.twitch_status.connect(self._twitch_status)
        self.bus.device_code.connect(self._twitch_code)
        self.session.paletteChanged.connect(self._palette_changed)
        self.session.noticeNeeded.connect(self._show_notice)
        self.session.statusChanged.connect(lambda _s: self.settings_page.refresh() if self.stack.currentWidget() is self.settings_page else None)
        self.atmosphere.settled.connect(self._restyle)
        self.atmosphere.changed.connect(self._tokens_moved)
        self._clock = QTimer(self, interval=30_000)
        self._clock.timeout.connect(self._update_numbers)
        self._clock.start()
        if self.music is not None:
            self.music.restore_choice()
            # Finished Spotify requests are deleted after their retention, checked a few times a day.
            self._retention = QTimer(self, interval=6 * 3600 * 1000)
            self._retention.timeout.connect(self._prune_spotify)
            self._retention.start()
        self.refresh_queue()
        self.update_track(None)
        self._twitch_id_seen = (self.settings.twitch_client_id or '').strip()
        if start_services:
            self._retry_undeleted_twitch_logins()
        if start_services and self.music is not None:
            self.music.compact_if_pending()      # an earlier Spotify deletion's file clean-up, if unfinished
        # Watching the player loads Windows' media library on its own thread, and that competes with
        # this one for Python: started before the window was drawn it held the first paint up by about
        # half a second. It starts once the event loop has had time to paint.
        self._monitor_start = QTimer(self, singleShot=True, interval=150)
        self._monitor_start.timeout.connect(self.start_monitor)
        self._monitor_start.timeout.connect(self._panels_ahead.start)    # signed in to Spotify in an earlier run
        if start_services:
            self._monitor_start.start()
            self.auto_queue.start()
            self.settings_page.updates.start()   # asks nothing until its notice was seen in an earlier run

    # ================================================================== layout

    def tokens(self):
        return self.atmosphere.tokens

    def build_ui(self):
        self.field = Field(self.atmosphere)
        self.setCentralWidget(self.field)
        row = QHBoxLayout(self.field)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.rail = Rail(self.tokens)
        row.addWidget(self.rail)
        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)
        self.now_page = NowPage(self)
        self.studio_page = StudioPage(self)
        self.activity_page = ActivityPage(self)
        self.stats_page = StatsPage(self)
        self.settings_page = SettingsPage(self)
        self.pages = {'now': self.now_page, 'studio': self.studio_page, 'activity': self.activity_page,
                      'stats': self.stats_page, 'settings': self.settings_page}
        for page in self.pages.values():
            self.stack.addWidget(page)
        self.rail.page.connect(self._page_selected)
        self.rail.mode.connect(lambda m: {'listen': self.open_listen, 'mini': self.open_mini}[m]())
        # Names the original handlers use.
        self.query = self.now_page.command
        self.add_button = self.now_page.request_button
        self.local_feedback = self.now_page.feedback
        self.connect_button = self.settings_page.connect_button
        self.query.returnPressed.connect(self._command_entered)
        # Every change to the request box counts, so a request that finishes clears the box only if
        # nothing was typed since it was sent (F-02).
        self._query_revision = 0
        self.query.textChanged.connect(self._query_edited)
        self.query.textChanged.connect(lambda t: self.add_button.setVisible(bool(t.strip())
                                                                             and t.strip() not in self.actions))
        self.add_button.clicked.connect(self.add_local)
        self.now_page.thread.action.connect(self._request_action)
        self.studio_page.table.action.connect(self._request_action)
        self.studio_page.inspector.action.connect(self._request_action)
        self.now_page.notice.accepted.connect(self._notice_answered)
        self.now_page.signals.items['attention'].clicked.connect(lambda: self.show_studio_tab('look'))
        self.now_page.signals.items['twitch'].clicked.connect(self.connect_twitch)
        for b in (self.studio_page.inspect_button, self.activity_page.inspect_button, self.settings_page.inspect_button):
            b.clicked.connect(self.save_diagnostics)
            self.inspect_buttons.append(b)
        self.diagnostics_button = self.settings_page.inspect_button
        for b in (self.studio_page.records_button, self.activity_page.folder_button, self.settings_page.folder_button):
            b.clicked.connect(self.open_diagnostics_folder)
        self.settings_page.about_button.clicked.connect(self._about)
        self.settings_page.support_button.clicked.connect(lambda: self.save_support_bundle())
        self.settings_page.saved.connect(self.apply_core_settings)
        self.field.light_at = self._light_point
        self.field.rings_at = self._rings_spec
        self.field.cover_rect = self._cover_rect
        self.field.text_rects = self._text_rects
        self._register_shortcuts()
        self.preview_badge = None
        if self.preview_label:
            from .gui.widgets import Badge
            self.preview_badge = Badge(self.tokens, self.preview_label, parent=self.field)
            self.preview_badge.show()
        self._restyle()
        self._build_tray()
        # The setup guide and Now's notes (F-13): read from the window's own state, never assumed.
        from .gui.onboarding import SetupGuide
        self.guide = SetupGuide(self)
        self.guide.refresh()
        self.now_page.set_activity(self.entries)   # an empty evening says so instead of leaving a blank column
        # Windows' contrast theme, colours and animation setting: read again when Qt says the system
        # theme or palette changed (no polling, no global hook).
        from .gui.system import watch_appearance
        self._appearance_watch = watch_appearance(self, self._system_appearance_changed)
        if theme.CONTRAST.high:
            self._follow_contrast()     # what Qt itself gave its own colours (a field's clear button)

    # ================================================================== keyboard and system appearance

    def _register_shortcuts(self):
        """The dashboard's shortcuts (spindle.gui.shortcuts lists them, F1 shows them): window-scoped
        only, so they never reach a game. Ctrl+K works from every page: the Now page's own Ctrl+K is
        turned off so the two never compete (an ambiguous key does nothing in Qt)."""
        from .gui import shortcuts
        pages = ('now', 'studio', 'activity', 'stats', 'settings')
        actions = {f'Ctrl+{n}': (lambda k=key: self.show_page(k)) for n, key in enumerate(pages, 1)}
        actions.update({'Ctrl+,': lambda: self.show_page('settings'), 'Ctrl+K': self.focus_request_box,
                        'Ctrl+Shift+L': self.open_listen, 'Ctrl+Shift+M': self.open_mini, 'F1': self.show_shortcuts})
        own = getattr(self.now_page, 'shortcut', None)
        if isinstance(own, QShortcut):
            own.setEnabled(False)
        self.shortcuts = shortcuts.register(self, actions)

    def focus_request_box(self):
        self.show_page('now')
        focus = getattr(self.now_page, '_focus_command', None)
        if callable(focus):
            QTimer.singleShot(0, self, focus)       # after the page switch

    def show_shortcuts(self):
        from .gui.shortcuts import ShortcutsDialog
        if not self.isVisible():
            self.show_dashboard()
        dialog = self.style_dialog(ShortcutsDialog(self))
        self._shortcuts_dialog = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        return dialog

    def _read_contrast(self) -> bool:
        """Whether a contrast theme is on (Windows' flag, or Qt's reading of it) and its colours.
        Returns True when that changed."""
        from .gui.system import high_contrast, system_colors
        on = high_contrast()
        return theme.CONTRAST.set(on, system_colors() if on else None)

    def _system_appearance_changed(self):
        motion = MOTION.reduced
        MOTION.refresh()
        if self._read_contrast():
            self.atmosphere.refresh_contrast()      # every field follows at once
            self._follow_contrast()
            self._refresh_compact()
        elif MOTION.reduced != motion:
            self.atmosphere.modesChanged.emit()     # moving fields stop or resume

    def _follow_contrast(self):
        """A contrast theme came, changed or went: everything that keeps a colour takes the new ones now,
        on screen or not. An album change styles only what shows, one part at a time; here a page or a
        dialog left behind would be unreadable, and the parts an album never recolours change too."""
        from .gui import icons
        from .gui.system import follow_caption
        app = QApplication.instance()
        self._css = css = stylesheet(self.atmosphere.tokens)
        self._style_generation += 1
        self._style_queue.clear()
        app.setStyleSheet(css)
        for widget in (self.rail, *self.pages.values(), self.listen_window, self.mini_window, self.micro_window):
            for part in self._style_parts(widget):
                self._style_container(part)
        for widget in app.allWidgets():
            if widget.property(STYLED):         # a dialog or a menu that is open
                widget.setStyleSheet(css)
            follow_caption(widget, self.atmosphere.tokens.base)
            widget.update()
        icons.follow_theme()
        for line in self.now_page.note_lines:
            if line.note is not None:
                line.set_note(line.note)        # its mark is a drawn picture
        inspector = self.studio_page.inspector
        inspector.show_view(inspector.view)     # drawn once per request, not with the page
        for key, page in self.pages.items():
            # Words and pictures made from the colours; the other pages when they are shown. Settings has
            # none, and reading it again would undo what is being typed there.
            if self.stack.currentWidget() is page and key != 'settings':
                self._refresh_page(key)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        badge = getattr(self, 'preview_badge', None)
        if badge is not None:
            # Top centre, above every page's header row, so it never covers content.
            rail = self.rail.width() if getattr(self, 'rail', None) is not None else 0
            badge.move(rail + (self.field.width() - rail - badge.width()) // 2, 4)
            badge.raise_()

    def _about(self):
        dialog = self.style_dialog(AboutDialog(self, on_guide=self.show_setup_guide))
        dialog.exec()
        dialog.deleteLater()

    def show_setup_guide(self):
        """Open the setup guide on Now again; what was already done stays done."""
        self.guide.reopen()

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(brand.app_icon(), self)
        self.tray.setToolTip('Spindle')
        menu = QMenu()
        menu.addAction('Show Spindle', self.show_dashboard)
        menu.addAction('Listen', self.open_listen)
        menu.addAction('Mini player', self.open_mini)
        menu.addAction('Micro player', self.open_micro)
        menu.addSeparator()
        # The compact players never take keyboard focus; the tray menu reaches the same recovery
        # menu from the keyboard (Win+B, then the menu key).
        self._tray_recovery = menu.addMenu('Requests that need you')
        self._tray_recovery.aboutToShow.connect(self._fill_tray_recovery)
        # The current song's own page, when Spindle knows it (filled each time the menu opens).
        self._tray_song = menu.addAction('Open this song')
        self._tray_song.triggered.connect(lambda: self.open_url(self._tray_song.data() or ''))
        menu.aboutToShow.connect(self._fill_tray_song)
        menu.addAction('Keyboard shortcuts', self.show_shortcuts)
        menu.addSeparator()
        menu.addAction('Quit Spindle', self.close)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_dashboard()
                                    if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self._tray_menu = menu
        self.tray.show()

    def _fill_tray_recovery(self):
        from .gui.modes import fill_recovery_menu
        self._clear_tray_recovery()
        fill_recovery_menu(self._tray_recovery, self)

    def _clear_tray_recovery(self):
        for request in self._tray_recovery.findChildren(QMenu):     # clear() leaves these alive, with their words
            request.deleteLater()
        self._tray_recovery.clear()

    def _fill_tray_song(self):
        from .gui.modes import provider_name
        link = self.current_song_link(self.track)
        self._tray_song.setData(link)
        self._tray_song.setVisible(bool(link))
        if link:
            self._tray_song.setText(f'Open this song in {provider_name(self.track)}')

    def _light_point(self):
        if self.stack.currentWidget() is self.now_page and self.now_page.isVisible():
            hero = self.now_page.hero
            c = hero.cover_center_in(self.field)
            return QPointF(c.x() + hero.cover.width() * 0.55, c.y())
        return None

    def _rings_spec(self):
        if self.stack.currentWidget() is self.now_page and self.now_page.isVisible():
            hero = self.now_page.hero
            return hero.cover_center_in(self.field), hero.cover_radius() * 1.22
        return None

    def _cover_rect(self):
        if self.stack.currentWidget() is self.now_page and self.now_page.isVisible():
            cover = self.now_page.hero.cover
            r = cover._cover_rect()
            top_left = cover.mapTo(self.field, r.topLeft().toPoint())
            return QRectF(top_left.x(), top_left.y(), r.width(), r.height())
        return None

    def _text_rects(self):
        if self.atmosphere.mode('dashboard') != 'fluid':
            return []        # the darker modes need no local scrim on the dashboard
        rects = []
        if self.stack.currentWidget() is self.now_page and self.now_page.isVisible():
            block = self.now_page.hero.block
            top_left = block.mapTo(self.field, block.rect().topLeft())
            rects.append(QRectF(top_left.x(), top_left.y(), block.width(), block.height()))
        return rects

    def field_geometry_changed(self):
        if not hasattr(self, '_geometry_timer'):
            self._geometry_timer = QTimer(self, singleShot=True, interval=60)
            self._geometry_timer.timeout.connect(self.field.geometry_changed)
        self._geometry_timer.start()

    _style_generation = 0
    _part_styles = None             # the current stylesheet, taken apart for the parts of Settings

    def _restyle(self):
        app = QApplication.instance()
        css = stylesheet(self.atmosphere.tokens)
        visible = any(w is not None and w.isVisible() for w in
                      (self, self.listen_window, self.mini_window, self.micro_window))
        if css != getattr(self, '_css', None) and (visible or not getattr(self, '_css', None)):
            self._css = css
            self._style_generation += 1
            if app is not None and not app.styleSheet():
                # Once, at start: the base for tooltips and anything not yet given album colours.
                # Rebuilding the application stylesheet re-styles every widget of every page
                # (about 95 ms); album colours go to what is on screen instead (a few ms).
                app.setStyleSheet(css)
            self._style_visible()
        from .gui.widgets import Switch
        from .gui.atmosphere import qcolor
        Switch.accent = qcolor(self.atmosphere.tokens.accent)
        for page in (self.now_page,):
            page.hero.attribution.render()
        self.studio_page.set_song(self.track, self.attribution_now)
        if self.isVisible():
            dark_title_bar(self, self.atmosphere.tokens.base)
        self.update()

    def _style_container(self, widget):
        """Give one page or window the current album colours, unless it already has them. A part of a page
        gets only the rules for what is in it: Qt keeps a parsed copy for every widget with a stylesheet."""
        css = getattr(self, '_css', None)
        if widget is None or not css or getattr(widget, '_album_style', None) == self._style_generation:
            return
        widget._album_style = self._style_generation
        if any(page is not widget and page.isAncestorOf(widget) for page in self.pages.values()):
            if self._part_styles is None or self._part_styles.css != css:
                self._part_styles = PartStyles(css)
            css = self._part_styles.sheet(widget)
            self._part_watcher.watch(widget)
            if widget.styleSheet() == css:
                return                          # looked at again for a widget that needs no other rules
        widget.setStyleSheet(css)

    def _part_grew(self, widget, about_to_show):
        """A widget was added inside a part, which may have no rules for it: look at the part again. Before the
        widget is first drawn, or in the next pass for one that was drawn before (Qt says so only once)."""
        while not hasattr(widget, '_album_style'):
            widget = widget.parentWidget()
            if widget is None:
                return                          # taken out of its part
        if widget._album_style == self._style_generation and not about_to_show:
            widget._album_style = LOOK_AGAIN
            # Not _style_soon: it asks for the part's widgets, and this one is perhaps still being built.
            # (Python would then know it as a plain QWidget from now on.)
            self._style_queue.append(widget)
            self._style_timer.start()
        elif widget._album_style == LOOK_AGAIN and about_to_show:
            self._style_container(widget)

    def _style_visible(self):
        """Album colours for what is on screen; hidden pages and windows get them when shown."""
        self._style_soon(self.rail, self.stack.currentWidget(),
                         *(w for w in (self.listen_window, self.mini_window, self.micro_window)
                           if w is not None and w.isVisible()))

    def _style_soon(self, *widgets):
        """Queue pages and windows for the album colours, one per pass of the event loop.
        Restyling a container re-styles every widget in it (20-30 ms for Settings alone), so
        doing several in one pass, or during a song change, held up the interface."""
        for widget in widgets:
            for part in self._style_parts(widget):
                if part not in self._style_queue:
                    self._style_queue.append(part)
        if self._style_queue and not self._style_timer.isActive():
            self._style_timer.start()

    @classmethod
    def _style_parts(cls, widget):
        """A large page can name the parts that carry its album colours (Settings does, and so do
        its larger groups), so no single restyle re-styles too many widgets at once."""
        if widget is None:
            return []
        named = getattr(widget, 'style_parts', None)
        if not callable(named):
            return [widget]
        out = []
        for part in named():
            out.extend([part] if part is widget else cls._style_parts(part))
        return out

    def _style_next(self):
        if self._style_queue:
            widget = self._style_queue.pop(0)
            try:
                self._style_container(widget)
            except RuntimeError:
                pass        # a window deleted meanwhile
        if self._style_queue:
            self._style_timer.start()

    def style_dialog(self, dialog):
        """Dialogs are separate windows: give them the album colours when they open."""
        css = getattr(self, '_css', None)
        dialog.setProperty(STYLED, True)        # a contrast theme that changes while it is open finds it
        if css:
            dialog.setStyleSheet(css)
        return dialog

    def _tokens_moved(self):
        # Accent-tinted painted items follow the transition; stylesheets update once it settles.
        self.rail.update()
        self.now_page.hero.progress.update()

    def _palette_changed(self, palette):
        # Spotify is never themed from its artwork: its covers give the neutral look, and the cover
        # itself is never handed to the atmosphere (shown as delivered, nothing derived from it).
        spotify = (getattr(self.track, 'provider', 'apple_music') == 'spotify'
                   or getattr(self.session, '_still_provider', None) == 'spotify')
        if spotify:
            self.atmosphere.set_album(None, theme.NEUTRAL)
            return
        self.atmosphere.set_album(self.session.still(), palette)

    def _page_selected(self, key):
        page = self.pages[key]
        if self.stack.currentWidget() is page:
            return
        self._finish_page_transition()
        self._refresh_page(key)
        if MOTION.reduced:
            for part in self._style_parts(page):
                self._style_container(part)   # no fade to cover it: styled before it shows
        else:
            self._style_soon(page)        # it fades in from transparent: styled in the next passes
        self.stack.setCurrentWidget(page)
        if not MOTION.reduced:
            effect = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(effect)
            pos = page.pos()

            def step(v):
                effect.setOpacity(v)
                page.move(pos.x(), int(pos.y() + 8 * (1 - v)))

            def done():
                self._page_transition = None
                page.setGraphicsEffect(None)
                page.move(pos)
            animation = MOTION.run(page, anim.FAST, step, on_done=done)
            self._page_transition = (animation, done) if animation is not None else None
        self.field.geometry_changed()

    _page_transition = None

    def _finish_page_transition(self):
        """A new switch arrives while the last one is still fading: end that one cleanly first."""
        if self._page_transition is not None:
            animation, done = self._page_transition
            self._page_transition = None
            animation.stop()
            done()

    def show_page(self, key):
        if self.isVisible():
            self.rail.select(key)
            return
        self.show_dashboard()
        # Showing the dashboard is a pass of its own; the page is chosen in the next one.
        QTimer.singleShot(0, self, lambda: self.rail.select(key))

    def show_studio_tab(self, tab):
        self.show_page('studio')
        self.studio_page.show_tab(tab)

    def _refresh_page_soon(self):
        """Redraw the page on screen once in the next pass, however many changes asked for it."""
        self._page_redraw.start()

    def _refresh_page_now(self):
        page = self.stack.currentWidget()
        key = next((k for k, p in self.pages.items() if p is page), None)
        if key in ('studio', 'activity'):
            self.redraw_counts['page'] += 1
            (self.studio_page if key == 'studio' else self.activity_page).refresh()

    def _status_soon(self):
        """The status strip, the numbers and the provider panels, once in the next pass."""
        self._status_redraw.start()

    def _refresh_status_now(self):
        self.redraw_counts['status'] += 1
        self._update_signals()
        self._update_numbers()
        self._update_provider_panels()

    def show_settings_section(self, key: str) -> None:
        """Open Settings at one of its sections (the Studio's Blocklist link)."""
        self.show_page('settings')
        page = self.settings_page
        if key in getattr(page, 'groups', {}):
            # The page lays itself out when shown; scroll once that has happened.
            QTimer.singleShot(0, self, lambda: page.scroll_to(key))

    def points_request_ids(self):
        """The ids of requests that came from Channel Points, read only (None if unreadable)."""
        return self.history.points_request_ids()

    def _refresh_page(self, key):
        self._update_provider_panels()      # waits and refusals the worker learned since (no polling)
        if key == 'studio':
            self.studio_page.refresh()
        elif key == 'activity':
            self.activity_page.refresh()
        elif key == 'stats':
            self.stats_page.refresh()
        elif key == 'settings':
            self.settings_page.refresh()
        elif key == 'now':
            self._draw_now()            # before the page is on screen: its first frame is current

    def _now_seen(self) -> bool:
        """Whether anyone can see the Now page. When not, its drawing waits (NowPage.draw_unseen);
        everything else follows the queue at once: the views, the credit, Mini and Micro, the export,
        the tray, the signals and the setup guide."""
        return (self.stack.currentWidget() is self.now_page and self.isVisible() and not self.isMinimized()
                and not self._now_covered)

    def _draw_now(self, at_once: bool = False):
        """``at_once``: painted here too, because what covers Now goes away before the next pass."""
        if self.now_page.draw_unseen():
            self.redraw_counts['now'] += 1
            if at_once:
                self.now_page.repaint()

    # ================================================================== context for pages

    def request_views(self):
        return self._views

    def past_views(self):
        return self._past

    def chat_entries(self):
        return self.chat_log

    def activity_entries(self):
        return self.entries

    def delivery_steps(self):
        return self.delivery_log

    def background_line(self) -> bool:
        return bool(self.provider_session.is_apple and self.settings.effective_background_alpha)

    def player_name(self) -> str:
        """The provider requests go to now ('Apple Music' in a normal run)."""
        return self.provider_session.profile.display_name

    def active_provider(self) -> str:
        return self.provider_session.name

    def delivery_mode_text(self) -> str:
        if not self.settings.native_queue_enabled:
            return 'automatic requests off'
        if not self.provider_session.is_apple:
            if self.provider_session.paused_for(self.auto_queue.clock) > 0:
                return f'paused: {self.player_name()} asked Spindle to wait'
            return 'add to queue, one at a time (accepted, not confirmed)'
        if self.background_line():
            return 'background, Play Next one at a time'
        if self.settings.protect_foreground:
            return 'game-safe: waits for Apple Music to be in front'
        return 'automatic'

    def rules_summary(self):
        s = self.settings
        rows = [('Requests', 'Open' if s.requests_enabled else 'Paused'),
                ('Viewers request with', {CHAT: '!sr in chat', POINTS: 'Channel Points', BOTH: 'chat or Channel Points'}[
                    request_mode(s)]),
                ('Sending', 'On' if s.native_queue_enabled else 'Paused'),
                ('Per viewer', f'{s.max_per_viewer} waiting'),
                ('Cooldown', f'{s.cooldown_seconds} seconds')]
        for role, word in (('subscriber', 'Subscribers'), ('vip', 'VIPs')):
            n, wait = s.limits_for({role})
            if (n, wait) != (s.max_per_viewer, s.cooldown_seconds):
                rows.append((word, f'{n} waiting, {wait} s cooldown'))
        rows += [('Longest song', f'{s.max_duration_minutes} minutes'),
                 ('Max pending', str(s.max_queue))]
        if s.live_only:
            live = {True: 'live now', False: 'offline: viewers are refused', None: 'not known yet: viewers are refused'}
            rows.append(('Only while live', live.get(self.engine.stream_live, 'not known yet')))
        counts = self.blocklist.counts()
        if any(counts.values()):
            rows.append(('Blocked', ', '.join(f'{n} {k}{"s" if n != 1 else ""}' for k, n in counts.items() if n)))
        return rows

    def paid_with_points(self, request_id) -> bool:
        """Whether this request came from a Channel Points redemption (False when it cannot be read)."""
        return bool(self.history.points_request_ids((request_id,)))

    def chat_message_for(self, v):
        if not v.viewer or self.paid_with_points(v.id):
            return ''                       # a redemption's words are not a chat message
        for e in self.chat_log:
            if e['who'].lower() == v.viewer.lower() and e['message'].lower().startswith('!sr'):
                return e['message']
        return ''

    def stats_for(self, window, provider=None):
        """Counts for one time window and one provider (the active one unless named): Apple Music
        and another provider's numbers are never added together."""
        since = dict(views.windows(self.session_start)).get(window)
        return self.history.stats(window, since, provider=provider or self.provider_session.name)

    def providers_with_history(self, window):
        since = dict(views.windows(self.session_start)).get(window)
        return self.history.providers_with_history(since)

    def recap_text(self):
        stats = self.history.stats('This session', self.session_start)
        if not stats.received:
            return 'No requests since Spindle opened.'
        if self.provider_session.is_apple:
            confirmed = f'{stats.confirmed} confirmed in Apple Music, '
        else:   # only Apple Music can confirm a placement; another provider's adds are never "confirmed"
            confirmed = f'{stats.confirmed} confirmed in Apple Music earlier, ' if stats.confirmed else ''
        return (f'{stats.received} request{"s" if stats.received != 1 else ""} from {stats.requesters} '
                f'viewer{"s" if stats.requesters != 1 else ""}; {confirmed}'
                f'{stats.played} played, {stats.removed} removed.')

    def twitch_summary(self):
        if self.twitch_state == 'connected':
            return 'Connected to Twitch chat.', True
        if self.twitch_state in ('connecting', 'reconnecting'):
            return 'Connecting to Twitch…', True
        if not self.settings.twitch_client_id:
            return 'Paste your Twitch Client ID above, then click Connect Twitch.', False
        return 'Not connected.', False

    def current_track(self):
        return self.track

    def current_attribution(self):
        return self.attribution_now

    def next_view(self):
        """The request that will actually play next: never one that needs a look or is waiting with delivery off."""
        return next((v for v in self._views if v.key not in ('look', 'off', 'held')), None)

    def light_states(self):
        twitch = {'connected': ('ok', 'Twitch chat connected'), 'connecting': ('wait', 'Connecting to Twitch'),
                  'reconnecting': ('wait', 'Reconnecting to Twitch')}.get(self.twitch_state, ('bad', 'Twitch offline'))
        return [twitch, self._delivery_signal()]

    def status_items(self):
        """(key, state, count, label) for the compact players' status strip, from real state only."""
        twitch, delivery = self.light_states()
        waiting = sum(v.key in ('line', 'placing', 'checking', 'off') for v in self._views)
        looks = sum(v.key == 'look' for v in self._views)
        items = [('twitch', twitch[0], 0, twitch[1]), ('delivery', delivery[0], 0, delivery[1])]
        if waiting:
            items.append(('waiting', 'muted', waiting, f'{waiting} request{"s" if waiting != 1 else ""} waiting'))
        if looks:
            items.append(('attention', 'bad', looks, f'{looks} request{"s" if looks != 1 else ""} '
                                                       f'{"needs" if looks == 1 else "need"} a look'))
        return items

    def byline_html(self, track, width, font=None, credit=True):
        """Artist and requester on one line. With a font, both are shortened to fit `width`: the
        requester keeps up to 60 % of the line so a long artist never pushes the name out of view.
        ``credit=False`` leaves out ' · Spotify' where the window names the service on its own."""
        import html
        from PySide6.QtGui import QFont, QFontMetrics
        tk = self.tokens()
        accent = 'rgb({},{},{})'.format(*tk.accent[:3])
        muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
        artist = track.artist or ''
        att = self.attribution_now
        who = att.who if att.kind == 'viewer' else ('you' if att.kind == 'you' else '')
        # Spotify's song details and cover are credited wherever they are shown.
        source = ' · Spotify' if credit and getattr(track, 'provider', 'apple_music') == 'spotify' else ''
        if font is not None:
            plain = QFontMetrics(font)
            strong = QFont(font)
            strong.setWeight(QFont.Weight.DemiBold)
            bold = QFontMetrics(strong)
            room = int(width) - (plain.horizontalAdvance(source) if source else 0)
            if who:
                who = bold.elidedText(who, Qt.TextElideMode.ElideRight, int(width * 0.6))
                room -= plain.horizontalAdvance(' for ') + bold.horizontalAdvance(who) + 2
            artist = plain.elidedText(artist, Qt.TextElideMode.ElideRight, max(room, 0))
        extra = (f' for <span style="color:{accent}; font-weight:600">{html.escape(who)}</span>'
                 if who else '')
        credit = f'<span style="color:{muted}">{html.escape(source)}</span>' if source else ''
        return f'<span style="color:{muted}">{html.escape(artist)}</span>{extra}{credit}'

    def current_song_link(self, track=None) -> str:
        """The playing song's own page, or '': its Apple Music link, or Spotify's track page built
        from its ID (data.safe_link: nothing else is ever opened). Apple Music's now-playing report
        has no link, so for Apple Music the link comes from the one request this song exactly
        matches, for the same service; with none, or more than one, there is no link."""
        track = self.track if track is None else track
        if track is None:
            return ''
        provider = getattr(track, 'provider', 'apple_music')
        own = views.safe_link(provider, getattr(track, 'track_id', ''), getattr(track, 'url', ''))
        if own:
            return own
        links = set()
        for r in list(self._active_requests()) + list(self.history.recent(limit=20)):
            if views.is_request_for(r, track):
                links.add(views.safe_link(provider, r.track_id, r.url))
        links.discard('')
        return links.pop() if len(links) == 1 else ''

    def thumb_pixmap(self, v, side):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter, QPixmap
        from .gui.covers import placeholder, rounded
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(side * dpr), int(side * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(0, 0, side, side)
        image = self.thumbs.image(v.art_key)
        if image is not None:
            p.setClipPath(rounded(r, 6))
            p.drawImage(r, image)
        else:
            placeholder(p, r, self.tokens(), v.title, 6)
        p.end()
        return pm

    def set_pref(self, name, value):
        setattr(self.prefs, name, value)
        self.save_prefs()
        if name == 'atmosphere':
            self.atmosphere.set_modes(dashboard=value)
        if name == 'listen_atmosphere':
            self.atmosphere.set_modes(listen=value)
        if name == 'listen_layout' and self.listen_window is not None:
            self.listen_window.relayout()
        if name == 'reduce_motion':
            MOTION.set_preference(value)
            self.atmosphere.modesChanged.emit()     # moving fields stop or resume at once
        if name in ('animated_artwork', 'motion_quality', 'motion_when_paused', 'reduce_motion'):
            self.session.apply_prefs(self.prefs)
        if name == 'compact_animation':
            for w in (self.mini_window, self.micro_window):
                if w is not None:
                    w.cover.release()
                    w.close()
                    w.deleteLater()
            self.mini_window = self.micro_window = None

    def save_prefs(self):
        try:
            self.prefs.save(self.prefs_dir)
        except OSError:
            pass

    def run_in_background(self, work) -> bool:
        """Run file work on the artwork session's worker thread, away from the interface."""
        try:
            self.session._pool.submit(work)
            return True
        except RuntimeError:
            return False     # shutting down

    def motion_cache_usage(self):
        """Bytes and complete albums in the animated cover cache. Reads every file's size: call it
        from a worker thread (run_in_background), never from the interface thread."""
        root = data_dir() / 'MotionCache' / 'videos'
        total, albums = 0, 0
        try:
            for entry in root.iterdir():
                if entry.is_dir() and (entry / '.complete').exists():
                    albums += 1
                    total += sum(f.stat().st_size for f in entry.iterdir() if f.is_file())
        except OSError:
            pass
        return total, albums

    def clear_motion_cache(self):
        from .motion.hls import MotionCache
        import shutil
        MotionCache(data_dir() / 'MotionCache', 0).clear()
        shutil.rmtree(data_dir() / 'MotionCache' / 'albums', ignore_errors=True)
        if self.session._resolver is not None:
            self.session._resolver.forget()
        self.log('Animated cover cache cleared.')

    # ================================================================== notice

    def _show_notice(self):
        self.now_page.notice.setVisible(True)

    def _notice_answered(self, allow: bool):
        self.prefs.artwork_notice_seen = True
        self.prefs.animated_artwork = bool(allow)
        self.save_prefs()
        self.now_page.notice.setVisible(False)
        self.thumbs.enabled = True
        self.settings_page.animated.setChecked(self.prefs.animated_artwork)
        self.session.apply_prefs(self.prefs)
        self.refresh_queue()

    # ================================================================== original handlers

    def start_monitor(self):
        self.start_worker(lambda: asyncio.run(self.monitor.run()), 'AppleMedia')

    def start_worker(self, target, name: str) -> None:
        """Run ``target`` on a thread of its own that may use the request database: shutdown leaves the
        database open while one is running. Interface thread only."""
        thread = threading.Thread(target=target, daemon=True, name=name)
        thread.start()
        self._workers = [t for t in self._workers if t.is_alive()] + [thread]

    def _from_active_provider(self, track) -> bool:
        """A song reported for a provider that is no longer active (a late answer from before a
        switch) must not replace the active provider's view. Always true in a normal run."""
        if track is None or self.runtime is None:
            return True
        return getattr(track, 'provider', 'apple_music') == self.runtime.session.name

    def _stale(self, session) -> bool:
        """True for a result read from a provider session that is no longer the active one: a late
        answer from before a switch or a reconnect of the same provider. Never in a normal run."""
        return session is not None and self.runtime is not None and session is not self.runtime.session

    def on_media(self, track, session=None):
        """The media monitor's report (its thread). ``session`` is the provider session it was read
        from, when the monitor follows sessions (the developer preview)."""
        if self._shut_down:
            return                  # a read that was already out when Spindle closed
        if self._stale(session) or not self._from_active_provider(track) or self._left_behind(track):
            return
        self.engine.set_current(track)
        self.bus.track.emit(track, session)
        # A request may have just started playing: let the next one go in.
        self.auto_queue.wake()

    def on_media_details(self, details, session=None):
        if not self._stale(session):
            self.bus.details.emit(details, session)

    def _apply_track(self, track, session=None):
        if not self._stale(session) and not self._left_behind(track):
            # checked again here: a switch or a new sign-in may have come since
            self._follow_sign_in()
            self.update_track(track)

    def _apply_details(self, details, session=None):
        if not self._stale(session):
            self._follow_sign_in()
            self.update_details(details)

    def _left_behind(self, track) -> bool:
        """A song Spotify reported under a sign-in that is no longer the one in use (or an account that is
        closed): whoever is signed in now has nothing to do with it. Any thread."""
        sign_in = getattr(track, 'sign_in', '')
        if not sign_in:
            return False                # Apple Music, or nothing playing
        account = self.music.account if self.music is not None else None
        return account is None or account.covers.stopped or account.sign_in_id != sign_in

    def _follow_sign_in(self):
        """The Spotify sign-in changed since this window last looked: let go of the song, timing, credit
        and covers of the earlier one, before anything of the new one is shown. Does nothing the second
        time, whether an answer or the news of the change got here first."""
        account = self.music.account if self.music is not None else None
        if (self._spotify_cover_generation() == self._seen_cover_generation
                or account is not None and account.covers.stopped):
            return
        with self.engine._lock:         # the reader may be setting the new sign-in's song meanwhile
            if self._left_behind(self.engine.get_current()):
                self.engine.set_current(None)
        if self._left_behind(self.track):
            self.update_track(None)
        self._forget_spotify_artwork()

    def _spotify_cover_generation(self):
        """The Spotify cover cache's current generation, or None without a Spotify account."""
        account = self.music.account if self.music is not None else None
        return account.covers.generation if account is not None else None

    def _spotify_details_allowed(self, details):
        """Spotify playback details, cover included, are shown only while Spotify is the active provider
        and still connected; an answer read before the covers were last cleared (disconnect, a new sign-in,
        a switch away) is dropped whole, timing included, even if it arrives later. A cover with no stamp
        is not shown. Returns the details to apply, or None."""
        if not details or details.get('provider') != 'spotify':
            return details
        account = self.music.account if self.music is not None else None
        if account is None or account.connection() != 'connected':
            return None
        if self.runtime is not None and self.runtime.session.name != 'spotify':
            return None
        generation = details.get('cover_generation')
        if generation is None:
            return dict(details, thumbnail=None) if details.get('thumbnail') else details
        return details if generation == account.covers.generation else None

    def update_track(self, track):
        if not self._from_active_provider(track):
            return          # queued before a switch, delivered after it
        previous = self.track
        old_views = list(self._views)
        self.track = track
        active = self._active_requests()
        self.attribution_now = views.attribution(track, active, self.history.recent(limit=50)[:20],
                                                 self.history.points_request_ids() or ())
        changed = (track is None) != (previous is None) or (
            track is not None and previous is not None
            and (track.title, track.artist, track.album, track.provider, track.sign_in)
            != (previous.title, previous.artist, previous.album, previous.provider, previous.sign_in))
        if changed and track is not None and old_views:
            # The request that is credited, and no other, flies into place.
            match = next((v for v in old_views if v.id == self.attribution_now.request_id), None)
            if match is not None:
                image = self.thumbs.image(match.art_key)
                if image is not None:
                    key = (track.title, track.artist, track.album)
                    self.session.set_track(track)
                    self.now_page.hero.cover.prime(key, image)
                    self.now_page.fly_from_thread(match, image)
        self.session.set_track(track)
        self.now_page.set_song(track, self.attribution_now)
        self.studio_page.set_song(track, self.attribution_now)
        if changed and track is not None:
            self.field.pulse_rings()
        if track is None:
            self.now_page.hero.progress.clear()
            self.studio_page.progress.clear()
            for window in (self.listen_window, self.mini_window, self.micro_window):
                if window is not None:
                    window.progress.clear()
        self._update_signals()
        self._refresh_compact()
        self.export_feed.changed()

    def _show_credit(self):
        """Who asked for the playing song changed while it plays: Now and the Studio say the same."""
        credit = self.attribution_now
        self.now_page.set_credit(credit)
        self.studio_page.set_song(self.track, credit)

    def update_details(self, details):
        allowed = self._spotify_details_allowed(details)
        if details and allowed is None:
            return          # a Spotify answer after a disconnect or a switch away
        details = allowed
        self.details = details
        self.session.set_details(details)
        if details and self.track is not None and details.get('key') == (self.track.title, self.track.artist,
                                                                          self.track.album):
            for progress in (self.now_page.hero.progress, self.studio_page.progress):
                progress.set_timeline(details.get('position_ms'), details.get('duration_ms'), details.get('updated'),
                                      details.get('playing'))
            for window in (self.listen_window, self.mini_window, self.micro_window):
                if window is not None and window.isVisible():
                    window.progress.set_timeline(details.get('position_ms'), details.get('duration_ms'),
                                                 details.get('updated'), details.get('playing'))
                    if hasattr(window, '_tick_times'):
                        window._tick_times()
        caption = 'Animated cover' if self.session.frame() is not None else ''
        if getattr(self.track, 'provider', '') == 'spotify':
            caption = 'Song and cover from Spotify'     # attribution for Spotify's metadata and artwork
        self.now_page.hero.progress.set_caption(caption)
        self.export_feed.changed()

    def _delivery_line(self, message: str):
        """A line from the delivery worker (its thread), marked when it comes from a step for Spotify."""
        self.bus.status.emit(Said(message, self.auto_queue.spotify_since))

    def _words_gone(self, line) -> bool:
        """The line may name a song of Spotify's, and is from before those were deleted."""
        since = getattr(line, 'spotify_since', None)
        return since is not None and since <= self._spotify_words_gone

    def forget_spotify_words(self, before: float | None = None):
        """Spotify requests were deleted: so are the lines in memory that can name their songs (Activity,
        Studio's delivery steps, Spindle's replies in chat, the answer under the request box, the tray's
        menus), from the lists and from every page, on screen or not. One that is still on its way is
        dropped when it arrives (_words_gone). What viewers typed stays, and so does every other line.
        ``before`` (time.perf_counter()): only lines from up to then; all of them without it."""
        self._spotify_words_gone = max(self._spotify_words_gone, time.perf_counter() if before is None else before)
        self.entries[:] = [e for e in self.entries if not self._words_gone(e[1])]
        self.delivery_log[:] = [e for e in self.delivery_log if not self._words_gone(e[1])]
        self.activity = [line for line in self.activity if not self._words_gone(line)]
        for e in self.chat_log:
            if self._words_gone(e['reply']):
                e['reply'] = ''
        if self._words_gone(self._feedback_line):
            self._feedback_line = ''
            self.local_feedback.setText('')
            self.local_feedback.setVisible(False)
        if self.tray is not None:           # both are filled again each time the menu opens
            self._clear_tray_recovery()
            self._tray_song.setData('')
        self.now_page.set_activity(self.entries, new=False)
        self.activity_page.refresh()
        self.studio_page.lines_deleted()
        if self.stats_page.artists.items:   # it counts artists, and is otherwise only read when it is opened
            self.stats_page.refresh()

    def on_status(self, message: str):
        if self._words_gone(message):
            return                          # said before Spotify's data was deleted
        self.log(message)
        lower = message.lower()
        request_id = self.reasons.observe(message)
        if 'connected to twitch chat' in lower:
            self.twitch_state = 'connected'
            self.twitch_connected_at = time.monotonic()
            self.connect_button.setText('Connected')
            self.connect_button.setEnabled(False)
        elif 'connecting to twitch' in lower or 'authorize twitch in your browser' in lower:
            self.twitch_state = 'connecting'
        elif 'twitch disconnected' in lower:
            self.twitch_state = 'reconnecting' if (self.twitch and self.twitch.running) else 'offline'
            self.twitch_connected_at = None
            self.connect_button.setEnabled(True)
            self.connect_button.setText('Reconnect Twitch')
        elif 'connection failed' in lower:
            self.twitch_state = 'offline'
            self.twitch_connected_at = None
            self.connect_button.setEnabled(True)
            self.connect_button.setText('Reconnect Twitch')
        if ('twitch' in lower or 'channel points' in lower) and self.stack.currentWidget() is self.settings_page:
            self.settings_page.points_section.refresh()     # what can be done now changed
        if 'twitch' in lower or 'channel points' in lower:
            self.points_feed.schedule()                     # Studio's Channel Points section follows
            guide = self.__dict__.get('guide')
            if guide is not None:
                guide.refresh_soon()                        # Now says how viewers can request
        if request_id is not None or any(w in lower for w in DELIVERY_WORDS):
            if 'twitch' not in lower:
                self.delivery_log.insert(0, (datetime.now().strftime('%H:%M:%S'), message, classify(message)))
                del self.delivery_log[40:]
        if request_id is not None:
            self._queue_redraw.start()      # status lines come in bursts: one redraw per pass
        self._status_soon()                 # the strip, numbers and panels: once per pass, not per line

    def _twitch_status(self, client, message: str):
        """A line from a Twitch client. One that was left (Disconnect, Reconnect, another Client ID)
        may still be sending: what it says about its own connection no longer applies here."""
        if client is not self.twitch and any(words in message.lower() for words in TWITCH_CONNECTION_WORDS):
            return
        self.on_status(message)

    def _twitch_code(self, client, code: str, url: str):
        if client is self.twitch:           # else nobody waits for this code any more
            self.show_code(code, url)

    def log(self, message: str):
        if self._words_gone(message):
            return
        since = getattr(message, 'spotify_since', None)
        entry = Said(datetime.now().strftime('%H:%M') + '   ' + message, since)
        self.activity.insert(0, entry)
        self.activity = self.activity[:7]
        when = datetime.now().strftime('%H:%M')
        if message.startswith('Received from @') and ': ' in message:
            who, said = message[len('Received from @'):].split(': ', 1)
            self.chat_log.insert(0, {'when': when, 'who': who, 'message': said, 'reply': ''})
            del self.chat_log[200:]
        elif message.startswith('Replied to @') and ': ' in message:
            who, reply = message[len('Replied to @'):].split(': ', 1)
            for e in self.chat_log:
                if e['who'] == who and not e['reply']:
                    e['reply'] = Said(reply, since)
                    break
            self._refresh_page_soon()
            return    # the reply is shown under its chat line, not as separate activity
        self.entries.insert(0, (when, message, classify(message)))
        del self.entries[300:]
        self.now_page.set_activity(self.entries, self._now_seen())
        self._refresh_page_soon()           # Studio or Activity, once per pass however many lines came

    def _active_requests(self):
        """The queue for display, read without waiting for a chat or delivery write."""
        active = self.history.active()
        return active if active is not None else self.store.active()

    def refresh_queue(self, unseen_too: bool = False):
        """Read the queue and show it. ``unseen_too``: Now is drawn even if nobody can see it (requests
        were deleted, or the provider changed: nothing of before may wait there)."""
        pending = self._active_requests()
        self.reasons.forget_missing({r.id for r in pending})
        alpha_line = bool(self.settings.effective_background_alpha)
        self._views = views.view_requests(pending, native_enabled=self.settings.native_queue_enabled,
                                          background_line=alpha_line, protect_foreground=self.settings.protect_foreground,
                                          reasons=self.reasons.reasons, active_provider=self.provider_session.name)
        recent = self.history.recent(limit=50)
        self._past = [views.past_view(r) for r in recent]
        earlier = [v for v in self._past if v.key == 'played'][:3]
        self.now_page.set_requests(self._views, earlier, self._now_seen())
        if unseen_too:
            self._draw_now()
        if self.stack.currentWidget() is self.studio_page:
            self._page_redraw.stop()        # drawn now: a pending pass would only repeat it
            self.studio_page.refresh()
        if self.stack.currentWidget() is self.settings_page:
            self.settings_page.sync_from_settings()   # e.g. a moderator's !sr on/off
        if self.track is not None:
            # The credit looks no further back than the 20 latest (as update_track does): the same rows,
            # newest first, already read above.
            credit = views.attribution(self.track, pending, recent[:20], self.history.points_request_ids() or ())
            if credit != self.attribution_now:
                self.attribution_now = credit
                self._show_credit()
        self.thumbs.request([v.artwork_id for v in self._views[:30]] + [v.artwork_id for v in self._past[:5]])
        self._status_redraw.stop()          # drawn now: a pending pass would only repeat it
        self._refresh_status_now()
        self._refresh_compact()
        self.export_feed.changed()

    def resolve(self, request_id, action, expect=None):
        """Mark played or remove: the owner's decision, compared against the request as it was
        shown, so a request the worker picked up in the meantime is left alone."""
        if action not in ('played', 'removed'):
            raise ValueError('invalid request status')
        if expect is None:
            v = self._view_for(request_id)
            expect = v.expect if v is not None and v.expect else None
        done = (self.store.owner_mark_played(request_id, expect) if action == 'played'
                else self.store.owner_remove(request_id, expect))
        if done:
            self.log(f'Request #{request_id} marked {action}.')
            self._queue_redraw.start()      # several marked together are redrawn once
        else:
            self._changed_before(request_id)

    def _view_for(self, request_id):
        return next((x for x in self._views if x.id == request_id), None)

    def _changed_before(self, request_id):
        """An owner's action found the request changed since it was shown: say so, change nothing."""
        state = self.store.delivery_state(request_id)
        if state is None:
            now = 'gone'
        else:
            now = _STATE_WORDS.get((state['status'], state['delivery_phase'])) or _STATUS_WORDS.get(
                state['status'], state['status'])
        self.log(f'Request #{request_id} changed before your action (now {now}). Nothing was done.')
        self.refresh_queue()

    def confirm(self, title: str, body: str, confirm: str, detail: str = '') -> bool:
        """Ask one careful question. Cancel is the default; closing cancels."""
        dialog = self.style_dialog(ConfirmDialog(title, body, confirm, detail=detail, parent=self))
        accepted = bool(dialog.exec())
        dialog.deleteLater()
        return accepted

    def confirm_retry(self, v) -> bool:
        """Ask before sending an uncertain request again. Cancel is the default; closing cancels."""
        player = views.player_of(v)
        dialog = self.style_dialog(ConfirmDialog(
            'Send it again?',
            f'Spindle could not tell whether “{v.title}” reached {player}. The earlier add may already be '
            'in the queue, so sending it again could make the song play twice.',
            'Send again', detail=f'Look in {player} first. If the song is there, choose Cancel and mark it played or '
                                 'resolved instead.', parent=self))
        accepted = bool(dialog.exec())          # Accepted is 1; Cancel, Esc and closing are 0
        dialog.deleteLater()
        return accepted

    def save_diagnostics(self):
        """Collect controls in a background COM worker; leave Apple Music alone."""
        if not self.provider_session.is_apple:
            self.log(f'Inspect Apple Music is for Apple Music only. {self.player_name()} diagnostics are in '
                     'Settings and Activity.')
            return
        for b in self.inspect_buttons:
            b.setEnabled(False)
        self.log('Inspecting Apple Music controls without changing playback…')

        def work():
            try:
                report = self.native_queue.diagnose()
                support_bundle.record_inspection(report)      # its numbers only, never the report
                # Avoid modifying the report with music metadata or credentials.
                folder = data_dir() / 'diagnostics'
                folder.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
                path = folder / f'apple-music-controls-{stamp}.json'
                tmp = path.with_suffix('.tmp')
                tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
                tmp.replace(path)
                keep_newest_inspections(folder)
                self.bus.diagnostics_finished.emit(str(path))
            except Exception as exc:
                support_bundle.record_exception(exc, 'apple_inspect')
                self.bus.diagnostics_finished.emit(
                    f'ERROR: Apple Music inspection could not be saved ({type(exc).__name__}).'
                )

        threading.Thread(target=work, daemon=True, name='InspectAppleMusic').start()

    def diagnostics_done(self, result: str):
        for b in self.inspect_buttons:
            b.setEnabled(True)
        if result.startswith('ERROR:'):
            self.log(result)
            return
        path = Path(result)
        self.log('Apple Music inspection saved to ' + str(path))
        self.log('You can upload that JSON to diagnose native queue controls. No upload was performed.')
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def make_support_dialog(self, parent=None, choose_path=None):
        """The support bundle preview (spindle.gui.support), read from this window's state now."""
        from .gui.support import SupportBundleDialog
        self.settings_page.flush()          # a settings edit still waiting to save is what the bundle shows
        dialog = SupportBundleDialog(lambda: support_bundle.collect(self), choose_path=choose_path,
                                     on_saved=lambda path: self.log('Support bundle saved. Nothing was sent.'),
                                     parent=parent or self)
        return self.style_dialog(dialog)

    def save_support_bundle(self, parent=None):
        """Preview what a support bundle holds and save it where the streamer chooses. Never sends it."""
        dialog = self.make_support_dialog(parent)
        dialog.exec()
        dialog.deleteLater()

    def open_diagnostics_folder(self):
        folder = data_dir() / 'diagnostics'
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def send_to_apple_music(self, request_id: int):
        """Request a single serialized worker retry/check, never a parallel Add.

        The previous Retry button launched a second native queue operation
        alongside the background worker, risking two insertions. All requests
        now pass through the one durable, idempotent worker.
        """
        if not self.settings.native_queue_enabled:
            self.log('Enable automatic Apple Music requests in Settings first.')
            return
        active = next((r for r in self.store.active() if r.id == request_id), None)
        if not active:
            self.log(f'Request #{request_id} is no longer pending.')
            return
        if active.status == 'verifying':
            self.log(
                f'Checking request #{request_id} without sending another Add '
                'to Queue action.'
            )
        elif active.status == 'pending':
            self.log(f'Waking automatic delivery for request #{request_id}.')
        else:
            self.log(f'Request #{request_id} is already marked as queued.')
            return
        self.auto_queue.wake(request_id)

    def open_url(self, url):
        # Only an Apple Music page or a canonical Spotify track page; nothing else is ever opened.
        if views.is_safe_link(url):
            QDesktopServices.openUrl(QUrl(url))

    def _request_action(self, request_id: int, name: str, shown=None):
        """Every request action maps onto the original handlers or one store decision. The owner's
        decisions compare and set against the request as it was shown: ``shown`` is the state the
        menu or row displayed when it was drawn, so a redraw while a menu was open does not move the
        check forward. Without it, the latest drawn state is used. Nothing here goes around the
        delivery worker."""
        v = self._view_for(request_id)
        expect = tuple(shown) if shown else (tuple(v.expect) if v is not None and v.expect else None)
        apple_row = v is None or v.provider == 'apple_music'
        if name == 'open':
            v = next((x for x in self._views + self._past if x.id == request_id), None)
            if v is not None:
                self.open_url(views.safe_link(v.provider, v.track_id, v.url))
        elif name == 'wake' or (name == 'check' and apple_row):
            self.send_to_apple_music(request_id)
        elif name == 'check':
            self.check_queue(v)
        elif name == 'played':
            self.resolve(request_id, 'played', expect)
        elif name == 'remove':
            if v is not None and v.status == 'verifying':
                # It may already be in the player: removing cannot cancel it there.
                self.log(f'Request #{request_id} may already be in {views.player_of(v)}. Use Mark resolved to stop '
                         'tracking it; nothing is cancelled there.')
                return
            self.resolve(request_id, 'removed', expect)
        elif name == 'resolve':
            self.resolve_uncertain(v, request_id, expect)
        elif name == 'retry':
            self.retry_uncertain(v, request_id, expect)

    def check_queue(self, v):
        """One read-only look at an append-only provider's queue, on the delivery worker's thread."""
        if v.provider != self.provider_session.name:
            self.log(f'Request #{v.id} belongs to {views.player_of(v)}, which is not the active provider. Only the '
                     'active provider can be checked.')
            return
        self.log(f'Checking {views.player_of(v)} once for request #{v.id} (read only).')
        self.auto_queue.request_check(v.id)

    def resolve_uncertain(self, v, request_id, expect=None):
        """Stop tracking a request that may be in the player. Nothing is cancelled there."""
        player = views.player_of(v) if v is not None else self.player_name()
        if expect is None:
            expect = v.expect if v is not None and v.expect else None
        if self.store.owner_resolve(request_id, player, expect=expect):
            self.log(f'Request #{request_id} marked resolved. Spindle stopped tracking it; nothing was cancelled '
                     f'in {player}.')
            self._queue_redraw.start()
        else:
            self._changed_before(request_id)

    def retry_uncertain(self, v, request_id, expect=None):
        """Send an uncertain request again, only after the owner confirms the duplicate risk."""
        if expect is None:
            expect = tuple(v.expect) if v is not None and v.expect else None
        if v is None or v.phase != 'quarantined' or (expect and tuple(expect) != tuple(v.expect)):
            self._changed_before(request_id)
            return
        if not self.confirm_retry(v):
            self.log(f'Request #{request_id} was not sent again.')
            return
        if self.store.retry_uncertain(request_id, acknowledge_duplicate_risk=True, expect=expect or None):
            self.log(f'Request #{request_id} goes back in line at your request. If the earlier add went in, the song '
                     'may play twice.')
            self.auto_queue.wake(request_id)
            self._queue_redraw.start()
        else:
            self._changed_before(request_id)

    # ================================================================== recovery from anywhere

    def unresolved_views(self):
        """Live requests the owner may need to settle (needs a look, being checked), in order. Held
        requests only wait for their provider and are not listed."""
        return [v for v in self._views if v.key in views.UNRESOLVED_KEYS]

    def recovery_actions(self, v):
        """(name, icon, label, tip, enabled) for one request, in the order Now and the Studio use and
        with their wording. Opening the Apple Music page is left to Now and the Studio. Check is
        available only where it can run: Apple Music's own check, or a read of the active
        provider's queue when that provider adds to a queue."""
        out = []
        active = self.provider_session
        for name in views.ACTION_ORDER:
            if name not in v.actions or name == 'open':
                continue
            icon, label, tip = views.action_text(v, name)
            enabled = True
            if name == 'check':
                if v.provider == views.APPLE:
                    enabled = active.is_apple
                else:
                    enabled = v.provider == active.name and active.profile.placement == 'append'
                if not enabled:
                    tip = (f'Only the active provider can be checked. {views.player_of(v)} is not active '
                           f'({active.profile.display_name} is).')
            elif name == 'retry':
                enabled = v.phase == 'quarantined'
            out.append((name, icon, label, tip, enabled))
        return out

    def open_request_in_studio(self, request_id: int):
        """The full details of one request: the dashboard, the Studio tab it is in, the row selected."""
        v = self._view_for(request_id)
        self.show_dashboard()
        self.rail.select('studio')
        self.studio_page.show_tab('look' if v is not None and v.key == 'look' else 'next')
        self.studio_page.select_request(request_id)

    # ================================================================== provider (preview and tests only)

    def _active_session(self):
        """The provider intake and delivery use now: the runtime's, when there is one."""
        return self.runtime.session if self.runtime is not None else self.provider_session

    def _ensure_runtime(self):
        """The switch for intake, delivery and this window, made when a second provider exists."""
        if self.runtime is None:
            from .providers.runtime import ProviderRuntime
            make_runtime = self._make_runtime or ProviderRuntime
            self.runtime = make_runtime(self.store, self.engine, self.auto_queue, self.provider_session)
            self.runtime.listeners.append(self._provider_listener)
        return self.runtime

    def _local_cover(self, key):
        """A cover for a provider-scoped key: Spotify's own image (in memory), or a test's."""
        if self._given_artwork is not None:
            image = self._given_artwork(key)
            if image is not None:
                return image
        music = self.music
        if music is None or music.account is None or not str(key).startswith('spotify:'):
            return None
        if music.account.connection() != 'connected' or (
                self.runtime is not None and self.runtime.session.name != 'spotify'):
            return None         # Spotify's covers are shown only while it is the active, connected provider
        covers = music.account.covers
        if covers.on_ready is None:
            covers.on_ready = lambda _id: self.thumbs._landed.emit()     # repaint once a cover lands
        data = covers.get(str(key).split(':', 1)[1])
        if not data:
            return None
        from .gui.artwork import image_from_bytes
        return image_from_bytes(data)

    def _music_changed(self):
        """The Spotify connection changed (a sign-in finished, a Client ID was saved)."""
        music = self.music
        if music is not None and music.account is not None and music.account.covers.on_ready is None:
            music.account.covers.on_ready = lambda _id: self.thumbs._landed.emit()
        self._follow_sign_in()                  # disconnected, signed in again or a new Client ID
        if music is not None:
            self.alternate_session = music.session
        self._music_redraw.start()              # the rest only shows the change: once, in the next pass

    def _show_music_change(self):
        """The export, Settings, the provider panels and the signals follow the Spotify connection."""
        self.export_feed.music_changed()
        self.settings_page.refresh_music()
        self._update_provider_panels()
        self._update_signals()
        self._panels_ahead.start()

    def _forget_spotify_artwork(self):
        """Remove every Spotify cover this window holds: the row covers in memory, the still behind the
        hero and the compact players, each cover view's scaled copies, a cover in flight, the last
        playback details and any thumbnail already drawn into a label. When Spotify is not the active
        provider its cover cache is emptied too. Apple Music's covers stay. (Python and Qt may keep freed memory until it
        is reused; nothing here claims the bytes are overwritten.)"""
        from PySide6.QtGui import QImage
        from .gui.covers import CoverView
        from .gui.now import Flight
        account = self.music.account if self.music is not None else None
        spotify_active = self.runtime is not None and self.runtime.session.name == 'spotify'
        if account is not None and not spotify_active:
            account.covers.clear()
        self._seen_cover_generation = self._spotify_cover_generation()
        self.thumbs.forget_prefix('spotify:')
        self.session.forget_still('spotify')
        views = list(self.findChildren(CoverView))
        for window in (self.listen_window, self.mini_window, self.micro_window):
            if window is not None:
                views += window.findChildren(CoverView)
        for view in views:
            view.forget_artwork()
        for flight in self.findChildren(Flight):
            flight.image = QImage()                  # it deletes itself when its time is up
            flight.hide()
        if self.details and self.details.get('provider') == 'spotify':
            self.details = None
        self.refresh_queue(unseen_too=True)
        if self.stack.currentWidget() is not self.studio_page:
            self.studio_page.refresh()               # hidden: the redraw above did not reach it
        self.studio_page.inspector.repaint_thumb()   # also for a request that reads the same as before
        for window in (self.listen_window, self.mini_window, self.micro_window):
            if window is not None:
                window.refresh()                     # hidden ones too: Listen's next-up thumbnail

    def _prune_spotify(self):
        self._tidy_points()                 # first: a request is kept until its points are decided
        pruned = self.music is not None and self.music.prune()
        if pruned:
            self._tidy_points()             # what was kept of a redemption goes with its request
        # The lines about requests finished that long ago are at least as old.
        self.forget_spotify_words(time.perf_counter() - SPOTIFY_RETENTION_DAYS * 86400)
        if pruned:
            self.refresh_queue(unseen_too=True)

    def _tidy_points(self):
        try:
            self.points.prune()
        except Exception as exc:
            self.log(f'Channel Points could not be tidied up: {type(exc).__name__}')

    def switch_provider(self, target):
        """Switch intake, delivery and this window together (developer preview and tests). Raises
        ProviderSwitchBlocked and changes nothing when the switch is refused. A listener that fails
        does not undo the switch: it stands, the log says so, and Refresh tells the listeners again."""
        summary = self.runtime.switch(target)
        if self.runtime.is_current(summary.generation):
            # Otherwise a newer switch has committed since: its own notification told every
            # listener again, and its caller reports how that went.
            self._report_listener_failures(summary.listener_failures)
        return summary

    def refresh_provider_view(self):
        """Tell every listener (this window included) the active provider again."""
        if self.runtime is None:
            return ()
        generation = self.runtime.generation
        failures = self.runtime.rebind()
        if not self.runtime.is_current(generation):
            return failures         # a newer switch has committed meanwhile and reports for itself
        if failures:
            self._report_listener_failures(failures, again=True)
        else:
            self.provider_refresh_needed = False
            self.actions.pop('Refresh provider view', None)
            self.now_page.command.refresh_actions()
            self.log(f'The window is up to date: requests go to {self._active_session().profile.display_name}.')
            self._update_provider_panels()
        return failures

    def _report_listener_failures(self, failures, again: bool = False):
        if not failures:
            return
        name = self._active_session().profile.display_name
        n = len(failures)
        parts = f'{n} part{"s" if n != 1 else ""} of the window'
        if again:
            self.log(f'Refresh did not finish: {parts} still could not update. Requests still go to {name}.')
        else:
            self.log(f'Requests now go to {name}, but {parts} could not update, so some labels may still show '
                     'the previous provider. The switch stands. Choose Refresh to update the window.')
        self.provider_refresh_needed = True
        self.actions['Refresh provider view'] = self.refresh_provider_view
        self.now_page.command.refresh_actions()
        self._update_provider_panels()

    def _provider_listener(self, session):
        """ProviderRuntime calls this on the thread that switched; the window rebinds on its own,
        with the generation of the switch it was told about."""
        from PySide6.QtCore import QThread
        self.export_feed.invalidate()       # local export files go blank before anything else follows the switch
        generation = self.runtime.delivering if self.runtime is not None else None
        if QThread.currentThread() is self.thread():
            self._provider_switched(session, generation)
        else:
            self.bus.provider.emit(session, generation)

    def _provider_switched(self, session=None, generation=None):
        """Intake and delivery switched together: follow them with the media source, the held filter,
        covers and every status line. Layout, playback preferences and windows stay as they are.

        The runtime's session is the authority: a notification can arrive late (from another thread,
        after a newer switch), so the session it carries is only a hint. One for an older generation
        is dropped here, where it would be applied (the newer switch's own notification follows);
        one without a generation (not from the runtime) is ignored if its session is not current."""
        if generation is not None and self.runtime is not None and not self.runtime.is_current(generation):
            return
        current = self._active_session() if self.runtime is not None else session
        if current is None:
            return
        previous = self.provider_session
        if session is not None and session is not current and previous is current:
            return      # a late notification for a session that is no longer active
        self.provider_session = current
        self.export_feed.provider_changed()
        if current.is_apple:
            current.provider.now_playing = self.engine.get_current
        follow = getattr(self.monitor, 'follow', None)
        self.update_track(None)
        self.details = None
        if previous is not current:
            # Nothing of the service left behind stays up, the last song's cover included.
            self.session.forget_still(previous.name)
            self._forget_spotify_artwork()           # a switch away from Spotify, or a reconnect
        if callable(follow):
            follow(current)
        name = current.profile.display_name
        if previous is current:
            self.log(f'The window follows {name} again.')
        elif previous.name == current.name:
            self.log(f'Reconnected to {name}. Every request stays where it is.')
        else:
            self.log(f'Requests now go to {name}. Requests for {previous.profile.display_name} wait here until '
                     f'you switch back.')
        self.points.follow_reward()     # Channel Points: Twitch is asked for redemptions while they can be taken
        self._apply_provider_diagnostics()
        if previous is current:
            self.refresh_queue(unseen_too=True)
        else:
            # The queue was redrawn for the new provider with the covers above, before the monitor could
            # report a song (update_track shows that one). Only the line logged since may wait in Now.
            self._draw_now()
        self._update_numbers()
        # The page on screen rewords itself for the new provider (Activity, Stats, Settings). The queue's
        # redraw, in either case, has already done so for the Studio when that is the page.
        shown = next((key for key, page in self.pages.items() if page is self.stack.currentWidget()), None)
        if shown is not None and shown != 'studio':
            self._refresh_page(shown)

    def _apply_provider_diagnostics(self):
        """Apple Music: its inspection, exactly as before. Another provider: no Apple Music controls,
        and the provider diagnostics panel instead."""
        apple = self.provider_session.is_apple
        for b in self.inspect_buttons:
            b.setVisible(apple)
        for page in (self.studio_page, self.activity_page):
            page.show_apple_diagnostics(apple)
        self.settings_page.show_apple_diagnostics(apple, self.provider_session.profile.display_name)
        if apple:
            self.actions['Inspect Apple Music'] = self.save_diagnostics
        else:
            self.actions.pop('Inspect Apple Music', None)
            while self._build_provider_panel():
                pass                    # those not built ahead
        for panel in self.provider_panels:
            panel.setVisible(not apple)
        self.now_page.command.refresh_actions()
        self._update_provider_panels()

    PANEL_PAGES = (('studio', True), ('activity', False), ('settings', False))     # page, compact

    def _build_provider_panel(self) -> bool:
        """Build the next provider diagnostics panel, hidden. False when all of them are there."""
        built = len(self.provider_panels)
        if built == len(self.PANEL_PAGES):
            return False
        from .gui.provider_health import ProviderHealthPanel
        key, compact = self.PANEL_PAGES[built]
        panel = ProviderHealthPanel(self.tokens, compact=compact)
        panel.hide()                    # until another provider is active: its page may be on screen
        panel.refresh_requested.connect(self.refresh_provider_view)
        self.pages[key].set_provider_panel(panel)
        self.provider_panels.append(panel)
        return True

    def _build_panels_ahead(self):
        """Once Spotify is connected, one panel per pass of the event loop, so the first switch to it does
        not have to build them all. Someone who is not signed in to Spotify gets none."""
        account = self.music.account if self.music is not None else None
        if self._shut_down or account is None or len(self.provider_panels) == len(self.PANEL_PAGES):
            return
        if account.connection() == 'connected' and self._build_provider_panel():
            self._panels_ahead.start()

    def provider_health(self):
        """The active provider's diagnostics in plain words, or None for Apple Music."""
        session = self.provider_session
        if session.is_apple:
            return None
        from .gui.provider_health import connection_state, describe
        return describe(session, self.auto_queue.health(), connection=connection_state(session.provider),
                        native_enabled=self.settings.native_queue_enabled)

    def _health_changed(self, session=None):
        """The worker's diagnostics changed (queued here from its thread). Dropped when they concern
        a session that is no longer active, and when there is no provider panel (a normal run)."""
        if self._stale(session) or not self.provider_panels or self.provider_session.is_apple:
            return
        self._panels_redraw.start()

    def _update_provider_panels(self):
        if not self.provider_panels or self.provider_session.is_apple:
            return
        report = self.provider_health()
        for panel in self.provider_panels:
            panel.show_report(report, self.provider_refresh_needed)
        # One update when a wait ends, so the panel never claims a wait that is over. Nothing ticks.
        wait = self.provider_session.paused_for(self.auto_queue.clock)
        if wait > 0:
            if not hasattr(self, '_provider_wait_timer'):
                self._provider_wait_timer = QTimer(self, singleShot=True)
                self._provider_wait_timer.timeout.connect(self._update_provider_panels)
            self._provider_wait_timer.start(int(wait * 1000) + 250)

    def _command_entered(self):
        if self.query.run_or_none():
            return
        self.add_local()

    LOCAL_FEEDBACK_MS = 9000
    _feedback_line = ''             # what the line under the request box says

    def _show_local_feedback(self, message, *, hide_after=True):
        """The line under the request box. One timer for every message, restarted each time, so an
        earlier message's timer never hides a newer one."""
        timer = getattr(self, '_local_feedback_timer', None)
        if timer is None:
            timer = self._local_feedback_timer = QTimer(self, singleShot=True)
            timer.timeout.connect(lambda: self.local_feedback.setVisible(False))
        timer.stop()
        self.local_feedback.setVisible(True)
        self._feedback_line = message
        self.local_feedback.setText(message)
        if hide_after:
            timer.start(self.LOCAL_FEEDBACK_MS)

    def _query_edited(self, _text=''):
        self._query_revision = getattr(self, '_query_revision', 0) + 1

    def add_local(self):
        raw = self.query.text().strip()
        if not raw:
            return
        if getattr(self, '_local_busy', False):
            return          # one request from the box at a time; Enter while searching does nothing
        from .gui.now import local_request_text
        text, problem = local_request_text(raw)
        if problem:          # a pasted chat command the box cannot run: nothing is sent, the text stays
            self._show_local_feedback(problem)
            return
        self._local_busy = True
        self._local_revision = getattr(self, '_query_revision', 0)
        self.add_button.setEnabled(False)
        self._show_local_feedback('Searching Apple’s catalog…' if self.provider_session.is_apple
                                  else f'Searching {self.player_name()}…', hide_after=False)

        def work():
            try:
                result = self.engine.handle(
                    'local', 'Streamer', f'!sr {text}',
                    is_moderator=True, is_broadcaster=True,
                )
            except Exception as exc:
                result = f'Could not complete request: {exc}'
            self.bus.local_result.emit(result or 'Could not process that request.', raw)
        self.start_worker(work, 'Request box')

    def local_done(self, response, submitted=''):
        """A request from the box finished. Saved: the box is cleared, but only if nothing was typed in
        it since it was sent (text typed meanwhile is kept, even if it reads the same). Refused or
        failed: the text stays to fix and retry."""
        self._local_busy = False
        self.add_button.setEnabled(True)
        if self._words_gone(response):
            response = 'Spotify was disconnected meanwhile. Please send your request again.'
        message = response if isinstance(response, str) else str(response)
        self._show_local_feedback(message)
        self.log(message)
        saved = getattr(response, 'request_id', None) is not None
        untouched = getattr(self, '_query_revision', 0) == getattr(self, '_local_revision', None)
        if saved and untouched and self.query.text().strip() == submitted:
            self.query.clear()
        self._local_revision = None

    def open_settings_section(self, key: str):
        """The Settings page at one group (for example 'twitch' or 'music'); the page's first group if
        it has no group by that name."""
        self.show_page('settings')
        page = self.settings_page
        groups = getattr(page, 'groups', {})
        if key in groups:
            page.scroll_to(key)

    def open_twitch_settings(self, note: str = ''):
        """The Twitch Client ID field on the Settings page, with the cursor in it."""
        self.open_settings_section('twitch')
        if note:
            self.settings_page.twitch_state.setText(note)       # beside Connect Twitch
        self.settings_page.form.client.setFocus(Qt.FocusReason.OtherFocusReason)

    def ask_for_twitch_client_id(self):
        """Connecting needs a Client ID: take the owner to the field for it on the Settings page,
        instead of a modal that could be closed with nothing done."""
        self.open_twitch_settings(TWITCH_CLIENT_ID_NEEDED)
        self.log(TWITCH_CLIENT_ID_NEEDED)

    def open_settings(self):
        """Older callers asked for a modal Settings dialog here. Settings has one home now, the Settings
        page, with every field the dialog had: this opens it. SettingsDialog stays importable for
        scripts that build it themselves."""
        self.open_settings_section('twitch')

    # ------------------------------------------------------------------ request controls (Studio)

    def set_intake_open(self, open_: bool) -> None:
        """Requests open or paused: whether new requests are taken. Waiting requests still go out."""
        self.settings.requests_enabled = bool(open_)
        self.settings.save()
        self.log('Requests are open again.' if open_ else
                 'Requests are paused: new requests are refused. Waiting requests still go out.')
        self.settings_page.sync_from_settings()
        self.refresh_queue()

    def how_viewers_request(self) -> str:
        """How viewers can request songs now, or why they cannot (for Now's and Studio's empty lists)."""
        problem = closed = ''
        if request_mode(self.settings) != CHAT:
            if self.points.open_to_viewers():
                closed = self.points.reward_closed()
            else:
                problem = self.points.availability().sentence
        return how_viewers_request(self.settings, problem, closed)

    def show_how_viewers_request(self) -> None:
        """The mode or the reward changed in Settings: Now and Studio explain it as it is now."""
        self.guide.refresh()
        self.refresh_queue()

    def request_mode_changed(self) -> None:
        """How viewers request songs was changed in Settings: say it, and show it where it is explained."""
        self.log(f'How viewers request songs: {dict(MODES)[request_mode(self.settings)]}.')
        self.show_how_viewers_request()

    def set_sending(self, on: bool) -> None:
        """Sending on or paused: whether waiting requests go to the music service. Intake is unchanged.
        A request already being sent finishes; nothing more starts until sending is resumed."""
        self.settings.native_queue_enabled = bool(on)
        self.settings.save()
        self.apply_core_settings()

    def _clearable_count(self) -> int:
        """How many requests Clear Pending would remove, read without waiting for a writer (the same
        condition as QueueStore.clearable, on the read-only connection the interface uses)."""
        active = self.history.active()
        if active is None:
            return 0                     # unreadable for a moment: the button waits for the next refresh
        name = self.provider_session.name
        return sum(r.status == 'pending' and r.delivery_outcome != 'uncertain' and r.provider == name
                   for r in active)

    def clear_waiting(self) -> list[int]:
        """Clear Pending: after a preview and a confirmation, remove every request of the active service
        that was never sent. Requests being sent, sent, accepted, confirmed, quarantined or uncertain are
        never touched, and nothing is removed from the music service's own queue."""
        player = self.player_name()
        waiting = self.store.clearable(self.provider_session.name)
        if not waiting:
            self.log('No waiting requests to clear.')
            return []
        n = len(waiting)
        points_note = ''
        try:
            preview = self.points.preview_removal([r.id for r in waiting])
        except Exception:
            preview = {}
        if preview.get('refund'):
            k = preview['refund']
            points_note += f' {k} paid with Channel Points get{"s" if k == 1 else ""} the points back.'
        if preview.get('held'):
            k = preview['held']
            points_note += (f' {k} paid with Channel Points wait{"s" if k == 1 else ""} for you to refund or complete in '
                            'Twitch (automatic refunds are off).')
        if preview.get('review'):
            k = preview['review']
            points_note += (f' {k} paid with Channel Points {"is" if k == 1 else "are"} left to you to complete or refund: the '
                            'song may have been added by the earlier try.')
        points_note += external_note(preview.get('external', 0))
        again = sum(not never_added(r.attempts, r.delivery_outcome, r.adds_refused) for r in waiting)
        if again:                           # sent again by the streamer after an uncertain add
            body = (f'{"These requests are" if n != 1 else "This request is"} waiting and will be removed from Spindle. '
                    f'{again if n != 1 else "It"} may already be in {player} from an earlier try.')
        else:
            body = (f'{"These requests have" if n != 1 else "This request has"} not been sent to {player} and will be '
                    'removed from Spindle.')
        shown = '\n'.join(f'• {r.title} — {r.artist} (@{r.viewer_name})' for r in waiting[:5])
        if n > 5:
            shown += f'\n…and {n - 5} more'
        if not self.confirm(f'Clear {n} waiting request{"s" if n != 1 else ""}?',
                            body + '\n\n' + shown,
                            'Clear waiting',
                            detail=f'Only the requests listed are removed. Requests already sent, being sent '
                                   f'right now, or uncertain (they may have reached {player}) are never touched, '
                                   f'and nothing is removed from {player} itself. A request that starts sending '
                                   'before you confirm is kept.' + points_note):
            return []
        removed = self.store.clear_pending([r.id for r in waiting])
        self.log(clear_summary(len(removed), [self.store.delivery_state(r.id) for r in waiting
                                              if r.id not in set(removed)]))
        for listener in list(self.cleared_listeners):
            try:
                listener(removed)
            except Exception as exc:          # a listener's problem never undoes the clear
                self.log(f'After clearing: {exc}')
        self.refresh_queue()
        return removed

    def apply_core_settings(self):
        """What open_settings did after the dialog was accepted (shared with the Settings page)."""
        self._twitch_client_id_applied()
        self.native_queue.allow_focus_handoff = self.settings.effective_focus_handoff
        self.native_queue.protect_foreground = self.settings.protect_foreground
        self.native_queue.background_alpha = self.settings.effective_background_alpha
        if self.settings.live_only and self.twitch is not None:
            self.twitch.watch_stream()   # 'Only while live' turned on while connected
        self.auto_queue.wake()
        self.log(
            ('Sending requests is on.' if self.settings.native_queue_enabled
             else 'Sending paused: requests are taken and wait until you resume.')
            + (' Background delivery is on.'
               if self.settings.effective_background_alpha else '')
        )
        self.settings_page.reload()
        self.refresh_queue()

    def connect_twitch(self):
        if self._shut_down:
            return                  # a Channel Points answer that came late asks for a reconnect
        if self._services is not None and getattr(self._services, 'twitch', True) is False:
            self.log('Twitch chat is not connected in this window.')
            return
        if self.twitch and self.twitch.running:
            return
        if self.twitch is not None and self.twitch_state in ('connecting', 'connected', 'reconnecting'):
            return   # a client is already starting or running: never two chat sessions
        if not self.settings.twitch_client_id:
            self.ask_for_twitch_client_id()
            return
        self.connect_button.setText('Connecting…'); self.connect_button.setEnabled(False)
        self.twitch_state = 'connecting'
        self._update_signals()
        guide = getattr(self, 'guide', None)
        if guide is not None:
            guide.refresh_soon()
        from .channel_points import scope_for
        points = self.points if self.settings.channel_points_enabled else None
        allow, self._allow_points = self._allow_points, False
        managed = (self.settings.channel_points_reward_managed
                   or not self.settings.channel_points_reward_id)   # managing until a read-only reward is chosen
        client = TwitchClient(self.settings.twitch_client_id, self.engine,
                              lambda message: self.bus.twitch_status.emit(client, message), self.bus.chat.emit,
                              lambda code, url: self.bus.device_code.emit(client, code, url), rewards=points,
                              extra_scopes=scope_for(managed) if (points is not None or allow) else '',
                              ask_extra_scopes=allow)
        self.twitch = client
        self.start_worker(lambda: asyncio.run(client.run()), 'Twitch')

    def reconnect_twitch(self, allow_points: bool = False) -> None:
        """Leave chat and connect again with the saved login, so a Channel Points change applies now.
        ``allow_points``: the sign-in also asks Twitch for the Channel Points permission (the streamer
        clicked to allow it); a login that already has it is used without asking."""
        self._allow_points = bool(allow_points)
        self._leave_twitch()
        self.connect_twitch()

    def _leave_twitch(self) -> None:
        """Let go of the Twitch client, if there is one, and everything the window says about its connection.
        A client that was left says nothing more about it (_twitch_status), so nobody else clears this."""
        client, self.twitch = self.twitch, None
        if client is not None:
            client.stop()
        self.twitch_state = 'offline'
        self.twitch_connected_at = None
        self.connect_button.setText('Connect Twitch'); self.connect_button.setEnabled(True)
        guide = getattr(self, 'guide', None)
        if guide is not None:
            guide.twitch_problem = ''       # its last words ("Reconnecting in 5 s.") are no longer true
            guide.refresh_soon()
        self._status_soon()

    def twitch_has_login(self) -> bool:
        from .twitch import saved_login_exists
        return saved_login_exists(self.settings.twitch_client_id)

    def disconnect_twitch(self) -> bool:
        """Leave chat and delete the Twitch login saved on this PC, after asking."""
        if not self.confirm('Disconnect Twitch?',
                            'Spindle leaves your chat and deletes the Twitch login saved on this PC.',
                            'Disconnect',
                            detail='Your requests and settings stay. To remove Spindle\'s access at Twitch as well, '
                                   'open Connections in your Twitch account settings.'):
            return False
        return self._disconnect_twitch()

    def _twitch_client_id_applied(self) -> None:
        """The Twitch Client ID changed (or was removed): leave chat if connected with the old one, and
        delete the login saved for it. If Credential Manager refuses, it is said, never used again
        (logins are looked up by Client ID) and deleted at the next start."""
        new = (self.settings.twitch_client_id or '').strip()
        old = getattr(self, '_twitch_id_seen', new)
        self._twitch_id_seen = new
        if old == new or not old:
            return
        from .twitch import forget_saved_login
        if self.twitch is not None:
            self._leave_twitch()
            self._update_signals()
        if forget_saved_login(old):
            self.log('The Twitch Client ID changed. The login saved for the previous one was deleted from this PC.')
            return
        pending = [v for v in getattr(self.settings, 'twitch_undeleted_logins', []) if isinstance(v, str)]
        if old not in pending:
            self.settings.twitch_undeleted_logins = pending + [old]
            try:
                self.settings.save()
            except OSError:
                pass
        self.log('The Twitch Client ID changed, but the login saved for the previous one could not be deleted. '
                 'It is never used with the new Client ID; Spindle tries again when it starts, or remove '
                 '"Spindle Twitch" in Windows Credential Manager.')

    def _retry_undeleted_twitch_logins(self) -> None:
        from .twitch import forget_saved_login
        pending = [v for v in getattr(self.settings, 'twitch_undeleted_logins', []) if isinstance(v, str) and v]
        left = [v for v in pending if v != (self.settings.twitch_client_id or '').strip() and not forget_saved_login(v)]
        if left != pending:
            self.settings.twitch_undeleted_logins = left
            try:
                self.settings.save()
            except OSError:
                pass

    def _disconnect_twitch(self) -> bool:
        from .twitch import forget_saved_login
        self._leave_twitch()
        gone = forget_saved_login(self.settings.twitch_client_id)
        self.log('Disconnected from Twitch. The saved Twitch login was deleted from this PC.' if gone else
                 'Disconnected from Twitch, but the saved login could not be deleted. Remove "Spindle Twitch" in '
                 'Windows Credential Manager.')
        self._update_signals()
        self.settings_page.refresh()
        return gone

    def show_code(self, code, url):
        dialog = self.style_dialog(DeviceCodeDialog(code, url, self))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
        QApplication.instance().quit() if QApplication.instance() else None

    def shutdown(self) -> bool:
        """Stop everything this window started and let go of it. Safe to call again, and on a window that
        was only partly built. It never quits the application: that is closeEvent's.

        Returns whether the request database is no longer in use. A worker thread cannot be stopped
        from outside (Twitch may take seconds to answer the call it is in), and its last write must
        not find the database closed, so while one is still running the database stays open and False
        is returned; calling again later closes it. Waits only for the export's last write (1.5 s),
        the delivery worker (2 s) and the cover lookup (1 s), each at most."""
        if not self._shut_down:
            self._shut_down = True
            self._stop_everything()
        return self._close_store()

    def _stop_everything(self) -> None:
        part = self.__dict__.get        # None for a part a failed start never made

        def stop(what, name, action):
            """One part. If it fails, the others are still stopped."""
            thing = part(name)
            if thing is not None:
                try:
                    action(thing)
                except Exception:
                    log.exception('Closing: %s did not stop cleanly.', what)

        # A window on its way out answers no second start: that one waits for the lock instead.
        stop('second starts', '_instance_server', lambda server: server.close())
        stop('settings', 'settings_page', lambda page: page.flush())    # an edit still waiting to save is kept
        stop('the update check', 'settings_page', lambda page: page.updates.stop())
        stop('requests', 'engine', lambda engine: engine.close())       # nothing new is taken or answered
        # Local export files are blanked ("stopped"), never left half-written.
        stop('local export', 'export_feed', lambda feed: feed.shutdown())
        stop('Twitch', 'twitch', lambda client: client.stop())
        stop('the delayed start of the monitor', '_monitor_start', lambda timer: timer.stop())
        stop('the media monitor', 'monitor', lambda monitor: monitor.stop())
        stop('Spotify', 'music', lambda music: music.close())
        # Calls that never started are cancelled, never sent. The delivery worker is told first, so it
        # takes no other request, and waited for after, so it can record how its last one ended.
        stop('delivery', 'auto_queue', lambda worker: worker.stop_event.set())
        stop('Apple Music calls', 'native_queue', lambda bridge: bridge.shutdown())
        stop('delivery', 'auto_queue', lambda worker: worker.stop())
        stop('what was still on its way', 'bus', lambda _bus: self._detach())
        # Windows of their own: Qt does not delete them with this one, and each refers back to it.
        for name in ('listen_window', 'mini_window', 'micro_window'):
            stop('a compact window', name,
                 lambda window: (window.cover.release(), window.close(), window.deleteLater()))
            setattr(self, name, None)
        stop('row covers', 'thumbs', lambda thumbs: thumbs.stop())
        stop('artwork', 'session', lambda session: session.shutdown())
        stop('history', 'history', lambda history: history.close())     # the interface's read-only view
        stop('the tray icon', 'tray', lambda tray: tray.hide())
        stop('the tray menu', '_tray_menu', lambda menu: menu.deleteLater())    # also a window of its own

    def _detach(self) -> None:
        """Nothing that arrives late touches the window: its timers, the signals worker threads use and
        their calls already on the way, and its place on lists that may outlive it."""
        timers = self.findChildren(QTimer)
        for timer in timers:
            timer.stop()
            timer.blockSignals(True)        # started again by a late change, it still does nothing
        for animation in self.findChildren(QAbstractAnimation):
            animation.stop()
        crossed = [self.__dict__.get(name)
                   for name in ('bus', 'music', 'session', 'thumbs', 'points_feed', 'export_feed')]
        for source in crossed:
            if source is not None:
                source.blockSignals(True)
        for receiver in (self, *crossed, *timers):
            if receiver is not None:
                QCoreApplication.removePostedEvents(receiver, QEvent.Type.MetaCall.value)
        if self.__dict__.get('points_feed') is not None:
            self.points_feed.stop()
        runtime, page = self.__dict__.get('runtime'), self.__dict__.get('settings_page')
        if runtime is not None and self._provider_listener in runtime.listeners:
            runtime.listeners.remove(self._provider_listener)
        listeners = self.blocklist.listeners if page is not None else []
        if page is not None and page.blocklist_section._changed_elsewhere in listeners:
            listeners.remove(page.blocklist_section._changed_elsewhere)

    def _close_store(self) -> bool:
        store = self.__dict__.get('store')
        if store is None:
            return True
        delivery, bridge = self.__dict__.get('auto_queue'), self.__dict__.get('native_queue')
        threads = [*self._workers, getattr(delivery, 'thread', None),
                   getattr(self.__dict__.get('monitor'), '_thread', None),
                   *(getattr(bridge, 'workers', list)() if bridge is not None else ())]
        busy = sorted({t.name for t in threads if t is not None and t.is_alive()})
        if busy:
            log.info('The request database is left open: %s may still use it.', ', '.join(busy))
            return False
        if self._owns_store:
            store.close()
        return True

    # ================================================================== signals and numbers

    def _delivery_signal(self):
        if not self.settings.native_queue_enabled:
            return 'wait', 'Sending paused'
        if not self.provider_session.is_apple:
            if self.provider_session.paused_for(self.auto_queue.clock) > 0:
                return 'wait', f'{self.player_name()} asked Spindle to wait'
            return 'ok', f'Adding to {self.player_name()}'
        if self.background_line():
            return 'ok', 'Background delivery on'
        if self.settings.protect_foreground:
            return 'ok', 'Game-safe delivery'
        return 'ok', 'Automatic delivery on'

    def _update_signals(self):
        twitch = {'connected': ('ok', 'Twitch chat connected', False, False),
                  'connecting': ('wait', 'Connecting to Twitch', False, True),
                  'reconnecting': ('wait', 'Reconnecting to Twitch', False, True)}.get(
            self.twitch_state, ('bad', 'Connect Twitch', True, False))
        if self.provider_session.is_apple:
            apple = ('ok', 'Apple Music ready') if self.track is not None else ('wait', 'Apple Music not playing')
        else:
            player = self.player_name()
            apple = ('ok', f'{player} playing') if self.track is not None else ('wait', f'{player} not playing')
        delivery = self._delivery_signal()
        looks = sum(v.key == 'look' for v in self._views)
        for line in (self.now_page.signals, self.studio_page.signals):
            line.set('twitch', twitch[0], twitch[1], twitch[2], twitch[3])
            line.set('apple', *apple)
            line.set('delivery', *delivery)
            line.set('attention', 'bad', f'{looks} {"needs" if looks == 1 else "need"} a look' if looks else '', link=True)
            line.set('requests', 'ok' if self.settings.requests_enabled else 'wait',
                     'Requests open' if self.settings.requests_enabled else 'Requests closed')
        self.studio_page.set_controls(self.settings.requests_enabled, self.settings.native_queue_enabled,
                                      self._clearable_count(), self.player_name())
        if self.listen_window is not None:
            self.listen_window.signals.set('twitch', twitch[0], twitch[1], False, twitch[3])
            self.listen_window.signals.set('delivery', *delivery)
            # Listen names what needs the owner too (in words, as a link back to the Studio).
            self.listen_window.signals.set('attention', 'bad', f'{looks} {"needs" if looks == 1 else "need"} a look'
                                           if looks else '', link=True)
        if self.tray is not None:
            self.tray.setToolTip('Spindle · ' + twitch[1] + ' · ' + delivery[1])

    def _update_numbers(self):
        session = self._active_session()
        name = session.name if session is not None else None
        stats = self.history.stats('This session', self.session_start, provider=name)
        minutes = None
        if self.twitch_connected_at is not None:
            minutes = int((time.monotonic() - self.twitch_connected_at) // 60)
        if session is not None and not session.is_apple:
            # An append-only service only acknowledges adds: count those, and say so.
            self.now_page.set_numbers(stats.accepted, stats.requesters, minutes,
                                      f'songs {session.profile.display_name} accepted')
        else:
            self.now_page.set_numbers(stats.confirmed, stats.requesters, minutes)

    # ================================================================== windows

    def show_dashboard(self):
        if self._shut_down:
            return
        for window in (self.mini_window, self.micro_window):
            if window is not None and window.isVisible():
                window.hide()
        self._listen_in_front = self._now_covered = False       # about to come in front of Listen, if that is open
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        if self._now_seen():
            self._draw_now(at_once=True)
        self.raise_()
        self.activateWindow()
        self._update_occlusion()

    def open_listen(self):
        if self._shut_down:
            return
        if self.listen_window is None:
            self.listen_window = ListenWindow(self)
            self.listen_window.closed.connect(self._listen_closing)
            self.listen_window.geometryChanged.connect(self._update_occlusion)
            self.listen_window.signals.set('twitch', *self.light_states()[0])
            self.listen_window.signals.set('delivery', *self._delivery_signal())
            self._update_signals()          # and what needs a look, if anything
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        if not self.listen_window.isVisible():
            self.listen_window.setGeometry(screen)
        self._style_container(self.listen_window)
        self.listen_window.show()
        QTimer.singleShot(0, self._update_occlusion)
        self.listen_window.raise_()
        self.listen_window.activateWindow()
        if self.details:
            self.update_details(self.details)

    def _compact(self, which):
        if which == 'mini':
            if self.mini_window is None:
                self.mini_window = MiniWindow(self)
                self.mini_window.expand.connect(self.show_dashboard)
                self.mini_window.smaller.connect(self.open_micro)
            return self.mini_window
        if self.micro_window is None:
            self.micro_window = MicroWindow(self)
            self.micro_window.expand.connect(self.show_dashboard)
        return self.micro_window

    def open_mini(self):
        if self._shut_down:
            return
        if self.micro_window is not None:
            self.micro_window.hide()
        self._style_container(self._compact('mini'))
        self._compact('mini').open()
        self.hide()
        if self.details:
            self.update_details(self.details)

    def open_micro(self):
        if self._shut_down:
            return
        if self.mini_window is not None:
            self.mini_window.hide()
        self._style_container(self._compact('micro'))
        self._compact('micro').open()
        self.hide()
        if self.details:
            self.update_details(self.details)

    def _refresh_compact(self):
        self._compact_redraw.start()

    def _refresh_compact_now(self):
        for window in (self.mini_window, self.micro_window, self.listen_window):
            if window is not None and window.isVisible():
                window.refresh()

    def changeEvent(self, event):
        super().changeEvent(event)
        # Restored, or in front of Listen again. (Qt also sends these while the window is being built.)
        if event.type() == QEvent.Type.ActivationChange and getattr(self, 'listen_window', None) is not None:
            self._update_occlusion()
        elif event.type() == QEvent.Type.WindowStateChange and self.stack is not None and self._now_seen():
            self._draw_now()

    def showEvent(self, event):
        super().showEvent(event)
        if self._now_seen():
            self._draw_now()          # changes that came while the window was hidden: before the first frame
        dark_title_bar(self, self.atmosphere.tokens.base)
        if stylesheet(self.atmosphere.tokens) != getattr(self, '_css', None):
            self._restyle()           # the album changed while every window was hidden

    stack = None                    # until build_ui
    _now_covered = False            # Listen hides the whole dashboard, Now included
    _listen_in_front = False        # of the dashboard: the one of the two that was active last

    def _listen_closing(self):
        """Listen is about to close: Now is drawn while it is still covered, so what appears is current."""
        if self._shut_down:
            return                    # Spindle itself is closing: nothing appears, and nothing may call back
        if self._now_covered:
            self._now_covered = False
            if self._now_seen():
                self._draw_now(at_once=True)
        QTimer.singleShot(0, self._update_occlusion)

    def _update_occlusion(self):
        """A full-screen Listen window over the dashboard: the hidden cover stops drawing and decoding for it."""
        if self._shut_down:
            return                    # asked for just before closing; the window may already be gone
        lw = self.listen_window
        if self.isActiveWindow():
            self._listen_in_front = False
        elif lw is not None and lw.isActiveWindow():
            self._listen_in_front = True
        covered = bool(lw is not None and lw.isVisible() and not self.isMinimized()
                       and lw.frameGeometry().contains(self.frameGeometry()))
        cover = self.now_page.hero.cover
        if cover.suppressed != covered:
            cover.suppressed = covered
            self.session.views_changed()
            self.field.set_occluded(covered)
        # Now waits only if it is certainly out of sight: the dashboard can also be the one in front.
        self._now_covered = covered and self._listen_in_front and not lw.isMinimized()
        if self._now_seen():
            self._draw_now()


def clear_summary(removed: int, kept_states) -> str:
    """What Clear waiting did, counted honestly: how many were removed, and for each one kept, why
    (it started sending between the preview and the confirmation, it was already gone, or it
    changed in another way). ``kept_states`` are the stored states of the requests left alone."""
    out = f'Cleared {removed} waiting request{"s" if removed != 1 else ""}.'
    started = gone = other = 0
    for state in kept_states:
        if state is None or state.get('status') in ('removed', 'played'):
            gone += 1
        elif state.get('status') in ('verifying', 'queued'):
            started += 1
        else:
            other += 1
    if started:
        out += f' {started} had started sending meanwhile and {"were" if started != 1 else "was"} kept.'
    if gone:
        out += f' {gone} had already left the list meanwhile (played or removed).'
    if other:
        out += f' {other} changed meanwhile and {"were" if other != 1 else "was"} left as {"they were" if other != 1 else "it was"}.'
    return out


INSTANCE_NAME = 'Vatari.Spindle.instance'
SECOND_START_SECONDS = 8            # how long a second start waits for a Spindle that is still closing


def _already_running(app) -> bool:
    """True if another Spindle is running for this user (it is asked to come forward).

    Two copies would run two chat sessions and two delivery workers on one
    request database, answering every command twice (audit, Nov 24, 2026).

    A Spindle on its way out answers nobody but keeps the lock until its last call to Twitch has ended:
    then the lock is tried again for a few seconds. ``app._spindle_unanswered`` says that did not help.
    """
    from PySide6.QtCore import QLockFile
    from PySide6.QtNetwork import QLocalSocket
    lock = QLockFile(str(data_dir() / 'spindle.lock'))
    lock.setStaleLockTime(0)
    give_up = time.monotonic() + SECOND_START_SECONDS
    while not lock.tryLock(0):
        socket = QLocalSocket()
        socket.connectToServer(INSTANCE_NAME)
        if socket.waitForConnected(500):
            socket.write(b'show')
            socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return True
        if time.monotonic() >= give_up:
            app._spindle_unanswered = True
            return True
        time.sleep(0.25)
    app._spindle_lock = lock          # held for the life of the process
    return False


def _listen_for_second_launch(window):
    from PySide6.QtNetwork import QLocalServer
    QLocalServer.removeServer(INSTANCE_NAME)
    server = QLocalServer(window)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), window.show_dashboard()))
    server.listen(INSTANCE_NAME)
    window._instance_server = server


def launch() -> int:
    started = time.perf_counter()
    set_app_user_model_id()
    app = QApplication(sys.argv)
    if _already_running(app):
        if getattr(app, '_spindle_unanswered', False):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(None, 'Spindle did not open', 'Another Spindle is still closing, or is not '
                                    'answering, so this one did not start. Wait a moment, then open Spindle again. '
                                    'If it keeps happening, end Spindle in Task Manager first.')
        return 0
    from .gui.collector import install as collect_here
    app._spindle_collector = collect_here(app)      # never on a worker: that can end the process
    # Errors nothing else handled: still reported as before, then a sanitized code is recorded and
    # the streamer is offered safe diagnostics (spindle.gui.support). Installed before the window
    # exists, so an error while starting is offered too (with Close only).
    from .gui.support import install_crash_handler
    started_window = []
    app._spindle_crash_handler = install_crash_handler(
        app, window=lambda: started_window[0] if started_window else None)
    app.setStyle('Fusion')
    app.setQuitOnLastWindowClosed(False)
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    try:
        window = SpindleWindow()
    except StoreMigrationError as exc:
        # The request database could not be opened safely (an interrupted upgrade or restore, a newer
        # Spindle's database): say so instead of closing without a word. Nothing was changed.
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, 'Spindle could not open its request database', str(exc))
        return 1
    started_window.append(window)
    _listen_for_second_launch(window)
    window.show()
    support_bundle.record_timing('startup_seconds', time.perf_counter() - started)
    code = app.exec()
    window.shutdown()       # normally done when the window closed: this closes the database once no worker uses it
    return code
