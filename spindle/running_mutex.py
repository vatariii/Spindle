"""A named Windows mutex that says "Spindle is open", for Spindle's installer.

Setup and the uninstaller look for it (``AppMutex`` in packaging/spindle.iss) and ask the streamer
to quit Spindle first, so files in use are never replaced. It decides nothing inside Spindle: one
copy at a time is still ensured by the lock file (spindle/ui.py). Best effort: without it
Spindle starts as usual.
"""
from __future__ import annotations

import ctypes
import sys

NAME = 'Vatari.Spindle.running'       # packaging/spindle.iss names the same mutex
_held = {}


def _create(name: str):
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    return kernel.CreateMutexW(None, False, name)


def hold(name: str = NAME) -> bool:
    """Open the mutex and keep it until this process ends (Windows closes it then, however it ends)."""
    if sys.platform != 'win32':
        return False
    if name not in _held:
        try:
            handle = _create(name)
        except (AttributeError, OSError):
            handle = None
        if not handle:
            return False
        _held[name] = handle
    return True
