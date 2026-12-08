"""Render the Stage 3 screenshots from the development preview.

    python tools/stage3_evidence.py [OUTPUT_DIR]

Writes screenshots (PNG; JPEG for whole windows) to docs/spotify-stage3/evidence/ (or OUTPUT_DIR). Runs offscreen in a throwaway
profile, with the same simulated world as tools/provider_preview.py: invented songs, locally
drawn covers, no network, no Twitch. The delivery worker is stepped by hand, so every picture
shows a settled state.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
DEFAULT_OUT = ROOT / 'docs' / 'spotify-stage3' / 'evidence'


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
            print(f'Could not delete the preview profile {folder}; delete it by hand.', file=sys.stderr)


def render(folder: Path, out: Path) -> int:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-evidence'])
    from spindle.gui import brand, fonts
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    import preview_panel
    import preview_sim as sim
    from spindle.gui.dialogs import ConfirmDialog

    world = sim.build_preview(folder)
    win = world.window
    panel = preview_panel.PreviewPanel(world, interactive=False)
    written = []

    def pump(seconds=0.4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def save(widget, name, settle=1.6):
        pump(settle)            # album colours ease in; wait until they have settled
        image = widget.grab()
        # Whole windows carry the album's grain and photograph badly as PNG (about 800 KB each);
        # they are saved as JPEG to keep the evidence light. Dialogs and menus stay lossless PNG.
        large = image.width() * image.height() > 600_000
        path = out / f'{name}.{"jpg" if large else "png"}'
        image.save(str(path), 'JPG' if large else 'PNG', 88 if large else -1)
        written.append(path.name)

    def scenario(key, steps=0):
        panel.apply(key)
        for _ in range(steps):
            world.worker.run_once()
        win.refresh_queue()

    win.resize(1280, 800)
    win.show()

    # Now: synthetic provider, one request accepted and a matching track playing (not proof).
    scenario('accepted')
    win.show_page('now')
    save(win, '01-now-synthetic-accepted-and-matching')

    # Studio, Needs a look: check, mark played, retry anyway (with a warning), mark resolved.
    scenario('unknown')
    win.show_studio_tab('look')
    save(win, '02-studio-needs-a-look-recovery')

    # The retry warning, as the window itself asks it (Cancel is the default).
    look = next(v for v in win._views if v.phase == 'quarantined')

    def grab_instead(dialog):
        dialog.show()
        save(dialog, '03-retry-warning-dialog', 0.4)
        dialog.hide()
        return 0
    original = ConfirmDialog.exec
    ConfirmDialog.exec = grab_instead
    try:
        win._request_action(look.id, 'retry')
    finally:
        ConfirmDialog.exec = original

    # The row's own menu, with icons, as the context menu and the Now hover buttons offer it.
    from spindle.gui.thread import request_menu
    menu = request_menu(win, look, lambda *_: None)
    win.style_dialog(menu)
    menu.adjustSize()
    menu.show()
    save(menu, '04-needs-a-look-menu', 0.3)
    menu.hide()

    # Provider onboarding: Apple Music by default, the synthetic provider, a disabled reference card.
    dialog = preview_panel.styled(win, preview_panel.ProviderChoiceDialog(world, win))
    dialog.show()
    save(dialog, '05-onboarding-provider-choice', 0.5)
    dialog.select('synthetic')
    dialog.go_on()
    dialog.adjustSize()
    save(dialog, '06-onboarding-what-changes', 0.4)
    dialog.hide()
    consent = preview_panel.styled(win, preview_panel.ConsentDialog(world.synthetic_session.profile.display_name, win))
    consent.show()
    save(consent, '07-simulated-consent', 0.4)
    consent.hide()

    # Held queue: Apple Music requests wait while the synthetic provider is active.
    scenario('held')
    win.show_studio_tab('held')
    save(win, '08-studio-held-queue')
    win.show_page('now')
    save(win, '09-now-held-count')

    # The switch summary, from ProviderRuntime.summary(...).sentence(), and a blocked switch.
    switch = preview_panel.styled(win, preview_panel.SwitchDialog(world, world.apple_session, win))
    switch.show()
    save(switch, '10-switch-summary', 0.4)
    switch.hide()
    scenario('unknown')
    blocked = preview_panel.styled(win, preview_panel.SwitchDialog(world, world.apple_session, win))
    blocked.show()
    save(blocked, '11-switch-blocked', 0.4)
    blocked.hide()

    # Long titles in the main window and in Listen.
    scenario('long_titles')
    win.show_page('now')
    save(win, '12-now-long-titles')
    win.open_listen()
    win.listen_window.resize(1280, 800)
    save(win.listen_window, '13-listen-long-titles')
    win.listen_window.close()

    # Mini and Micro, connected playback, then a song with no cover and no known length.
    scenario('connected')
    win.open_mini()
    save(win.mini_window, '14-mini-synthetic')
    win.open_micro()
    save(win.micro_window, '15-micro-synthetic')
    scenario('missing_art', steps=2)
    save(win.micro_window, '16-micro-missing-art')
    win.open_mini()
    save(win.mini_window, '17-mini-missing-art')
    win.mini_window.hide()
    win.show()

    # The main window at its minimum size.
    scenario('connected')
    win.resize(1100, 700)
    win.show_page('now')
    save(win, '18-main-1100x700')
    win.resize(1280, 800)

    # Apple Music (simulated): Play Next, confirmed rows.
    scenario('apple', steps=2)
    win.show_page('now')
    save(win, '19-now-apple-music-simulated')

    # The developer panel itself.
    scenario('rate_limited')
    panel.show()
    panel.resize(440, 1180)
    save(panel, '20-developer-panel')

    panel.dispose()
    win.hide()
    sim.shutdown(world)
    for name in written:
        print(out / name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
