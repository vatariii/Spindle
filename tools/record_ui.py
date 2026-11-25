"""Record a short clip of a Spindle view, rendered offscreen in real time (no window is shown).

Frames are grabbed from the offscreen window as fast as they can be painted
and encoded with ffmpeg at the measured rate, so motion plays at real speed.
Uses a throwaway data folder and local covers/videos; no network.

    python tools/record_ui.py OUT.mp4 --media DIR --view listen --cover sos.jpg --video DIR/artwork.mp4
        [--title ... --artist ... --album ...] [--seconds 12] [--size 1280x720] [--src DIR]
        [--then-cover eternal.jpg --then-video ... --then-title ...]   (a song change half way)
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


MAX_FPS = 30


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--media', required=True)
    ap.add_argument('--src', default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument('--view', default='listen', choices=('listen', 'now', 'mini', 'micro'))
    ap.add_argument('--cover', required=True)
    ap.add_argument('--video', default='')
    ap.add_argument('--title', default='Kill Bill')
    ap.add_argument('--artist', default='SZA')
    ap.add_argument('--album', default='SOS')
    ap.add_argument('--then-cover', default='')
    ap.add_argument('--then-video', default='')
    ap.add_argument('--then-title', default='')
    ap.add_argument('--then-artist', default='')
    ap.add_argument('--then-album', default='')
    ap.add_argument('--seconds', type=float, default=12)
    ap.add_argument('--size', default='1280x720')
    ap.add_argument('--pref', action='append', default=[])
    args = ap.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['SPINDLE_SOFTWARE_MOTION'] = '1'    # offscreen has no GPU layer: render the same motion in software
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
    os.environ['LOCALAPPDATA'] = tempfile.mkdtemp(prefix='spindle-rec-')
    sys.path.insert(0, args.src)
    media = Path(args.media)
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from spindle import ui
    from spindle.gui import fonts
    from spindle.gui.prefs import UiPrefs
    from spindle.models import Track
    from spindle.motion.remote import Outcome
    prefs = UiPrefs(artwork_notice_seen=True, reduce_motion='off')
    for item in args.pref:
        key, value = item.split('=', 1)
        if hasattr(prefs, key):
            setattr(prefs, key, value)
    prefs.save()
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    window = ui.SpindleWindow(**({'start_services': False} if 'start_services' in
                                 ui.SpindleWindow.__init__.__code__.co_varnames else {}))
    window.thumbs.enabled = False
    videos = {args.album: args.video, args.then_album: args.then_video}

    class LocalLookups:
        def request(self, serial, query):
            video = videos.get(query.album)
            window.session._resolved.emit(serial, query, Outcome(Path(video), 'index') if video else Outcome(None, 'none'))

        def forget(self):
            pass

        def stop(self, timeout=0):
            pass
    window.session._ensure_resolver = lambda: LocalLookups()
    for n, (t, a) in enumerate((('Paper Comets', 'Juniper Vale'), ('Velvet Interstate', 'The Night Ferries'))):
        window.store.add(Track(t, a, 'Record', 200000, str(500 + n), url=f'https://music.apple.com/x/{n}'),
                         f'v{n}', f'viewer{n}', cooldown_seconds=0)
    window.refresh_queue()
    width, height = (int(v) for v in args.size.split('x'))
    window.resize(1440, 900)
    window.show()

    def play(title, artist, album, cover):
        track = Track(title, artist, album, 200000, playing=True)
        window.update_track(track)
        window.update_details({'key': (track.title, track.artist, track.album),
                               'thumbnail': (media / 'covers' / cover).read_bytes(), 'album_artist': '',
                               'position_ms': 61000, 'duration_ms': 200000, 'updated': time.time(), 'playing': True})

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            time.sleep(0.002)

    play(args.title, args.artist, args.album, args.cover)
    if args.view == 'listen':
        window.open_listen()
        target = window.listen_window
        target.setGeometry(0, 0, width, height)
    elif args.view == 'mini':
        window.open_mini()
        target = window.mini_window
    elif args.view == 'micro':
        window.open_micro()
        target = window.micro_window
    else:
        window.resize(width, height)
        target = window
    pump(3.0)
    frames_dir = Path(tempfile.mkdtemp(prefix='spindle-frames-'))
    start = time.monotonic()
    count = 0
    switched = False
    while time.monotonic() - start < args.seconds:
        if args.then_cover and not switched and time.monotonic() - start >= args.seconds / 3:
            play(args.then_title or args.title, args.then_artist or args.artist, args.then_album or args.album,
                 args.then_cover)
            switched = True
        app.processEvents()
        # JPEG frames: PNG compression of a 1280 x 720 frame took longer than drawing it and
        # held recordings to about 3 fps.
        target.grab().toImage().save(str(frames_dir / f'f{count:05d}.jpg'), 'JPG', 93)
        count += 1
        while time.monotonic() < start + count / MAX_FPS:     # small windows grab far faster than 30 fps
            app.processEvents()
            time.sleep(0.002)
    fps = count / (time.monotonic() - start)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-framerate', f'{fps:.3f}',
                    '-i', str(frames_dir / 'f%05d.jpg'), '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', '-movflags', '+faststart', str(out)],
                   check=True)
    shutil.rmtree(frames_dir, ignore_errors=True)
    print(f'{out}  {count} frames at {fps:.1f} fps over {args.seconds:.0f} s')
    os._exit(0)


if __name__ == '__main__':
    main()
