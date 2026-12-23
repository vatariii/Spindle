"""The shared artwork session: one still cover, one palette, one muted decoder.

Every window (main, immersive, mini, micro) draws from this one session, so
opening more windows never starts another lookup, download or decoder.

* Still cover: the image Windows' media session reports for the playing song.
* Palette: extracted off the UI thread whenever the still changes.
* Motion: the album's official animated cover, when one exists, the streamer
  has seen the artwork notice, animated covers are on and motion is not
  reduced. It plays muted, appears only after its first decoded frame, keeps
  looping across songs of the same album, freezes while playback is paused
  (unless set to keep looping), and is suspended while no cover is visible.

Presentation only: nothing here reads or writes requests or touches delivery.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QObject, QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal, Slot)
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrame

from ..motion import match
from . import theme
from .system import reduce_motion

FADE_MS = 460
MAX_FPS = 30
RELEASE_HIDDEN_MS = 30_000
# Palette extraction is about 45 ms of Python on a worker thread, which shares the interpreter
# with the interface. It starts once the song change's own interface work is done, so the two
# never compete; the 1.4 s colour fade starts that much later. Rapid skips extract only the
# cover that stays.
EXTRACT_DELAY_MS = 300
# Software decoding. Spindle copies every frame to the CPU to paint it, so GPU
# decoding saves little for cover-sized video but loads the GPU driver. Measured on
# Nov 24, 2026 (32-thread CPU, NVIDIA): a 486 px cover took 38 MB and 25 threads in
# software versus 106 MB and 47 threads on the GPU, at similar CPU. Qt reads this
# once, when the first player is created; an explicit setting in the environment wins.
# (An empty value cannot be set on Windows, so a list of empty names is used.)
HW_DECODING_ENV = 'QT_FFMPEG_DECODING_HW_DEVICE_TYPES'
SOFTWARE_DECODING = ','
# FFmpeg sizes its decoder from the number of cores: 16 frame threads for one cover video on a
# 32-thread CPU, plus Qt's own 3 playback threads. Cover videos are at most about 800 px at
# 24 fps, which a few cores decode easily, and fewer frame threads also hold fewer buffers.
DECODER_CPUS = 4
_decoder_cpus_set = False


def limit_decoder_threads(cpus: int = DECODER_CPUS) -> bool:
    """Ask Qt's bundled FFmpeg to plan decoding for a few cores (libavutil's av_cpu_force_count).

    Process-wide and read when a decoder opens, so it is called before the first player is made.
    Returns False when the library or the function is not there; nothing changes then.
    """
    global _decoder_cpus_set
    if _decoder_cpus_set:
        return True
    try:
        import ctypes
        import glob
        import PySide6
        for path in sorted(glob.glob(os.path.join(os.path.dirname(PySide6.__file__), 'avutil-*.dll')), reverse=True):
            force = ctypes.CDLL(path).av_cpu_force_count     # the DLL Qt's FFmpeg plugin loads
            force.argtypes = [ctypes.c_int]
            force.restype = None
            force(int(cpus))
            _decoder_cpus_set = True
            return True
    except (OSError, AttributeError, ImportError):
        pass
    return False

SMART_TIERS = (('tiny', 360), ('small', 486), ('medium', 768), ('balanced', 1080))
TIER_ORDER = {'tiny': 0, 'small': 1, 'medium': 2, 'balanced': 3, 'maximum': 4}


def image_from_bytes(data: bytes | None) -> QImage | None:
    if not data:
        return None
    image = QImage.fromData(data)
    return None if image.isNull() else image


class ArtworkSession(QObject):
    stillChanged = Signal()
    frameChanged = Signal()
    playingChanged = Signal(bool)
    motionChanged = Signal(bool)
    paletteChanged = Signal(object)
    noticeNeeded = Signal()
    statusChanged = Signal(str)
    _resolved = Signal(int, object, object)
    _extracted = Signal(object, object)

    def __init__(self, prefs, *, cache_root: Path | None = None, network: bool = True, parent=None):
        super().__init__(parent)
        self.prefs = prefs
        self.cache_root = cache_root
        self.network = network
        self.track = None
        self.playing = False
        self._key = None              # (title, artist, album) of the current song
        self._owner = None            # (provider, sign-in) the current song was read from
        self._coverless_reads = 0
        self._still_key = None        # the song the still belongs to
        self._still = None
        self._still_pending = False
        self._still_provider = None   # whose cover the still is ('spotify' covers are forgotten on disconnect)
        self._still_generation = None # Spotify: the cover cache generation the still was read under
        # Set by the window: the cover cache's generation now. A Spotify still of any other is not
        # handed out from the moment the covers are cleared, whichever thread cleared them.
        self.generation_now = None
        self._still_serial = 0        # a new still (or none): a palette read from an older one is dropped
        self._album_artist = ''
        self._requested_key = None
        self._palette = theme.NEUTRAL
        self._views = []
        self._serial = 0
        self._resolver = None
        self._closed = False
        self._player = None
        self._sink = None
        self._motion_release = ''     # release whose video is loaded
        self._motion_video = None
        self._motion_shown = False
        self._frame = None
        self._last_frame_us = None
        self._frame_target = 0
        self._notice_sent = False
        self._status = 'Still cover'
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='spindle-palette')
        self._extract_timer = QTimer(self, singleShot=True, interval=EXTRACT_DELAY_MS)
        self._extract_timer.timeout.connect(self._extract_now)
        self._fade = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=FADE_MS)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.valueChanged.connect(lambda _v: self.frameChanged.emit())
        self._release_timer = QTimer(self, singleShot=True, interval=RELEASE_HIDDEN_MS)
        self._release_timer.timeout.connect(self._release_decoder)
        self._resolved.connect(self._on_resolved, Qt.ConnectionType.QueuedConnection)
        self._extracted.connect(self._on_extracted, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------------ inputs

    def set_track(self, track):
        """From the playback monitor's on_track. None when nothing is playing."""
        self.track = track
        if track is None:
            self._key = self._owner = None
            self._requested_key = None    # the same song coming back is looked up again
            self._serial += 1             # and a lookup still running cannot load meanwhile
            self._set_playing(False)
            self._hide_motion()
            self._unload()
            return
        key = (track.title, track.artist, track.album)
        owner = (getattr(track, 'provider', 'apple_music'), getattr(track, 'sign_in', ''))
        self._set_playing(bool(track.playing))
        if self._still_provider is not None and self._still_provider != owner[0]:
            self.forget_still(self._still_provider)     # one service's cover never stands for the other's song
        if key != self._key or owner != self._owner:
            same_album = (self._key is not None and owner == self._owner and bool(track.album)
                          and match.normalize_name(self._key[2]) == match.normalize_name(track.album)
                          and self._lead(self._key[1]) == self._lead(track.artist))
            self._key, self._owner = key, owner
            self._serial += 1
            self._coverless_reads = 0
            if not same_album:
                # A different album: never show the previous album's motion for this song.
                self._hide_motion()
                self._unload()
                self._still_pending = True
            else:
                self._still_key = key        # one album, one cover
        self._apply_playback()

    def set_details(self, details):
        """From the playback monitor's on_details (presentation-only extras)."""
        if not details:
            return
        key = details.get('key')
        if key != self._key:
            return
        # The key is the song's words only: a late answer from another provider's session (a
        # Spotify cover arriving after a switch to an Apple Music song of the same name, or the
        # reverse) must not become this song's cover.
        if (details.get('provider') or 'apple_music') != getattr(self.track, 'provider', 'apple_music'):
            return
        self._album_artist = details.get('album_artist') or ''
        generation = details.get('cover_generation')        # stamped by the reader before it read
        # Spotify's reader sends the cover with every read, a few seconds apart: decoded only when it is wanted.
        wanted = (self._still_pending or self._still_key != key or self._still is None
                  or self._still_generation != generation)
        image = image_from_bytes(details.get('thumbnail')) if wanted else None
        if image is not None:
            self._set_still(key, image, generation)
        elif image is None and self._still_pending and self._still_key != key:
            # Players often send the cover a read or two after the title.
            self._coverless_reads += 1
            if self._coverless_reads >= 3:
                self.give_up_still()
        if self._requested_key != key:
            self._requested_key = key
            self._request_motion()

    def forget_still(self, provider: str) -> bool:
        """Drop the still if it is ``provider``'s cover (Spotify's, on disconnect or a switch away).
        The song keeps waiting for a cover of its own; the atmosphere goes back to neutral."""
        if self._still is None or self._still_provider != provider:
            return False
        self._still = None
        self._still_key = None
        self._still_provider = None
        self._still_generation = None
        self._still_serial += 1
        self._still_pending = self._key is not None
        self._extract_timer.stop()
        self.stillChanged.emit()
        self._on_extracted(None, theme.NEUTRAL)
        return True

    def give_up_still(self):
        """No cover came for this song: stop showing the previous one."""
        if self._still_pending and self._still_key != self._key:
            self._set_still(self._key, None)

    @staticmethod
    def _lead(artist: str) -> str:
        """The first credited artist: "SZA & Travis Scott" is still SZA's album."""
        keys = match.artist_keys(artist)
        return keys[-1] if keys else ''

    def _set_playing(self, playing: bool):
        if playing != self.playing:
            self.playing = playing
            self.playingChanged.emit(playing)

    def set_playing(self, playing: bool):
        self._set_playing(bool(playing))
        self._apply_playback()

    def apply_prefs(self, prefs):
        self.prefs = prefs
        if self._resolver is not None:
            self._resolver.forget()
        cache = getattr(self, '_cache', None)
        if cache is not None and cache.budget != prefs.motion_cache_mb * 1024 * 1024:
            cache.budget = prefs.motion_cache_mb * 1024 * 1024
            cache.prune()
        if not self.motion_allowed():
            self._hide_motion()
            self._unload()
        self._requested_key = None
        if self._key is not None:
            self._requested_key = self._key
            self._request_motion()

    # ------------------------------------------------------------------ views

    def attach(self, view):
        if view not in self._views:
            self._views.append(view)
        self.views_changed()

    def detach(self, view):
        if view in self._views:
            self._views.remove(view)
        self.views_changed()

    def _visible_sizes(self):
        sizes = []
        for view in self._views:
            try:
                if view.isVisible() and not view.window().isMinimized():
                    sizes.append(int(view.artwork_pixels()))
            except RuntimeError:
                continue
        return sizes

    def views_changed(self):
        sizes = self._visible_sizes()
        self._frame_target = max(sizes) if sizes else 0
        self._apply_playback()
        loaded = self._motion_release.rsplit('', 1)[-1] if self._motion_release else ''
        if loaded and self._frame_target and TIER_ORDER.get(self.quality(), 0) > TIER_ORDER.get(loaded, 0):
            self._request_motion()     # a larger cover is showing: fetch a sharper rendition (never smaller mid-song)

    # ------------------------------------------------------------------ outputs

    def still(self) -> QImage | None:
        if (self._still_generation is not None and self.generation_now is not None
                and self._still_generation != self.generation_now()):
            return None         # the covers were cleared since; the window lets go of it in a moment
        return self._still

    def still_generation(self):
        """The cover cache generation the still was read under (None for Apple Music, or no still)."""
        return self._still_generation

    def still_key(self):
        return self._still_key

    def song_key(self):
        return self._key

    def still_is_current(self) -> bool:
        return self._still_key == self._key and not (self._still_pending and self._still_key != self._key)

    def frame(self) -> QImage | None:
        return self._frame if self._motion_shown else None

    def motion_opacity(self) -> float:
        if not self._motion_shown or self._frame is None:
            return 0.0
        value = self._fade.currentValue()
        return 1.0 if value is None else float(value)

    def palette(self):
        return self._palette

    def status(self) -> str:
        return self._status

    def motion_allowed(self) -> bool:
        p = self.prefs
        return bool(p.animated_artwork and p.artwork_notice_seen and self.network
                    and not reduce_motion(p.reduce_motion))

    def quality(self) -> str:
        """Smart: the smallest rendition that stays sharp at the largest cover on screen."""
        if self.prefs.motion_quality != 'smart':
            return self.prefs.motion_quality
        sizes = self._visible_sizes()
        needed = max(sizes) if sizes else 0
        for tier, cap in SMART_TIERS:
            if needed <= cap * 1.06:
                return tier
        return 'maximum'

    # ------------------------------------------------------------------ still + palette

    def _from_spotify(self) -> bool:
        """Spotify's covers are shown as delivered: no colours are taken from them for the
        atmosphere, and no animated cover is looked up for them anywhere else."""
        return getattr(self.track, 'provider', 'apple_music') == 'spotify'

    def _set_still(self, key, image, generation=None):
        self._still_key = key
        self._still = image
        self._still_provider = getattr(self.track, 'provider', 'apple_music') if image is not None else None
        self._still_generation = generation if image is not None else None
        self._still_serial += 1
        self._still_pending = False
        self.stillChanged.emit()
        if image is None or self._from_spotify():
            self._extract_timer.stop()
            self._on_extracted(key, theme.NEUTRAL)
            return
        self._extract_timer.start()

    def _extract_now(self):
        if self._still is None:
            return
        try:
            self._pool.submit(self._extract, (self._still_key, self._still_serial), QImage(self._still))
        except RuntimeError:
            pass   # shutting down

    def _extract(self, key, image):
        try:
            palette = theme.extract(theme.pixels_from_qimage(image, 72, sharp=True))
        except Exception:
            palette = theme.NEUTRAL
        try:
            self._extracted.emit(key, palette)
        except RuntimeError:
            pass   # the session was destroyed while extracting

    @Slot(object, object)
    def _on_extracted(self, key, palette):
        if isinstance(key, tuple) and len(key) == 2 and isinstance(key[1], int):
            key, serial = key           # from the worker: (song key, still serial)
            if serial != self._still_serial or self._still_provider == 'spotify' or self._from_spotify():
                return   # a newer still (or none) since, or a Spotify cover: never coloured from
        if key != self._still_key:
            return   # a newer cover has arrived since
        self._palette = palette
        self.paletteChanged.emit(palette)

    # ------------------------------------------------------------------ motion lookup

    def _set_status(self, text):
        if text != self._status:
            self._status = text
            self.statusChanged.emit(text)

    def _ensure_resolver(self):
        if self._resolver is not None:
            return self._resolver
        from ..motion.hls import MotionCache
        from ..motion.index import AlbumIndex
        from ..motion.remote import RemoteSource
        from ..motion.resolver import MotionResolver
        from ..settings import data_dir
        root = self.cache_root or (data_dir() / 'MotionCache')
        cache = MotionCache(root, self.prefs.motion_cache_mb * 1024 * 1024)
        self._cache = cache
        self._resolver = MotionResolver(RemoteSource(cache, AlbumIndex(cache)),
                                        lambda serial, query, outcome: self._resolved.emit(serial, query, outcome),
                                        on_start=cache.prune)
        return self._resolver

    def _request_motion(self):
        track = self.track
        if self._closed or track is None or not track.album or not track.artist:
            return
        if self._from_spotify():
            self._set_status('Cover from Spotify')
            return
        if self.prefs.animated_artwork and not self.prefs.artwork_notice_seen:
            if not self._notice_sent:
                self._notice_sent = True
                self.noticeNeeded.emit()
            self._set_status('Still cover until animated covers are allowed')
            return
        if not self.motion_allowed():
            self._set_status('Still cover')
            return
        from ..motion.remote import MotionQuery
        query = MotionQuery(track.title, track.artist, track.album, self._album_artist, self.quality())
        if self._motion_video is not None and self._motion_release.rsplit('', 1)[0] == query.release.rsplit('', 1)[0]                 and TIER_ORDER.get(query.quality, 0) <= TIER_ORDER.get(self._motion_release.rsplit('', 1)[-1], 0):
            self._show_motion_if_ready()
            return   # same album, same loop (a sharper one already playing is kept)
        self._set_status('Looking for an animated cover')
        self._ensure_resolver().request(self._serial, query)

    @Slot(int, object, object)
    def _on_resolved(self, serial, query, outcome):
        if serial != self._serial or not self.motion_allowed():
            return   # stale: the song has changed since this lookup started
        if outcome.video is None:
            self._set_status({'unavailable': 'Animated cover lookup is resting; still cover shown',
                              'failed': 'Animated cover could not be prepared; still cover shown'}
                             .get(outcome.how, 'No animated cover for this album'))
            return
        self._set_status('Animated cover')
        self._load(query.release, outcome.video)

    # ------------------------------------------------------------------ playback

    def _ensure_player(self):
        if self._player is not None:
            return
        os.environ.setdefault(HW_DECODING_ENV, SOFTWARE_DECODING)
        limit_decoder_threads()
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        self._player = QMediaPlayer(self)
        self._sink = QVideoSink(self)
        self._player.setVideoSink(self._sink)       # video only: no audio output is ever attached
        self._player.setLoops(QMediaPlayer.Loops.Infinite)
        self._sink.videoFrameChanged.connect(self._on_frame)
        self._player.errorOccurred.connect(self._on_player_error)

    def _load(self, release, video: Path):
        self._ensure_player()
        if self._motion_release == release and self._motion_video == video and self._player.source().isValid():
            self._apply_playback()
            return
        same_album = bool(self._motion_release) and self._motion_release.rsplit('', 1)[0] == release.rsplit('', 1)[0]
        if not (same_album and self._motion_shown):
            self._motion_shown = False
            self._frame = None
        self._last_frame_us = None
        self._motion_release = release
        self._motion_video = video
        self._player.setSource(QUrl.fromLocalFile(str(video)))
        cache = getattr(self, '_cache', None)
        if cache is not None:
            cache.pin(video)          # the playing cover is never evicted
            try:                      # a file write: kept off the interface thread
                self._pool.submit(cache.touch, video)
            except RuntimeError:
                pass                  # shutting down
        self._apply_playback()

    def _unload(self):
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        self._motion_release = ''
        self._motion_video = None
        self._frame = None
        cache = getattr(self, '_cache', None)
        if cache is not None:
            cache.pin(None)

    def _release_decoder(self):
        if self._player is not None and not self._visible_sizes():
            self._player.stop()
            self._player.setSource(QUrl())
            self._frame = None
            self._motion_shown = False

    def _wants_running(self) -> bool:
        if self._motion_video is None or not self._frame_target or not self.motion_allowed():
            return False
        if not self.playing and self.prefs.motion_when_paused == 'freeze':
            return False
        return True

    def _apply_playback(self):
        if self._player is None:
            return
        if not self._frame_target:
            self._player.pause()
            if not self._release_timer.isActive():
                self._release_timer.start()
            return
        self._release_timer.stop()
        if self._motion_video is not None and not self._player.source().isValid() and self.motion_allowed():
            self._player.setSource(QUrl.fromLocalFile(str(self._motion_video)))
        if self._wants_running():
            self._player.play()
        else:
            self._player.pause()

    def _show_motion_if_ready(self):
        if self._frame is not None and not self._motion_shown:
            self._motion_shown = True
            self._fade.stop()
            self._fade.start()
            self.motionChanged.emit(True)

    def _hide_motion(self):
        was = self._motion_shown
        self._motion_shown = False
        self._fade.stop()
        if was:
            self.motionChanged.emit(False)
            self.frameChanged.emit()

    @Slot(QVideoFrame)
    def _on_frame(self, frame):
        if not frame.isValid() or not self._frame_target:
            return
        start = frame.startTime()
        if self._last_frame_us is not None and 0 <= start - self._last_frame_us < (1_000_000 / MAX_FPS) - 100:
            return
        self._last_frame_us = start
        image = frame.toImage()
        if image.isNull():
            return
        target = self._frame_target
        if target and (image.width() > target * 1.15 or image.height() > target * 1.15):
            image = image.scaled(QSize(target, target), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation)
        self._frame = image
        if not self._motion_shown:
            if self._key is not None and self._motion_release:
                self._show_motion_if_ready()     # the first real frame: only now fade in
        else:
            self.frameChanged.emit()

    def _on_player_error(self, *_args):
        video, release = self._motion_video, self._motion_release
        self._hide_motion()
        self._unload()
        cache = getattr(self, '_cache', None)
        if video is not None and cache is not None:
            cache.discard(video)     # a broken file is fetched fresh next time, not replayed from the index
        if release and self._resolver is not None:
            self._resolver.forget_release(release)
        self._set_status('Animated cover could not play; still cover shown')

    # ------------------------------------------------------------------ lifetime

    def shutdown(self):
        self._closed = True             # no lookup is started again by a cover that changes later
        self._release_timer.stop()
        self._extract_timer.stop()
        if self._resolver is not None:
            self._resolver.stop(timeout=1.0)
            self._resolver = None
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        self._pool.shutdown(wait=False, cancel_futures=True)
