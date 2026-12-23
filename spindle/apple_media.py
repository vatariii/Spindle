"""Read-only official Apple Music playback detection using Windows GSMTC.

No claim of ability to modify Apple Music Up Next. No Windows focus stealing.
"""
import asyncio
import time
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
MEDIA_TIMEOUT = 5.0         # seconds Windows gets to answer a media-session call
POLL_SECONDS = 2.0
MANAGER_RETRY_SECONDS = 10.0


class MediaTimeout(TimeoutError):
    """Windows did not answer a media-session call in time; the call was cancelled."""


async def bounded(operation, seconds: float):
    """Await a Windows async operation for at most `seconds`.

    On timeout the operation is cancelled (IAsyncInfo.Cancel) and MediaTimeout is
    raised. No thread is involved, so a hung call strands nothing.
    """
    async def wait():
        return await operation
    try:
        return await asyncio.wait_for(wait(), seconds)
    except asyncio.TimeoutError:
        cancel = getattr(operation, 'cancel', None)
        if callable(cancel):
            try:
                cancel()
            except Exception:
                pass
        raise MediaTimeout(f'Windows did not answer within {seconds:g} s') from None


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
        self._stopped = False           # for good: a stop may come before the thread reaches run()
        self._details_key = None
        self._thumbnail_tries = 0
        self._none_reported = False
        self._last_error = None

    def _report_error(self, message: str):
        """Report a problem once; a different problem is always reported."""
        if message != self._last_error:
            self._last_error = message
            self.on_status(message)

    def _recovered(self):
        if self._last_error is not None:
            self._last_error = None
            self.on_status('Apple Music playback reading recovered.')

    async def _pause(self, seconds):
        end = time.monotonic() + seconds
        while self.running and time.monotonic() < end:
            await asyncio.sleep(min(0.25, max(0.0, end - time.monotonic())))

    async def run(self):
        self.running = True
        if self._stopped:               # looked at after setting it, so a stop at this moment still wins
            self.running = False
            return
        try:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus
            )
        except ImportError:
            self.on_status('Windows media dependency unavailable. Install requirements on Windows.')
            return
        manager = None
        while self.running and manager is None:
            try:
                manager = await bounded(Manager.request_async(), MEDIA_TIMEOUT)
            except Exception as exc:
                # Retry instead of giving up for the rest of the session.
                self._report_error(f'Windows media session unavailable: {exc}')
                await self._pause(MANAGER_RETRY_SECONDS)
        if manager is None:
            return
        self._last_error = None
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
                    props = await bounded(session.try_get_media_properties_async(), MEDIA_TIMEOUT)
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
                self._recovered()
                if current != previous:
                    self.on_track(current)
                    previous = current
                if self.on_details is not None:
                    await self._report_details(current, props if matches else None,
                                               timeline if matches else None)
            except Exception as exc:
                self._report_error(f'Could not read Apple Music playback: {exc}')
            await self._pause(POLL_SECONDS)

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
        self._stopped = True
        self.running = False
