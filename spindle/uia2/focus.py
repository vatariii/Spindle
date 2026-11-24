"""Passive foreground, focus and capture observation for the delivery alpha.

Read-only: GetForegroundWindow, GetGUIThreadInfo and out-of-context WinEvent
hooks. No input hooks, no activation, nothing touches another process.

Policy (decided for v0.6.0-alpha.1):

* A *sampled* change of the foreground, active, keyboard-focus or capture
  window to an Apple Music window, while Apple Music was not foreground at the
  start, is interference. The attempt stops, and the alpha path is switched
  off until the streamer re-enables it.
* A sampled change to any other window is treated as the streamer switching
  apps. The attempt stops before any queue write, without disabling the alpha.
* WinEvents raised by Apple Music (foreground, focus, capture, show) are
  recorded as warnings. They are not proof of focus theft and are never
  suppressed or relabelled as safe. Sampling cannot exclude very short
  changes between samples, so no zero-focus guarantee is claimed.
"""
from __future__ import annotations

import collections
import os
import queue
import threading
import time

EVENT_NAMES = {
    0x0003: 'foreground', 0x0006: 'menu_start', 0x0007: 'menu_end',
    0x0008: 'capture_start', 0x0009: 'capture_end', 0x0016: 'minimize_start',
    0x0017: 'minimize_end', 0x8002: 'show', 0x8005: 'focus',
}
WATCHED_FIELDS = ('foreground', 'active', 'focus', 'capture')


class InterferenceError(RuntimeError):
    """Apple Music took foreground, focus or capture during an attempt."""
    interference = True


class ForegroundChangedError(RuntimeError):
    """The streamer switched apps; stop without writing."""
    interference = False


# ------------------------------------------------------------------- rules

def classify_sample(baseline: dict, sample: dict, music_pid: int) -> tuple[str, str] | None:
    """Return (kind, reason) for the first watched change, or None.

    kind is 'interference' (moved to Apple Music) or 'switch' (moved elsewhere).
    Null focus/capture values are not compared, as in the pilot rules.
    """
    apple_was_foreground = baseline.get('foreground_pid') == music_pid
    for field in WATCHED_FIELDS:
        before = baseline.get(field) or 0
        after = sample.get(field) or 0
        if field in ('focus', 'capture') and (not before or not after):
            if field == 'capture' and after and not before and sample.get('capture_pid') == music_pid \
                    and not apple_was_foreground:
                return 'interference', 'Apple Music captured the mouse.'
            continue
        if after != before:
            after_pid = sample.get(f'{field}_pid')
            if after_pid == music_pid and not apple_was_foreground:
                return 'interference', f'Apple Music became the {field} window.'
            if after_pid and after_pid == baseline.get('foreground_pid'):
                # The streamer's own app moved focus or capture between its
                # own windows; that is not caused by Spindle.
                continue
            return 'switch', f'The {field} window changed during the attempt.'
    return None


def evaluate(baseline: dict, samples: list[dict], events: list[dict], music_pid: int) -> dict:
    """Summarize an attempt: interference, app switches and WinEvent warnings."""
    interference, switches = [], []
    for sample in samples:
        found = classify_sample(baseline, sample, music_pid)
        if found and found[0] == 'interference' and found[1] not in interference:
            interference.append(found[1])
        elif found and found[0] == 'switch' and found[1] not in switches:
            switches.append(found[1])
    apple_events = collections.Counter(
        EVENT_NAMES.get(e.get('event'), hex(int(e.get('event', 0))))
        for e in events if e.get('pid') == music_pid
    )
    warnings = []
    if apple_events.get('foreground'):
        warnings.append('Apple Music emitted a foreground WinEvent.')
    if apple_events.get('focus'):
        warnings.append('Apple Music emitted a focus WinEvent.')
    if apple_events.get('capture_start') or apple_events.get('capture_end'):
        warnings.append('Apple Music emitted a mouse capture WinEvent.')
    return {
        'interference': interference,
        'app_switches': switches,
        'warnings': warnings,
        'apple_event_counts': dict(apple_events),
        'event_total': len(events),
        'sample_total': len(samples),
        'zero_focus_claimed': False,
    }


# ------------------------------------------------------------ Win32 access

_win32 = None


def _api():
    """Load user32/kernel32 prototypes lazily so tests import on any OS."""
    global _win32
    if _win32 is not None:
        return _win32
    if os.name != 'nt':
        raise RuntimeError('Windows is required for background delivery.')
    import ctypes as ct
    from ctypes import wintypes as w

    user32 = ct.WinDLL('user32', use_last_error=True)
    kernel32 = ct.WinDLL('kernel32', use_last_error=True)
    user32.GetForegroundWindow.restype = w.HWND
    user32.GetWindowThreadProcessId.argtypes = (w.HWND, ct.POINTER(w.DWORD))
    user32.GetWindowThreadProcessId.restype = w.DWORD
    user32.GetGUIThreadInfo.argtypes = (w.DWORD, ct.c_void_p)
    user32.GetGUIThreadInfo.restype = w.BOOL
    user32.SetWinEventHook.argtypes = (w.DWORD, w.DWORD, w.HMODULE, ct.c_void_p, w.DWORD, w.DWORD, w.DWORD)
    user32.SetWinEventHook.restype = w.HANDLE
    user32.UnhookWinEvent.argtypes = (w.HANDLE,)
    user32.UnhookWinEvent.restype = w.BOOL
    user32.GetMessageW.argtypes = (ct.c_void_p, w.HWND, w.UINT, w.UINT)
    user32.GetMessageW.restype = ct.c_int
    user32.PeekMessageW.argtypes = (ct.c_void_p, w.HWND, w.UINT, w.UINT, w.UINT)
    user32.PeekMessageW.restype = w.BOOL
    user32.TranslateMessage.argtypes = (ct.c_void_p,)
    user32.DispatchMessageW.argtypes = (ct.c_void_p,)
    user32.PostThreadMessageW.argtypes = (w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
    user32.PostThreadMessageW.restype = w.BOOL
    kernel32.GetCurrentThreadId.restype = w.DWORD

    class RECT(ct.Structure):
        _fields_ = [('left', w.LONG), ('top', w.LONG), ('right', w.LONG), ('bottom', w.LONG)]

    class GUITHREADINFO(ct.Structure):
        _fields_ = [('cbSize', w.DWORD), ('flags', w.DWORD), ('hwndActive', w.HWND),
                    ('hwndFocus', w.HWND), ('hwndCapture', w.HWND), ('hwndMenuOwner', w.HWND),
                    ('hwndMoveSize', w.HWND), ('hwndCaret', w.HWND), ('rcCaret', RECT)]

    winevent = ct.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
    _win32 = dict(ct=ct, w=w, user32=user32, kernel32=kernel32,
                  GUITHREADINFO=GUITHREADINFO, WINEVENTPROC=winevent)
    return _win32


def pid_of(hwnd) -> int:
    if not hwnd:
        return 0
    api = _api()
    pid = api['w'].DWORD()
    api['user32'].GetWindowThreadProcessId(api['w'].HWND(hwnd), api['ct'].byref(pid))
    return int(pid.value)


def snapshot() -> dict:
    api = _api()
    ct, user32 = api['ct'], api['user32']
    fg = int(user32.GetForegroundWindow() or 0)
    info = api['GUITHREADINFO']()
    info.cbSize = ct.sizeof(api['GUITHREADINFO'])
    ok = bool(user32.GetGUIThreadInfo(0, ct.byref(info)))
    sample = dict(t_ns=time.perf_counter_ns(), gui_info_ok=ok, foreground=fg,
                  active=int(info.hwndActive or 0) if ok else 0,
                  focus=int(info.hwndFocus or 0) if ok else 0,
                  capture=int(info.hwndCapture or 0) if ok else 0)
    for field in WATCHED_FIELDS:
        sample[f'{field}_pid'] = pid_of(sample[field])
    return sample


class FocusWitness:
    """Background sampling plus out-of-context WinEvent hooks for one attempt."""

    HOOK_RANGES = ((0x0003, 0x0003), (0x0006, 0x0009), (0x0016, 0x0017),
                   (0x8002, 0x8002), (0x8005, 0x8005))

    def __init__(self, interval_ms: float = 2.0, sampler=snapshot):
        self.interval = interval_ms / 1000
        self.sampler = sampler
        self.samples: list[dict] = []
        self.events: list[dict] = []
        self.errors: list[str] = []
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._events = queue.SimpleQueue()
        self._thread_id = 0
        self._callback = None
        self._lock = threading.Lock()
        self._hook_thread = threading.Thread(target=self._hook_loop, name='SpindleWinEvents', daemon=True)
        self._poll_thread = threading.Thread(target=self._poll, name='SpindleFocusPoll', daemon=True)

    def start(self):
        self._hook_thread.start()
        if not self._ready.wait(4) or self.errors:
            self.stop()
            raise RuntimeError('Could not start the focus observer: ' + '; '.join(self.errors))
        self._poll_thread.start()

    def _hook_loop(self):
        api = _api()
        ct, w, user32, kernel32 = api['ct'], api['w'], api['user32'], api['kernel32']

        def on_event(hook, event, hwnd, obj, child, thread, ms):
            self._events.put(dict(t_ns=time.perf_counter_ns(), event=int(event),
                                  hwnd=int(hwnd or 0), pid=pid_of(hwnd) if hwnd else 0,
                                  obj=int(obj)))

        self._callback = api['WINEVENTPROC'](on_event)
        self._thread_id = int(kernel32.GetCurrentThreadId())
        msg = w.MSG()
        user32.PeekMessageW(ct.byref(msg), None, 0, 0, 0)
        hooks = []
        for lo, hi in self.HOOK_RANGES:
            # WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            handle = user32.SetWinEventHook(lo, hi, None, self._callback, 0, 0, 0x0002)
            if not handle:
                self.errors.append(f'SetWinEventHook {lo:#x} failed ({ct.get_last_error()})')
                break
            hooks.append(handle)
        self._ready.set()
        try:
            while not self._stop.is_set() and not self.errors:
                if user32.GetMessageW(ct.byref(msg), None, 0, 0) <= 0:
                    break
                user32.TranslateMessage(ct.byref(msg))
                user32.DispatchMessageW(ct.byref(msg))
        finally:
            for handle in hooks:
                user32.UnhookWinEvent(handle)

    def _poll(self):
        while not self._stop.is_set():
            try:
                sample = self.sampler()
            except Exception as exc:  # pragma: no cover - defensive
                self.errors.append('sampling failed: ' + type(exc).__name__)
                return
            with self._lock:
                self.samples.append(sample)
            time.sleep(self.interval)

    def samples_since(self, index: int) -> list[dict]:
        with self._lock:
            return self.samples[index:]

    def stop(self):
        self._stop.set()
        if self._thread_id:
            try:
                _api()['user32'].PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass
        if self._poll_thread.is_alive():
            self._poll_thread.join(timeout=2)
        if self._hook_thread.is_alive():
            self._hook_thread.join(timeout=2)
        while True:
            try:
                self.events.append(self._events.get_nowait())
            except queue.Empty:
                break

    def summary(self, baseline: dict, music_pid: int) -> dict:
        result = evaluate(baseline, list(self.samples), list(self.events), music_pid)
        if self.errors:
            result['observer_errors'] = list(self.errors)
        if not self.samples:
            result['observer_errors'] = result.get('observer_errors', []) + ['No samples captured.']
        return result


class FocusGuard:
    """Checked before every Apple Music write during an attempt."""

    def __init__(self, baseline: dict, music_pid: int, witness: FocusWitness | None = None,
                 sampler=snapshot):
        if not baseline.get('gui_info_ok') or not baseline.get('foreground'):
            raise ForegroundChangedError('The active window could not be read; nothing was changed.')
        self.baseline = baseline
        self.music_pid = music_pid
        self.witness = witness
        self.sampler = sampler
        self._seen = 0

    def check(self):
        samples = []
        if self.witness is not None:
            samples = self.witness.samples_since(self._seen)
            self._seen += len(samples)
        samples.append(self.sampler())
        for sample in samples:
            found = classify_sample(self.baseline, sample, self.music_pid)
            if found and found[0] == 'interference':
                raise InterferenceError(found[1])
            if found:
                raise ForegroundChangedError(found[1])
