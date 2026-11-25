"""Offscreen performance proxy for Spindle's window (no window is shown).

Measures startup to first idle, idle CPU, CPU with an animated cover playing,
CPU while hidden, and memory. Background services (Apple Music reading, the
delivery worker, Twitch) are not started, so only the interface is measured.
A throwaway data folder is used.

    python tools/measure_ui.py [--code DIR] [--video PATH] [--seconds 10]

--code points at another checkout (for example an export of the previous
version) to measure it the same way.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import tempfile
import time
from pathlib import Path


class Counters(ctypes.Structure):
    _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong), ('PeakWorkingSetSize', ctypes.c_size_t),
                ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                ('PeakPagefileUsage', ctypes.c_size_t), ('PrivateUsage', ctypes.c_size_t)]


def working_set_mb() -> float:
    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.WorkingSetSize / 1048576, 1)


def private_mb() -> float:
    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.PrivateUsage / 1048576, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--code', default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument('--video', default='')
    ap.add_argument('--cover', default='')
    ap.add_argument('--seconds', type=float, default=10)
    ap.add_argument('--tier', default='balanced', help='rendition tier of --video (small, medium, balanced)')
    args = ap.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['LOCALAPPDATA'] = tempfile.mkdtemp(prefix='spindle-measure-')
    sys.path.insert(0, args.code)
    t0 = time.perf_counter()
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle import ui
    from spindle.auto_queue import AutoQueueService
    from spindle.models import Track
    AutoQueueService.start = lambda self: None
    ui.SpindleWindow.start_monitor = lambda self: None
    new = hasattr(ui, 'Rail')
    if new:
        from spindle.gui import fonts
        from spindle.gui.prefs import UiPrefs
        UiPrefs(artwork_notice_seen=True, reduce_motion='off').save()
        fonts.load_fonts()
        app.setFont(fonts.font('body'))
        window = ui.SpindleWindow(start_services=False)

        class NoLookups:      # measure the interface, not a download
            def request(self, *a): pass
            def forget(self): pass
            def stop(self, timeout=0): pass
        window.session._ensure_resolver = lambda: NoLookups()
    else:
        app.setStyle('Fusion')
        app.setStyleSheet(ui.CSS)
        window = ui.SpindleWindow()
    window.resize(1440, 900)
    track = Track('Kill Bill', 'SZA', 'SOS', 153000, playing=True)
    window.update_track(track)
    if new and args.cover:
        window.update_details({'key': (track.title, track.artist, track.album),
                               'thumbnail': Path(args.cover).read_bytes(), 'album_artist': '', 'position_ms': 1000,
                               'duration_ms': 153000, 'updated': time.time(), 'playing': True})
    window.show()

    def pump(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.004)

    pump(0.05)
    startup_ms = round((time.perf_counter() - t0) * 1000)
    pump(2.5)

    def cpu(seconds):
        c0, w0 = time.process_time(), time.perf_counter()
        pump(seconds)
        return round(100 * (time.process_time() - c0) / (time.perf_counter() - w0), 1)

    result = {'version': 'resonance' if new else 'previous', 'startup_to_first_paint_ms': startup_ms,
              'idle_cpu_percent_of_one_core': cpu(args.seconds), 'working_set_mb': working_set_mb(),
              'private_mb': private_mb()}
    if new and args.video:
        from spindle.motion.remote import MotionQuery, Outcome
        session = window.session
        query = MotionQuery(track.title, track.artist, track.album, '', args.tier)
        result['smart_tier_for_this_window'] = session.quality()
        session._resolved.emit(session._serial, query, Outcome(Path(args.video), 'index'))
        pump(2.0)
        result['motion_visible'] = session.frame() is not None
        result['motion_cpu_percent_of_one_core'] = cpu(args.seconds)
        result['working_set_with_motion_mb'] = working_set_mb()
        result['private_with_motion_mb'] = private_mb()
        window.open_mini()
        pump(1.5)
        result['mini_motion_cpu_percent_of_one_core'] = cpu(args.seconds)
        window.mini_window.hide()
        session.views_changed()
        pump(1.0)
        result['hidden_cpu_percent_of_one_core'] = cpu(args.seconds)
        from PySide6.QtMultimedia import QMediaPlayer
        import gc
        result['media_players'] = sum(isinstance(o, QMediaPlayer) for o in gc.get_objects())
    print(json.dumps(result, indent=2))
    window.close()


if __name__ == '__main__':
    main()
