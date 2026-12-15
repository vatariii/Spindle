"""Render the v0.8.0 release screenshots on the physical display, Apple Music path only.

    python tools/stage5_evidence.py [OUTPUT_DIR]

Writes screenshots (PNG for small windows and menus, JPEG quality 88 for whole windows) to
docs/release-v0.8.0/evidence/ (or OUTPUT_DIR). Unlike tools/stage4_evidence.py this does not run
offscreen: the real Spindle window opens on the primary display with Windows' own platform, fonts,
scaling and GPU background, and each picture is a capture of the screen as Windows composed it.
A plain full-screen backdrop is kept above every other app while the pictures are taken, with
Spindle's windows above it, so only Spindle and the backdrop can appear. (widget.grab() is not
used: it cannot read the GPU background layer and returns uninitialised pixels in its place.)
Review every picture before publishing it all the same.

Everything shown is the development preview's simulated Apple Music: invented songs, invented
viewer names, locally drawn covers, a throwaway profile, no network, no Twitch, and no real
Apple Music, account or listening history. The delivery worker is stepped by hand, so every
picture shows a settled state.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
DEFAULT_OUT = ROOT / 'docs' / 'release-v0.8.0' / 'evidence'


class Refused(RuntimeError):
    """A picture was not taken because Windows did not show the window above the backdrop."""


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.path.insert(0, str(TOOLS))
    import provider_preview
    provider_preview.refuse_if_frozen()
    if os.environ.get('QT_QPA_PLATFORM', '').lower() == 'offscreen':
        raise SystemExit('These pictures are taken on the physical display; unset QT_QPA_PLATFORM.')
    out = Path(argv[0]).resolve() if argv else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    folder, _keep = provider_preview.prepare_profile(None)
    provider_preview.point_profile_at(folder)
    try:
        return render(folder, out)
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        import preview_sim
        if not preview_sim.remove_profile(folder):
            print('Could not delete the preview profile; delete it by hand.', file=sys.stderr)


def render(folder: Path, out: Path) -> int:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication(['spindle-evidence'])
    from spindle import __version__
    from spindle.gui import brand, fonts
    from spindle.gui.dialogs import AboutDialog
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    import preview_sim as sim

    screen = QGuiApplication.primaryScreen()
    print(f'display: {screen.size().width()}x{screen.size().height()} logical, '
          f'device pixel ratio {screen.devicePixelRatio():g}, platform {QGuiApplication.platformName()}')

    world = sim.build_preview(folder)
    win = world.window
    store, bridge = world.store, world.apple_bridge
    written = []

    def pump(seconds=0.4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def store_image(image, name):
        large = image.width() * image.height() > 600_000
        path = out / f'{name}.{"jpg" if large else "png"}'
        image.save(str(path), 'JPG' if large else 'PNG', 88 if large else -1)
        written.append(path.name)

    def showing(window) -> bool:
        """Windows reports ``window`` as the top window at its own centre (not the backdrop)."""
        import ctypes
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.restype = ctypes.c_void_p
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        centre = window.frameGeometry().center()
        hwnd = user32.WindowFromPoint(ctypes.c_longlong((centre.y() << 32) | (centre.x() & 0xFFFFFFFF)))
        return bool(hwnd) and user32.GetAncestor(hwnd, 2) == int(window.winId())      # GA_ROOT

    def capture(rects, name, top, settle=1.6, pad=12):
        """The screen inside the union of ``rects`` (global, logical), padded onto the backdrop,
        once Windows shows ``top`` above the backdrop."""
        pump(settle)            # album colours ease in; wait until they have settled
        for _ in range(10):
            top.raise_()
            pump(0.3)
            if showing(top):
                break
        else:
            raise Refused(f'{name}: the window never came above the backdrop; nothing was saved '
                             f'(visible {top.isVisible()}, at {top.frameGeometry().getRect()}).')
        area = rects[0]
        for r in rects[1:]:
            area = area.united(r)
        area = area.adjusted(-pad, -pad, pad, pad).intersected(screen.geometry())
        store_image(screen.grabWindow(0, area.x(), area.y(), area.width(), area.height()).toImage(), name)

    def on_top(window, place=None):
        """Above the backdrop, away from the notification corner."""
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        window.show()
        if place is not None:
            window.move(place)
        window.raise_()
        pump(0.3)

    def scenario(key, steps=0):
        sim.apply_scenario(world, key)
        for _ in range(steps):
            world.worker.run_once()
        win.refresh_queue()
        win.studio_page.refresh()

    def open_menu(player):
        menu = player.show_menu(player.mapToGlobal(QPoint(0, player.height() + 4)))
        pump(0.3)
        first = next(a for a in menu.actions() if a.menu() is not None)
        menu.setActiveAction(first)
        sub = first.menu()
        sub.popup(menu.mapToGlobal(QPoint(menu.width(), 0)))
        pump(0.3)
        return menu, sub

    def close_menus(*menus):
        from shiboken6 import isValid
        for m in menus:
            if m is not None and isValid(m):
                m.close()
        pump(0.1)

    def request_id(native_id):
        with store.lock:
            row = store.conn.execute("SELECT id FROM song_requests WHERE provider='apple_music' AND track_id=? "
                                     "ORDER BY id DESC LIMIT 1", (native_id,)).fetchone()
        return row[0]

    def state(rid):
        with store.lock:
            return tuple(store.conn.execute('SELECT status, delivery_phase, delivery_outcome FROM song_requests '
                                            'WHERE id=?', (rid,)).fetchone())

    backdrop = None
    try:
        corner = screen.availableGeometry().topLeft() + QPoint(60, 60)
        backdrop = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                           | Qt.WindowType.WindowStaysOnTopHint)
        backdrop.setStyleSheet('background: rgb(14, 13, 16);')
        backdrop.setGeometry(screen.geometry())
        backdrop.show()
        pump(0.3)
        win.resize(1280, 800)
        on_top(win, corner)
        pump(0.6)

        def main_window(name):
            capture([win.frameGeometry()], name, win)

        # 1. Now, Apple Music: one song playing, two requests confirmed in Playing Next, two waiting.
        scenario('apple')
        win.show_page('now')
        main_window('01-now-apple-music')

        # 2. An uncertain foreground add: Apple Music took the song but did not answer. Spindle settles
        #    it at once as "being checked", never sends it again, and offers the owner actions.
        bridge.fail_next('lost')
        world.worker.run_once()
        rid = request_id('9100000004')
        print('uncertain request state:', state(rid))
        win.refresh_queue()
        win.show_studio_tab('next')
        pump(0.4)
        win.studio_page.refresh()
        win.studio_page.select_request(rid)
        main_window('02-studio-apple-request-being-checked')

        # 3-4. The compact players list it too: Check Playing Next, Mark played, Mark resolved.
        for number, name, opener in ((3, 'mini', win.open_mini), (4, 'micro', win.open_micro)):
            opener()
            player = getattr(win, f'{name}_window')
            on_top(player, corner)
            pump(1.6)
            for attempt in range(5):
                menu, sub = open_menu(player)
                try:
                    capture([player.frameGeometry(), menu.geometry(), sub.geometry()],
                            f'{number:02d}-{name}-apple-recovery-menu', sub, settle=0.4)
                    break
                except Refused as exc:
                    print(f'retrying the {name} menu: {exc}')
                finally:
                    close_menus(sub, menu)
            else:
                raise Refused(f'the {name} menu never stayed open long enough to capture')
            player.hide()
        on_top(win, corner)

        # 5. Settings: Apple Music diagnostics, with nothing waiting on the owner's side.
        win.show_page('settings')
        pump(0.4)
        win.settings_page.scroll_to('diagnostics')
        main_window('05-settings-apple-diagnostics')

        # 6. Activity: what Spindle did, including the add it is checking without sending again.
        win.show_page('activity')
        main_window('06-activity-apple')

        # 7. The owner marks it played. It keeps its place in history, and Played counts it.
        store.owner_mark_played(rid)
        print('after Mark played:', state(rid))
        win.refresh_queue()
        win.show_studio_tab('played')
        pump(0.4)
        win.studio_page.history_filter.buttons['all'].click()
        win.studio_page.refresh()
        main_window('07-studio-played-apple')

        # 8. Stats: the Apple Music wording and its footnote.
        win.show_page('stats')
        pump(0.4)
        win.stats_page.refresh()
        main_window('08-stats-apple-footnote')

        # 9. Now at the 1100x700 minimum window size.
        win.resize(1100, 700)
        win.show_page('now')
        main_window('09-now-minimum-1100x700')
        win.resize(1280, 800)

        # 10. Listen fills the display it opens on (static preview covers; no animated artwork).
        win.open_listen()
        listen = win.listen_window
        on_top(listen)
        capture([listen.frameGeometry()], '10-listen-apple', listen, settle=2.0, pad=0)
        listen.close()
        pump(0.4)
        on_top(win, corner)

        # 11. About, with the release candidate's version.
        about = win.style_dialog(AboutDialog(win))
        about.show()
        about.raise_()
        capture([about.frameGeometry()], '11-about-version', about, settle=1.0)
        about.close()
        about.deleteLater()
        pump(0.2)
    finally:
        for window in (win.mini_window, win.micro_window, win.listen_window):
            if window is not None:
                window.hide()
        win.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        win.hide()
        if backdrop is not None:
            backdrop.close()
            backdrop.deleteLater()
        sim.shutdown(world)
    print(f'version shown: {__version__}')
    for name in written:
        print(name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
