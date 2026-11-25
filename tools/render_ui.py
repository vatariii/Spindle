"""Render Spindle's windows offscreen to PNG for review (no window is shown).

Uses a throwaway data folder with sample requests, so the streamer's real
settings, requests and caches are never read or changed.

    python tools/render_ui.py OUT_DIR [--cover PATH] [--mood NAME] [--scale 1.25] [--neutral]
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLE = [
    ('Paper Comets', 'Juniper Vale', 'Night Kites', 198000, 'lofi_luna'),
    ('Velvet Interstate', 'The Night Ferries', 'Coastline Motels', 245000, 'tank_mom'),
    ('Glasshouse (feat. Ren Aoki)', 'Sola Park', 'Glasshouse', 177000, 'pixelfox'),
    ('Northbound in July', 'Hollis & The Quiet', 'Northbound', 231000, 'local'),
    ('Undertow (Live)', 'Mara Lindqvist', 'Live at the Pier', 312000, 'driftwood_k'),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--cover', default='')
    ap.add_argument('--mood', default='sample')
    ap.add_argument('--title', default='Saltwater Hymn')
    ap.add_argument('--artist', default='Mira Okafor')
    ap.add_argument('--album', default='Low Tide Choir')
    ap.add_argument('--scale', default='1')
    ap.add_argument('--views', default='now,studio,activity,stats,settings,listen,mini,micro')
    ap.add_argument('--size', default='1440x900')
    ap.add_argument('--listen-size', default='1920x1080')
    ap.add_argument('--empty', action='store_true')
    ap.add_argument('--notice', action='store_true')
    ap.add_argument('--pref', action='append', default=[], help='ui preference, key=value')
    args = ap.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['QT_SCALE_FACTOR'] = args.scale
    data = tempfile.mkdtemp(prefix='spindle-render-')
    os.environ['LOCALAPPDATA'] = data
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle.gui import fonts, brand
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    from spindle.models import Track
    from spindle.queue_store import QueueStore
    from spindle.settings import Settings, data_dir
    from spindle.gui.prefs import UiPrefs

    Settings(native_queue_enabled=True, background_delivery_alpha=True, protect_foreground=True,
             twitch_client_id='sample').save()
    prefs = UiPrefs(artwork_notice_seen=not args.notice, reduce_motion='off')
    for item in args.pref:
        key, value = item.split('=', 1)
        setattr(prefs, key, {'true': True, 'false': False}.get(value.lower(), value))
    prefs.save()
    store = QueueStore(data_dir() / 'requests.db')
    current = Track(args.title, args.artist, args.album, 222000, '900', playing=True)
    if args.title:
        played = store.add(Track(args.title, args.artist, args.album, 222000, '900', url='https://music.apple.com/x/900'),
                           'night_owl_gg', 'night_owl_gg', cooldown_seconds=0)[0]
        store.mark_queued(played)
        store.change(played, 'played')
    if not args.empty:
        ids = []
        for n, (title, artist, album, ms, who) in enumerate(SAMPLE):
            t = Track(title, artist, album, ms, str(100 + n), url=f'https://music.apple.com/us/song/x/{100 + n}')
            ids.append(store.add(t, who, who, cooldown_seconds=0)[0])
        store.mark_queued(ids[0])
        token = store.claim(ids[4], 'uia2')
        store.mark_add_in_flight(ids[4], token, {})
        store.quarantine(ids[4], 'Playing Next could not be read after Play Next was sent, so Spindle stopped '
                                 'instead of risking a duplicate.')
        early = store.add(Track('Gold Leaf Summer', 'Ivy Marlowe', 'Gold Leaf', 205000, '200'), 'local', 'local',
                          cooldown_seconds=0)[0]
        store.change(early, 'played')
    store.close()

    from spindle import ui
    window = ui.SpindleWindow(start_services=False)
    from datetime import datetime, timedelta, timezone
    window.session_start = datetime.now(timezone.utc) - timedelta(hours=1)
    w, h = (int(v) for v in args.size.split('x'))
    window.resize(w, h)
    cover_bytes = Path(args.cover).read_bytes() if args.cover else None
    if cover_bytes is None:
        img = brand.icon_image(512, tile=True)
        buf = QByteArray()
        b = QBuffer(buf)
        b.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(b, 'PNG')
        cover_bytes = bytes(buf)
    if not args.empty:
        window.twitch_state = 'connected'
        window.twitch_connected_at = time.monotonic() - 41 * 60
        for line in ('Received from @lofi_luna: !sr paper comets juniper vale',
                     'Replied to @lofi_luna: Paper Comets is next in Apple Music.',
                     'Received from @tank_mom: !sr velvet interstate night ferries',
                     'Replied to @tank_mom: Velvet Interstate is in line, position 2.'):
            window.log(line)
        window.on_status('Request #2 is next in Apple Music. Play Next was confirmed.')
        window.on_status('Automatic queue request #6 pending; will retry without interrupting the active game. '
                         'Apple Music search did not show an exact match for this song, so nothing was added.')
    window.update_track(current if args.title else None)
    if args.title:
        window.update_details({'key': (current.title, current.artist, current.album), 'thumbnail': cover_bytes,
                               'album_artist': '', 'position_ms': 87000, 'duration_ms': 222000,
                               'updated': time.time(), 'playing': True})
    window.refresh_queue()
    window.show()

    def settle(ms=1700):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    settle(2200)
    shots = []
    for name in args.views.split(','):
        if name in window.pages:
            window.show_page(name)
            settle(500)
            target = window
        elif name == 'listen':
            window.open_listen()
            window.listen_window.setGeometry(0, 0, *(int(v) for v in args.listen_size.split('x')))
            settle(900)
            target = window.listen_window
        elif name in ('mini', 'micro'):
            (window.open_mini if name == 'mini' else window.open_micro)()
            settle(900)
            target = window.mini_window if name == 'mini' else window.micro_window
        else:
            continue
        image = target.grab().toImage()
        path = out / f'{args.mood}-{name}@{args.scale}x.png'
        image.save(str(path))
        shots.append(path)
        if name in ('mini', 'micro', 'listen'):
            target.hide()
            window.show()
            settle(200)
    print('\n'.join(str(s) for s in shots))
    window.close()


if __name__ == '__main__':
    main()
