"""What is playing, from whichever music service requests go to.

* Apple Music: :class:`spindle.apple_media.AppleMusicMonitor` reads the Windows media session,
  exactly as before. Its reports pass straight through while Apple Music is active.
* Spotify: Spotify's own playback state (the Web API's "Get Playback State"), read every
  ``SPOTIFY_POLL_SECONDS`` while Spotify is active and signed in. Nothing is read while Spotify
  has asked Spindle to wait, and playback is never started, paused or moved.

Every report says which provider session it was read from, so the window can drop one that
arrives after a switch. Covers for Spotify are Spotify's own album images, fetched from Spotify's
image host into memory and shown as delivered.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from .apple_media import AppleMusicMonitor
from .models import Track
from .providers.contracts import ProviderError, RateLimited, Rating

SPOTIFY_POLL_SECONDS = 4.0
SPOTIFY_IDLE_SECONDS = 15.0         # signed out, or nothing to read: look again less often
_EXPLICITNESS = {Rating.EXPLICIT: 'explicit'}


def spotify_track(snapshot) -> Optional[Track]:
    """A Spotify playback snapshot as the window's Track (None when nothing is loaded)."""
    if snapshot is None or snapshot.item is None:
        return None
    item = snapshot.item
    return Track(item.title, item.artist_line, item.album, item.duration_ms, item.ref.native_id, item.url,
                 playing=bool(snapshot.is_playing), source='Spotify',
                 explicitness=_EXPLICITNESS.get(item.rating, ''), provider='spotify')


class PlaybackMonitor:
    """The window's media monitor: Apple Music's, or Spotify's while Spotify is active."""

    def __init__(self, on_track, on_status, on_details=None, *, apple=None, apple_factory=None,
                 clock=time.monotonic, sleep=None):
        self.on_track = on_track
        self.on_status = on_status
        self.on_details = on_details
        self.clock = clock
        self.session = None             # None or an Apple session: Apple Music's reports pass through
        factory = apple_factory or AppleMusicMonitor
        self.apple = apple or factory(self._apple_track, on_status, on_details=self._apple_details)
        self._apple_last = (None, None)     # (track, details) last reported by Apple Music
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._sleep = sleep
        self._thread: Optional[threading.Thread] = None
        self._stopped = False
        self._last = object()
        self._problem = ''
        self._cover_wait = None         # (session, track ID, details) still waiting for its cover

    # Apple Music --------------------------------------------------------------------------
    async def run(self):
        await self.apple.run()

    def _following_apple(self) -> bool:
        session = self.session
        return session is None or session.is_apple

    def _apple_track(self, track):
        with self._lock:
            self._apple_last = (track, None)
            if not self._following_apple():
                return
            session = self.session
        self.on_track(track, session=session)

    def _apple_details(self, details):
        with self._lock:
            self._apple_last = (self._apple_last[0], details)
            if not self._following_apple() or self.on_details is None:
                return
            session = self.session
        self.on_details(details, session=session)

    # Following the active provider --------------------------------------------------------
    def follow(self, session) -> None:
        """Report playback from ``session`` from now on (the window calls this after a switch)."""
        with self._lock:
            self.session = session
            self._last = object()
            self._problem = ''
            apple_track, apple_details = self._apple_last
        if session is None or session.is_apple:
            # Apple Music's monitor only reports changes: say again what it last saw.
            self.on_track(apple_track, session=session)
            if self.on_details is not None and apple_details is not None:
                self.on_details(apple_details, session=session)
            return
        self._wake.set()
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._spotify_loop, daemon=True, name='SpotifyPlayback')
                self._thread.start()

    def stop(self) -> None:
        self._stopped = True
        self._wake.set()
        self.apple.stop()

    # Spotify ------------------------------------------------------------------------------
    def _report(self, message: str) -> None:
        if self._stopped:
            return              # the window is closing: a read that was already out says nothing
        if message != self._problem:
            self._problem = message
            if message:
                self.on_status(message)

    def _spotify_loop(self) -> None:
        while not self._stopped:
            with self._lock:
                session = self.session
            if session is None or session.is_apple:
                return
            wait = self.poll_once(session)
            self._wake.clear()
            if self._sleep is not None:
                self._sleep(wait)
                continue
            end = self.clock() + wait
            while not self._stopped and not self._wake.is_set():
                left = end - self.clock()
                if left <= 0:
                    break
                # A cover still on its way is shown as soon as it lands, without reading playback again.
                self._wake.wait(min(left, 0.25) if self._cover_wait is not None else left)
                self._cover_landed()

    def _cover_landed(self) -> None:
        pending = self._cover_wait
        if pending is None:
            return
        session, track_id, details = pending
        covers = getattr(getattr(session, 'account', None), 'covers', None)
        if covers is None or covers.generation != details.get('cover_generation'):
            self._cover_wait = None             # the covers were cleared since: this wait is over
            return
        data = covers.get(track_id)
        if data is None:
            return
        self._cover_wait = None
        with self._lock:
            if self._stopped or session is not self.session or self.on_details is None:
                return
        self.on_details(dict(details, thumbnail=data, updated=details['updated']), session=session)

    def poll_once(self, session) -> float:
        """One playback read for ``session``; returns how long to wait before the next one."""
        provider = session.provider
        paused = session.paused_for()
        if paused > 0:
            return min(paused, 60.0)
        connection = getattr(provider, 'connection', lambda: 'unknown')()
        if connection != 'connected':
            self._publish(session, None, None)
            return SPOTIFY_IDLE_SECONDS
        covers = getattr(getattr(session, 'account', None), 'covers', None)
        generation = getattr(covers, 'generation', None)     # read first: a clear while reading makes it stale
        try:
            snapshot = provider.playback()
        except RateLimited as exc:
            session.pause(exc.retry_after, str(exc)[:200] or 'Spotify asked Spindle to wait.')
            self._report('Spotify asked Spindle to wait before reading playback again.')
            return min(max(exc.retry_after, SPOTIFY_POLL_SECONDS), 60.0)
        except ProviderError as exc:
            self._report(f'Could not read Spotify playback: {exc}')
            return SPOTIFY_IDLE_SECONDS
        except Exception as exc:
            self._report(f'Could not read Spotify playback ({type(exc).__name__}).')
            return SPOTIFY_IDLE_SECONDS
        if self._stopped:
            return 0.0
        if self._problem:
            self._problem = ''
            self.on_status('Spotify playback reading recovered.')
        track = spotify_track(snapshot)
        thumbnail = None
        if track is not None and snapshot.item.artwork and covers is not None:
            covers.remember(track.track_id, snapshot.item.artwork, generation=generation)
            thumbnail = covers.get(track.track_id)
        details = None
        if track is not None:
            details = {'key': (track.title, track.artist, track.album), 'album_artist': '',
                       'position_ms': snapshot.progress_ms or 0, 'duration_ms': track.duration_ms,
                       'updated': time.time(), 'playing': track.playing, 'thumbnail': thumbnail,
                       'provider': 'spotify', 'cover_generation': generation}
        self._cover_wait = ((session, track.track_id, details) if track is not None and thumbnail is None
                            and snapshot.item.artwork else None)
        self._publish(session, track, details)
        return SPOTIFY_POLL_SECONDS

    def _publish(self, session, track, details) -> None:
        with self._lock:
            if self._stopped or session is not self.session:
                return          # closing, or switched while reading: this answer belongs to nobody now
            changed = track != self._last
            self._last = track
        if changed:
            self.on_track(track, session=session)
        if self.on_details is not None:
            self.on_details(details, session=session)
