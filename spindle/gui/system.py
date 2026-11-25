"""Small Windows integrations for the presentation layer. All are best effort.

None of these activate, focus or move another application's window.
"""
from __future__ import annotations

import ctypes
import sys

SPI_GETCLIENTAREAANIMATION = 0x1042
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR = 35
DWMWA_SYSTEMBACKDROP_TYPE = 38


def system_reduces_motion() -> bool:
    """Windows "Animation effects" is off (Settings > Accessibility > Visual effects)."""
    if sys.platform != 'win32':
        return False
    try:
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0):
            return not enabled.value
    except (AttributeError, OSError):
        pass
    return False


def reduce_motion(preference: str) -> bool:
    if preference == 'on':
        return True
    if preference == 'off':
        return False
    return system_reduces_motion()


def dark_title_bar(widget, caption_rgb=None):
    """Ask Windows for a dark caption on one of Spindle's own top-level windows."""
    if sys.platform != 'win32':
        return
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(on), ctypes.sizeof(on))
        if caption_rgb is not None:
            r, g, b = caption_rgb[:3]
            colour = ctypes.c_uint(r | (g << 8) | (b << 16))   # COLORREF is 0x00BBGGRR
            dwm.DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ctypes.byref(colour), ctypes.sizeof(colour))
    except (AttributeError, OSError, ValueError):
        pass


def set_app_user_model_id(app_id: str = 'Vatari.Spindle'):
    """Group Spindle's windows under its own taskbar icon."""
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except (AttributeError, OSError):
        pass
