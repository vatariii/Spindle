"""Small Windows integrations for the presentation layer. All are best effort.

None of these activate, focus or move another application's window, and none installs a global
hook: system preferences are read when asked and again when Qt reports a theme change.
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QGuiApplication

SPI_GETCLIENTAREAANIMATION = 0x1042
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR = 35
DWMWA_SYSTEMBACKDROP_TYPE = 38


def system_reduces_motion() -> bool:
    """Windows "Animation effects" is off (Settings > Accessibility > Visual effects)."""
    if sys.platform != 'win32':
        return bool(qt_reduces_motion())      # elsewhere: Qt's reading of the system preference
    try:
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0):
            return not enabled.value
    except (AttributeError, OSError):
        pass
    return bool(qt_reduces_motion())


def reduce_motion(preference: str) -> bool:
    if preference == 'on':
        return True
    if preference == 'off':
        return False
    return system_reduces_motion()


CAPTION = 'spindleCaption'            # the property that remembers a window whose caption is ours
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF


def dark_title_bar(widget, caption_rgb=None):
    """Ask Windows for a dark caption on one of Spindle's own top-level windows. In a contrast theme
    the caption goes back to Windows: it draws the theme's own, light or dark."""
    from . import theme
    widget.setProperty(CAPTION, list(caption_rgb[:3]) if caption_rgb is not None else [])
    if sys.platform != 'win32':
        return
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(0 if theme.CONTRAST.high else 1)
        dwm.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(on), ctypes.sizeof(on))
        if theme.CONTRAST.high:
            colour = ctypes.c_uint(DWMWA_COLOR_DEFAULT)
            dwm.DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(colour), ctypes.sizeof(colour))
        elif caption_rgb is not None:
            r, g, b = caption_rgb[:3]
            colour = ctypes.c_uint(r | (g << 8) | (b << 16))   # COLORREF is 0x00BBGGRR
            dwm.DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(colour), ctypes.sizeof(colour))
    except (AttributeError, OSError, ValueError):
        pass


APP_USER_MODEL_ID = 'Vatari.Spindle'     # the installer's Start Menu shortcut carries the same one


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID):
    """Group Spindle's windows under its own taskbar icon."""
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except (AttributeError, OSError):
        pass


# ---------------------------------------------------------------------------- high contrast

SPI_GETHIGHCONTRAST = 0x0042
HCF_HIGHCONTRASTON = 0x00000001
# GetSysColor indices: the colours a Windows contrast theme defines.
COLOR_WINDOW, COLOR_WINDOWTEXT, COLOR_HIGHLIGHT, COLOR_HIGHLIGHTTEXT = 5, 8, 13, 14
COLOR_GRAYTEXT, COLOR_HOTLIGHT = 17, 26
COLOR_BTNFACE, COLOR_BTNTEXT = 15, 18


class _HighContrast(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('dwFlags', ctypes.c_uint), ('lpszDefaultScheme', ctypes.c_wchar_p)]


def windows_high_contrast():
    """True or False from Windows' own contrast-theme flag, or None when it cannot be read."""
    if sys.platform != 'win32':
        return None
    try:
        info = _HighContrast()
        info.cbSize = ctypes.sizeof(_HighContrast)
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETHIGHCONTRAST, info.cbSize, ctypes.byref(info), 0):
            return bool(info.dwFlags & HCF_HIGHCONTRASTON)
    except (AttributeError, OSError, ValueError):
        pass
    return None


def qt_high_contrast():
    """Qt's own reading of the system contrast preference (Qt 6.10 and later), or None."""
    try:
        from PySide6.QtGui import QGuiApplication, Qt as _Qt
        if QGuiApplication.instance() is None:
            return None
        hints = QGuiApplication.styleHints().accessibility()
        return hints.contrastPreference() == _Qt.ContrastPreference.HighContrast
    except (AttributeError, RuntimeError, ImportError):
        return None


def high_contrast(preference: str = 'system') -> bool:
    """A contrast theme is on: Windows' flag first, then Qt's reading of the same preference.
    ``SPINDLE_HIGH_CONTRAST=1`` forces it (previews and renders); 'on' and 'off' are explicit."""
    import os
    if preference == 'on':
        return True
    if preference == 'off':
        return False
    forced = os.environ.get('SPINDLE_HIGH_CONTRAST', '')
    if forced in ('0', '1'):
        return forced == '1'
    native = windows_high_contrast()
    if native is not None:
        return native
    return bool(qt_high_contrast())


def _rgb(colorref: int):
    return (colorref & 0xFF, (colorref >> 8) & 0xFF, (colorref >> 16) & 0xFF)


def system_colors() -> dict:
    """The system colours a contrast theme sets (window, text, highlight, highlight_text, hotlight,
    gray, button, button_text), from GetSysColor on Windows, otherwise from Qt's system palette.
    Missing ones are left out."""
    if sys.platform == 'win32':
        try:
            get = ctypes.windll.user32.GetSysColor
            return {'window': _rgb(get(COLOR_WINDOW)), 'text': _rgb(get(COLOR_WINDOWTEXT)),
                    'highlight': _rgb(get(COLOR_HIGHLIGHT)), 'highlight_text': _rgb(get(COLOR_HIGHLIGHTTEXT)),
                    'hotlight': _rgb(get(COLOR_HOTLIGHT)), 'gray': _rgb(get(COLOR_GRAYTEXT)),
                    'button': _rgb(get(COLOR_BTNFACE)), 'button_text': _rgb(get(COLOR_BTNTEXT))}
        except (AttributeError, OSError, ValueError):
            pass
    try:
        from PySide6.QtGui import QGuiApplication, QPalette
        if QGuiApplication.instance() is None:
            return {}
        pal = QGuiApplication.palette()
        role = QPalette.ColorRole

        def rgb(r):
            c = pal.color(r)
            return (c.red(), c.green(), c.blue())
        return {'window': rgb(role.Window), 'text': rgb(role.WindowText), 'highlight': rgb(role.Highlight),
                'highlight_text': rgb(role.HighlightedText), 'hotlight': rgb(role.Link),
                'gray': rgb(role.PlaceholderText), 'button': rgb(role.Button), 'button_text': rgb(role.ButtonText)}
    except (AttributeError, RuntimeError, ImportError):
        return {}


def qt_reduces_motion():
    """Qt's reading of the system motion preference (Qt 6.10 and later), or None."""
    try:
        from PySide6.QtGui import QGuiApplication, Qt as _Qt
        if QGuiApplication.instance() is None:
            return None
        return QGuiApplication.styleHints().accessibility().motionPreference() == _Qt.MotionPreference.ReducedMotion
    except (AttributeError, RuntimeError, ImportError):
        return None


class _AppearanceWatcher(QObject):
    """Defined once, not once per window: Qt for Python keeps every QObject class for the life of the
    process, so a class made inside a function also keeps the window that function was given."""

    KINDS = (QEvent.Type.ThemeChange, QEvent.Type.ApplicationPaletteChange)

    def __init__(self, window, on_change):
        super().__init__(window)
        self.timer = QTimer(self, singleShot=True, interval=0)
        self.timer.timeout.connect(on_change)
        window.installEventFilter(self)
        try:
            hints = QGuiApplication.styleHints()
            hints.colorSchemeChanged.connect(self.timer.start)
            access = hints.accessibility()
            access.contrastPreferenceChanged.connect(self.timer.start)
            access.motionPreferenceChanged.connect(self.timer.start)
        except (AttributeError, RuntimeError):
            pass

    def eventFilter(self, obj, event):
        if event.type() in self.KINDS:
            self.timer.start()
        return False


def follow_caption(widget, base):
    """Give a window its caption again, after a contrast theme came, changed or went. One that asked for
    a colour gets ``base``, the album's now: a window opened under a contrast theme asked for that
    theme's colour, and white would stay behind Windows' white title words."""
    asked = widget.property(CAPTION)
    if asked is not None:
        dark_title_bar(widget, base if asked else None)


def watch_appearance(window, on_change):
    """Call ``on_change()`` once, in the next pass of the event loop, whenever the system theme,
    palette, contrast or motion preference may have changed. Watches only ``window``'s own
    events and Qt's style-hint signals: no global hook, no polling."""
    return _AppearanceWatcher(window, on_change)
