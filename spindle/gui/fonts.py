"""The editorial type grammar.

Music is serif (song titles in Sitka, albums in Sitka italic), people are sans
semibold, system text is sans regular (Segoe UI Variable), numbers are
Bahnschrift. Every role falls back to fonts every Windows install has.
Sizes are device-independent pixels, so they follow Windows display scaling.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
SERIF_DISPLAY = ('Sitka Display', 'Sitka Heading', 'Sitka Text', 'Georgia', 'Cambria')
SERIF = ('Sitka Text', 'Sitka Subheading', 'Georgia', 'Cambria')
SANS = ('Segoe UI Variable Text', 'Segoe UI Variable Display', 'Segoe UI', 'Arial')
SANS_DISPLAY = ('Segoe UI Variable Display', 'Segoe UI Variable Text', 'Segoe UI', 'Arial')
NUMBERS = ('Bahnschrift', 'Segoe UI Variable Display', 'Segoe UI', 'Arial')
WORDMARK = ('Inter Display', 'Segoe UI Variable Display', 'Segoe UI')

# role: (families, pixel size, weight, italic)
ROLES = {
    'hero': (SERIF_DISPLAY, 54, 600, False),
    'immersive': (SERIF_DISPLAY, 104, 600, False),
    'mini_title': (SERIF_DISPLAY, 22, 600, False),
    'micro_title': (SERIF_DISPLAY, 18, 600, False),
    'inspector': (SERIF_DISPLAY, 28, 600, False),
    'page': (SERIF_DISPLAY, 28, 600, False),
    'song': (SERIF, 15, 600, False),
    'song_small': (SERIF, 13, 600, False),
    'album': (SERIF, 17, 400, True),
    'album_small': (SERIF, 13, 400, True),
    'attribution': (SERIF, 17, 400, True),
    'artist': (SANS_DISPLAY, 21, 400, False),
    'artist_large': (SANS_DISPLAY, 32, 400, False),
    'section': (SANS_DISPLAY, 17, 600, False),
    'group': (SANS_DISPLAY, 19, 600, False),
    'handle': (SANS, 13, 600, False),
    'body': (SANS, 13, 400, False),
    'body_strong': (SANS, 13, 600, False),
    'small': (SANS, 12, 400, False),
    'caption': (SANS, 11, 400, False),
    'rail': (SANS, 11, 400, False),
    'number': (NUMBERS, 26, 500, False),
    'number_small': (NUMBERS, 12, 400, False),
    'code': (NUMBERS, 34, 600, False),
    'wordmark': (WORDMARK, 15, 600, False),
}


_loaded = False


def load_fonts():
    """Register Spindle's bundled fonts once (the wordmark face)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for path in (ASSETS / 'fonts').glob('*.otf'):
        QFontDatabase.addApplicationFont(str(path))


# Native Windows (DirectWrite) lists optical sizes as families ("Sitka Display");
# FreeType, used for offscreen rendering, lists one family with styles
# ("Sitka", "Display Semibold"). Both resolve to the same typeface.
ALIASES = {
    'Sitka Display': ('Sitka', 'Display'), 'Sitka Heading': ('Sitka', 'Heading'),
    'Sitka Text': ('Sitka', 'Text'), 'Sitka Subheading': ('Sitka', 'Subheading'),
    'Segoe UI Variable Display': ('Segoe UI Variable', 'Display'),
    'Segoe UI Variable Text': ('Segoe UI Variable', 'Text'),
}


@lru_cache(maxsize=None)
def resolve(candidates: tuple) -> tuple[str, str | None]:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name, None
        alias = ALIASES.get(name)
        if alias and alias[0] in available:
            return alias
    return candidates[-1], None


@lru_cache(maxsize=1)
def _families() -> frozenset:
    return frozenset(QFontDatabase.families())


def family(candidates: tuple) -> str:
    return resolve(candidates)[0]


def _style_name(name: str, prefix: str, weight: int, italic: bool) -> str | None:
    word = ' Bold' if weight >= 700 else ' Semibold' if weight >= 600 else ''
    style = prefix + word + (' Italic' if italic else '')
    return style if style in QFontDatabase.styles(name) else None


def font(role: str, size: float | None = None, weight: int | None = None) -> QFont:
    """A copy of the cached font for a role (QFont copies are cheap and safe to change)."""
    return QFont(_font(role, None if size is None else round(size), weight))


@lru_cache(maxsize=512)
def _font(role: str, size, weight) -> QFont:
    families, px, w, italic = ROLES[role]
    w = weight if weight is not None else w
    name, prefix = resolve(families)
    f = QFont(name)
    f.setPixelSize(max(1, round(size if size is not None else px)))
    style = _style_name(name, prefix, w, italic) if prefix else None
    semibold = f'{name} Semibold'
    if style:
        f.setStyleName(style)
    elif 600 <= w < 700 and semibold in _families():
        f.setFamily(semibold)        # native Windows lists semibold optical sizes as families
        f.setWeight(QFont.Weight.Normal)
        f.setItalic(italic)
    else:
        f.setWeight(QFont.Weight(w))
        f.setItalic(italic)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if families is NUMBERS:
        try:
            f.setFeature(QFont.Tag('tnum'), 1)
        except (AttributeError, TypeError):
            pass
    if px >= 40:
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 98.5)
    return f
