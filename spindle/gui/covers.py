"""Cover surfaces: the hero cover (still + shared motion) and small row covers."""
from __future__ import annotations

import threading
from collections import OrderedDict

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import anim, brand, fonts, theme
from .anim import MOTION
from .atmosphere import qcolor
from .theme import TEXT


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def placeholder(p: QPainter, rect: QRectF, tk, label: str = '', radius: float = 8):
    """A tile for songs without a cover: album-tinted, with the Spindle mark."""
    if tk.high_contrast:
        # The window's own colour with an outline: no tint, and the letter or mark at full strength.
        p.setPen(QPen(qcolor(tk.text), 1))
        p.setBrush(qcolor(tk.base))
        p.drawPath(rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))
        if label:
            p.setFont(fonts.font('song', rect.height() * 0.42))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label[:1].upper())
        else:
            side = rect.width() * 0.34
            brand.paint_mark(p, QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side),
                             pixels=side, colours=(qcolor(tk.text), qcolor(tk.accent)))
        return
    g = QLinearGradient(rect.topLeft(), rect.bottomRight())
    g.setColorAt(0, qcolor(tk.field, 0.55))
    g.setColorAt(1, qcolor(tk.base, 0.95))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawPath(rounded(rect, radius))
    if label:
        p.setPen(qcolor(TEXT, 0.72))
        p.setFont(fonts.font('song', rect.height() * 0.42))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label[:1].upper())
    else:
        side = rect.width() * 0.34
        mark = QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)
        p.setOpacity(0.5)
        brand.paint_mark(p, mark, 'white', pixels=side)
        p.setOpacity(1.0)


def scaled_pixmap(image: QImage, side_px: int) -> QPixmap:
    if image.width() == image.height():
        img = image
    else:
        s = min(image.width(), image.height())
        img = image.copy((image.width() - s) // 2, (image.height() - s) // 2, s, s)
    return QPixmap.fromImage(img.scaled(side_px, side_px, Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))


class CoverView(QWidget):
    """The current song's cover: the still cover, with motion faded in over it when real.

    One per window; all draw from the shared ArtworkSession, so there is one
    decoder no matter how many covers are visible.
    """

    def __init__(self, session, atmosphere, *, motion=True, radius=0.035, shadow=True, parent=None):
        super().__init__(parent)
        self.session = session
        self.atmosphere = atmosphere
        self.motion = motion
        self.radius_ratio = radius
        self.shadow = shadow
        self.dim_when_paused = True
        self._cache = {}               # (key, side_px) -> QPixmap
        self._previous = None          # pixmap fading out
        self._fade = 1.0
        self._primed = None            # (song key, QImage): a matching request's cover while Windows catches up
        self._shadow_cache = None
        # One crossfade at a time: a newer cover replaces a running fade (from where it is), and
        # hiding the view ends it at once, so rapid song changes always settle on the newest cover.
        self._fader = anim.Transition(self, anim.BASE, self._set_fade, visible=self.isVisible,
                                      on_done=self._fade_done)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAccessibleName('Album cover')
        self.suppressed = False        # covered by a full-screen Listen window: nothing to draw
        session.stillChanged.connect(self._still_changed)
        session.frameChanged.connect(self._frame_changed)
        session.motionChanged.connect(self._motion_changed)
        session.playingChanged.connect(self._motion_changed)
        if motion:
            session.attach(self)

    def _motion_changed(self, *_args):
        self.update()

    def release(self):
        """Stop listening to the session before this cover is deleted."""
        for signal, slot in ((self.session.stillChanged, self._still_changed),
                             (self.session.frameChanged, self._frame_changed),
                             (self.session.motionChanged, self._motion_changed),
                             (self.session.playingChanged, self._motion_changed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self.session.detach(self)

    def isVisible(self):
        return super().isVisible() and not self.suppressed

    # --------------------------------------------------------------- session hooks

    def artwork_pixels(self) -> int:
        return int(self._cover_rect().width() * self.devicePixelRatioF())

    def _cover_rect(self) -> QRectF:
        side = min(self.width(), self.height())
        pad = side * 0.06 if self.shadow else 0
        side -= 2 * pad
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2 - (pad * 0.25 if self.shadow else 0),
                      side, side)

    def prime(self, key, image: QImage | None):
        """Show a request's own catalog cover for a song that matches it exactly."""
        self._primed = (key, image) if image is not None and not image.isNull() else None
        self._crossfade()

    def forget_artwork(self):
        """Drop every scaled cover this view holds (cache, the one fading out, a primed one), so
        nothing of a disconnected provider's art can be painted again."""
        self._fader.finish()
        self._cache.clear()
        self._previous = None
        self._primed = None
        self._shown = None
        self._fade = 1.0
        self.update()

    def _current_pixmap(self):
        rect = self._cover_rect()
        side_px = max(1, int(rect.width() * self.devicePixelRatioF()))
        image = self.session.still()
        key = self.session.still_key()
        if (self._primed and self._primed[0] == self.session.song_key()
                and (not self.session.still_is_current() or image is None)):
            key, image = self._primed[0], self._primed[1]
        if image is None:
            return None
        cache_key = (image.cacheKey(), side_px)    # never id(): addresses are reused
        pm = self._cache.get(cache_key)
        if pm is None:
            while len(self._cache) >= 2:           # the current cover and the one fading out
                self._cache.pop(next(iter(self._cache)))
            pm = scaled_pixmap(image, side_px)
            pm.setDevicePixelRatio(self.devicePixelRatioF())
            self._cache[cache_key] = pm
        return pm

    def _set_fade(self, v):
        self._fade = v
        self.update()

    def _fade_done(self):
        self._previous = None
        self._fade = 1.0
        self.update()

    def _crossfade(self):
        if not self.isVisible() or MOTION.reduced:
            self._fader.finish()
            self.update()
            return
        if self._shown is None:
            self._fader.finish()       # nothing drawn yet: the new cover simply appears
            return
        # Interrupted mid-fade: the cover on screen now (not one two songs back) fades out.
        self._previous = self._shown
        self._fader.start(0.0)

    def _still_changed(self):
        self._crossfade()

    def _frame_changed(self):
        if self.motion and self.isVisible() and not self.window().isMinimized():
            self.update(self._cover_rect().toAlignedRect())

    _shown = None

    # --------------------------------------------------------------- events

    def showEvent(self, event):
        super().showEvent(event)
        if self.motion:
            self.session.views_changed()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._fader.finish()            # no fade keeps running for a hidden cover
        if self.motion:
            QTimer.singleShot(0, self.session.views_changed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._shadow_cache = None
        if self.motion:
            self.session.views_changed()

    def _shadow(self, rect: QRectF) -> QImage:
        key = (rect.size().toTuple(), self.devicePixelRatioF())
        if self._shadow_cache and self._shadow_cache[0] == key:
            return self._shadow_cache[1]
        dpr = self.devicePixelRatioF()
        w, h = self.width(), self.height()
        img = QImage(int(w * dpr), int(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        steps = 14
        spread = rect.width() * 0.07
        for i in range(steps, 0, -1):
            grow = spread * i / steps
            alpha = 0.055 * (1 - i / steps) ** 1.4 + 0.004
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, int(255 * alpha)))
            r = rect.adjusted(-grow * 0.7, -grow * 0.3, grow * 0.7, grow * 1.3)
            p.drawPath(rounded(r, rect.width() * self.radius_ratio + grow))
        p.end()
        self._shadow_cache = (key, img)
        return img

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self._cover_rect()
        radius = max(4.0, rect.width() * self.radius_ratio)
        tk = self.atmosphere.tokens
        if self.shadow and rect.width() > 60 and not tk.high_contrast:
            p.drawImage(0, 0, self._shadow(rect))
        clip = rounded(rect, radius)
        p.save()
        p.setClipPath(clip)
        current = self._current_pixmap()
        self._shown = current
        if self._previous is not None and self._fade < 1.0:
            p.drawPixmap(rect, self._previous, QRectF(self._previous.rect()))
            p.setOpacity(self._fade)
        if current is not None:
            p.drawPixmap(rect, current, QRectF(current.rect()))
        else:
            placeholder(p, rect, tk, radius=radius)
        p.setOpacity(1.0)
        veiled = current is not None or not tk.high_contrast    # a contrast theme's own tile is never faded
        if (veiled and not self.session.still_is_current()
                and not (self._primed and self._primed[0] == self.session.song_key())):
            p.fillRect(rect, qcolor(tk.base, 0.35))        # the old cover is not passed off as this song's
        if self.motion:
            frame = self.session.frame()
            opacity = self.session.motion_opacity()
            if frame is not None and opacity > 0:
                p.setOpacity(opacity)
                fw, fh = frame.width(), frame.height()
                s = min(fw, fh)
                source = QRectF((fw - s) / 2, (fh - s) / 2, s, s)
                exact = abs(s - rect.width() * self.devicePixelRatioF()) < 1.5
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not exact)
                p.drawImage(rect, frame, source)
                p.setOpacity(1.0)
        if veiled and self.dim_when_paused and self.session.track is not None and not self.session.playing:
            p.fillRect(rect, qcolor(tk.base, 0.18))
        p.restore()
        p.setPen(QPen(qcolor(theme.line(0.09, tk)), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))
        p.end()


class Thumbs(QObject):
    """Small catalog covers for request rows: memory cache over a disk cache over Apple.

    Keys are Apple Music catalog IDs (digits). A key scoped by provider ('name:id') is never
    looked up at Apple or kept in Apple's disk cache: it is drawn by ``local`` (a callable
    key -> QImage or None) when one is installed, and otherwise has no cover. With ``network``
    off, no cover is ever fetched; Apple keys then come only from the disk cache, or from
    ``local`` under the scoped key 'apple_music:<id>'."""

    ready = Signal()
    _landed = Signal()

    def __init__(self, root, parent=None, *, network: bool = True, local=None):
        super().__init__(parent)
        from ..motion.stills import StillCovers
        self.stills = StillCovers(root)
        self.enabled = False
        self.network = network
        self.local = local
        self._memory: OrderedDict = OrderedDict()
        self._wanted: set = set()
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._cancel = threading.Event()
        self._thread = None
        self._emit_timer = QTimer(self, singleShot=True, interval=120)
        self._emit_timer.timeout.connect(self.ready.emit)
        self._landed.connect(self._emit_timer.start, Qt.ConnectionType.QueuedConnection)

    STORED_SIDE = 192   # the largest row cover (96 px) at 200 % scaling

    def image(self, track_id: str) -> QImage | None:
        """A cached cover, or None. Never starts a lookup: painting must not cause network traffic."""
        track_id = str(track_id or '')
        if not track_id.isdigit():
            return self._local(track_id) if ':' in track_id else None
        if track_id in self._memory:
            self._memory.move_to_end(track_id)
            return self._memory[track_id]
        path = self.stills.cached(track_id)
        if path is not None:
            img = QImage(str(path))
            if not img.isNull():
                if max(img.width(), img.height()) > self.STORED_SIDE:
                    img = img.scaled(self.STORED_SIDE, self.STORED_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                self._memory[track_id] = img
                while len(self._memory) > 160:
                    self._memory.popitem(last=False)
                return img
        if not self.network:
            return self._local('apple_music:' + track_id)
        return None

    def _local(self, key: str) -> QImage | None:
        """A provider-scoped cover from the installed local source (kept in memory under its own key)."""
        if self.local is None:
            return None
        if key in self._memory:
            self._memory.move_to_end(key)
            return self._memory[key]
        try:
            img = self.local(key)
        except Exception:
            img = None
        if img is None or img.isNull():
            return None
        self._memory[key] = img
        while len(self._memory) > 160:
            self._memory.popitem(last=False)
        return img

    def forget_prefix(self, prefix: str) -> int:
        """Drop every cover kept in memory under a provider-scoped key ('spotify:' on disconnect).
        Apple Music's covers, keyed by catalog ID, stay."""
        gone = [k for k in self._memory if str(k).startswith(prefix)]
        for key in gone:
            del self._memory[key]
        if gone:
            self.ready.emit()       # rows on screen that read the same are not drawn again on their own
        return len(gone)

    def request(self, track_ids):
        """Look up covers for these requests (called when the queue changes, not when painting)."""
        if not self.enabled or not self.network or self.stills.resting():
            return
        wanted = [t for t in (str(i or '') for i in track_ids) if t.isdigit() and t not in self._memory
                  and self.stills.cached(t) is None]
        if not wanted:
            return
        with self._lock:
            self._wanted.update(wanted)
        self._start()

    def _start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='spindle-covers', daemon=True)
            self._thread.start()
        self._event.set()

    def _run(self):
        while not self._cancel.is_set():
            self._event.wait()
            self._event.clear()
            if self._cancel.is_set():
                return
            with self._lock:
                ids = list(self._wanted)
                self._wanted.clear()
            if not ids:
                continue
            try:
                got = self.stills.fetch_many(ids, self._cancel)
            except Exception:
                got = []
            if got:
                try:
                    self._landed.emit()
                except RuntimeError:
                    return

    def stop(self):
        self._cancel.set()
        self._event.set()
