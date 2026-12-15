"""Render the Stage 4 screenshots from the development preview.

    python tools/stage4_evidence.py [OUTPUT_DIR]

Writes screenshots (PNG for small windows and menus, JPEG quality 88 for whole windows) to
docs/spotify-stage4/evidence/ (or OUTPUT_DIR). Runs offscreen in a throwaway profile, with the same
simulated world as tools/provider_preview.py: invented songs, locally drawn covers, no network, no
Twitch. The delivery worker is stepped by hand, so every picture shows a settled state.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
DEFAULT_OUT = ROOT / 'docs' / 'spotify-stage4' / 'evidence'


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.path.insert(0, str(TOOLS))
    import provider_preview
    provider_preview.refuse_if_frozen()
    out = Path(argv[0]).resolve() if argv else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')    # offscreen Qt finds no fonts otherwise
    folder, _keep = provider_preview.prepare_profile(None)
    provider_preview.point_profile_at(folder)
    try:
        return render(folder, out)
    finally:
        import preview_sim
        if not preview_sim.remove_profile(folder):
            print('Could not delete the preview profile; delete it by hand.', file=sys.stderr)


def render(folder: Path, out: Path) -> int:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-evidence'])
    from spindle.gui import brand, fonts
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    import preview_panel
    import preview_sim as sim

    world = sim.build_preview(folder)
    win = world.window
    panel = preview_panel.PreviewPanel(world, interactive=False)
    written = []

    def pump(seconds=0.4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def store(image, name):
        large = image.width() * image.height() > 600_000
        path = out / f'{name}.{"jpg" if large else "png"}'
        image.save(str(path), 'JPG' if large else 'PNG', 88 if large else -1)
        written.append(path.name)

    def save(widget, name, settle=1.6):
        pump(settle)            # album colours ease in; wait until they have settled
        store(widget.grab(), name)

    def scenario(key, steps=0):
        panel.apply(key)
        for _ in range(steps):
            world.worker.run_once()
        win.refresh_queue()

    def compose(player, menu, sub=None, gap=10):
        """The compact player with its open menu below it (and a submenu beside), as on screen."""
        shots = [player.grab(), menu.grab()] + ([sub.grab()] if sub is not None else [])
        width = max(shots[0].width(), shots[1].width() + (gap + shots[2].width() if sub is not None else 0))
        height = shots[0].height() + gap + max(s.height() for s in shots[1:])
        canvas = QPixmap(width + 2 * gap, height + 2 * gap)
        canvas.fill(QColor(14, 13, 16))
        p = QPainter(canvas)
        p.drawPixmap(gap, gap, shots[0])
        anchor = player.attention.geometry()
        x = min(gap + anchor.x(), canvas.width() - gap - shots[1].width() - (shots[2].width() + gap if sub else 0))
        x = max(gap, x)
        y = gap + shots[0].height() + gap
        p.drawPixmap(x, y, shots[1])
        if sub is not None:
            p.drawPixmap(x + shots[1].width() + gap, y, shots[2])
        p.end()
        return canvas.toImage()

    def open_menu(player, with_sub=True):
        menu = player.show_menu(player.mapToGlobal(QPoint(0, player.height() + 4)))
        pump(0.3)
        sub = None
        if with_sub:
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

    win.resize(1280, 800)
    win.show()

    # 1. Mini: two requests need the owner; the attention control opens the recovery menu. The
    #    first request's submenu offers the same actions as the Studio (retry only once quarantined).
    scenario('uncertain')
    win.open_mini()
    pump(1.6)
    menu, sub = open_menu(win.mini_window)
    store(compose(win.mini_window, menu, sub), '01-mini-recovery-menu')
    close_menus(sub, menu)

    # 2. Micro: the same entry, as a small pill beside the status.
    win.open_micro()
    pump(1.6)
    menu, sub = open_menu(win.micro_window)
    store(compose(win.micro_window, menu, sub), '02-micro-recovery-entry')
    close_menus(sub, menu)
    win.micro_window.hide()
    win.show()

    # 3. Provider diagnostics in Activity: connected, but no device to play on.
    scenario('no_device', steps=1)
    win.show_page('activity')
    save(win, '03-activity-provider-diagnostics-no-device')

    # 4. Provider diagnostics in Settings: the provider asked Spindle to wait (a read hit the limit).
    scenario('quota_read', steps=1)
    win.show_page('settings')
    pump(0.3)
    win.settings_page.scroll_to('diagnostics')
    save(win, '04-settings-provider-diagnostics-quota-pause')

    # 5-6. The developer panel: signed out (Connect), then access expired (Reconnect).
    panel.show()
    panel.resize(440, 1180)
    scenario('signed_out')
    save(panel, '05-preview-signed-out-recovery', 0.6)
    scenario('reconnect', steps=1)
    save(panel, '06-preview-expired-reconnect', 0.6)
    panel.hide()

    # 7. Studio history, filtered to "seen, not attributed": never presented as played proof.
    scenario('connected')
    win.show_studio_tab('played')
    win.studio_page.history_filter.buttons['seen'].click()
    save(win, '07-studio-history-filter-seen')
    win.studio_page.history_filter.buttons['all'].click()

    # 8. The main window at its minimum size, a very long title and no cover.
    world.art.missing.add('synthetic:syn0010')
    scenario('long_titles', steps=1)
    win.resize(1100, 700)
    win.show_page('now')
    save(win, '08-main-1100x700-long-title-missing-art')
    world.art.missing.discard('synthetic:syn0010')

    panel.dispose()
    win.hide()
    sim.shutdown(world)
    for name in written:
        print(name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
