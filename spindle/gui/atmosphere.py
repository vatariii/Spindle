"""The resonance field: the current album becomes the room.

Each album yields 4-6 perceptual colours (theme.palette). They become soft,
independently drifting colour fields in a small image (about 160 x 90) that is
redrawn each frame and scaled to the window. Static parts (vignette, local
scrims behind text, a discreet glow behind the cover, faint rings and fine
dithering) live in a cached overlay drawn on top. A field that does not move keeps
the two as one finished image instead.

Modes: Off, Static, Subtle, Cinematic, Fluid. Motion runs only while the
field is visible, not minimized and not covered, and never when motion is
reduced. When a GPU is available the moving field is drawn on a separate
OpenGL layer, so the interface above it is not repainted every frame; without
one, every surface shows the field in its still form.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import time
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient, QTransform
from PySide6.QtWidgets import QWidget

from . import anim, theme
from .anim import MOTION

MODES = ('off', 'static', 'subtle', 'cinematic', 'fluid')
ANIMATED = ('subtle', 'cinematic', 'fluid')
# Album crossfades and the rings pulse redraw the whole window: 30 frames a second
# is smooth for a 1.4 s colour fade and half the work of the animation's own rate.
TRANSITION_FPS = 30
GPU_FPS = {'subtle': 12, 'cinematic': 15, 'fluid': 30}
SOFTWARE_FPS = 12          # only when SPINDLE_SOFTWARE_MOTION forces motion without a GPU
LOW_WIDTH = 160            # the moving colour field is this small, then scaled up
# mode: (blob alpha, drift amplitude as a fraction of width, base lightness range, blob lightness range, chroma gain)
STYLE = {
    'static': (0.62, 0.0, (0.13, 0.26), (0.26, 0.66), 1.0),
    'subtle': (0.42, 0.05, (0.12, 0.22), (0.24, 0.56), 0.85),
    'cinematic': (0.55, 0.09, (0.10, 0.20), (0.22, 0.60), 0.95),
    'fluid': (0.74, 0.17, (0.16, 0.36), (0.30, 0.70), 1.15),
}


def qcolor(rgb, alpha: float | None = None) -> QColor:
    c = QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]))
    if alpha is None and len(rgb) == 4:
        alpha = rgb[3]
    if alpha is not None:
        c.setAlphaF(max(0.0, min(1.0, float(alpha))))
    return c


@lru_cache(maxsize=1)
def gpu_available() -> bool:
    """An OpenGL context on a real GPU (not a software renderer), on the Windows platform."""
    if os.environ.get('SPINDLE_NO_GPU'):
        return False
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    if app is None or app.platformName() != 'windows':
        return False
    try:
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
        context = QOpenGLContext()
        if not context.create():
            return False
        surface = QOffscreenSurface()
        surface.create()
        if not context.makeCurrent(surface):
            return False
        renderer = str(context.functions().glGetString(0x1F01) or '')
        context.doneCurrent()
    except Exception:
        return False
    return bool(renderer) and not any(s in renderer for s in ('GDI Generic', 'llvmpipe', 'Basic Render', 'SwiftShader'))


class Atmosphere(QObject):
    """Album colours and modes shared by every window, interpolated between albums."""

    changed = Signal()        # tokens moved (during a transition)
    settled = Signal()        # a transition finished
    albumChanged = Signal()   # a new field is needed
    albumKept = Signal()      # another song, the same field: only the shade behind its words may move
    modesChanged = Signal()

    def __init__(self, dashboard: str = 'cinematic', listen: str = 'fluid', parent=None):
        super().__init__(parent)
        self.modes = {'dashboard': dashboard if dashboard in MODES else 'cinematic',
                      'listen': listen if listen in MODES else 'fluid'}
        self.extracted = theme.NEUTRAL
        self.cover: QImage | None = None
        self.album_key = ''
        self.target = theme.current_tokens(theme.NEUTRAL, self.modes['dashboard'])
        self.tokens = self.target
        self._from = self.target
        self.progress = 1.0
        self.generation = 0
        self._animation = None

    # ------------------------------------------------------------------ modes

    def mode(self, surface: str) -> str:
        """The effective mode: compact players never animate; reduced motion stops all motion; a
        contrast theme turns the atmosphere off everywhere (system colours, no gradients)."""
        if theme.CONTRAST.high:
            return 'off'
        if surface == 'compact':
            mode = 'off' if self.modes['dashboard'] == 'off' else 'static'
        else:
            mode = self.modes.get(surface, 'static')
        if mode in ANIMATED and MOTION.reduced:
            return 'static'
        return mode

    def set_modes(self, dashboard: str | None = None, listen: str | None = None):
        changed = False
        for surface, value in (('dashboard', dashboard), ('listen', listen)):
            if value in MODES and value != self.modes[surface]:
                self.modes[surface] = value
                changed = True
        if changed:
            self.modesChanged.emit()
            self._retarget()

    def set_intensity(self, mode: str):
        self.set_modes(dashboard=mode)

    # ------------------------------------------------------------------ albums

    def set_album(self, cover: QImage | None, extracted):
        extracted = extracted or theme.NEUTRAL
        if (cover is None and self.cover is None and self.album_key and extracted == self.extracted
                and self.target == theme.current_tokens(extracted, self.modes['dashboard'])):
            # Nothing it shows changes (every Spotify song is neutral): no fade between two equal pictures.
            # One still running, away from an album's colours, goes on to its end.
            self.albumKept.emit()
            return
        self.cover = cover
        self.extracted = extracted
        digest = hashlib.sha1(repr([s.rgb for s in self.extracted.swatches]).encode()).hexdigest()
        self.album_key = digest[:12]
        self._retarget()

    def _retarget(self):
        self._from = self.tokens
        self.target = theme.current_tokens(self.extracted, self.modes['dashboard'])
        self.generation += 1
        self.albumChanged.emit()
        if self._animation is not None:
            self._animation.stop()
        self.progress = 0.0
        self._animation = MOTION.run(self, MOTION.ms(anim.FIELD), self._step, on_done=self._done)

    def refresh_contrast(self):
        """A contrast theme was turned on or off: every field rebuilds and the tokens move to the
        new set (instantly: no colour transition into or out of a contrast theme)."""
        self.modesChanged.emit()
        self._from = self.tokens
        self.target = theme.current_tokens(self.extracted, self.modes['dashboard'])
        self.generation += 1
        self.albumChanged.emit()
        if self._animation is not None:
            self._animation.stop()
            self._animation = None
        self._done()

    def _step(self, t: float):
        self.progress = t
        self.tokens = theme.mix(self._from, self.target, t)
        self.changed.emit()

    def _done(self):
        self._animation = None
        self.progress = 1.0
        self.tokens = self.target
        self.changed.emit()
        self.settled.emit()


# ---------------------------------------------------------------------- the colour field

def _adjust(swatch, lightness, chroma_gain):
    """A swatch's own hue, with its lightness kept in range and its chroma tuned."""
    lo, hi = lightness
    L = min(max(swatch.L, lo), hi)
    C = min(swatch.C * chroma_gain, 0.20)
    return theme.from_oklab(L, C * math.cos(swatch.h), C * math.sin(swatch.h))


def readable(color, tokens, target: float = 4.5):
    """The colour with its own hue, darkened (OKLab lightness) until muted text over it reads at
    ``target`` and faint text at theme.FAINT_CONTRAST."""
    L, a, b = theme.oklab(color)
    c = color
    while L > 0.05 and (theme.contrast(theme.over(tokens.muted, c), c) < target
                        or theme.contrast(theme.over(tokens.faint, c), c) < theme.FAINT_CONTRAST):
        L -= 0.02
        c = theme.from_oklab(L, a, b)
    return c


class FieldModel:
    """Drifting colour fields for one album and mode, rendered into a small image.

    With ``text_everywhere`` (the dashboard and compact windows, where lists and small text sit
    anywhere on the field) every colour is kept dark enough for muted text; Listen, whose text is
    the song alone, may glow brighter and relies on local scrims instead."""

    def __init__(self, extracted, tokens, mode: str, seed: str, text_everywhere: bool = False):
        self.mode = mode
        style = STYLE.get(mode, STYLE['static'])
        self.alpha, self.amplitude, base_range, blob_range, gain = style
        swatches = list(extracted.swatches) or list(theme.NEUTRAL.swatches)
        bright = getattr(extracted, 'mean_lightness', 0.2) > 0.6
        if mode == 'off':
            self.base = tokens.base
            self.blobs = []
            return
        if bright and mode == 'fluid':
            base_range = (0.28, 0.50)     # bright covers may glow; local scrims keep text readable
            blob_range = (0.36, 0.78)
        dominant = max(swatches, key=lambda s: s.share)
        self.base = _adjust(dominant, base_range, gain * 0.8)
        # Screen blending brightens where fields overlap, past any colour checked here.
        self.screen = mode == 'fluid' and not bright and not text_everywhere
        if text_everywhere:
            self.base = readable(self.base, tokens)
        rng = random.Random(seed + mode)
        self.blobs = []
        for i, swatch in enumerate(swatches[:6]):
            angle = rng.uniform(0, 2 * math.pi)
            spread = rng.uniform(0.18, 0.42)
            color = _adjust(swatch, blob_range, gain)
            self.blobs.append({
                'color': readable(color, tokens) if text_everywhere else color,
                'alpha': self.alpha * (0.55 + 0.45 * min(1.0, swatch.share * 4 + swatch.C * 3)),
                'x': 0.5 + math.cos(angle) * spread, 'y': 0.5 + math.sin(angle) * spread * 0.8,
                'r': rng.uniform(0.42, 0.78) * (1.15 if i == 0 else 1.0),
                'periods': (rng.uniform(37, 61), rng.uniform(43, 71), rng.uniform(53, 89)),
                'phases': (rng.uniform(0, 6.28), rng.uniform(0, 6.28), rng.uniform(0, 6.28)),
            })

    def render(self, t: float, size: QSize) -> QImage:
        w = LOW_WIDTH
        h = max(2, round(w * size.height() / max(1, size.width())))
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(qcolor(self.base))
        if not self.blobs:
            return img
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.screen:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        a = self.amplitude
        for blob in self.blobs:
            t1, t2, t3 = blob['periods']
            f1, f2, f3 = blob['phases']
            cx = (blob['x'] + a * math.sin(2 * math.pi * t / t1 + f1)) * w
            cy = (blob['y'] + a * 0.8 * math.sin(2 * math.pi * t / t2 + f2)) * h
            r = blob['r'] * (1 + (0.10 if a else 0) * math.sin(2 * math.pi * t / t3 + f3)) * w
            g = QRadialGradient(QPointF(cx, cy), r)
            g.setColorAt(0.0, qcolor(blob['color'], blob['alpha']))
            g.setColorAt(0.5, qcolor(blob['color'], blob['alpha'] * 0.42))
            g.setColorAt(1.0, qcolor(blob['color'], 0.0))
            p.fillRect(QRectF(0, 0, w, h), g)
        p.end()
        return img


_DITHER: QImage | None = None


def dither_tile() -> QImage:
    """Fine, static specks of one or two levels either way: invisible, they only break up banding."""
    global _DITHER
    if _DITHER is None:
        # Six equally likely pixels (nothing twice, white or black at alpha 1 or 2), premultiplied, picked
        # by one run of seeded bytes. Drawing 16,384 pixels one by one held up the first paint.
        pixels = [bytes(4), bytes(4), bytes((1, 1, 1, 1)), bytes((0, 0, 0, 1)), bytes((2, 2, 2, 2)), bytes((0, 0, 0, 2))]
        data = b''.join([pixels[b % 6] for b in random.Random(11).randbytes(128 * 128)])
        img = QImage(data, 128, 128, 512, QImage.Format.Format_ARGB32_Premultiplied).copy()
        _DITHER = img
    return _DITHER


def scrim_alpha(tokens, field_colors) -> float:
    """How dark a local scrim must be for muted text to keep 4.5:1 over the brightest field colour."""
    if not field_colors:
        return 0.0
    worst = max(field_colors, key=theme.luminance)
    muted = tokens.muted
    s = 0.0
    while s < 0.9:
        bg = theme.over(tokens.base + (s,), worst)
        if theme.contrast(theme.over(muted, bg), bg) >= 4.5 and theme.contrast(theme.TEXT, bg) >= 7.0:
            return s
        s += 0.04
    return 0.9


def render_overlay(size: QSize, dpr: float, tokens, model: FieldModel, mode: str, cover: QRectF | None,
                   texts: list, rings_center: QPointF | None, rings_from: float) -> QImage:
    w, h = max(1, size.width()), max(1, size.height())
    img = QImage(int(w * dpr), int(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)
    if getattr(tokens, 'high_contrast', False):
        return img          # a contrast theme: the plain system window colour, nothing over it
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    base = tokens.base
    if cover is not None and mode != 'off' and model.blobs:
        vivid = max(model.blobs, key=lambda b: theme.saturation(b['color']) + theme.lightness(b['color']) * 0.3)
        glow = QRadialGradient(cover.center(), cover.width() * 0.95)
        strength = {'fluid': 0.20, 'cinematic': 0.13, 'static': 0.13, 'subtle': 0.09}.get(mode, 0.1)
        glow.setColorAt(0.0, qcolor(vivid['color'], strength))
        glow.setColorAt(0.6, qcolor(vivid['color'], strength * 0.35))
        glow.setColorAt(1.0, qcolor(vivid['color'], 0.0))
        p.fillRect(QRectF(0, 0, w, h), glow)
    edge = {'fluid': 0.38, 'cinematic': 0.62, 'static': 0.55, 'subtle': 0.5, 'off': 0.45}.get(mode, 0.5)
    vignette = QRadialGradient(QPointF(w / 2, h * 0.45), max(w, h) * 0.78)
    vignette.setColorAt(0.0, qcolor(base, 0.0))
    vignette.setColorAt(0.6, qcolor(base, edge * 0.2))
    vignette.setColorAt(1.0, qcolor(base, edge))
    p.fillRect(QRectF(0, 0, w, h), vignette)
    if texts and model.blobs:
        alpha = scrim_alpha(tokens, [b['color'] for b in model.blobs] + [model.base])
        for rect in texts:
            if alpha <= 0 or rect.width() < 4:
                continue
            # A wide, soft pool of shade: enough under the text, never a visible shape.
            grow = max(90.0, max(rect.width(), rect.height()) * 0.45)
            outer = rect.adjusted(-grow, -grow * 0.8, grow, grow * 0.8)
            g = QRadialGradient(QPointF(0, 0), 1.0)
            g.setColorAt(0.0, qcolor(base, alpha))
            g.setColorAt(0.45, qcolor(base, alpha * 0.9))
            g.setColorAt(0.75, qcolor(base, alpha * 0.45))
            g.setColorAt(1.0, qcolor(base, 0.0))
            p.save()
            p.translate(outer.center())
            p.scale(outer.width() / 2, outer.height() / 2)
            p.fillRect(QRectF(-1, -1, 2, 2), g)
            p.restore()
    if rings_center is not None:
        reach = (w * w + h * h) ** 0.5
        r, n = rings_from, 0
        strength = 0.045 if mode != 'fluid' else 0.03
        while r < reach and n < 24:
            alpha = max(0.0, strength - n * 0.0028)
            if alpha <= 0.003:
                break
            p.setPen(QPen(qcolor(tokens.ring, alpha), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(rings_center, r, r)
            r += 34 + n * 3.2
            n += 1
    tile = dither_tile()
    for y in range(0, h, tile.height()):
        for x in range(0, w, tile.width()):
            p.drawImage(QPointF(x, y), tile)
    p.end()
    return img


def draw_pulse(p: QPainter, center: QPointF, first: float, t: float, tokens):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for k in range(3):
        u = t - k * 0.12
        if u <= 0:
            continue
        radius = first + u * 360
        p.setPen(QPen(qcolor(tokens.ring, 0.30 * (1 - u) ** 1.6), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, radius, radius)


# ---------------------------------------------------------------------- the GPU layer

@lru_cache(maxsize=1)         # Qt for Python never frees a QObject class: make it once, not per layer
def _gpu_layer_class():
    from PySide6.QtOpenGLWidgets import QOpenGLWidget

    class GpuLayer(QOpenGLWidget):
        """Draws the field on the GPU; the interface above it is composited, not repainted."""

        def __init__(self, field):
            super().__init__(field)
            self.field = field
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def paintGL(self):
            p = QPainter(self)
            self.field.paint_layers(p, QRectF(self.rect()))
            p.end()

    return GpuLayer


class Field(QWidget):
    """A window background painted from the shared atmosphere."""

    def __init__(self, atmosphere: Atmosphere, parent=None, surface: str = 'dashboard'):
        super().__init__(parent)
        self.atmosphere = atmosphere
        self.surface = surface
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.light_at = None          # callable -> QPointF (cover centre) in this widget's coordinates, or None
        self.rings_at = None          # callable -> (QPointF centre, float first radius) or None
        self.text_rects = None        # callable -> [QRectF] where text sits (gets a local scrim)
        self.cover_rect = None        # callable -> QRectF of the cover (gets a discreet glow)
        self._model: FieldModel | None = None
        self._previous_model: FieldModel | None = None
        self._overlay: QPixmap | None = None
        self._previous_overlay: QPixmap | None = None
        self._frame: QImage | None = None
        self._previous_frame: QImage | None = None
        # The still form, finished: frame and overlay in one image. While it is there, no overlay is kept.
        self._static: QImage | None = None
        self._previous_static: QImage | None = None
        self._key = None
        self._unplaced = False        # built while hidden: a hidden page names no place for glow, rings or shade
        self._occluded = False
        self._t0 = time.monotonic() - random.uniform(0, 60)
        self._pulse = 0.0
        self._pulse_anim = None
        self._gpu = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._resize_timer = QTimer(self, singleShot=True, interval=80)
        self._resize_timer.timeout.connect(self._rebuild)
        self._repaint_timer = QTimer(self, singleShot=True)
        self._repaint_timer.timeout.connect(self._repaint)
        self._last_paint_request = 0.0
        atmosphere.albumChanged.connect(self._album_changed)
        atmosphere.albumKept.connect(self._album_kept)
        atmosphere.modesChanged.connect(self._modes_changed)
        atmosphere.changed.connect(self._transition_step)
        atmosphere.settled.connect(self._settled)
        self._watching = None
        # Create the GPU layer before the window is first shown: adding it later makes Qt
        # switch an already visible window to GPU composition (a one-time flicker).
        self._ensure_gpu()

    # ------------------------------------------------------------- state

    @property
    def mode(self) -> str:
        return self.atmosphere.mode(self.surface)

    def animated(self) -> bool:
        """Continuous motion only on the GPU layer: in software every frame would repaint the
        whole interface (measured at about half a CPU core for a 1080p Listen window), so the
        field is shown in its still form instead. SPINDLE_SOFTWARE_MOTION=1 forces software
        motion for diagnostics and recordings."""
        if self.mode not in ANIMATED:
            return False
        return self._gpu is not None or bool(os.environ.get('SPINDLE_SOFTWARE_MOTION'))

    def _running_allowed(self) -> bool:
        return (self.isVisible() and not self._occluded and self.window() is not None
                and not self.window().isMinimized())

    def set_occluded(self, occluded: bool):
        if occluded != self._occluded:
            self._occluded = occluded
            self._sync_timer()

    def release_images(self):
        """Drop the large images while this window is closed; showing it builds them again first."""
        self._timer.stop()
        self._resize_timer.stop()       # a rebuild still due would only fill them again
        self._overlay = self._previous_overlay = None
        self._static = self._previous_static = None
        self._frame = self._previous_frame = None
        self._key = None

    def geometry_changed(self):
        self._resize_timer.start()

    # ------------------------------------------------------------- building

    def _ensure_gpu(self):
        want = self.mode in ANIMATED and self.surface != 'compact' and gpu_available()
        if want and self._gpu is None:
            try:
                self._gpu = _gpu_layer_class()(self)
                self._gpu.setGeometry(self.rect())
                self._gpu.lower()
                self._gpu.show()
            except Exception:
                self._gpu = None
        elif not want and self._gpu is not None:
            self._gpu.hide()
            self._gpu.deleteLater()
            self._gpu = None

    def _geometry(self):
        cover = self.cover_rect() if self.cover_rect else None
        if cover is None and self.light_at:
            centre = self.light_at()
            if centre is not None:
                cover = QRectF(centre.x() - 160, centre.y() - 160, 320, 320)
        texts = self.text_rects() if self.text_rects else []
        rings = self.rings_at() if self.rings_at else None
        return cover, texts or [], rings

    def _rebuild(self):
        if self.width() < 2 or self.height() < 2:
            return
        self._ensure_gpu()
        if self._gpu is not None:
            self._gpu.setGeometry(self.rect())
        atmos = self.atmosphere
        model = FieldModel(atmos.extracted, atmos.target, self.mode, atmos.album_key,
                           text_everywhere=self.surface != 'listen')
        cover, texts, rings = self._geometry()
        centre, first = rings if rings else (None, 0.0)
        # Each of these images is as large as the window (4 MB at 1280 x 800), so the old one goes before the
        # new one is made. One that fades out is kept in _previous_*.
        self._static = self._overlay = None
        overlay = render_overlay(self.size(), self.devicePixelRatioF(), atmos.target, model, self.mode, cover, texts,
                                 centre, first)
        if self.surface == 'compact' and atmos.target.high_contrast:
            self._outline(overlay)
        self._model = model
        self._frame = model.render(self._now(), self.size())
        if self.animated():
            self._overlay = QPixmap.fromImage(overlay)
        else:
            self._static = self._composite(self._frame, overlay)
            # Nothing shines through the finished image, so it is kept without its fourth byte: the same
            # pixels in 3 MB instead of 4. During a fade every open window keeps two of them.
            self._static.convertTo(QImage.Format.Format_RGB888)
        self._key = (self.size().toTuple(), self.devicePixelRatioF(), atmos.generation, self.mode)
        self._unplaced = not self.isVisible()
        self._sync_timer()
        self._repaint()

    def _outline(self, overlay: QImage):
        """A contrast theme's edge for the frameless players: without it, one lying on another window
        of the same colour has no visible boundary (elsewhere the cover's colours mark it)."""
        p = QPainter(overlay)
        p.setPen(QPen(qcolor(self.atmosphere.target.text), 1))
        p.drawRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1))
        p.end()

    def _composite(self, frame: QImage, overlay: QImage) -> QImage:
        """The colours painted under what the overlay already shows: the same sum, without a second image."""
        p = QPainter(overlay)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOver)
        p.drawImage(QRectF(0, 0, self.width(), self.height()), frame)
        p.end()
        return overlay

    def _now(self) -> float:
        return time.monotonic() - self._t0

    # ------------------------------------------------------------- album transitions

    def _album_changed(self):
        if not self.isVisible():
            if self.surface == 'dashboard':
                # Kept current while a compact player hides the dashboard, so coming back does not
                # rebuild it during the show (Listen frees its large images while closed instead).
                self._previous_model = self._previous_overlay = None
                self._previous_frame = self._previous_static = None
                self._rebuild()
            else:
                self._key = None
            return
        self._previous_model, self._previous_overlay = self._model, self._overlay
        self._previous_frame, self._previous_static = self._frame, self._static
        self._rebuild()

    def _album_kept(self):
        """The field stays as it is, but the shade behind the words follows the new song's title (in Fluid
        on the dashboard, always in Listen), once the title has been laid out."""
        if not self.isVisible():
            if self.surface == 'dashboard' and self.mode == 'fluid':
                self._key = None        # built again when it is shown
        elif self._unplaced or (self.text_rects is not None and self.text_rects()):
            self.geometry_changed()

    def _modes_changed(self):
        if self.surface == 'compact' and not self.isVisible():
            self.release_images()       # a closed player keeps no images; they are built when it is shown
        else:
            self._rebuild()

    def _transition_step(self):
        if (self._previous_overlay is not None or self._previous_static is not None) and self.isVisible():
            self._repaint_paced()

    def _settled(self):
        self._previous_model = self._previous_overlay = None
        self._previous_frame = self._previous_static = None
        self._repaint_timer.stop()
        self._repaint()                 # the final frame is always drawn at once

    def _repaint_paced(self):
        """Repaint for an animation step, at most TRANSITION_FPS times a second."""
        if self._repaint_timer.isActive():
            return                      # a repaint is already due; it will show the latest state
        wait = self._last_paint_request + 1.0 / TRANSITION_FPS - time.monotonic()
        if wait <= 0:
            self._repaint()
        else:
            self._repaint_timer.start(max(1, int(wait * 1000)))

    # ------------------------------------------------------------- motion

    def _sync_timer(self):
        if self.animated() and self._running_allowed():
            fps = GPU_FPS.get(self.mode, 12) if self._gpu is not None else SOFTWARE_FPS
            self._timer.setInterval(int(1000 / fps))
            if not self._timer.isActive():
                self._timer.start()
            self._watch_window()
        else:
            self._timer.stop()

    def _watch_window(self):
        window = self.window()
        if window is not None and window is not self._watching:
            if self._watching is not None:
                self._watching.removeEventFilter(self)
            window.installEventFilter(self)
            self._watching = window

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.WindowStateChange:
            QTimer.singleShot(0, self._sync_timer)   # minimized: stop; restored: resume
        return False

    def _tick(self):
        if not self._running_allowed():
            self._timer.stop()
            return
        if self._model is None:
            return
        t = self._now()
        self._frame = self._model.render(t, self.size())
        if self._previous_model is not None:
            self._previous_frame = self._previous_model.render(t, self.size())
        self._repaint()

    def _repaint(self):
        self._last_paint_request = time.monotonic()
        if self._gpu is not None:
            self._gpu.update()
        else:
            self.update()

    def pulse_rings(self):
        """The rings expand once when a song changes."""
        if MOTION.reduced or not self.isVisible() or not self.rings_at or self.rings_at() is None:
            return
        if self._pulse_anim is not None:
            self._pulse_anim.stop()

        def step(t):
            self._pulse = t
            self._repaint_paced()

        def done():
            self._pulse = 0.0
            self._pulse_anim = None
            self._repaint_timer.stop()
            self._repaint()
        self._pulse_anim = MOTION.run(self, anim.RINGS, step, on_done=done)

    # ------------------------------------------------------------- painting

    def paint_layers(self, p: QPainter, rect: QRectF):
        """The field: moving colours, then the cached overlay (used by both the GPU layer and paintEvent)."""
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._frame is None or self._overlay is None:
            p.fillRect(rect, qcolor(self.atmosphere.tokens.base))
            return
        transitioning = self._previous_overlay is not None and self.atmosphere.progress < 1.0
        if transitioning and self._previous_frame is not None:
            p.drawImage(rect, self._previous_frame)
            p.drawPixmap(rect, self._previous_overlay, QRectF(self._previous_overlay.rect()))
            p.setOpacity(self.atmosphere.progress)
        p.drawImage(rect, self._frame)
        p.drawPixmap(rect, self._overlay, QRectF(self._overlay.rect()))
        p.setOpacity(1.0)
        self._paint_pulse(p)

    def _paint_pulse(self, p: QPainter):
        if self._pulse > 0 and self.rings_at:
            rings = self.rings_at()
            if rings:
                draw_pulse(p, rings[0], rings[1], self._pulse, self.atmosphere.tokens)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._gpu is not None:
            self._gpu.setGeometry(self.rect())
        self._resize_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        key = (self.size().toTuple(), self.devicePixelRatioF(), self.atmosphere.generation, self.mode)
        if (self._overlay is None and self._static is None) or key != self._key:
            self._rebuild()
        else:
            self._sync_timer()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        if self._gpu is not None:
            return    # the GPU layer covers this widget
        p = QPainter(self)
        rect = QRectF(self.rect())
        if self._static is not None:
            place = QPointF(0, 0)
            if self._key is None or self._key[0] != self.size().toTuple():
                place = rect            # the rebuild for a new size is still due: stretched until then
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self._previous_static is not None and self.atmosphere.progress < 1.0:
                p.drawImage(place, self._previous_static)
                p.setOpacity(self.atmosphere.progress)
            p.drawImage(place, self._static)
            p.setOpacity(1.0)
            self._paint_pulse(p)
        else:
            self.paint_layers(p, rect)
        p.end()


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path
