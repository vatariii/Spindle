"""Album-adaptive design tokens for the Resonance interface.

Pure functions (no Qt needed) so the colour rules are testable:

* extract(pixels) clusters the current cover's pixels and picks a field,
  glow, accent, base and ring colour. Grey or missing covers fall back to
  the neutral Lead-in palette (obsidian, velvet and copper).
* tokens_for(extracted, intensity) turns that into tokens and enforces
  contrast against the brightest background the window can actually show
  (blurred cover layer, field glow and veil composited over the base).
* mix(a, b, t) interpolates tokens for album transitions.

Status colours (confirmed, waiting, attention) are fixed and never come from
the album.
"""
from __future__ import annotations

import math
import sys

import colorsys
from dataclasses import dataclass, fields, replace

RGB = tuple
TEXT = (244, 238, 232)
OK = (147, 214, 176)
WAIT = (230, 196, 124)
BAD = (241, 144, 127)
APRICOT = (242, 181, 140)
LAVENDER = (185, 165, 239)
MIDNIGHT = (17, 14, 24)
# Lead-in brand (spindle/gui/brand.py): the neutral look when there is no album colour to follow
# (Spotify, whose covers never colour the window, and grey or missing covers).
OBSIDIAN = (20, 19, 24)          # #141318
COPPER = (224, 174, 141)         # #E0AE8D
DEEP_COPPER = (185, 113, 79)     # #B9714F
VELVET = (58, 30, 40)            # #3A1E28
IVORY = (244, 239, 230)          # #F4EFE6


# ------------------------------------------------------------ colour maths

def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb) -> float:
    r, g, b = rgb[:3]
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _hls(rgb):
    return colorsys.rgb_to_hls(*(c / 255.0 for c in rgb[:3]))


def hue(rgb) -> float:
    return _hls(rgb)[0] * 360.0


def lightness(rgb) -> float:
    return _hls(rgb)[1]


def saturation(rgb) -> float:
    return _hls(rgb)[2]


def from_hls(h: float, l: float, s: float):
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return (round(r * 255), round(g * 255), round(b * 255))


def with_lightness(rgb, l: float, max_sat: float = 1.0):
    h, _, s = _hls(rgb)
    return from_hls(h, l, min(s, max_sat))


def over(top, bottom, alpha: float | None = None):
    """Composite top (rgb or rgba) over an opaque bottom colour."""
    a = top[3] if alpha is None and len(top) == 4 else (1.0 if alpha is None else alpha)
    return tuple(round(t * a + b * (1 - a)) for t, b in zip(top[:3], bottom[:3]))


# ------------------------------------------------------------ extraction

@dataclass(frozen=True)
class Extracted:
    base: tuple
    field: tuple
    glow: tuple
    accent: tuple
    ring: tuple
    mean: tuple
    mean_lightness: float
    neutral: bool
    swatches: tuple = ()      # 4-6 perceptual colours for the atmosphere (Swatch), most important first


# ------------------------------------------------------------ perceptual palette (OKLab)

def _lin_channel(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gamma(c: float) -> int:
    c = 12.92 * c if c <= 0.0031308 else 1.055 * (max(c, 0.0) ** (1 / 2.4)) - 0.055
    return max(0, min(255, round(c * 255)))


def oklab(rgb):
    r, g, b = (_lin_channel(v) for v in rgb[:3])
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def from_oklab(L, a, b):
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (_gamma(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
            _gamma(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
            _gamma(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s))


@dataclass(frozen=True)
class Swatch:
    rgb: tuple
    share: float      # fraction of the cover
    L: float          # OKLab lightness 0..1
    C: float          # chroma
    h: float          # hue, radians


def _swatch(lab, share):
    L, a, b = lab
    return Swatch(from_oklab(L, a, b), share, L, (a * a + b * b) ** 0.5, math.atan2(b, a))


def palette(pixels, max_colors: int = 6) -> tuple:
    """The cover's meaningful colours: dominant ones, plus distinct minority hues.

    Clustered in OKLab (perceptually even), so near-duplicates merge and small
    but clearly different accents survive instead of averaging into mud.
    Monochrome covers keep their own tones; no hue is invented.
    """
    points = [tuple(p[:3]) for p in pixels]
    if len(points) < 16:
        return ()
    if len(points) > 2304:
        step = len(points) / 2304
        points = [points[int(i * step)] for i in range(2304)]
    labs = [oklab(p) for p in points]
    k = 8
    order = sorted(range(len(labs)), key=lambda i: (labs[i][0], labs[i][1], labs[i][2]))
    centers = [labs[order[min(len(order) - 1, int((j + 0.5) * len(order) / k))]] for j in range(k)]
    # Seed two centres from the most chromatic pixels so a small vivid accent has a chance.
    vivid = sorted(range(len(labs)), key=lambda i: -(labs[i][1] ** 2 + labs[i][2] ** 2))
    if vivid:
        centers[1] = labs[vivid[0]]
        centers[k - 2] = labs[vivid[min(len(vivid) - 1, len(vivid) // 20)]]
    assign = [0] * len(labs)
    for _ in range(8):
        sums = [[0.0, 0.0, 0.0, 0] for _ in centers]
        for i, (L, a, b) in enumerate(labs):
            best, best_d = 0, 9.0
            for ci, (cL, ca, cb) in enumerate(centers):
                d = (L - cL) ** 2 + (a - ca) ** 2 + (b - cb) ** 2
                if d < best_d:
                    best, best_d = ci, d
            assign[i] = best
            s = sums[best]
            s[0] += L; s[1] += a; s[2] += b; s[3] += 1
        centers = [(s[0] / s[3], s[1] / s[3], s[2] / s[3]) if s[3] else centers[j] for j, s in enumerate(sums)]
    total = len(labs)
    clusters = []
    for j, c in enumerate(centers):
        n = assign.count(j)
        if n:
            clusters.append([c, n / total])
    # Merge near-duplicates (a perceptual distance under 0.07).
    merged = True
    while merged and len(clusters) > 1:
        merged = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                (c1, w1), (c2, w2) = clusters[i], clusters[j]
                if sum((x - y) ** 2 for x, y in zip(c1, c2)) ** 0.5 < 0.07:
                    w = w1 + w2
                    clusters[i] = [tuple((x * w1 + y * w2) / w for x, y in zip(c1, c2)), w]
                    del clusters[j]
                    merged = True
                    break
            if merged:
                break
    # Accent pass: strongly chromatic pixels grouped by hue, so a vivid minority colour
    # (Glinda's pink, Elphaba's green) is not averaged into its duller neighbours.
    bins = {}
    for L, a, b in labs:
        chroma = (a * a + b * b) ** 0.5
        if chroma >= 0.09 and 0.2 <= L <= 0.95:
            bins.setdefault(int((math.degrees(math.atan2(b, a)) % 360) // 30), []).append((L, a, b))
    candidates = [list(c) for c in clusters]
    for members in bins.values():
        share = len(members) / total
        if share >= 0.012:
            n = len(members)
            candidates.append([(sum(m[0] for m in members) / n, sum(m[1] for m in members) / n,
                                sum(m[2] for m in members) / n), share])
    swatches = [_swatch(c, w) for c, w in candidates]
    # Tiny specks are noise unless they are a clearly distinct, chromatic accent.
    pool = [s for s in swatches if s.share >= 0.02 or (s.share >= 0.006 and s.C >= 0.06)] or swatches

    def score(sw):
        return (sw.share ** 0.5) * (0.3 + 5 * sw.C)

    def distance(x, y):
        return ((x.L - y.L) ** 2 + (x.C * math.cos(x.h) - y.C * math.cos(y.h)) ** 2
                + (x.C * math.sin(x.h) - y.C * math.sin(y.h)) ** 2) ** 0.5
    def hue_gap(x, y):
        d = abs(x.h - y.h) % (2 * math.pi)
        return math.degrees(min(d, 2 * math.pi - d))

    def distinct(sw, chosen):
        return all(distance(sw, c) >= 0.06 for c in chosen)

    # Up to three dominant colours, then vivid accents of a clearly different hue, then the rest.
    chosen = [max(pool, key=score)]
    for sw in sorted(pool, key=score, reverse=True):
        if len(chosen) >= min(3, max_colors):
            break
        if sw not in chosen and distinct(sw, chosen):
            chosen.append(sw)
    for sw in sorted((s for s in pool if s.C >= 0.09), key=lambda s: -s.share):
        if len(chosen) >= max_colors:
            break
        # A clearly different hue, or the same family but far more vivid (rose beside rosy tan).
        if sw not in chosen and distinct(sw, chosen) and all(hue_gap(sw, c) >= 35 or sw.C >= 1.35 * c.C
                                                             for c in chosen if c.C >= 0.05):
            chosen.append(sw)
    for sw in sorted(pool, key=score, reverse=True):
        if len(chosen) >= max_colors:
            break
        if sw not in chosen and distinct(sw, chosen):
            chosen.append(sw)
    return tuple(chosen)


NEUTRAL = Extracted(base=OBSIDIAN, field=VELVET, glow=COPPER, accent=COPPER, ring=DEEP_COPPER,
                    mean=(38, 28, 32), mean_lightness=0.16, neutral=True,
                    swatches=tuple(_swatch(oklab(c), w) for c, w in
                                   ((VELVET, 0.5), (COPPER, 0.2), (DEEP_COPPER, 0.2), ((92, 54, 58), 0.1))))


def _kmeans(points, k=5, rounds=8):
    """Plain k-means on 8-bit RGB. Integer arithmetic throughout, so the work below (written for
    speed: it runs on a worker that shares the interpreter with the interface) gives exactly the
    clusters of the straightforward version: the nearest centre, the first one on a tie."""
    ordered = sorted(points, key=lambda p: (luminance(p), p))
    centers = [ordered[min(len(ordered) - 1, int((i + 0.5) * len(ordered) / k))] for i in range(k)]
    assign = [0] * len(points)
    for _ in range(rounds):
        sums = [[0, 0, 0, 0] for _ in centers]
        indexed = tuple(enumerate(centers))
        for idx, (r, g, b) in enumerate(points):
            best, best_d = 0, None
            for ci, (cr, cg, cb) in indexed:
                dr, dg, db = r - cr, g - cg, b - cb
                d = dr * dr + dg * dg + db * db
                if best_d is None or d < best_d:
                    best, best_d = ci, d
            assign[idx] = best
            s = sums[best]
            s[0] += r; s[1] += g; s[2] += b; s[3] += 1
        centers = [(round(s[0] / s[3]), round(s[1] / s[3]), round(s[2] / s[3])) if s[3] else centers[i]
                   for i, s in enumerate(sums)]
    counts = [0] * len(centers)
    for a in assign:
        counts[a] += 1
    return [(c, n) for c, n in zip(centers, counts) if n]


def extract(pixels) -> Extracted:
    """Pick atmosphere colours from a cover's pixels (rgb tuples)."""
    points = [tuple(p[:3]) for p in pixels]
    if len(points) < 16:
        return NEUTRAL
    if len(points) > 2304:
        step = len(points) / 2304
        points = [points[int(i * step)] for i in range(2304)]
    total = len(points)
    mean = tuple(round(sum(p[i] for p in points) / total) for i in range(3))
    clusters = _kmeans(points)
    info = [(c, n / total, *_hls(c)) for c, n in clusters]       # (rgb, share, h, l, s)
    mean_l = sum(share * l for _, share, _, l, _ in info)
    colourful = [x for x in info if x[4] >= 0.18 and 0.08 <= x[3] <= 0.92]
    swatches = palette(points)
    if not colourful or sum(x[1] for x in colourful) < 0.08:
        # Grey or nearly grey: interface accents stay Spindle's, the atmosphere keeps the cover's own tones.
        return replace(NEUTRAL, mean=mean, mean_lightness=mean_l, swatches=swatches or NEUTRAL.swatches)
    field = max(colourful, key=lambda x: x[1] * (x[4] + 0.15) * (1 - abs(x[3] - 0.45) * 0.8))
    def hue_gap(a, b):
        d = abs(a - b) % 1.0
        return min(d, 1 - d)
    glow_pool = [x for x in colourful if x is not field and x[3] >= 0.4]
    glow = max(glow_pool, key=lambda x: x[1] * (0.4 + hue_gap(x[2], field[2])) * x[4]) if glow_pool else field
    accent_pool = [x for x in colourful if 0.25 <= x[3] <= 0.88] or colourful
    accent = max(accent_pool, key=lambda x: x[4] * (0.35 + x[1]) * (1.1 - abs(x[3] - 0.6)))
    base = from_hls(field[2], 0.075, min(field[4] * 0.6, 0.45))
    ring = from_hls(field[2], 0.62, min(field[4], 0.55))
    return Extracted(base=base, field=field[0], glow=glow[0], accent=accent[0], ring=ring, mean=mean,
                     mean_lightness=mean_l, neutral=False, swatches=swatches)


def pixels_from_qimage(image, size: int = 48, sharp: bool = False):
    """Downsample a QImage and return its opaque pixels (used off the UI thread).

    sharp=True samples without averaging, so small vivid areas keep their colour.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if image is None or image.isNull():
        return []
    mode = Qt.TransformationMode.FastTransformation if sharp else Qt.TransformationMode.SmoothTransformation
    small = image.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, mode).convertToFormat(QImage.Format.Format_ARGB32)
    # Read the pixels in one go rather than one call each: this runs at every song change on a
    # worker thread that shares the Python interpreter with the interface.
    width, height, line = small.width(), small.height(), small.bytesPerLine()
    data = bytes(small.constBits())
    out = []
    for y in range(height):
        row = data[y * line:y * line + width * 4]
        if sys.byteorder == 'little':     # 0xAARRGGBB is stored as B, G, R, A
            out.extend((r, g, b) for b, g, r, a in zip(row[0::4], row[1::4], row[2::4], row[3::4]) if a > 200)
        else:
            out.extend((r, g, b) for a, r, g, b in zip(row[0::4], row[1::4], row[2::4], row[3::4]) if a > 200)
    return out


# ------------------------------------------------------------ tokens

@dataclass(frozen=True)
class Tokens:
    base: tuple
    field: tuple
    glow_color: tuple
    accent: tuple
    accent_hi: tuple
    ring: tuple
    focus: tuple
    art_mean: tuple
    text: tuple
    muted: tuple          # rgba
    faint: tuple          # rgba
    hair: tuple           # rgba
    ok: tuple
    wait: tuple
    bad: tuple
    glow: float           # peak alpha of the field glow
    art_opacity: float    # blurred cover layer
    veil: float           # base-coloured veil over everything
    neutral: bool
    high_contrast: bool = False   # a Windows contrast theme is on: system colours, no atmosphere
    # Only in a contrast theme (empty otherwise), each with the colour it is drawn on or with:
    select: tuple = ()            # the system's selection: chosen rows, tabs, switches that are on
    select_text: tuple = ()       # words and icons on ``select``
    select_edge: tuple = ()       # the line around ``select``, visible on ``base`` whatever the fill
    link: tuple = ()              # on ``base``; always underlined as well
    disabled: tuple = ()          # on ``base``; always with a dashed or missing outline as well
    button: tuple = ()            # a button's face
    button_text: tuple = ()       # and its words


# Secondary (muted) and tertiary (faint) text: cream at these opacities at least, raised further on
# a bright background until both read at 4.5:1, the target for normal-size text. (0.7.0 used 0.64
# and 0.42 at 4.5:1 and 3:1; 0.8 raised faint to 3.5:1 after the owner found small text too faint on
# a 2560 x 1440 screen; 1.0 Stage 2 holds every text colour to 4.5:1, since faint text is small.)
MUTED_ALPHA, FAINT_ALPHA = 0.76, 0.58
FAINT_CONTRAST = 4.5
# Non-text contrast: focus rings, the progress fill and status shapes against what is behind them.
CONTROL_CONTRAST = 3.0
# Status colours are text as well as shapes: 4.5:1, with room for the field's own estimate.
STATUS_CONTRAST = 4.7

INTENSITY = {'off': (0.0, 0.0), 'static': (0.42, 0.30), 'subtle': (0.32, 0.20), 'cinematic': (0.42, 0.30),
             'fluid': (0.50, 0.36), 'rich': (0.50, 0.36)}


def brightest_background(tk: Tokens):
    """The lightest colour the field can reach behind text."""
    bg = over(tk.art_mean, tk.base, tk.art_opacity)
    bg = over(tk.glow_color, bg, tk.glow)
    return over(tk.base, bg, tk.veil)


def tokens_for(ex: Extracted, intensity: str = 'rich') -> Tokens:
    glow, art = INTENSITY.get(intensity, INTENSITY['rich'])
    source = ex if intensity != 'off' else replace(NEUTRAL, mean=ex.mean, mean_lightness=ex.mean_lightness)
    bright = max(0.0, ex.mean_lightness - 0.45)
    base = source.base if ex.mean_lightness < 0.55 else with_lightness(source.base, 0.06)
    if lightness(base) > 0.12:
        base = with_lightness(base, 0.10, 0.45)
    glow_color = with_lightness(source.field, min(lightness(source.field), 0.45), 0.7)
    art_opacity = max(0.0, art - bright * 0.35) if art else 0.0
    veil = min(0.45, bright * 1.1) if art else 0.0
    tk = Tokens(base=base, field=source.field, glow_color=glow_color, accent=source.accent,
                accent_hi=source.accent, ring=source.ring, focus=source.accent, art_mean=ex.mean,
                text=TEXT, muted=TEXT + (MUTED_ALPHA,), faint=TEXT + (FAINT_ALPHA,), hair=TEXT + (0.09,),
                ok=OK, wait=WAIT, bad=BAD, glow=glow, art_opacity=art_opacity, veil=veil,
                neutral=source.neutral)
    # Keep the brightest background dark enough for comfortable reading: song text at 7:1,
    # secondary text at 4.5:1, and the status colours (words such as "1 needs a look") at 4.5:1 too,
    # with a little room, since the field's own shapes can come slightly above this estimate.
    def readable(tk):
        bg = brightest_background(tk)
        return (contrast(TEXT, bg) >= 7.0 and contrast(over(tk.muted, bg), bg) >= 4.5
                and min(contrast(c, bg) for c in (OK, WAIT, BAD)) >= STATUS_CONTRAST)
    while not readable(tk) and tk.veil < 0.7:
        tk = replace(tk, veil=round(tk.veil + 0.04, 3))
    worst = brightest_background(tk)
    accent = with_lightness(tk.accent, max(lightness(tk.accent), 0.55), 0.8)
    while contrast(accent, worst) < 4.5 and lightness(accent) < 0.97:
        accent = with_lightness(accent, lightness(accent) + 0.03, 0.8)
    accent_hi = with_lightness(accent, min(0.94, lightness(accent) + 0.16), 0.75)
    muted_a, faint_a = MUTED_ALPHA, FAINT_ALPHA
    while contrast(over(TEXT + (muted_a,), worst), worst) < 4.5 and muted_a < 1:
        muted_a = round(muted_a + 0.02, 3)
    while contrast(over(TEXT + (faint_a,), worst), worst) < FAINT_CONTRAST and faint_a < 1:
        faint_a = round(faint_a + 0.02, 3)
    ring = with_lightness(tk.ring, max(0.5, lightness(tk.ring)), 0.6)
    return replace(tk, accent=accent, accent_hi=accent_hi, focus=accent, ring=ring,
                   muted=TEXT + (muted_a,), faint=TEXT + (faint_a,))


# ------------------------------------------------------------ high contrast

# A contrast theme's own colours (Windows "Night sky" style) when the system's cannot be read.
HC_DEFAULT = {'window': (0, 0, 0), 'text': (255, 255, 255), 'highlight': (26, 235, 255),
              'highlight_text': (0, 0, 0), 'hotlight': (255, 255, 0), 'gray': (166, 166, 166)}


class Contrast:
    """Whether a contrast theme is on, and its colours. Set by the window from system.high_contrast()
    and system.system_colors() when it starts and whenever Qt reports a theme change."""

    def __init__(self):
        self.high = False
        self.colors = dict(HC_DEFAULT)
        self._tokens = None

    def set(self, high: bool, colors: dict | None = None) -> bool:
        """Returns True when anything changed."""
        colors = dict(HC_DEFAULT, **(colors or {})) if high else self.colors
        changed = bool(high) != self.high or (high and colors != self.colors)
        self.high, self.colors = bool(high), colors
        self._tokens = None
        return changed

    def tokens(self) -> Tokens:
        """These colours as tokens (kept: painters ask for them on every paint)."""
        if self._tokens is None:
            self._tokens = high_contrast_tokens(self.colors)
        return self._tokens


CONTRAST = Contrast()


def _first_readable(candidates, background, target):
    for c in candidates:
        if c is not None and contrast(c, background) >= target:
            return tuple(c[:3])
    return None


def _pair(ground, words, fallback):
    """Two system colours that belong together, or ``fallback`` (a pair that is known to read) when
    one is missing or they cannot be read on each other. Never one of them with a colour of ours."""
    if ground is None or words is None or contrast(ground, words) < 4.5:
        return fallback
    return tuple(ground[:3]), tuple(words[:3])


def high_contrast_tokens(colors: dict | None = None) -> Tokens:
    """Tokens for a contrast theme: the system's own colours, light or dark, always as the pairs
    Windows defines (window and its text, selection and its text, button and its text), no album
    colour, no glow, art layer or veil, opaque secondary text and strong hairlines.

    A colour that is used alone on the window (accent, link, disabled words) is taken only where it
    reads at 4.5:1 there; otherwise the window's own text colour stands in for it."""
    c = dict(HC_DEFAULT, **(colors or {}))
    window, text_rgb = _pair(c['window'], c['text'], (HC_DEFAULT['window'], HC_DEFAULT['text']))
    select, select_text = _pair(c.get('highlight'), c.get('highlight_text'), (text_rgb, window))
    button, button_text = _pair(c.get('button'), c.get('button_text'), (window, text_rgb))
    accent = _first_readable((c.get('highlight'), c.get('hotlight'), c.get('highlight_text')), window, 4.5) or text_rgb
    alert = _first_readable((c.get('hotlight'), c.get('highlight')), window, 4.5) or text_rgb
    hair = 0.55
    while contrast(over(text_rgb + (hair,), window), window) < 3.5 and hair < 1:
        hair = round(hair + 0.05, 2)
    return Tokens(base=window, field=window, glow_color=window, accent=accent, accent_hi=accent, ring=accent,
                  focus=accent, art_mean=window, text=text_rgb, muted=text_rgb + (1.0,), faint=text_rgb + (1.0,),
                  hair=text_rgb + (hair,), ok=text_rgb, wait=text_rgb, bad=alert, glow=0.0, art_opacity=0.0,
                  veil=0.0, neutral=True, high_contrast=True, select=select, select_text=select_text,
                  select_edge=_first_readable((select,), window, CONTROL_CONTRAST) or text_rgb,
                  link=_first_readable((c.get('hotlight'),), window, 4.5) or text_rgb,
                  disabled=_first_readable((c.get('gray'),), window, 4.5) or text_rgb,
                  button=button, button_text=button_text)


def on_selection(tk: Tokens) -> Tokens:
    """The same contrast theme for what is drawn on the selection's fill (a chosen row): everything
    in the selection's text colour, which is the only one the system promises to be readable there."""
    t = tk.select_text
    return replace(tk, base=tk.select, field=tk.select, accent=t, accent_hi=t, ring=t, focus=t, text=t,
                   muted=t + (1.0,), faint=t + (1.0,), hair=t + (1.0,), ok=t, wait=t, bad=t, link=t, disabled=t,
                   select=t, select_text=tk.select, select_edge=t, button=tk.select, button_text=t)


# ------------------------------------------------------------ the fixed light colour, by its purpose
#
# Painters and stylesheets draw words, tints and lines in one light colour at many strengths. In a
# contrast theme a strength means nothing (a blend is not one of the system's colours), so each use
# says what it is for. In the normal theme all of these are exactly TEXT at the given alpha.

def contrast_tokens(tk: Tokens | None = None) -> Tokens | None:
    """The contrast theme's tokens when one is on, else None. ``tk`` are the tokens being painted
    with; without them, the theme as the window last read it."""
    if tk is not None:
        return tk if tk.high_contrast else None
    return CONTRAST.tokens() if CONTRAST.high else None


def ink(alpha: float = 1.0, tk: Tokens | None = None) -> tuple:
    """Words and icons: the window's own text colour, opaque, in a contrast theme."""
    hc = contrast_tokens(tk)
    return hc.text + (1.0,) if hc else TEXT + (alpha,)


def line(alpha: float, tk: Tokens | None = None) -> tuple:
    """A line that separates or outlines (3:1 or more in a contrast theme)."""
    hc = contrast_tokens(tk)
    return hc.hair if hc else TEXT + (alpha,)


def rule_lift(tk: Tokens) -> float:
    """How far a one pixel rule under a row is moved up in a contrast theme: onto whole pixels. On the
    boundary between two rows it is spread over both at half strength, under 3:1."""
    return 0.5 if tk.high_contrast else 0.0


def wash(alpha: float, tk: Tokens | None = None) -> tuple:
    """A tint behind something. A contrast theme has none: an outline or the selection says it."""
    hc = contrast_tokens(tk)
    return hc.text + (0.0,) if hc else TEXT + (alpha,)


def current_tokens(ex: Extracted, intensity: str = 'rich') -> Tokens:
    """tokens_for, unless a contrast theme is on (then its system colours, whatever the album)."""
    return CONTRAST.tokens() if CONTRAST.high else tokens_for(ex, intensity)


def focus_rules(tk: Tokens) -> str:
    """Stylesheet rules for a visible keyboard focus ring on every button kind and field: the focus
    colour at full strength (3:1 or more against the window), appended last so no button kind's own
    rule can hide it (navigation buttons and quiet buttons had a transparent or half-strength one).
    Borders keep their width, so focus never moves anything. List rows and switches paint their own
    ring in ``tokens.focus``."""
    if tk.high_contrast:
        return _contrast_focus_rules(tk)
    ring = css(tk.focus)
    soft = css(tk.focus, 0.20)
    return f'''
QPushButton:focus, QPushButton[kind="quiet"]:focus, QPushButton[segment="true"]:focus,
QPushButton[nav="true"]:focus {{ border: 1px solid {ring}; }}
QPushButton[kind="primary"]:focus {{ border: 1px solid {css(TEXT)}; }}
QPushButton[tab="true"]:focus {{ color: {css(TEXT)}; background: {soft}; }}
QLineEdit:focus, QSpinBox:focus {{ border: 1px solid {ring}; }}
'''


def _contrast_focus_rules(tk: Tokens) -> str:
    """The same rings in a contrast theme: two pixels wide, so focus is a change of shape and not only
    of colour. On a filled (chosen or primary) control the ring is an inner line in the fill's own
    text colour: the outer line alone could be the same colour as the window. Padding gives back what
    the border takes, so nothing moves. A scroll area keeps two clear pixels for its ring; the setup
    guide draws its own (now.GuideEdge), and Earlier tonight, exactly as tall as its rows, takes no focus."""
    ring = f'2px solid {css(tk.focus)}'
    inner = f'3px double {css(tk.select_text)}'
    return f'''
QPushButton:focus {{ border: {ring}; padding: 6px 12px; }}
QPushButton[segment="true"]:focus {{ border: {ring}; padding: 5px 10px; }}
QPushButton[tab="true"]:focus {{ border: {ring}; padding: 6px 2px 8px 2px; }}
QPushButton[nav="true"]:focus {{ border: {ring}; padding: 7px 11px; }}
QPushButton:checked:focus, QPushButton[kind="primary"]:focus {{ border: {inner}; padding: 5px 11px; }}
QPushButton[kind="quiet"]:checked:focus {{ border: {ring}; padding: 6px 12px; }}
QPushButton[toggle="true"]:checked:focus {{ border: {inner}; }}
QPushButton[segment="true"]:checked:focus {{ border: {inner}; padding: 4px 9px; }}
QPushButton[tab="true"]:checked:focus {{ border: {inner}; padding: 5px 1px 7px 1px; }}
QPushButton[nav="true"]:checked:focus {{ border: {inner}; padding: 6px 10px; }}
QAbstractScrollArea:focus {{ border: {ring}; }}
QScrollArea[guide="true"], QScrollArea[guide="true"]:focus, QListView[past="true"] {{ border: none; }}
QLineEdit:focus, QSpinBox:focus {{ border: {ring}; padding: 6px 9px; }}
QPlainTextEdit:focus {{ border: {ring}; padding: 5px; }}
QLineEdit[search="true"]:focus {{ padding-left: 33px; }}
QCheckBox:focus {{ border: {ring}; padding: 0; }}
'''


def contrast_rules(tk: Tokens) -> str:
    """Stylesheet rules a contrast theme adds after Spindle's own: every colour comes from the system,
    in the pairs it defines, and what is chosen or cannot be used also differs in shape."""
    text, edge = css(tk.text), css(tk.select_edge)
    chosen = f'background: {css(tk.select)}; color: {css(tk.select_text)};'
    disabled = css(tk.disabled)
    # A button's outline. While it is pressed the outline doubles and the face stays: its icon is a
    # picture in the face's own words' colour, which Qt has no other version of for a pressed button.
    edge_rgb = _first_readable((tk.button_text,), tk.base, CONTROL_CONTRAST) or tk.text
    return f'''
QPushButton {{ background: {css(tk.button)}; color: {css(tk.button_text)};
    border: 1px solid {css(edge_rgb)}; }}
QPushButton:hover {{ background: {css(tk.button)}; border-color: {css(tk.focus)}; text-decoration: underline; }}
QPushButton:pressed {{ {chosen} border-color: {edge}; }}
QPushButton[kind="quiet"]:pressed {{ background: transparent; color: {text}; border-color: {text}; }}
QPushButton[kind="ghost"]:pressed {{ background: {css(tk.button)}; color: {css(tk.button_text)};
    border: 3px double {css(edge_rgb)}; padding: 5px 11px; }}
QPushButton[kind="ghost"]:checked:pressed {{ {chosen} }}
QPushButton:checked {{ {chosen} border-color: {edge}; }}
QPushButton[kind="primary"], QPushButton[kind="primary"]:hover {{ {chosen} border-color: {edge}; }}
QPushButton[kind="quiet"], QPushButton[kind="quiet"]:checked, QPushButton[segment="true"], QPushButton[tab="true"],
QPushButton[nav="true"] {{ background: transparent; color: {text}; }}
QPushButton[kind="quiet"]:hover, QPushButton[segment="true"]:hover, QPushButton[nav="true"]:hover {{
    background: transparent; color: {text}; border-color: {css(tk.focus)}; }}
QPushButton[segment="true"]:checked, QPushButton[nav="true"]:checked, QPushButton[toggle="true"]:checked {{
    {chosen} border-color: {edge}; }}
QPushButton[tab="true"]:checked {{ {chosen} border-bottom-color: {edge}; }}
QPushButton:disabled {{ background: transparent; color: {disabled}; border: 1px dashed {disabled}; }}
QPushButton[kind="quiet"]:disabled {{ border-color: transparent; }}
QFrame[segments="true"] {{ background: {css(tk.base)}; }}
QAbstractScrollArea {{ border: 2px solid transparent; }}
QLineEdit, QSpinBox, QPlainTextEdit {{ background: {css(tk.base)}; color: {text}; border: 1px solid {text};
    placeholder-text-color: {disabled}; selection-background-color: {css(tk.select)};
    selection-color: {css(tk.select_text)}; }}
QLineEdit:hover, QSpinBox:hover {{ border-color: {css(tk.focus)}; }}
QLineEdit:disabled, QSpinBox:disabled {{ color: {disabled}; border: 1px dashed {disabled}; }}
QAbstractItemView {{ selection-background-color: {css(tk.select)}; selection-color: {css(tk.select_text)}; }}
QAbstractItemView::item:selected {{ {chosen} }}
QMenu, QAbstractScrollArea > QMenu, QListView[popup="true"] {{ background: {css(tk.base)}; border: 1px solid {text};
    border-radius: 0; }}
QMenu::item {{ border: 1px solid transparent; padding: 6px 25px 6px 11px; }}
QMenu::item:selected {{ {chosen} border-color: {edge}; }}
QMenu::item:disabled {{ color: {disabled}; }}
QMenu::item:disabled:selected {{ background: transparent; border-color: {disabled}; }}
QToolTip {{ background: {css(tk.base)}; color: {text}; border-color: {text}; border-radius: 0; }}
QScrollBar::handle:vertical {{ background: {text}; }}
QScrollBar::handle:vertical:hover {{ background: {css(tk.focus)}; }}
QCheckBox {{ border: 2px solid transparent; }}
QCheckBox::indicator {{ width: 8px; height: 8px; padding: 2px; border: 1px solid {text}; background: {css(tk.base)};
    background-clip: content; }}
QCheckBox::indicator:checked {{ background: {text}; }}
QCheckBox:disabled {{ color: {disabled}; }}
'''


def mix(a: Tokens, b: Tokens, t: float) -> Tokens:
    if t <= 0:
        return a
    if t >= 1:
        return b
    values = {}
    for f in fields(Tokens):
        x, y = getattr(a, f.name), getattr(b, f.name)
        if isinstance(x, bool):
            values[f.name] = y if t >= 0.5 else x
        elif isinstance(x, float):
            values[f.name] = x * (1 - t) + y * t
        else:
            values[f.name] = tuple((round(p * (1 - t) + q * t) if isinstance(p, int) else p * (1 - t) + q * t)
                                   for p, q in zip(x, y))
    return Tokens(**values)


def css(rgb, alpha: float | None = None) -> str:
    """A colour for a stylesheet, as #rrggbb or #aarrggbb: Qt keeps every part of rgba(...) as a word of its own."""
    if alpha is None and len(rgb) == 4:
        alpha = rgb[3]
    if alpha is None:
        return f'#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}'
    return f'#{int(round(alpha, 3) * 255):02x}{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}'    # rounded as Qt does in rgba()
