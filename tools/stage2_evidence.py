"""Render the v1.0.0 Stage 2 screenshots, a manifest and one contact sheet.

    python tools/stage2_evidence.py OUTPUT_DIR [--skip-dpi] [--skip-after-render] [--only PART,...]

Every picture is an offscreen Qt render (QWidget.grab on Qt's offscreen platform) of the real
Spindle window, in a throwaway profile, with invented songs, viewers, rewards and covers. Nothing
reaches the network (outbound connections are refused), Twitch, Apple Music or Spotify; the
keyring is an in-memory one, so Windows Credential Manager is never read or written; the streamer's
real profile is never opened. The Spotify picture uses tools/spotify_sim.py, a local stand-in that
answers with invented songs and generated covers: no Spotify data, metadata or artwork.

Each part runs in its own process with its own fresh profile:

  first-run   a profile nothing has been saved in: the setup guide, nothing playing
  preview     the development preview's simulated Apple Music (tools/preview_sim.py): Now, notes,
              Activity, Stats, Settings, the support bundle preview, Listen, Mini, Micro, a long
              title without a cover, the error dialog
  points      Apple Music requests paid with invented Channel Points: Studio, the Inspector's points
              line, the Channel Points attention section (held refund, external reward, refunded,
              manual review); no Twitch call is made
  spotify     Spotify active over the simulator: the neutral look, a request accepted by Spotify
  contrast    the preview again with SPINDLE_HIGH_CONTRAST=1

Every image has a strip added below the window (the window's pixels are unchanged above it):
"SYNTHETIC — offscreen Qt render, invented data. Not a physical-display capture."

Also written: after-render/ (tools/render_ui.py with the arguments the Stage 2 "before" renders
used, run unchanged but with the in-memory keyring, so before and after are the same invented data
at the same sizes), dpi/ (tools/stage2_dpi.py: simulated 100/125/150/200 % scaling), manifest.json
(per image: view, logical size, device pixel ratio, physical pixel size, capture mechanism, source
commit, sha256) and contact-sheet.png. Write OUTPUT_DIR outside the repository: screenshots are
evidence, not source. None of this is evidence of how a physical display, Windows scaling, GPU
composition or real-time motion looks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
LABEL = 'SYNTHETIC — offscreen Qt render, invented data. Not a physical-display capture.'
STRIP = 30
NORMAL, MINIMUM = (1440, 900), (1100, 700)
MECHANISM = 'Qt offscreen grab (QWidget.grab, QT_QPA_PLATFORM=offscreen)'
PARTS = ('first-run', 'preview', 'points', 'spotify', 'contrast')
# The arguments the lead's Stage 2 "before" renders were made with (scratchpad stage2-before/).
AFTER_RENDERS = (
    ('normal', ['--size', '1440x900']),
    ('min', ['--size', '1100x700', '--views', 'now,studio,activity,stats,settings']),
    ('empty', ['--size', '1440x900', '--empty', '--title', '', '--views', 'now,studio']),
)


# ------------------------------------------------------------------------------------- isolation (children)

def _isolate(high_contrast: bool) -> Path:
    """Before anything from Spindle is imported: offscreen Qt, a throwaway profile, an in-memory
    keyring and no outbound network. Returns the profile folder."""
    if getattr(sys, 'frozen', False):
        raise SystemExit('The evidence renderer never runs in a packaged build.')
    if any(name == 'spindle' or name.startswith('spindle.') for name in sys.modules):
        raise RuntimeError('Spindle was imported before the throwaway profile was set.')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')    # offscreen Qt finds no fonts otherwise
    os.environ.pop('QT_SCALE_FACTOR', None)
    os.environ['SPINDLE_HIGH_CONTRAST'] = '1' if high_contrast else '0'
    folder = Path(tempfile.mkdtemp(prefix='spindle-s2-evidence-'))
    os.environ['LOCALAPPDATA'] = str(folder)
    for path in (str(ROOT), str(TOOLS)):
        if path not in sys.path:
            sys.path.insert(0, path)
    _memory_keyring()
    _no_network()
    return folder


def _memory_keyring():
    import keyring
    import keyring.backend

    class Memory(keyring.backend.KeyringBackend):       # never Windows Credential Manager
        priority = 1
        items: dict = {}

        def get_password(self, service, username):
            return self.items.get((service, username))

        def set_password(self, service, username, password):
            self.items[(service, username)] = password

        def delete_password(self, service, username):
            self.items.pop((service, username), None)
    keyring.set_keyring(Memory())


def _no_network():
    import socket
    local = ('127.0.0.1', '::1', 'localhost')
    original, original_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(self, address):
        if isinstance(address, tuple) and address and address[0] in local:
            return original(self, address)
        raise OSError(f'Outbound network is refused by the evidence renderer ({address!r}).')

    def connect_ex(self, address):
        if isinstance(address, tuple) and address and address[0] in local:
            return original_ex(self, address)
        return 10013

    def create_connection(address, *a, **k):
        raise OSError(f'Outbound network is refused by the evidence renderer ({address!r}).')
    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.create_connection = create_connection


def _remove(folder: Path):
    import gc
    import shutil
    for _ in range(10):
        gc.collect()
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.2)
    print(f'Could not delete the throwaway profile {folder}; delete it by hand.', file=sys.stderr)


# ------------------------------------------------------------------------------------- capture helpers

class Shooter:
    """Saves labelled grabs and remembers what each one shows."""

    def __init__(self, app, out: Path, part: str):
        self.app, self.out, self.part = app, out, part
        self.entries = []

    def pump(self, seconds=0.4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    @staticmethod
    def strip_height(width: int, dpr: float = 1.0) -> int:
        """The label strip's height: one line, or as many as a narrow window (Mini, Micro) needs."""
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QFont, QFontMetrics
        font = QFont('Segoe UI')
        font.setPixelSize(int(13 * dpr))
        text = QFontMetrics(font).boundingRect(QRect(0, 0, max(40, width - int(24 * dpr)), 1000),
                                               int(Qt.TextFlag.TextWordWrap), LABEL)
        return max(int(STRIP * dpr), text.height() + int(14 * dpr))

    @classmethod
    def labelled(cls, image):
        """The window's pixels, unchanged, with the label strip added below them (never over them)."""
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        dpr = image.devicePixelRatio()
        strip = cls.strip_height(image.width(), dpr)
        result = QImage(image.width(), image.height() + strip, QImage.Format.Format_RGB32)
        result.fill(QColor('#141318'))
        painter = QPainter(result)
        painter.drawImage(0, 0, image)
        painter.fillRect(QRect(0, image.height(), image.width(), strip), QColor('#3A1E28'))
        painter.setPen(QColor('#F4EFE6'))
        font = QFont('Segoe UI')
        font.setPixelSize(int(13 * dpr))
        painter.setFont(font)
        painter.drawText(QRect(int(12 * dpr), image.height(), image.width() - int(24 * dpr), strip),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
                         LABEL)
        painter.end()
        return result

    def save(self, widget, name: str, view: str, shows: str, settle=1.2):
        self.pump(settle)               # album colours and page fades ease in; wait until they settle
        image = widget.grab().toImage()
        if image.isNull() or image.width() < 50:
            raise RuntimeError(f'{name}: the grab is empty')
        path = self.out / f'{name}.png'
        self.labelled(image).save(str(path), 'PNG')
        self.entries.append({'file': path.name, 'view': view, 'shows': shows, 'part': self.part,
                             'logical_size': [widget.width(), widget.height()],
                             'device_pixel_ratio': image.devicePixelRatio(),
                             'physical_px': [image.width(), image.height()],
                             'label_strip_px': self.strip_height(image.width(), image.devicePixelRatio())})
        print(path.name, flush=True)

    def write(self):
        (self.out / f'_part-{self.part}.json').write_text(json.dumps(self.entries, indent=1), encoding='utf-8')


def _app():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-stage2-evidence'])
    from spindle.gui import brand, fonts
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    return app


def _tag(wh):
    return f'{wh[0]}x{wh[1]}'


# ------------------------------------------------------------------------------------- parts

def part_first_run(out: Path) -> None:
    """A profile nothing has been saved in: the setup guide opens on Now; nothing is playing."""
    folder = _isolate(False)
    try:
        app = _app()
        shot = Shooter(app, out, 'first-run')
        from spindle import ui

        class Services:             # nothing reaches Twitch or the network; Apple Music is not read
            network = False
        window = ui.SpindleWindow(start_services=False, services=Services())
        window.show()
        for wh in (NORMAL, MINIMUM):
            window.resize(*wh)
            window.show_page('now')
            shot.save(window, f'01-first-run-now-{_tag(wh)}', 'now',
                      'First run: nothing saved yet, the setup guide open on Now, nothing playing.', settle=2.0)
        shot.write()
        window.session.shutdown()
        window.thumbs.stop()
        window.history.close()
        window.store.close()
    finally:
        _remove(folder)


def _preview_world(folder):
    import preview_sim as sim
    world = sim.build_preview(folder)
    sim.apply_scenario(world, 'apple')
    win = world.window
    win.settings.twitch_client_id = 'sample'        # invented, as tools/render_ui.py saves it
    win.settings.save()
    win.settings_page.reload()
    win.twitch_state = 'connected'                  # as a returning streamer's chat would be
    win.twitch_connected_at = time.monotonic() - 41 * 60
    for user, message in (('quietfox', '!sr amber tram sable rooms'), ('harbourlight', '!sr northbound kite season')):
        win.log(f'Received from @{user}: {message}')
    win.refresh_queue()
    return sim, world, win


def part_preview(out: Path) -> None:
    folder = _isolate(False)
    import provider_preview
    provider_preview.refuse_if_frozen()
    (folder / provider_preview.MARKER).write_text(provider_preview.MARKER_TEXT, encoding='utf-8')
    try:
        app = _app()
        shot = Shooter(app, out, 'preview')
        sim, world, win = _preview_world(folder)
        win.show()

        def at(wh):
            win.resize(*wh)
            shot.pump(0.4)

        # 02 Returning user, Now, Apple Music playing with a sample queue.
        for wh in (NORMAL, MINIMUM):
            at(wh)
            win.show_page('now')
            shot.save(win, f'02-returning-now-apple-{_tag(wh)}', 'now',
                      'Returning user: Apple Music (simulated) playing, sample requests in Up next.', settle=1.6)

        # 04 Requests paused, sending paused, Only while live on and Twitch has not said whether live.
        win.settings.live_only = True
        win.settings.save()
        win.engine.stream_live = None
        win.set_intake_open(False)
        win.set_sending(False)
        win._update_signals()
        win.guide.refresh()
        for wh in (NORMAL, MINIMUM):
            at(wh)
            win.show_page('now')
            shot.save(win, f'04-now-paused-live-unknown-{_tag(wh)}', 'now',
                      'Requests paused and sending paused; Only while live on and the live state not known.')
        win.set_intake_open(True)
        win.set_sending(True)
        win.settings.live_only = False
        win.settings.save()
        win._update_signals()
        win.guide.refresh()

        # 08 Activity and 09 Stats.
        for page, number, shows in (('activity', '08', 'Activity: chat and delivery events of this session.'),
                                    ('stats', '09', 'Stats: this session, counted by request rules.')):
            for wh in (NORMAL, MINIMUM):
                at(wh)
                win.show_page(page)
                shot.save(win, f'{number}-{page}-{_tag(wh)}', page, shows)

        def settings_at(group):
            win.show_page('settings')
            shot.pump(0.4)
            win.settings_page.refresh()
            win.settings_page.scroll_to(group)
            shot.pump(0.4)

        # 10 Blocklist, filtered, with its count.
        bl = win.blocklist
        bl.add('artist', 'Juniper Vale', reason='Asked to keep it off stream', added_by='moderator mod_luna')
        bl.add('song', '', title='Paper Comets', artist='Juniper Vale', added_by='Spindle')
        bl.add('viewer', 'spam_account_77', key='viewer-77', reason='Repeated spam', added_by='moderator mod_luna')
        for n in range(40):
            bl.add('artist', f'Sample Band {n:02d}', added_by='moderator mod_luna')
        for wh in (NORMAL, MINIMUM):
            at(wh)
            settings_at('blocklist')
            win.settings_page.blocklist_section.find.setText('juniper')
            shot.pump(0.5)
            win.settings_page.scroll_to('blocklist')
            shot.save(win, f'10-settings-blocklist-filter-{_tag(wh)}', 'settings/blocklist',
                      'Settings, Blocklist: 43 invented rules filtered by "juniper", with the count shown.')
        win.settings_page.blocklist_section.find.setText('')

        # 11 Channel Points facts (reward list read from an invented answer; no Twitch call).
        from spindle.channel_points import MANAGE_SCOPE
        s = win.settings
        s.channel_points_enabled = True
        s.channel_points_reward_id, s.channel_points_reward_title = 'reward-sim-1', 'Request a song'
        s.channel_points_reward_managed = True
        s.save()
        points = win.points
        points.granted_scopes = {'user:read:chat', 'user:write:chat', MANAGE_SCOPE}
        points.broadcaster_type = 'affiliate'
        section = win.settings_page.points_section
        section._finished('list', [
            {'id': 'reward-sim-1', 'title': 'Request a song', 'cost': 500, 'managed': True, 'enabled': True,
             'input_required': True, 'skips_queue': False},
            {'id': 'reward-sim-2', 'title': 'Hydrate!', 'cost': 100, 'managed': False, 'enabled': True,
             'input_required': False, 'skips_queue': True}])
        win.settings_page.reload()
        for wh in (NORMAL, MINIMUM):
            at(wh)
            settings_at('points')
            section.refresh()
            win.settings_page.scroll_to('points')
            shot.save(win, f'11-settings-channel-points-{_tag(wh)}', 'settings/points',
                      'Settings, Channel Points: on, an invented Spindle reward chosen, the facts it works from.')

        # 12 Local integrations, 13 Support.
        for group, number, view, shows in (
                ('export', '12', 'settings/export', 'Settings, Local integrations: local file export, off by default.'),
                ('diagnostics', '13', 'settings/support', 'Settings, Support: support bundle, reports and credits.')):
            for wh in (NORMAL, MINIMUM):
                at(wh)
                settings_at(group)
                shot.save(win, f'{number}-settings-{view.split("/")[1]}-{_tag(wh)}', view, shows)

        # 14 The support bundle preview (nothing is saved or sent: Cancel is never pressed either).
        at(NORMAL)
        win.show_page('now')
        dialog = win.make_support_dialog(choose_path=lambda *_a: '')
        dialog.comment.setPlainText('Requests stopped going to Apple Music after I switched scenes.')
        dialog.show()
        shot.save(dialog, '14-support-bundle-preview', 'dialog/support-bundle',
                  'Support bundle preview: categories, what is never included, the exact support.json text.')
        dialog.close()

        # 15 Listen, 16 Mini, 17 Micro.
        win.show_page('now')
        shot.pump(0.4)
        win.open_listen()
        win.listen_window.setGeometry(0, 0, *NORMAL)
        shot.save(win.listen_window, f'15-listen-{_tag(NORMAL)}', 'listen', 'Listen: the full-window player.')
        win.listen_window.close()
        win.show_dashboard()
        shot.pump(0.3)
        for name, opener, number in (('mini', win.open_mini, '16'), ('micro', win.open_micro, '17')):
            opener()
            target = win.mini_window if name == 'mini' else win.micro_window
            shot.save(target, f'{number}-{name}', name, f'{name.capitalize()} compact player.')
            target.hide()
            win.show_dashboard()
            shot.pump(0.3)

        # 19 A very long title, artist and album, and no cover.
        from spindle.models import Track
        long_id = '9100000099'
        world.apple_catalog.songs[long_id] = Track(
            'The Lighthouse Keeper Who Counted Every Wave Until the Morning Ferry Came Home (Extended)',
            'Ada Whitlock, Benedikt Sørensen & The Harbour Lights Chamber Orchestra and Choir',
            'Songs for the Night Watch: Collected Recordings, Volume Two (Anniversary Edition)', 222000, long_id, '')
        world.art.missing.add(f'apple_music:{long_id}')
        world.apple_bridge.play(long_id)
        world.publish()
        win.refresh_queue()
        for wh in (NORMAL, MINIMUM):
            at(wh)
            win.show_page('now')
            shot.save(win, f'19-now-long-title-no-cover-{_tag(wh)}', 'now',
                      'Now with a very long invented title, artist and album and no cover.', settle=1.6)

        # 20 The error dialog, for an invented error code.
        from spindle.gui.support import CrashDialog, CrashHandler
        handler = CrashHandler(window=lambda: win)
        crash = win.style_dialog(CrashDialog('KeyError@spindle.gui.studio:refresh:412', fatal=False,
                                             copy_text=handler.safe_text, save_bundle=handler.save_bundle, parent=win))
        crash.show()
        shot.save(crash, '20-error-dialog', 'dialog/error',
                  'The error dialog for an invented error code: copy safe diagnostics, save a bundle, keep open or quit.',
                  settle=0.6)
        crash.close()
        handler.deleteLater()

        shot.write()
        sim.shutdown(world)
    finally:
        _remove(folder)


def part_contrast(out: Path) -> None:
    folder = _isolate(True)
    import provider_preview
    (folder / provider_preview.MARKER).write_text(provider_preview.MARKER_TEXT, encoding='utf-8')
    try:
        app = _app()
        shot = Shooter(app, out, 'contrast')
        sim, world, win = _preview_world(folder)
        win.show()
        win.resize(*NORMAL)
        for page in ('now', 'studio', 'settings'):
            win.show_page(page)
            shot.save(win, f'18-high-contrast-{page}-{_tag(NORMAL)}', f'{page} (high contrast)',
                      f'{page.capitalize()} with SPINDLE_HIGH_CONTRAST=1 (the contrast theme, forced).', settle=1.4)
        shot.write()
        sim.shutdown(world)
    finally:
        _remove(folder)


def part_points(out: Path) -> None:
    """Apple Music requests, some paid with invented Channel Points, and every case Studio's
    attention section shows. The ledger is written directly; no Twitch call is ever made."""
    folder = _isolate(False)
    try:
        import types
        app = _app()
        shot = Shooter(app, out, 'points')
        from spindle.channel_points import MANAGE_SCOPE, Redemption, RedemptionLedger
        from spindle.gui.prefs import UiPrefs
        from spindle.models import Track
        from spindle.queue_store import QueueStore
        from spindle.settings import Settings, data_dir
        Settings(native_queue_enabled=True, background_delivery_alpha=True, twitch_client_id='sample',
                 channel_points_enabled=True, channel_points_reward_id='reward-1',
                 channel_points_reward_title='Request a song', channel_points_reward_managed=True,
                 channel_points_auto_refund=False).save()
        UiPrefs(artwork_notice_seen=True, reduce_motion='off', animated_artwork=False).save()
        store = QueueStore(data_dir() / 'requests.db')
        ledger = RedemptionLedger(store)
        n = [0]

        def song(title, artist, album, ms=200000):
            n[0] += 1
            return Track(title, artist, album, ms, str(300 + n[0]), url=f'https://music.apple.com/us/song/x/{300 + n[0]}')

        def paid(track, rid, who, managed=True):
            item = Redemption('b-1', 'reward-1' if managed else 'reward-other', rid, managed=managed, user_id=f'u-{who}',
                              user_name=who, user_input=f'{track.title} {track.artist}', cost=500,
                              points='awaiting' if managed else 'external', client_id='client-id' if managed else '',
                              reward_title='Request a song' if managed else 'Song of your choice')
            ledger.receive(item)
            with store.admission_hook(ledger.admission_hook(item.key)):
                return store.add(track, f'u-{who}', who, cooldown_seconds=0)[0]

        def free(track, who):
            return store.add(track, f'u-{who}', who, cooldown_seconds=0)[0]

        first = free(song('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000), 'night_owl_gg')
        store.mark_queued(first)
        selected = paid(song('Paper Comets', 'Juniper Vale', 'Night Kites', 198000), 'r-a', 'lofi_luna')
        free(song('Glasshouse (feat. Ren Aoki)', 'Sola Park', 'Glasshouse', 177000), 'pixelfox')
        free(song('Northbound in July', 'Hollis & The Quiet', 'Northbound', 231000), 'driftwood_k')
        # Refunded: removed before Spindle sent it, the points went back (Twitch's answer is invented).
        refunded = paid(song('Undertow (Live)', 'Mara Lindqvist', 'Live at the Pier', 312000), 'r-e', 'harbourlight')
        store.change(refunded, 'removed')
        ledger.reconcile(auto_refund=True)              # r-e: refund_pending
        ledger.settle(('b-1', 'reward-1', 'r-e'), 'CANCELED', 'Points returned.')
        # Manual review: marked played, never confirmed in Playing Next.
        review = paid(song('Velvet Interstate', 'The Night Ferries', 'Coastline Motels', 245000), 'r-b', 'tank_mom')
        store.owner_mark_played(review)
        # Held refund: the request was refused (no song matched); automatic refunds are off.
        ledger.receive(Redemption('b-1', 'reward-1', 'r-c', managed=True, user_id='u-marlowe', user_name='marlowe',
                                  user_input='zzzz unknown tune', cost=500, client_id='client-id',
                                  reward_title='Request a song'))
        ledger.refuse(('b-1', 'reward-1', 'r-c'), 'No Apple Music song matched that request.')
        # External: another app's reward, refused; only the streamer can refund it in Twitch.
        ledger.receive(Redemption('b-1', 'reward-other', 'r-d', managed=False, user_id='u-quietfox',
                                  user_name='quietfox', user_input='something loud please', cost=300,
                                  points='external', reward_title='Song of your choice'))
        ledger.refuse(('b-1', 'reward-other', 'r-d'), 'The request was empty after the song text was read.')
        ledger.reconcile(auto_refund=False)             # r-b: manual review, r-c: refund held
        states = sorted((r.redemption_id, r.points) for r in ledger.select())
        print('ledger:', states, flush=True)
        store.close()

        from spindle import ui
        window = ui.SpindleWindow(start_services=False)
        p = window.points
        p.client_id, p.granted_scopes = 'client-id', {MANAGE_SCOPE}
        p.session_started('b-1')
        window.twitch = types.SimpleNamespace(running=True, rewards=p, user_id='b-1', user_name='streamer',
                                              stop=lambda: None, granted_scopes={MANAGE_SCOPE})
        window.twitch_state = 'connected'
        window.twitch_connected_at = time.monotonic() - 41 * 60
        window.refresh_queue()
        window.show()
        shot.pump(1.2)

        def studio(wh):
            window.resize(*wh)
            shot.pump(0.3)
            window.show_studio_tab('next')
            shot.pump(0.4)
            window.points_feed.reload()
            shot.pump(0.2)
            window.studio_page.select_request(selected)
            shot.pump(0.3)

        studio(NORMAL)
        shot.save(window, f'05-studio-inspector-points-{_tag(NORMAL)}', 'studio',
                  'Studio queue, a paid request selected; the Inspector shows its points line.')
        attention = window.studio_page.points_attention
        attention.expand()
        shot.save(window, f'06-studio-points-attention-{_tag(NORMAL)}', 'studio/points-attention',
                  'Studio, Channel Points attention open: refund held, another app\'s reward (external), manual review.')
        window.show_studio_tab('removed')
        shot.pump(0.4)
        window.studio_page.select_request(refunded)
        shot.save(window, f'06b-studio-refunded-inspector-{_tag(NORMAL)}', 'studio/removed',
                  'Studio, Removed: the refunded request selected; the Inspector says the points were returned.')
        attention.collapse() if hasattr(attention, 'collapse') else None
        studio(MINIMUM)
        shot.save(window, f'07-studio-{_tag(MINIMUM)}', 'studio',
                  'Studio at the minimum window size, a paid request selected.')
        attention.expand()
        shot.save(window, f'07b-studio-points-attention-{_tag(MINIMUM)}', 'studio/points-attention',
                  'Studio at the minimum window size with the Channel Points attention section open.')
        shot.write()
        window.twitch = None
        window.session.shutdown()
        window.thumbs.stop()
        window.history.close()
        window.store.close()
    finally:
        _remove(folder)


def part_spotify(out: Path) -> None:
    """Spotify active over tools/spotify_sim.py (invented songs, generated covers, no Spotify
    content); the window stays neutral and a request is accepted by Spotify."""
    folder = _isolate(False)
    try:
        import threading
        app = _app()
        shot = Shooter(app, out, 'spotify')
        import spotify_sim
        spotify_sim.refuse_if_frozen()
        from spindle import ui
        from spindle.catalog import CatalogError
        from spindle.gui.prefs import UiPrefs
        from spindle.media_monitor import PlaybackMonitor
        from spindle.native_queue import Delivery
        from spindle.providers.session import ProviderSession
        UiPrefs(artwork_notice_seen=True, reduce_motion='off', animated_artwork=False).save()
        api = spotify_sim.FakeSpotifyAPI()
        accounts = []

        def make_account(client_id, on_change):
            acct, _ = spotify_sim.account(api=api, client_id=client_id, on_change=on_change)
            accounts.append(acct)
            return acct

        class AppleCatalog:             # never Apple's catalog
            def best(self, query, prefer_clean=False):
                raise CatalogError('I could not find that song.')

            def is_link(self, text):
                return False

        class AppleBridge:              # never the Apple Music app
            background_alpha = False
            allow_focus_handoff = False
            protect_foreground = True

            def enqueue(self, track, first_request=False):
                return Delivery(False, 'Not used in this render.')

            def check_present(self, track):
                return Delivery(False, 'Not used in this render.')

            def shutdown(self):
                pass

        class SilentApple:
            async def run(self):
                pass

            def stop(self):
                pass

        bridge = AppleBridge()

        class Services:
            spotify_account_factory = staticmethod(make_account)
            native_queue = bridge
            apple_session = ProviderSession.apple(AppleCatalog(), bridge)
            make_monitor = staticmethod(lambda on_track, on_status, on_details=None: PlaybackMonitor(
                on_track, on_status, on_details, apple=SilentApple()))
            network = False
            twitch = False

        window = ui.SpindleWindow(start_services=False, services=Services())
        window.settings.native_queue_enabled = True
        window.settings.cooldown_seconds = 0
        window.twitch_state = 'connected'
        window.twitch_connected_at = time.monotonic() - 25 * 60
        window.show()
        music = window.music
        music.set_client_id('0123456789abcdef0123456789abcdef')         # invented
        accounts[-1]._sign_in(threading.Event())
        ok, why = music.switch_to('spotify')
        if not ok:
            raise SystemExit(f'Spotify could not be set up on the simulator: {why}')
        shot.pump(0.5)
        tracks = list(api.tracks)
        api.play(tracks[1])                                             # Glass Harbour, Mira Vale (invented)
        for viewer, text in (('quietfox', '!sr Static Bloom North Arcade'), ('marlowe', '!sr Slow Orbit Juniper'),
                             ('harbourlight', '!sr Lighthouse Radio Oro Lane')):
            window.on_status(f'Received from @{viewer}: {text}')
            reply = window.engine.handle(viewer, viewer, text)
            window.on_status(f'Replied to @{viewer}: {reply}')
        window.auto_queue.run_once()                                    # the first request: accepted by Spotify
        session = window.runtime.session
        window.monitor.poll_once(session)
        window.refresh_queue()
        shot.pump(1.0)
        window.monitor.poll_once(session)                               # the cover, once the simulator gave it
        for wh in (NORMAL, MINIMUM):
            window.resize(*wh)
            window.show_page('now')
            shot.save(window, f'03-now-spotify-neutral-{_tag(wh)}', 'now',
                      'Now with Spotify active over the local simulator: neutral look, a request accepted by '
                      'Spotify. Invented songs and generated covers, no Spotify data.', settle=1.6)
        shot.write()
        window.monitor.stop()
        window.auto_queue.stop()
        window.session.shutdown()
        window.thumbs.stop()
        window.history.close()
        window.store.close()
    finally:
        _remove(folder)


def part_render_ui(args: list) -> None:
    """tools/render_ui.py, unchanged, after the in-memory keyring and the network refusal are in place
    (render_ui.py sets its own throwaway LOCALAPPDATA before importing Spindle)."""
    import runpy
    for path in (str(ROOT), str(TOOLS)):
        if path not in sys.path:
            sys.path.insert(0, path)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['SPINDLE_HIGH_CONTRAST'] = '0'
    _memory_keyring()
    _no_network()
    holder = os.environ.get('SPINDLE_EVIDENCE_TMP', '')
    if holder:
        tempfile.tempdir = holder       # render_ui.py's throwaway profile goes here; the parent deletes it
    sys.argv = [str(TOOLS / 'render_ui.py'), *args]
    runpy.run_path(str(TOOLS / 'render_ui.py'), run_name='__main__')


CHILDREN = {'first-run': part_first_run, 'preview': part_preview, 'points': part_points, 'spotify': part_spotify,
            'contrast': part_contrast}


# ------------------------------------------------------------------------------------- the parent

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _git(*args) -> str:
    try:
        return subprocess.run(['git', *args], cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ''


def _child(argv, env_extra=None):
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONIOENCODING='utf-8')
    env.pop('QT_SCALE_FACTOR', None)
    env.update(env_extra or {})
    subprocess.run([sys.executable, str(Path(__file__).resolve()), *argv], env=env, check=True, cwd=str(ROOT))


def _after_render(out: Path) -> list:
    """render_ui.py with the before renders' arguments; the strip is added below each window."""
    entries = []
    from PySide6.QtGui import QImage
    for folder, args in AFTER_RENDERS:
        target = out / 'after-render' / folder
        target.mkdir(parents=True, exist_ok=True)
        holder = Path(tempfile.mkdtemp(prefix='spindle-s2-render-'))
        try:
            _child(['--render-ui', '--', str(target), *args], {'SPINDLE_EVIDENCE_TMP': str(holder)})
        finally:
            _remove(holder)             # the child has exited, so its database handles are closed
        for path in sorted(target.glob('*.png')):
            image = QImage(str(path))
            if image.height() and not path.stem.endswith('-labelled'):
                Shooter.labelled(image).save(str(path), 'PNG')
                view = path.stem.split('-', 1)[1].split('@')[0]
                entries.append({'file': f'after-render/{folder}/{path.name}', 'view': view, 'part': 'after-render',
                                'shows': f'tools/render_ui.py {" ".join(a if a else repr(a) for a in args)}: the same '
                                         'invented data and size as the "before" render of the same name.',
                                'logical_size': [image.width(), image.height()], 'device_pixel_ratio': 1.0,
                                'physical_px': [image.width(), image.height()],
                                'label_strip_px': Shooter.strip_height(image.width())})
    return entries


def _sheet_sections(out: Path, entries: list, before: Path | None) -> list:
    """What the contact sheet shows: every capture, the before/after pairs, and one DPI sample."""
    caps = [(out / e['file'], e['file'], f"{e['logical_size'][0]}x{e['logical_size'][1]} · {e['view']}")
            for e in entries if e['part'] not in ('after-render', 'dpi')]
    sections = [('Captures (this commit)', 5, caps)]
    if before is not None:
        pairs = []
        for e in entries:
            if e['part'] != 'after-render':
                continue
            rel = Path(e['file']).relative_to('after-render')
            old = before / rel
            if old.is_file():
                pairs.append((old, f'BEFORE {rel.as_posix()}', 'lead render, earlier commit (unlabelled original)'))
                pairs.append((out / e['file'], f'AFTER {rel.as_posix()}', 'this commit, same arguments and data'))
        if pairs:
            sections.append(('Before / after: tools/render_ui.py, same invented data and size', 4, pairs))
    dpi = [e for e in entries if e['part'] == 'dpi' and 'long-missing-art-1100x700-now' in e['file']]
    if dpi:
        sections.append(('Simulated scaling (dpi/): long title, no cover, 1100x700 logical, Now', 4,
                         [(out / e['file'], e['file'], f"{e['physical_px'][0]}x{e['physical_px'][1]} physical px, "
                                                       f"DPR {e['device_pixel_ratio']}") for e in dpi]))
    return sections


def _contact_sheet(out: Path, sections: list, commit: str) -> Path:
    """One PNG of thumbnails with captions, drawn with QImage and QPainter."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    width_cols, pad, caption, heading = 5, 18, 46, 40
    thumb5 = 340
    width = width_cols * thumb5 + (width_cols + 1) * pad
    laid = []                       # (heading, [(rows of (image, name, line), row height)], thumb width)
    height = 96
    for title, cols, items in sections:
        thumb_w = (width - (cols + 1) * pad) // cols
        rows = []
        for i in range(0, len(items), cols):
            row = []
            for path, name, line in items[i:i + cols]:
                img = QImage(str(path))
                if img.isNull():
                    continue
                if img.width() > thumb_w:
                    img = img.scaledToWidth(thumb_w, Qt.TransformationMode.SmoothTransformation)
                row.append((img, name, line))
            if row:
                rows.append((row, max(img.height() for img, _, _ in row)))
        laid.append((title, rows, thumb_w))
        height += heading + sum(h + caption + pad for _, h in rows)
    height += pad
    sheet = QImage(width, height, QImage.Format.Format_RGB32)
    sheet.fill(QColor('#141318'))
    p = QPainter(sheet)
    title_font = QFont('Segoe UI')
    title_font.setPixelSize(22)
    title_font.setBold(True)
    head_font = QFont('Segoe UI')
    head_font.setPixelSize(16)
    head_font.setBold(True)
    small = QFont('Segoe UI')
    small.setPixelSize(12)
    p.setPen(QColor('#F4EFE6'))
    p.setFont(title_font)
    p.drawText(QRect(pad, 14, width - 2 * pad, 32), Qt.AlignmentFlag.AlignLeft, 'Spindle v1.0.0 Stage 2 — UI evidence')
    p.setFont(small)
    p.setPen(QColor('#E0AE8D'))
    p.drawText(QRect(pad, 50, width - 2 * pad, 40), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
               f'{LABEL}  Source commit {commit[:12]}. Thumbnails only: the full-size PNGs and manifest.json (sizes, '
               'scale, capture mechanism, sha256) are in the same folder. Simulated scaling is not physical-display '
               'evidence.')
    y = 96
    for title, rows, thumb_w in laid:
        p.setPen(QColor('#F4EFE6'))
        p.setFont(head_font)
        p.drawText(QRect(pad, y + 8, width - 2 * pad, 26), Qt.AlignmentFlag.AlignLeft, title)
        y += heading
        for row, h in rows:
            x = pad
            for img, name, line in row:
                p.drawImage(x, y, img)
                p.setFont(small)
                p.setPen(QColor('#E0AE8D'))
                p.drawText(QRect(x, y + h + 4, thumb_w, 16), Qt.AlignmentFlag.AlignLeft,
                           p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, thumb_w))
                p.setPen(QColor('#F4EFE6'))
                p.drawText(QRect(x, y + h + 20, thumb_w, 26), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
                           line)
                x += thumb_w + pad
            y += h + caption + pad
    p.end()
    path = out / 'contact-sheet.png'
    sheet.save(str(path), 'PNG')
    return path


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if '--render-ui' in argv:
        rest = argv[argv.index('--') + 1:]
        part_render_ui(rest)
        return 0
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('out')
    ap.add_argument('--part', default='', help=argparse.SUPPRESS)
    ap.add_argument('--only', default='', help='comma-separated parts to render (default: all)')
    ap.add_argument('--skip-dpi', action='store_true', help='do not run tools/stage2_dpi.py into dpi/')
    ap.add_argument('--skip-after-render', action='store_true', help='do not run tools/render_ui.py into after-render/')
    ap.add_argument('--before', default='', help='a folder of earlier render_ui.py renders (normal/, min/, empty/) to '
                                                  'pair with after-render/ on the contact sheet')
    args = ap.parse_args(argv)
    if getattr(sys, 'frozen', False):
        raise SystemExit('The evidence renderer never runs in a packaged build.')
    out = Path(args.out).resolve()
    if args.part:
        CHILDREN[args.part](out)
        return 0
    if out == ROOT or ROOT in out.parents:
        raise SystemExit('Write the evidence outside the repository.')
    out.mkdir(parents=True, exist_ok=True)
    parts = [p for p in (args.only.split(',') if args.only else PARTS) if p]
    for part in parts:
        if part not in CHILDREN:
            raise SystemExit(f'Unknown part {part!r}; parts: {", ".join(PARTS)}')
        _child([str(out), '--part', part])

    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(['spindle-stage2-evidence'])  # noqa: F841 (fonts, QImage)
    entries = []
    for part in parts:              # only what this run rendered (an earlier run's lists are not trusted)
        part_file = out / f'_part-{part}.json'
        entries += json.loads(part_file.read_text(encoding='utf-8'))
        part_file.unlink()
    if not args.skip_after_render:
        entries += _after_render(out)
    if not args.skip_dpi:
        dpi = out / 'dpi'
        subprocess.run([sys.executable, str(TOOLS / 'stage2_dpi.py'), str(dpi)], check=True, cwd=str(ROOT),
                       env=dict(os.environ, SPINDLE_HIGH_CONTRAST='0'))
        for item in json.loads((dpi / 'manifest.json').read_text(encoding='utf-8'))['images']:
            entries.append({'file': f"dpi/{item['file']}", 'view': item['view'], 'part': 'dpi',
                            'shows': f"Simulated {int(item['scale'] * 100)} % scaling (QT_SCALE_FACTOR), "
                                     'tools/stage2_dpi.py.',
                            'logical_size': item['logical'], 'device_pixel_ratio': item['device_pixel_ratio'],
                            'physical_px': item['physical'], 'label_strip_px': None,
                            'label': item.get('label', '')})
    commit = _git('rev-parse', 'HEAD')
    dirty = bool(_git('status', '--porcelain', '--untracked-files=no'))
    for e in entries:
        path = out / e['file']
        e['capture_mechanism'] = MECHANISM
        e['source_commit'] = commit
        e['bytes'] = path.stat().st_size
        e['sha256'] = _sha256(path)
        e.setdefault('label', LABEL)
    before = Path(args.before).resolve() if args.before else None
    sheet = _contact_sheet(out, _sheet_sections(out, entries, before), commit)
    pairs = []
    if before is not None:
        for e in entries:
            if e['part'] == 'after-render':
                rel = Path(e['file']).relative_to('after-render')
                if (before / rel).is_file():
                    pairs.append({'after': e['file'], 'before': str(before / rel), 'before_sha256': _sha256(before / rel)})
    manifest = {
        'title': 'Spindle v1.0.0 Stage 2 UI evidence',
        'label': LABEL,
        'note': ('Offscreen Qt renders of the real Spindle window in throwaway profiles with invented songs, viewers, '
                 'rewards and covers; in-memory keyring; outbound network refused. Not captures of a physical display: '
                 'they say nothing about Windows scaling, high DPI, GPU composition or real-time motion. dpi/ simulates '
                 'scaling with QT_SCALE_FACTOR. The Spotify picture uses tools/spotify_sim.py (invented, no Spotify '
                 'data). The "before" renders this after-render/ folder matches were made by the lead from an earlier '
                 'commit with the same tools/render_ui.py arguments.'),
        'source_commit': commit,
        'source_tree_dirty': dirty,
        'generated': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'tool': 'tools/stage2_evidence.py',
        'qt_platform': 'offscreen',
        'contact_sheet': {'file': sheet.name, 'sha256': _sha256(sheet)},
        'before_after_pairs': pairs,
        'images': entries,
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding='utf-8')
    print(f'{len(entries)} images, manifest.json and {sheet.name} in {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
