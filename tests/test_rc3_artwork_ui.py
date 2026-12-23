"""RC3: song changes without interface stalls, fewer redraws, and the segment heap in the package.

The RC2 soak found a 95 ms stall on every song change (the whole application's
stylesheet was rebuilt for the album's colours) and full-window repaints at the
animation's full rate during each colour transition.
"""
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from spindle.models import Track
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)

ROOT = Path(__file__).resolve().parents[1]


def album_change(qapp, window, n):
    """A song from another album, with a cover in a different colour, then let the transition settle."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(QColor.fromHsv((n * 97) % 360, 200, 200))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    track = Track(f'Song {n}', 'Artist', f'Album {n}', 200000, playing=True)
    window.update_track(track)
    window.update_details({'key': (track.title, track.artist, track.album), 'thumbnail': bytes(data),
                           'album_artist': '', 'position_ms': 0, 'duration_ms': 200000, 'updated': time.time(),
                           'playing': True})
    pump(qapp, 2.2)


def test_an_album_change_never_rebuilds_the_application_stylesheet(qapp, window, monkeypatch):
    calls = []
    original = QApplication.setStyleSheet
    monkeypatch.setattr(QApplication, 'setStyleSheet', lambda self, css: (calls.append(css), original(self, css)))
    album_change(qapp, window, 1)
    album_change(qapp, window, 2)
    assert calls == []


def test_what_is_on_screen_gets_the_albums_colours(qapp, window):
    from spindle.gui import theme
    album_change(qapp, window, 3)
    accent = theme.css(window.atmosphere.tokens.accent)
    assert accent in window.stack.currentWidget().styleSheet()
    assert accent in window.rail.styleSheet()


def test_hidden_pages_get_the_colours_when_they_are_shown(qapp, window):
    from spindle.gui import theme
    window.show_page('now')
    pump(qapp, 0.3)
    album_change(qapp, window, 4)
    accent = theme.css(window.atmosphere.tokens.accent)
    parts = window._style_parts(window.settings_page)
    assert not any(accent in part.styleSheet() for part in parts)   # not restyled while hidden
    window.show_page('settings')
    # One part per pass: with the Stage 1 Blocklist and Channel Points groups there are more parts,
    # so wait for the queue itself (bounded), as the restyle test below does, not a fixed time.
    deadline = time.monotonic() + 5
    pump(qapp, 0.1)
    while (window._style_queue or window.atmosphere.progress < 1.0) and time.monotonic() < deadline:
        pump(qapp, 0.05)
    assert all(accent in part.styleSheet() for part in parts)


def test_listen_and_the_compact_players_get_the_colours_when_opened(qapp, window):
    from spindle.gui import theme
    album_change(qapp, window, 5)
    accent = theme.css(window.atmosphere.tokens.accent)
    window.open_listen()
    pump(qapp, 0.3)
    assert accent in window.listen_window.styleSheet()
    window.listen_window.close()
    window.open_mini()
    pump(qapp, 0.3)
    assert accent in window.mini_window.styleSheet()
    window.show_dashboard()
    pump(qapp, 0.3)


def test_an_album_change_while_listen_is_open_restyles_it_too(qapp, window):
    from spindle.gui import theme
    window.open_listen()
    pump(qapp, 0.3)
    album_change(qapp, window, 6)
    assert theme.css(window.atmosphere.tokens.accent) in window.listen_window.styleSheet()
    window.listen_window.close()


def test_menus_and_dialogs_follow_the_album(qapp, window):
    from spindle.gui import theme
    album_change(qapp, window, 7)
    accent = theme.css(window.atmosphere.tokens.accent)
    from spindle.gui.dialogs import AboutDialog
    dialog = AboutDialog(window)
    window.style_dialog(dialog)
    assert accent in dialog.styleSheet()
    dialog.deleteLater()


def test_colour_transitions_repaint_at_most_about_30_times_a_second(qapp, window, monkeypatch):
    from spindle.gui import atmosphere
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', False, raising=False)
    field = window.field
    repaints = []
    monkeypatch.setattr(field, 'update', lambda *a: repaints.append(time.monotonic()))
    album_change(qapp, window, 8)                  # 1.4 s transition plus the rings pulse
    span = (repaints[-1] - repaints[0]) if len(repaints) > 1 else 1
    assert repaints, 'the transition still repaints'
    assert len(repaints) / max(span, 0.5) <= atmosphere.TRANSITION_FPS * 1.25
    assert atmosphere.TRANSITION_FPS <= 30


def test_the_last_transition_frame_is_always_drawn(qapp, window, monkeypatch):
    field = window.field
    album_change(qapp, window, 9)
    # Settled: the old album is gone.
    assert field._previous_overlay is None and field._previous_static is None
    assert not field._repaint_timer.isActive()


def test_the_build_asks_windows_for_the_segment_heap():
    manifest = (ROOT / 'tools' / 'spindle.manifest.xml').read_text(encoding='utf-8')
    assert '<heapType xmlns="http://schemas.microsoft.com/SMI/2020/WindowsSettings">SegmentHeap</heapType>' in manifest
    script = (ROOT / 'tools' / 'build_candidate.py').read_text(encoding='utf-8')
    assert '--manifest' in script and 'spindle.manifest.xml' in script


def test_history_reuses_one_connection_and_reads_only_when_the_database_changed(tmp_path, monkeypatch):
    """The interface read the request history on every refresh and log line, opening a new
    database connection each time (a stall source on the interface thread)."""
    import sqlite3
    from spindle.gui import data as views
    from spindle.queue_store import QueueStore
    store = QueueStore(tmp_path / 'requests.db')
    for n in range(5):
        rid = store.add(Track(f'S{n}', 'A', '', 1, str(100 + n)), f'v{n}', f'v{n}', cooldown_seconds=0)[0]
        store.change(rid, 'played')
    opened = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, 'connect', lambda *a, **k: opened.append(a) or real_connect(*a, **k))
    history = views.History(tmp_path / 'requests.db')
    selects = []
    first = history.recent(limit=50)
    history._conn.set_trace_callback(lambda sql: selects.append(sql) if sql.lstrip().upper().startswith('SELECT') else None)
    again = history.recent(limit=50)
    stats = history.stats('This session', None)
    stats_again = history.stats('This session', None)
    assert len(first) == len(again) == 5 and stats.received == stats_again.received == 5
    assert len(opened) == 1                                   # one connection, kept
    assert len([s for s in selects if 'song_requests' in s]) == 3     # only the first stats call read rows
    rid = store.add(Track('New', 'A', '', 1, '999'), 'w', 'w', cooldown_seconds=0)[0]
    store.change(rid, 'played')
    assert len(history.recent(limit=50)) == 6                 # a change in the database is seen at once
    assert history.stats('This session', None).received == 6
    history.close()
    store.close()


def test_background_python_work_hands_the_interpreter_back_to_the_interface_quickly(window):
    """Palette extraction runs about 60 ms of Python on a worker thread at each song change.
    At Python's default 5 ms switch interval every interface callback could wait up to 5 ms for
    the interpreter, which doubled the worst UI timer lateness during song changes."""
    import sys
    from spindle import ui
    assert ui.INTERFACE_SWITCH_INTERVAL < 0.001   # Windows waits in whole milliseconds: under 1 ms means at once
    assert sys.getswitchinterval() <= ui.INTERFACE_SWITCH_INTERVAL + 1e-9


def _pixels_one_by_one(image, size, sharp):
    """The RC2 implementation: one pixelColor call per pixel."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    mode = Qt.TransformationMode.FastTransformation if sharp else Qt.TransformationMode.SmoothTransformation
    small = image.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, mode).convertToFormat(QImage.Format.Format_ARGB32)
    out = []
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            if c.alpha() > 200:
                out.append((c.red(), c.green(), c.blue()))
    return out


@pytest.mark.parametrize('fmt', ['Format_RGB32', 'Format_ARGB32', 'Format_ARGB32_Premultiplied', 'Format_RGB888',
                                 'Format_Grayscale8', 'Format_Indexed8'])
def test_cover_pixels_are_read_in_bulk_with_exactly_the_same_result(qapp, fmt):
    """Palette extraction read 5,184 pixels one call at a time (about 14 ms of Python per song change)."""
    import random
    from PySide6.QtGui import QColor, QImage, QPainter
    from spindle.gui import theme
    rng = random.Random(5)
    src = QImage(137, 91, QImage.Format.Format_ARGB32)
    for y in range(91):
        for x in range(137):
            src.setPixelColor(x, y, QColor(rng.randrange(256), rng.randrange(256), rng.randrange(256),
                                           rng.choice((0, 120, 201, 255, 255))))
    if fmt == 'Format_Indexed8':
        image = src.convertToFormat(QImage.Format.Format_Indexed8)
    else:
        image = src.convertToFormat(getattr(QImage.Format, fmt))
    for size, sharp in ((72, True), (48, False), (7, True)):
        assert theme.pixels_from_qimage(image, size, sharp=sharp) == _pixels_one_by_one(image, size, sharp)
    for cover in sorted((ROOT / 'tests' / 'fixtures').glob('*.png')) + sorted((ROOT / 'tests' / 'fixtures').glob('*.jpg')):
        real = QImage(str(cover))
        if not real.isNull():
            assert theme.pixels_from_qimage(real, 72, sharp=True) == _pixels_one_by_one(real, 72, True)


def test_the_cache_size_is_measured_off_the_interface_thread_and_shown(qapp, window, monkeypatch):
    """Settings walked the motion cache folder on the interface thread at every artwork status
    change while it was open (12-19 ms each in the soak)."""
    import threading
    threads = []
    real = type(window).motion_cache_usage

    def measured(self):
        threads.append(threading.current_thread() is threading.main_thread())
        return (3 * 1048576, 2)
    monkeypatch.setattr(type(window), 'motion_cache_usage', measured)
    window.show_page('settings')
    pump(qapp, 0.5)
    for _ in range(5):                                  # a burst of status changes: one walk at a time
        window.settings_page._update_cache_label()
    pump(qapp, 0.5)
    assert threads and not any(threads)                 # never on the interface thread
    assert len(threads) <= 3                            # the burst was coalesced
    assert window.settings_page.cache_label.text() == '3 MB used by 2 albums'
    monkeypatch.setattr(type(window), 'motion_cache_usage', real)
    window.show_page('now')
    pump(qapp, 0.3)


def test_a_burst_of_queue_changes_from_chat_redraws_the_queue_once(qapp, window, monkeypatch):
    """Each chat request or delivery step announces a queue change from its own thread. Five
    arriving together redrew the whole queue five times in a row (about 50 ms in the soak)."""
    import threading
    calls = []
    real = type(window).refresh_queue
    monkeypatch.setattr(type(window), 'refresh_queue', lambda self: (calls.append(1), real(self)))
    worker = threading.Thread(target=lambda: [window.bus.queue_changed.emit() for _ in range(5)])
    worker.start()
    worker.join()
    pump(qapp, 0.3)
    assert len(calls) == 1
    window.bus.queue_changed.emit()                  # a later change is still shown
    pump(qapp, 0.3)
    assert len(calls) == 2


def test_listen_and_the_compact_players_refresh_once_for_a_burst_of_updates(qapp, window, monkeypatch):
    """A song change, queue redraws and status lines arriving together each refreshed Listen in
    full (about 6.5 ms each in the soak); they now share one refresh."""
    from spindle.gui.modes import ListenWindow
    window.open_listen()
    pump(qapp, 0.4)
    calls = []
    real = ListenWindow.refresh
    monkeypatch.setattr(ListenWindow, 'refresh', lambda self: (calls.append(1), real(self)))
    for _ in range(5):
        window._refresh_compact()
    pump(qapp, 0.3)
    assert len(calls) == 1
    window.update_track(Track('Another', 'Artist', 'Album X', 200000, playing=True))
    pump(qapp, 0.3)
    assert len(calls) == 2
    assert window.listen_window.title.text() == 'Another' or 'Another' in window.listen_window.title.toolTip()
    window.listen_window.close()
    pump(qapp, 0.2)



def test_ffmpeg_plans_cover_decoding_for_a_few_cores(qapp):
    """FFmpeg sizes its decoder from the core count: 16 frame threads for one cover video on this
    PC (with Qt's 3 playback threads, half the app's threads). Cover videos are at most about
    800 px at 24 fps; a few cores are plenty."""
    import ctypes
    import glob
    import os
    import sys
    import PySide6
    from spindle.gui import artwork
    if sys.platform != 'win32' or not glob.glob(os.path.join(os.path.dirname(PySide6.__file__), 'avutil-*.dll')):
        pytest.skip("Qt's bundled FFmpeg is a Windows DLL")
    assert artwork.limit_decoder_threads() is True
    lib = ctypes.CDLL(sorted(glob.glob(os.path.join(os.path.dirname(PySide6.__file__), 'avutil-*.dll')))[-1])
    lib.av_cpu_count.restype = ctypes.c_int
    assert lib.av_cpu_count() == artwork.DECODER_CPUS <= 4


def test_palette_extraction_waits_for_the_song_change_to_settle(qapp, monkeypatch):
    """Extraction is about 45 ms of Python on a worker that shares the interpreter with the
    interface. Started at once it overlapped the song change's own interface work and made it
    take about twice as long (62 ms stalls in the soak); started a moment later it does not, and
    rapid skipping extracts only the cover that stays."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    from spindle.gui import artwork
    from spindle.gui.prefs import UiPrefs
    session = artwork.ArtworkSession(UiPrefs(artwork_notice_seen=True, reduce_motion='off'), network=False)
    submitted = []
    real_submit = session._pool.submit
    monkeypatch.setattr(session._pool, 'submit', lambda fn, *a: (submitted.append(time.monotonic()), real_submit(fn, *a)))
    started = time.monotonic()
    for n in range(4):                                     # four covers in quick succession
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor.fromHsv(n * 80, 200, 200))
        session._set_still(('s', n), image)
        pump(qapp, 0.05)
    pump(qapp, artwork.EXTRACT_DELAY_MS / 1000 + 0.4)
    extractions = [t for t in submitted if t >= started]
    assert len(extractions) == 1                           # only the cover that stayed
    assert extractions[0] - started >= artwork.EXTRACT_DELAY_MS / 1000
    assert 150 <= artwork.EXTRACT_DELAY_MS <= 400          # still well inside the 1.4 s colour fade
    session.shutdown()


def _kmeans_rc2(points, k=5, rounds=8):
    from spindle.gui.theme import luminance
    ordered = sorted(points, key=lambda p: (luminance(p), p))
    centers = [ordered[min(len(ordered) - 1, int((i + 0.5) * len(ordered) / k))] for i in range(k)]
    assign = [0] * len(points)
    for _ in range(rounds):
        sums = [[0, 0, 0, 0] for _ in centers]
        for idx, p in enumerate(points):
            best, best_d = 0, None
            for ci, c in enumerate(centers):
                d = (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2
                if best_d is None or d < best_d:
                    best, best_d = ci, d
            assign[idx] = best
            s = sums[best]
            s[0] += p[0]; s[1] += p[1]; s[2] += p[2]; s[3] += 1
        centers = [(round(s[0] / s[3]), round(s[1] / s[3]), round(s[2] / s[3])) if s[3] else centers[i]
                   for i, s in enumerate(sums)]
    counts = [0] * len(centers)
    for a in assign:
        counts[a] += 1
    return [(c, n) for c, n in zip(centers, counts) if n]


def test_the_faster_colour_clustering_gives_exactly_the_same_clusters():
    import random
    from spindle.gui import theme
    rng = random.Random(3)
    cases = [[(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(n)] for n in (16, 300, 2304)]
    cases.append([(10, 10, 10)] * 50 + [(250, 0, 0)] * 3)               # ties and empty clusters
    cases.append([(rng.choice((0, 128, 255)),) * 3 for _ in range(500)])  # many equal distances
    for points in cases:
        for k in (3, 5, 8):
            assert theme._kmeans(points, k) == _kmeans_rc2(points, k)


def test_restyling_is_spread_over_passes_one_page_or_window_at_a_time(qapp, window, monkeypatch):
    """Restyling the Settings page alone takes 20-30 ms. Switching to it during a song change,
    with the rail and other windows restyled in the same pass, blocked the interface for up to
    113 ms in the soak. Each container is now restyled in its own pass of the event loop."""
    from spindle.gui import theme
    styled_per_pass = []
    real = type(window)._style_container

    def counting(self, widget):
        styled_per_pass.append(widget)
        return real(self, widget)
    monkeypatch.setattr(type(window), '_style_container', counting)
    window.show_page('settings')
    pump(qapp, 0.4)
    styled_per_pass.clear()
    album_change(qapp, window, 11)                       # restyles the rail and the Settings page
    # The parts are restyled one per pass after the transition settles; under load that can run past
    # album_change's fixed pump, so wait for the queue itself (bounded), not for a fixed time.
    deadline = time.monotonic() + 5
    while (window._style_queue or window.atmosphere.progress < 1.0) and time.monotonic() < deadline:
        pump(qapp, 0.05)
    accent = theme.css(window.atmosphere.tokens.accent)
    parts = window._style_parts(window.settings_page)
    assert len(parts) >= 4 and all(accent in part.styleSheet() for part in parts) and accent in window.rail.styleSheet()
    assert window.settings_page.styleSheet() == ''          # never the whole page (180 widgets) at once
    assert window._style_timer.interval() == 0 and window._style_timer.isSingleShot()
    window.show_page('now')
    pump(qapp, 0.4)
    assert accent in window.now_page.styleSheet()


def test_a_page_shown_during_an_album_change_is_styled_after_it_starts_fading_in(qapp, window):
    from spindle.gui import theme
    window.show_page('now')
    pump(qapp, 0.3)
    album_change(qapp, window, 12)
    accent = theme.css(window.atmosphere.tokens.accent)
    window.show_page('stats')                          # not styled within the click itself
    assert accent not in window.stats_page.styleSheet()
    pump(qapp, 0.3)
    assert accent in window.stats_page.styleSheet()    # styled in the next passes, while still transparent
    window.show_page('now')
    pump(qapp, 0.3)


def test_the_settings_page_is_styled_in_parts_of_a_few_milliseconds(qapp, window):
    """Restyling cost is per widget, not per rule: 34 ms for Settings' 180 widgets whatever the
    stylesheet. Its navigation column and each settings group are styled separately."""
    from PySide6.QtWidgets import QWidget
    from PySide6.QtWidgets import QFrame
    page = window.settings_page
    parts = window._style_parts(page)
    widgets = page.findChildren(QWidget)
    covered = set()
    for part in parts:
        covered.add(part)
        covered.update(part.findChildren(QWidget))
    fixed = [w for w in widgets if w not in covered]
    # Everything left out is a container with no album colours of its own: the scroll area and its
    # body, a split group's own container, panels and the lines between rows (fixed text-based
    # colours).
    def colourless(w):
        if isinstance(w, QFrame) and (w.property('panel') or w.property('rule')):
            return True
        return type(w).__name__ in ('QScrollArea', 'QWidget', 'QScrollBar', 'Group')
    assert all(colourless(w) for w in fixed), sorted({(type(w).__name__, w.objectName()) for w in fixed if not colourless(w)})
    assert max(len(part.findChildren(QWidget)) for part in parts) <= 30


def test_marking_several_requests_redraws_the_queue_once(qapp, window, monkeypatch):
    """Marking five requests played in one go redrew the whole queue after each (12.5 ms each
    with their store writes: 151 ms in the soak). The redraws now share one pass."""
    ids = []
    for n in range(5):
        rid = window.store.add(Track(f'Mark {n}', 'Artist', '', 1, str(700 + n)), f'm{n}', f'm{n}', cooldown_seconds=0)[0]
        ids.append(rid)
    pump(qapp, 0.3)
    calls = []
    real = type(window).refresh_queue
    monkeypatch.setattr(type(window), 'refresh_queue', lambda self: (calls.append(1), real(self)))
    for rid in ids:
        window._request_action(rid, 'played')
    assert calls == []                                   # nothing redrawn inside the burst
    pump(qapp, 0.3)
    assert len(calls) == 1
    assert not any(v.id in ids for v in window._views)   # the redraw shows all five gone


def test_the_interface_reads_the_queue_without_waiting_for_a_write(qapp, window):
    """Chat and delivery write the store holding its lock while SQLite waits for the disk
    (synchronous=FULL, for durable claims). The interface read the queue through the same lock,
    so a slow disk flush stalled it (151 ms in the soak). It now reads through the read-only
    connection, which in WAL mode never waits for a writer, and gets exactly the same requests."""
    import threading
    rid = window.store.add(Track('Locked', 'Artist', '', 1, '880'), 'lk', 'lk', cooldown_seconds=0)[0]
    pump(qapp, 0.3)
    assert window.history.active() == window.store.active()
    held, release = threading.Event(), threading.Event()

    def writer_holding_the_lock():
        with window.store.lock:
            held.set()
            release.wait(2)
    threading.Thread(target=writer_holding_the_lock, daemon=True).start()
    held.wait(1)
    began = time.monotonic()
    window.refresh_queue()
    window.update_track(Track('Locked', 'Artist', '', 1, playing=True))
    took = time.monotonic() - began
    release.set()
    assert took < 0.5                                    # did not wait for the 2 s write
    assert any(v.id == rid for v in window._views)


def test_the_dashboard_atmosphere_stays_current_while_a_compact_player_is_open(qapp, window, monkeypatch):
    """Coming back from the mini player rebuilt the dashboard's colour field during the show
    (17 ms), on top of showing the window: 44 ms, and 68 ms with a song change in the soak."""
    from spindle.gui.atmosphere import Field
    window.open_mini()
    pump(qapp, 0.3)
    assert not window.field.isVisible()
    album_change(qapp, window, 13)
    assert window.field._key is not None and window.field._key[2] == window.atmosphere.generation
    rebuilds = []
    real = Field._rebuild
    monkeypatch.setattr(Field, '_rebuild', lambda self: (rebuilds.append(self.surface), real(self)))
    window.show_dashboard()
    assert 'dashboard' not in rebuilds                 # nothing left to rebuild in the show itself
    pump(qapp, 0.3)                                    # (the layout settling afterwards is a pass of its own)


def test_choosing_a_page_from_a_compact_player_shows_the_dashboard_then_the_page(qapp, window):
    window.show_page('now')
    pump(qapp, 0.2)
    window.open_mini()
    pump(qapp, 0.3)
    window.show_page('stats')
    assert window.isVisible()                          # the dashboard comes back at once
    pump(qapp, 0.4)
    assert window.stack.currentWidget() is window.stats_page    # the page follows in the next pass
    window.show_page('now')
    pump(qapp, 0.3)
