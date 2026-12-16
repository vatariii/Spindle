"""Render the v1.0.0 Stage 1 screenshots from the development preview.

    python tools/stage1_evidence.py OUTPUT_DIR

Offscreen (Qt's offscreen platform) in a throwaway profile, over the simulated world of
tools/provider_preview.py: invented songs, viewers and rewards, locally drawn covers, no network,
no Twitch, no Apple Music. Every picture carries a strip saying so. These are not captures of a
physical display: they say nothing about Windows scaling, high-DPI or GPU composition.

Shows the Stage 1 controls (requests and sending paused, Clear Pending), the blocklist, a request
set aside by a rule added after it was requested, request rules, and the Channel Points section
in its refused and ready states, at the normal and the minimum window size. Write OUTPUT_DIR
outside the repository: screenshots are evidence, not source.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
LABEL = 'SYNTHETIC — offscreen Qt render, invented data. Not a physical-display capture.'
NORMAL, MINIMUM = (1280, 800), (1100, 700)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        raise SystemExit(__doc__)
    sys.path.insert(0, str(TOOLS))
    import provider_preview
    provider_preview.refuse_if_frozen()
    out = Path(argv[0]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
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
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-evidence'])
    from spindle.gui import brand, fonts
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    import preview_sim as sim
    from spindle.channel_points import MANAGE_SCOPE
    from spindle.gui.dialogs import ConfirmDialog

    world = sim.build_preview(folder)
    win = world.window
    written = []

    def pump(seconds=0.4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def labelled(image: QImage) -> QImage:
        strip = 30
        result = QImage(image.width(), image.height() + strip, QImage.Format.Format_RGB32)
        result.fill(QColor('#141318'))
        painter = QPainter(result)
        painter.drawImage(0, 0, image)
        painter.fillRect(QRect(0, image.height(), image.width(), strip), QColor('#3A1E28'))
        painter.setPen(QColor('#F4EFE6'))
        painter.setFont(fonts.font('small'))
        painter.drawText(QRect(12, image.height(), image.width() - 24, strip),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, LABEL)
        painter.end()
        return result

    def save(widget, name, settle=1.4):
        pump(settle)            # album colours ease in; wait until they have settled
        path = out / f'{name}.png'
        labelled(widget.grab().toImage()).save(str(path), 'PNG')
        written.append(path.name)

    def size(wh):
        win.resize(*wh)
        pump(0.3)

    def settings_at(group):
        win.show_page('settings')
        pump(0.3)
        win.settings_page.refresh()
        win.settings_page.scroll_to(group)
        pump(0.3)

    win.show()
    size(NORMAL)

    # Requests waiting for Apple Music, controls open.
    sim.apply_scenario(world, 'apple')
    win.refresh_queue()
    win.show_studio_tab('next')
    win._update_signals()
    save(win, '01-studio-controls-normal')

    # Requests and sending paused, at the minimum window size.
    win.set_intake_open(False)
    win.set_sending(False)
    win._update_signals()
    size(MINIMUM)
    win.show_studio_tab('next')
    save(win, '02-studio-paused-minimum')
    win.set_intake_open(True)
    win.set_sending(True)
    size(NORMAL)

    # Blocklist rules, as a moderator and the streamer would add them.
    bl = win.blocklist
    bl.add('artist', 'Juniper Vale', reason='Asked to keep it off stream', added_by='mod_luna')
    bl.add('song', 'Paper Comets — Juniper Vale', title='Paper Comets', artist='Juniper Vale', added_by='Settings')
    bl.add('viewer', 'spam_account_77', key='viewer-77', reason='Repeated spam', added_by='mod_luna')
    settings_at('blocklist')
    save(win, '03-settings-blocklist-normal')
    size(MINIMUM)
    settings_at('blocklist')
    save(win, '04-settings-blocklist-minimum')
    size(NORMAL)

    # A rule added after a request came in: the request is set aside before it is sent.
    waiting = win.store.pending()
    if waiting:
        target = waiting[0]
        bl.add('artist', target.artist, reason='Added after it was requested', added_by='mod_luna')
        win.set_sending(True)
        world.worker.run_once()
        win.refresh_queue()
        win.show_studio_tab('next')
        pump(0.3)
        win.studio_page.refresh()
        win.studio_page.select_request(target.id)
        save(win, '05-studio-blocked-after-request')

    # Request rules: subscriber and VIP limits, only while live, explicit songs.
    s = win.settings
    s.subscriber_max_per_viewer, s.vip_max_per_viewer, s.vip_cooldown_seconds = 3, 4, 30
    s.live_only, s.explicit_policy, s.allow_explicit = True, 'clean_only', False
    s.save()
    win.settings_page.reload()
    settings_at('rules')
    save(win, '06-settings-request-rules')

    # Channel Points: turned on, reward list read (invented), Twitch refused the subscription.
    points = win.points
    s.channel_points_enabled = True
    s.channel_points_reward_id, s.channel_points_reward_title = 'reward-sim-1', 'Request a song'
    s.channel_points_reward_managed = True
    s.save()
    points.granted_scopes, points.broadcaster_type = {'user:read:chat', 'user:write:chat', MANAGE_SCOPE}, 'affiliate'
    points.problem = ('Channel Points requests are off: Twitch refused the subscription (403 Forbidden). '
                      'Chat requests keep working.')
    section = win.settings_page.points_section
    rewards = [{'id': 'reward-sim-1', 'title': 'Request a song', 'cost': 500, 'managed': True, 'enabled': True,
                'input_required': True, 'skips_queue': False},
               {'id': 'reward-sim-2', 'title': 'Hydrate!', 'cost': 100, 'managed': False, 'enabled': True,
                'input_required': False, 'skips_queue': True}]
    section._finished('list', rewards)
    size(MINIMUM)
    settings_at('points')
    section.refresh()
    save(win, '07-settings-channel-points-refused-minimum')
    points.problem = ''
    size(NORMAL)
    settings_at('points')
    section.refresh()
    save(win, '08-settings-channel-points-ready-normal')

    # Clear Pending's confirmation, with what happens to paid requests.
    dialog = win.style_dialog(ConfirmDialog(
        'Clear 3 waiting requests?',
        'These requests have not been sent to Apple Music and will be removed from Spindle.\n\n'
        '• Saltwater Hymn — Mira Okafor (@fan_one)\n• Night Kites — Juniper Vale (@fan_two)\n'
        '• Low Tide — Mira Okafor (@fan_three)',
        'Clear waiting',
        detail='Requests already sent, or being sent, stay where they are, and nothing is removed from Apple Music. '
               '1 paid with Channel Points gets the points back.', parent=win))
    dialog.show()
    save(dialog, '09-clear-pending-confirm', settle=0.6)
    dialog.close()

    print('\n'.join(written))
    sim.shutdown(world)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
