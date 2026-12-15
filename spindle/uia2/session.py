"""Raw COM UI Automation client for the background delivery alpha.

One ``Uia2Client`` lives on one dedicated worker thread, initialized as a COM
multithreaded apartment. UIA element pointers never leave that thread.

* ``CUIAutomation8`` is created with the ``IUIAutomation2`` interface and
  ``AutoSetFocus`` is set to FALSE and read back on this exact client. See
  https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation2-put_autosetfocus
  This suppresses UIA's *client-side* default focus behaviour. It does not
  control what the Apple Music app itself does.
* No legacy MSAA fallback, no SetFocus, no input injection, no window
  activation, no ShowWindow. A minimized or hidden Apple Music window is
  reported as unsupported rather than restored.
"""
from __future__ import annotations

import os
import sys

CLSID_CUIAUTOMATION8 = '{E22AD333-B25F-460C-83D0-0581107395C9}'
TREE_DESCENDANTS = 4
NAME_PROP = 30005
CONTROL_TYPE_PROP = 30003
AUTOMATION_ID_PROP = 30011
CLASS_NAME_PROP = 30012
BUTTON_CONTROL = 50000
LISTITEM_CONTROL = 50007
MENUITEM_CONTROL = 50011
TEXT_CONTROL = 50020
INVOKE_PATTERN = 10000
VALUE_PATTERN = 10002
TOGGLE_PATTERN = 10015
SCROLL_ITEM_PATTERN = 10017
APPLE_WINDOW_CLASS = 'WinUIDesktopWin32WindowClass'


class UnsupportedState(RuntimeError):
    """Apple Music is in a state the alpha does not operate in; nothing changed."""


def com_initialize_mta():
    """CoInitializeEx(COINIT_MULTITHREADED) on the calling worker thread."""
    import ctypes as ct
    ole32 = ct.WinDLL('ole32')
    ole32.CoInitializeEx.argtypes = (ct.c_void_p, ct.c_ulong)
    ole32.CoInitializeEx.restype = ct.c_long
    code = ole32.CoInitializeEx(None, 0)
    if code not in (0, 1):  # S_OK, S_FALSE
        raise OSError(f'CoInitializeEx(MTA) failed: HRESULT={code & 0xFFFFFFFF:#x}')
    return ole32


def _import_comtypes_on_mta_thread():
    """Import comtypes without re-initializing this thread as an STA.

    comtypes calls CoInitializeEx on its first import using sys.coinit_flags,
    which defaults to apartment threading and would fail on an MTA thread.
    The flag is applied only for that import and then restored, so Spindle's
    Qt main thread and the legacy uiautomation worker are unaffected.
    """
    if 'comtypes' in sys.modules:
        import comtypes.client  # noqa: F401
        return
    missing = object()
    previous = getattr(sys, 'coinit_flags', missing)
    sys.coinit_flags = 0  # COINIT_MULTITHREADED
    try:
        import comtypes.client  # noqa: F401
    finally:
        if previous is missing:
            del sys.coinit_flags
        else:
            sys.coinit_flags = previous


class Uia2Client:
    """Thread-affine UIA2 client. Create, use and close on the same thread."""

    def __init__(self):
        if os.name != 'nt':
            raise UnsupportedState('Windows is required for background delivery.')
        self._ole32 = com_initialize_mta()
        self._initialized = True
        try:
            _import_comtypes_on_mta_thread()
            import comtypes.client
            self.U = comtypes.client.GetModule('UIAutomationCore.dll')
            if not hasattr(self.U, 'IUIAutomation2'):
                raise UnsupportedState('This Windows build does not expose IUIAutomation2.')
            self.api = comtypes.client.CreateObject(CLSID_CUIAUTOMATION8, interface=self.U.IUIAutomation2)
            self.api.AutoSetFocus = False
            if self.autosetfocus_enabled():
                raise UnsupportedState('UI Automation AutoSetFocus could not be turned off.')
        except BaseException:
            self.close()
            raise

    def autosetfocus_enabled(self) -> bool:
        return bool(self.api.AutoSetFocus)

    def element_from_handle(self, hwnd):
        element = self.api.ElementFromHandle(hwnd)
        if not element:
            raise UnsupportedState('Apple Music did not expose its window to UI Automation.')
        return element

    def close(self):
        for name in ('api', 'U'):
            if hasattr(self, name):
                setattr(self, name, None)
        if getattr(self, '_initialized', False):
            self._ole32.CoUninitialize()
            self._initialized = False


class Uia2Scope:
    """Element queries restricted to one Apple Music root element."""

    def __init__(self, client: Uia2Client, root):
        self.client = client
        self.api = client.api
        self.U = client.U
        self.root = root

    def all_within(self, element, prop, value):
        condition = self.api.CreatePropertyCondition(prop, value)
        found = element.FindAll(TREE_DESCENDANTS, condition)
        if found is None:
            return []
        return [found.GetElement(i) for i in range(int(found.Length))]

    def all_by(self, prop, value):
        return self.all_within(self.root, prop, value)

    def one_by_id(self, automation_id):
        matches = self.all_by(AUTOMATION_ID_PROP, automation_id)
        if len(matches) != 1:
            raise UnsupportedState(
                f'Expected one Apple Music control {automation_id!r}; found {len(matches)}.')
        return matches[0]

    def pattern(self, element, pattern_id, interface_name):
        raw = element.GetCurrentPattern(pattern_id)
        if not raw:
            raise UnsupportedState(f'Apple Music control does not support {interface_name}.')
        return raw.QueryInterface(getattr(self.U, interface_name))

    def optional_pattern(self, element, pattern_id, interface_name):
        raw = element.GetCurrentPattern(pattern_id)
        return raw.QueryInterface(getattr(self.U, interface_name)) if raw else None

    def parents(self, element, limit=12):
        """Bounded raw ancestor chain of (automation id, name, class).

        comtypes can return a non-None NULL pointer for "no parent", so pointer
        truthiness is tested. An unreadable non-null ancestor fails closed.
        """
        walker = self.api.RawViewWalker
        chain, current = [], element
        for depth in range(limit):
            if current is None or not bool(current):
                break
            try:
                chain.append((str(current.CurrentAutomationId or ''), str(current.CurrentName or ''),
                              str(current.CurrentClassName or '')))
                current = walker.GetParentElement(current)
            except Exception as exc:
                raise UnsupportedState(
                    f'Could not read Apple Music control ancestry at depth {depth} '
                    f'({type(exc).__name__}).') from exc
        return chain

    def parent(self, element):
        return self.api.RawViewWalker.GetParentElement(element)

    def ancestor_types(self, element, limit=6):
        """Control types of the element and its ancestors, nearest first."""
        walker = self.api.RawViewWalker
        types, current = [], element
        for depth in range(limit):
            if current is None or not bool(current):
                break
            try:
                types.append(int(current.CurrentControlType))
                current = walker.GetParentElement(current)
            except Exception as exc:
                raise UnsupportedState(
                    f'Could not read Apple Music control types at depth {depth} '
                    f'({type(exc).__name__}).') from exc
        return types

    @staticmethod
    def rect(element):
        """Visible bounds or None for offscreen or zero-size elements."""
        if bool(element.CurrentIsOffscreen):
            return None
        b = element.CurrentBoundingRectangle
        if int(b.right) <= int(b.left) or int(b.bottom) <= int(b.top):
            return None
        return (int(b.left), int(b.top), int(b.right), int(b.bottom))

    @staticmethod
    def name(element) -> str:
        return str(element.CurrentName or '')


# ------------------------------------------------------- window identification

def choose_window(found: list[dict], allow_minimized: bool = True) -> dict:
    """Pick the single Apple Music window from the enumerated candidates."""
    if not found:
        raise UnsupportedState('Open the Apple Music app to deliver requests in the background.')
    if len(found) > 1:
        raise UnsupportedState('More than one Apple Music window is open; background delivery waits until only one is open.')
    window = found[0]
    if window.get('minimized') and not allow_minimized:
        raise UnsupportedState(
            'Apple Music is minimized. Background delivery needs it visible, for example on a second monitor.')
    return window


def find_apple_window(allow_minimized: bool = True) -> dict:
    """Locate exactly one Apple Music window.

    Returns dict(hwnd, pid, minimized). Minimized windows are allowed by
    default: in a controlled run on Nov 23, 2026 Apple Music kept its
    accessibility tree and acted on Toggle/Invoke while minimized, and stayed
    minimized. Never restores, shows, moves or activates a window.
    """
    if os.name != 'nt':
        raise UnsupportedState('Windows is required for background delivery.')
    import ctypes as ct
    from ctypes import wintypes as w
    from .focus import pid_of

    user32 = ct.WinDLL('user32', use_last_error=True)
    user32.IsWindowVisible.argtypes = (w.HWND,)
    user32.IsIconic.argtypes = (w.HWND,)
    user32.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, ct.c_int)
    user32.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, ct.c_int)
    proc = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user32.EnumWindows.argtypes = (proc, w.LPARAM)
    found = []

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        klass, title = ct.create_unicode_buffer(256), ct.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, klass, 256)
        user32.GetWindowTextW(hwnd, title, 256)
        if klass.value == APPLE_WINDOW_CLASS and 'apple music' in title.value.casefold():
            found.append(dict(hwnd=int(hwnd), pid=pid_of(hwnd), minimized=bool(user32.IsIconic(hwnd))))
        return True

    callback = proc(visit)
    if not user32.EnumWindows(callback, 0):
        raise UnsupportedState('Windows could not list open windows.')
    return choose_window(found, allow_minimized)


POPUP_HOST_CLASS = 'Microsoft.UI.Content.PopupWindowSiteBridge'


def apple_popup_hosts(pid: int) -> list[int]:
    """Handles of Apple Music's WinUI popup host windows, visible or hidden.

    With Apple Music minimized, its More menu is built in one of these hidden
    "PopupHost" windows instead of the main window (read live, Nov 23, 2026).
    Read-only enumeration; nothing is shown or changed.
    """
    if os.name != 'nt':
        return []
    import ctypes as ct
    from ctypes import wintypes as w
    from .focus import pid_of

    user32 = ct.WinDLL('user32', use_last_error=True)
    user32.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, ct.c_int)
    proc = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user32.EnumWindows.argtypes = (proc, w.LPARAM)
    found = []

    def visit(hwnd, _):
        klass = ct.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, klass, 128)
        if klass.value == POPUP_HOST_CLASS and pid_of(hwnd) == pid:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(proc(visit), 0)
    return found


def current_window_state(window: dict) -> dict | None:
    """The same Apple Music window's current state, or None if it changed."""
    try:
        current = find_apple_window(allow_minimized=True)
    except UnsupportedState:
        return None
    if current['hwnd'] != window['hwnd'] or current['pid'] != window['pid']:
        return None
    return current


def window_still_valid(window: dict) -> bool:
    return current_window_state(window) is not None
