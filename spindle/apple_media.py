"""Read-only official Apple Music playback detection using Windows GSMTC.

No claim of ability to modify Apple Music Up Next. No Windows focus stealing.
"""
import asyncio
from .models import Track

ARTIST_ALBUM_SEPARATORS = (' — ', ' – ')


def split_artist_album(artist: str, album: str) -> tuple[str, str]:
    """Undo Apple Music's "Artist — Album" artist field.

    Read live on Nov 23, 2026: Apple Music for Windows reports the artist to
    Windows as "Laufey — Bewitched: The Goddess Edition" and leaves the album
    empty, so a playing request never matched its exact artist. The text is
    split only when the album is empty, at the first spaced dash.
    """
    artist = artist or ''
    album = album or ''
    if album.strip():
        return artist, album
    for separator in ARTIST_ALBUM_SEPARATORS:
        if separator in artist:
            name, rest = artist.split(separator, 1)
            if name.strip() and rest.strip():
                return name.strip(), rest.strip()
    return artist, album


class AppleMusicMonitor:
    def __init__(self, on_track, on_status):
        self.on_track = on_track
        self.on_status = on_status
        self.running = False

    async def run(self):
        self.running = True
        try:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus
            )
        except ImportError:
            self.on_status('Windows media dependency unavailable. Install requirements on Windows.')
            return
        try:
            manager = await Manager.request_async()
        except Exception as exc:
            self.on_status(f'Windows media session unavailable: {exc}')
            return
        self.on_status('Watching Apple Music playback')
        previous = object()
        while self.running:
            current = None
            try:
                sessions = list(manager.get_sessions() or [])
                matches = [s for s in sessions if 'apple' in s.source_app_user_model_id.lower()
                           and 'music' in s.source_app_user_model_id.lower()]
                if matches:
                    session = matches[0]
                    props = await session.try_get_media_properties_async()
                    info = session.get_playback_info()
                    timeline = session.get_timeline_properties()
                    artist, album = split_artist_album(props.artist, props.album_title)
                    current = Track(
                        title=props.title or '', artist=artist, album=album,
                        duration_ms=(int(timeline.end_time.total_seconds() * 1000) if timeline else 0),
                        playing=bool(info and info.playback_status == PlaybackStatus.PLAYING),
                        source=session.source_app_user_model_id
                    )
                    if not current.title:
                        current = None
                if current != previous:
                    self.on_track(current)
                    previous = current
            except Exception as exc:
                self.on_status(f'Could not read Apple Music playback: {exc}')
            await asyncio.sleep(2)

    def stop(self):
        self.running = False
