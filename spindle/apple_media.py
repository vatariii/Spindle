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


MAX_THUMBNAIL_BYTES = 8 * 1024 * 1024
THUMBNAIL_TRIES = 3
THUMBNAIL_TIMEOUT = 3.0     # seconds; a stalled read must never hold up song detection


async def read_thumbnail(props) -> bytes | None:
    """Read the session's cover image (bounded in size and time). Read-only; never raises."""
    try:
        return await asyncio.wait_for(_read_thumbnail(props), THUMBNAIL_TIMEOUT)
    except Exception:       # includes the timeout
        return None


async def _read_thumbnail(props) -> bytes | None:
    try:
        if not props.thumbnail:
            return None
        from winsdk.windows.storage.streams import Buffer, InputStreamOptions
        stream = await props.thumbnail.open_read_async()
        size = int(stream.size)
        if size <= 0 or size > MAX_THUMBNAIL_BYTES:
            return None
        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        return bytes(memoryview(buf))[:buf.length] or None
    except Exception:
        return None


class AppleMusicMonitor:
    def __init__(self, on_track, on_status, on_details=None):
        self.on_track = on_track
        self.on_status = on_status
        # Optional, presentation only: playback position and the cover image.
        # It never affects on_track or what the engine sees.
        self.on_details = on_details
        self.running = False
        self._details_key = None
        self._thumbnail_tries = 0
        self._none_reported = False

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
                if self.on_details is not None:
                    await self._report_details(current, props if matches else None,
                                               timeline if matches else None)
            except Exception as exc:
                self.on_status(f'Could not read Apple Music playback: {exc}')
            await asyncio.sleep(2)

    async def _report_details(self, current, props, timeline):
        if current is None or props is None:
            if not self._none_reported:
                self._none_reported = True
                self._details_key = None
                self._emit_details(None)
            return
        self._none_reported = False
        key = (current.title, current.artist, current.album)
        thumbnail = None
        if key != self._details_key:
            self._details_key = key
            self._thumbnail_tries = 0
        if self._thumbnail_tries < THUMBNAIL_TRIES:
            # Players often deliver the cover a moment after the title.
            self._thumbnail_tries += 1
            thumbnail = await read_thumbnail(props)
            if thumbnail:
                self._thumbnail_tries = THUMBNAIL_TRIES
        updated = None
        try:
            updated = timeline.last_updated_time.timestamp()
        except Exception:
            pass
        album_artist = ''
        try:
            album_artist = (props.album_artist or '').split(' — ')[0].split(' – ')[0].strip()
        except Exception:
            pass
        self._emit_details({
            'key': key,
            'album_artist': album_artist,
            'position_ms': int(timeline.position.total_seconds() * 1000) if timeline else 0,
            'duration_ms': int(timeline.end_time.total_seconds() * 1000) if timeline else 0,
            'updated': updated,
            'playing': current.playing,
            'thumbnail': thumbnail,
        })

    def _emit_details(self, details):
        try:
            self.on_details(details)
        except Exception:
            pass  # a presentation error must never disturb playback reading

    def stop(self):
        self.running = False
