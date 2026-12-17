"""Render Spindle's pages and its Listen, mini and micro windows at simulated Windows scaling.

    python tools/stage2_dpi.py OUT_DIR [--scales 1,1.25,1.5,2] [--sizes 1100x700,1440x900,1920x1080]

Each scale runs in its own process (QT_SCALE_FACTOR is read once, when Qt starts), offscreen, in
a throwaway data folder with invented songs and viewers: the streamer's real settings, requests,
caches and Credential Manager are never read or changed, and nothing touches the network.

Every image is labelled "SYNTHETIC offscreen, simulated scale" in a band added below the window
(the window's own pixels are unchanged above it). manifest.json records, per image, the logical
window size, the physical pixel size actually rendered and the scale. Two variants: 'sample' (a
cover, ordinary titles) and 'long-missing-art' (very long title and artist, no cover). Offscreen
rendering simulates scaling: it is not evidence of how a physical screen at that scale looks.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ('now', 'studio', 'activity', 'stats', 'settings')
SAMPLE = [
    ('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, 'lofi_luna'),
    ('Velvet Interstate', 'The Night Ferries', 'Coastline Motels', 245000, 'tank_mom'),
    ('Glasshouse (feat. Ren Aoki)', 'Sola Park', 'Glasshouse', 177000, 'pixelfox'),
    ('Undertow (Live)', 'Mara Lindqvist', 'Live at the Pier', 312000, 'driftwood_k'),
]
VARIANTS = {
    'sample': ('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', True),
    'long-missing-art': ('The Lighthouse Keeper Who Counted Every Wave Until the Morning Ferry Came Home (Extended)',
                         'Ada Whitlock, Benedikt Sørensen & The Harbour Lights Chamber Orchestra and Choir',
                         'Songs for the Night Watch: Collected Recordings, Volume Two (Anniversary Edition)', False),
}


def _label(image, text):
    """The rendered window, unchanged, with a labelled band below it."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from PySide6.QtGui import QFontMetrics
    dpr = image.devicePixelRatio()
    font = QFont('Segoe UI')
    font.setPixelSize(int(13 * dpr))
    flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap
    width = image.width() - int(16 * dpr)
    # The band grows to the wrapped label: a narrow window (mini, micro) gets two or three lines.
    needed = QFontMetrics(font).boundingRect(QRect(0, 0, width, 10000), flags, text).height()
    band = max(int(26 * dpr), needed + int(10 * dpr))
    out = QImage(image.width(), image.height() + band, QImage.Format.Format_ARGB32)
    out.fill(QColor(20, 19, 24))
    p = QPainter(out)
    p.drawImage(0, 0, image)
    p.setPen(QColor(244, 239, 230))
    p.setFont(font)
    p.drawText(QRect(int(8 * dpr), image.height(), width, band), flags, text)
    p.end()
    return out


def child(out: Path, scale: str, sizes, variants):
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ.setdefault('SPINDLE_HIGH_CONTRAST', '0')     # the ordinary look unless asked (set 1 for a contrast theme)
    data = tempfile.mkdtemp(prefix='spindle-dpi-')
    os.environ['LOCALAPPDATA'] = data
    sys.path.insert(0, str(ROOT))
    import keyring
    import keyring.backend

    class Memory(keyring.backend.KeyringBackend):     # never Windows Credential Manager
        priority = 1
        items = {}

        def get_password(self, service, username):
            return self.items.get((service, username))

        def set_password(self, service, username, password):
            self.items[(service, username)] = password

        def delete_password(self, service, username):
            self.items.pop((service, username), None)
    keyring.set_keyring(Memory())

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle.gui import brand, fonts
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    from spindle.models import Track
    from spindle.queue_store import QueueStore
    from spindle.settings import Settings, data_dir
    from spindle.gui.prefs import UiPrefs

    Settings(native_queue_enabled=True, background_delivery_alpha=True, protect_foreground=True,
             twitch_client_id='sample').save()
    UiPrefs(artwork_notice_seen=True, reduce_motion='on', animated_artwork=False).save()
    store = QueueStore(data_dir() / 'requests.db')
    ids = []
    for n, (title, artist, album, ms, who) in enumerate(SAMPLE):
        t = Track(title, artist, album, ms, str(100 + n), url=f'https://music.apple.com/us/song/x/{100 + n}')
        ids.append(store.add(t, who, who, cooldown_seconds=0)[0])
    store.mark_queued(ids[0])
    token = store.claim(ids[3], 'uia2')
    store.mark_add_in_flight(ids[3], token, {})
    store.quarantine(ids[3], 'Playing Next could not be read after Play Next was sent, so Spindle stopped '
                             'instead of risking a duplicate.')
    store.close()

    from spindle import ui

    class Services:
        network = False
        twitch = False
    window = ui.SpindleWindow(start_services=False, services=Services())
    window.twitch_state = 'connected'
    window.twitch_connected_at = time.monotonic() - 30 * 60
    img = brand.icon_image(512, tile=True)
    buf = QByteArray()
    b = QBuffer(buf)
    b.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(b, 'PNG')
    cover = bytes(buf)

    def settle(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    entries = []

    def shoot(widget, name, logical):
        image = widget.grab().toImage()
        dpr = image.devicePixelRatio()
        label = (f'SYNTHETIC offscreen, simulated scale {scale} ({int(float(scale) * 100)} %) | '
                 f'{logical[0]}x{logical[1]} logical, {image.width()}x{image.height()} physical | {name}')
        path = out / f'{name}@{scale}x.png'
        _label(image, label).save(str(path))
        entries.append({'file': path.name, 'scale': float(scale), 'view': name.split('-')[-1],
                        'logical': list(logical), 'physical': [image.width(), image.height()],
                        'device_pixel_ratio': dpr, 'label': 'SYNTHETIC offscreen, simulated scale'})

    for n, variant in enumerate(variants):
        title, artist, album, with_cover = VARIANTS[variant]
        song_id = str(900 + n)
        played = window.store.add(Track(title, artist, album, 222000, song_id,
                                        url=f'https://music.apple.com/us/song/x/{song_id}'),
                                  'night_owl_gg', 'night_owl_gg', cooldown_seconds=0)[0]
        window.store.mark_queued(played)
        window.store.change(played, 'played')
        current = Track(title, artist, album, 222000, song_id, playing=True)
        window.update_track(current)
        window.update_details({'key': (title, artist, album), 'thumbnail': cover if with_cover else None,
                               'album_artist': '', 'position_ms': 87000, 'duration_ms': 222000,
                               'updated': time.time(), 'playing': True})
        if not with_cover:
            window.session.give_up_still()
        window.refresh_queue()
        for size in sizes:
            w, h = size
            window.show_dashboard()
            window.resize(w, h)
            settle(0.4)
            for page in PAGES:
                window.show_page(page)
                settle(0.3)
                shoot(window, f'{variant}-{w}x{h}-{page}', (window.width(), window.height()))
            window.open_listen()
            window.listen_window.setGeometry(0, 0, w, h)
            settle(0.4)
            shoot(window.listen_window, f'{variant}-{w}x{h}-listen',
                  (window.listen_window.width(), window.listen_window.height()))
            window.listen_window.close()
            settle(0.1)
        for name, opener in (('mini', window.open_mini), ('micro', window.open_micro)):
            opener()
            settle(0.4)
            target = window.mini_window if name == 'mini' else window.micro_window
            shoot(target, f'{variant}-{name}', (target.width(), target.height()))
        window.show_dashboard()
        settle(0.2)
    (out / f'manifest-{scale}.json').write_text(json.dumps(entries, indent=1), encoding='utf-8')
    window.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('out')
    ap.add_argument('--scales', default='1,1.25,1.5,2')
    ap.add_argument('--sizes', default='1100x700,1440x900,1920x1080')
    ap.add_argument('--variants', default=','.join(VARIANTS))
    ap.add_argument('--child-scale', default='')
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sizes = [tuple(int(v) for v in s.split('x')) for s in args.sizes.split(',')]
    variants = [v for v in args.variants.split(',') if v in VARIANTS]
    if args.child_scale:
        child(out, args.child_scale, sizes, variants)
        return
    manifest = {'note': 'SYNTHETIC offscreen renders with simulated Windows scaling (QT_SCALE_FACTOR). '
                        'Invented songs and viewers. Not physical-display evidence.',
                'images': []}
    for scale in args.scales.split(','):
        env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM='offscreen')
        subprocess.run([sys.executable, str(Path(__file__).resolve()), str(out), '--sizes', args.sizes,
                        '--variants', ','.join(variants), '--child-scale', scale], env=env, check=True, cwd=str(ROOT))
        part = out / f'manifest-{scale}.json'
        manifest['images'] += json.loads(part.read_text(encoding='utf-8'))
        part.unlink()
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    print(f'{len(manifest["images"])} images and manifest.json in {out}')


if __name__ == '__main__':
    main()
