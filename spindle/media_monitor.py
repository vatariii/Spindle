"""What is playing, from whichever music service requests go to.

* Apple Music: :class:`spindle.apple_media.AppleMusicMonitor` reads the Windows media session,
  exactly as before. Its reports pass straight through while Apple Music is active.
* Spotify: Spotify's own playback state (the Web API's "Get Playback State"). This monitor is the
  only reader of it: every read is published on the session's
  :class:`~spindle.providers.playback_feed.PlaybackFeed` as an immutable observation, which the
  window shows and the delivery worker uses as evidence, so one read serves both.

Spotify pace (``poll_once`` returns the wait):

* about ``SPOTIFY_POLL_SECONDS`` (4 s) while something is happening: music playing, or the worker
  has a request waiting or in flight;
* about ``SPOTIFY_IDLE_SECONDS`` (15 s) when nothing plays and no request waits;
* no reads at all while signed out, while another provider is active, or while Spotify has asked
  Spindle to wait (the loop sleeps until the pause ends).

A provider switch, a sign-in change or a newly waiting request wakes the loop at once. Playback is
never started, paused, skipped or moved.

There is one long-lived Spotify loop thread per monitor. It sleeps while Apple Music is active and
ends only with :meth:`PlaybackMonitor.stop`, so a quick Spotify, Apple Music, Spotify switch can
never leave no loop or two. Every report says which provider session (and follow generation) it
was read for, so a read that finishes after a switch is dropped. Covers for Spotify are Spotify's
own album images, fetched from Spotify's image host into memory and shown as delivered.
"""
from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Optional

from .apple_media import AppleMusicMonitor
from .models import Track
from .providers.contracts import ProviderError, RateLimited, Rating

SPOTIFY_POLL_SECONDS = 4.0          # music playing, or a request waiting or in flight
SPOTIFY_IDLE_SECONDS = 15.0         # nothing playing and nothing waiting (also after a failed read)
SIGNED_OUT_RECHECK_SECONDS = 60.0   # signed out: no reads; the local sign-in state is looked at again
MIN_READ_GAP_SECONDS = 1.0          # wakes that come together never read more often than this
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
                 clock=time.monotonic, sleep=None, threaded: bool = True):
        """``threaded=False`` (tests): no loop thread is started; the caller drives :meth:`step`."""
        self.on_track = on_track
        self.on_status = on_status
        self.on_details = on_details
        self.clock = clock
        self.session = None             # None or an Apple session: Apple Music's reports pass through
        factory = apple_factory or AppleMusicMonitor
        self.apple = apple or factory(self._apple_track, on_status, on_details=self._apple_details)
        self._apple_last = (None, None)     # (track, details) last reported by Apple Music
        self._apple_cover = (None, None)    # (song key, bytes): Windows gives a song's cover once, then only its key
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()
        self._sleep = sleep
        self._thread: Optional[threading.Thread] = None
        self._threaded = threaded
        self.loops_started = 0          # Spotify loop threads ever started (one per monitor)
        self._stopped = False
        self._generation = 0            # moves on with every follow(): a read of an earlier one is dropped
        self._last = object()
        self._problem = ''
        self._cover_wait = None         # (session, track ID, details) still waiting for its cover
        self._last_read_at = None       # clock() of the last playback read
        self._last_read_for = None      # (session, generation) of that read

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
            key = details.get('key') if details else None
            if details and details.get('thumbnail'):
                self._apple_cover = (key, details['thumbnail'])
            elif key != self._apple_cover[0]:
                self._apple_cover = (None, None)
            if not self._following_apple() or self.on_details is None:
                return
            session = self.session
        self.on_details(details, session=session)

    # Following the active provider --------------------------------------------------------
    def follow(self, session) -> None:
        """Report playback from ``session`` from now on (the window calls this after a switch).

        It only changes the followed session and wakes the Spotify loop; the loop thread itself
        is started once, the first time a provider other than Apple Music is followed, and ends
        only with :meth:`stop`."""
        with self._lock:
            previous = self.session
            self.session = session
            self._generation += 1
            self._last = object()
            self._problem = ''
            self._cover_wait = None
            apple_track, apple_details = self._apple_last
            key, cover = self._apple_cover
            if apple_details and cover and key == apple_details.get('key'):
                apple_details = dict(apple_details, thumbnail=cover)
            spotify = session is not None and not session.is_apple
            if previous is not None and previous is not session:
                self._detach(previous)
            if spotify:
                self._attach(session)
                self._ensure_loop()
        self._wake.set()
        if not spotify:
            # Apple Music's monitor only reports changes: say again what it last saw.
            self.on_track(apple_track, session=session)
            if self.on_details is not None and apple_details is not None:
                self.on_details(apple_details, session=session)

    def _attach(self, session) -> None:
        feed = getattr(session, 'feed', None)
        if feed is not None and not self._stopped:
            feed.attach(self, self._wake.set)

    def _detach(self, session) -> None:
        feed = getattr(session, 'feed', None)
        if feed is not None:
            feed.detach(self)

    def _ensure_loop(self) -> None:
        """Start the Spotify loop thread if this monitor has none yet (call under the lock)."""
        if self._stopped or not self._threaded or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._spotify_loop, daemon=True, name='SpotifyPlayback')
        self.loops_started += 1
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            session = self.session
        self._stop_event.set()
        if session is not None:
            self._detach(session)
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

    def step(self) -> Optional[float]:
        """One pass of the Spotify loop: at most one playback read. Returns the seconds until the
        next pass, or None when there is nothing to read until something wakes the loop (another
        provider is active, or the monitor is stopping)."""
        with self._lock:
            if self._stopped:
                return None
            session = self.session
        if session is None or session.is_apple:
            return None
        return self.poll_once(session)

    def _spotify_loop(self) -> None:
        while not self._stopped:
            self._wake.clear()          # a wake from here on is kept for the wait below
            try:
                wait = self.step()
            except Exception as exc:    # a failing report never ends the one loop
                self._report(f'Could not show Spotify playback ({type(exc).__name__}).')
                wait = SPOTIFY_IDLE_SECONDS
            if self._stopped:
                return
            if self._sleep is not None:
                self._sleep(wait if wait is not None else SIGNED_OUT_RECHECK_SECONDS)
                continue
            self._idle(wait)
            self._spaced()

    def _idle(self, wait: Optional[float]) -> None:
        """Sleep ``wait`` seconds (None: until woken), waking early for follow(), a sign-in change,
        a newly waiting request or stop()."""
        if wait is None:
            self._wake.wait()
            return
        end = self.clock() + wait
        while not self._stopped and not self._wake.is_set():
            left = end - self.clock()
            if left <= 0:
                break
            # A cover still on its way is shown as soon as it lands, without reading playback again.
            self._wake.wait(min(left, 0.25) if self._cover_wait is not None else left)
            self._cover_landed()

    def _spaced(self) -> None:
        """Wakes that arrive together (a request, then a sign-in) read at most once a second."""
        with self._lock:
            last, read_for = self._last_read_at, self._last_read_for
            current = (self.session, self._generation)
        if last is None or read_for is None or read_for[0] is not current[0] or read_for[1] != current[1]:
            return
        left = MIN_READ_GAP_SECONDS - (self.clock() - last)
        if left > 0 and not self._stopped:
            self._stop_event.wait(min(left, MIN_READ_GAP_SECONDS))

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
        with self._lock:
            generation = self._generation
        paused = session.paused_for(self.clock)
        if paused > 0:
            return paused               # nothing is read until the wait Spotify asked for is over
        connection = getattr(provider, 'connection', lambda: 'unknown')()
        if connection != 'connected':
            self._publish(session, None, None, generation)
            return SIGNED_OUT_RECHECK_SECONDS       # no reads; a sign-in wakes the loop at once
        covers = getattr(getattr(session, 'account', None), 'covers', None)
        cover_generation = getattr(covers, 'generation', None)     # read first: a clear while reading makes it stale
        sign_in = _sign_in_of(session)
        observed_at = self.clock()
        with self._lock:
            self._last_read_at, self._last_read_for = observed_at, (session, generation)
        try:
            snapshot = provider.playback()
        except RateLimited as exc:
            session.pause(exc.retry_after, str(exc)[:200] or 'Spotify asked Spindle to wait.', self.clock)
            self._report('Spotify asked Spindle to wait before reading playback again.')
            return max(session.paused_for(self.clock), SPOTIFY_POLL_SECONDS)
        except ProviderError as exc:
            self._report(f'Could not read Spotify playback: {exc}')
            return SPOTIFY_IDLE_SECONDS
        except Exception as exc:
            self._report(f'Could not read Spotify playback ({type(exc).__name__}).')
            return SPOTIFY_IDLE_SECONDS
        if self._stopped:
            return 0.0
        if _sign_in_of(session) != sign_in:
            return MIN_READ_GAP_SECONDS     # the sign-in changed during the read: it belongs to nobody
        if self._problem:
            self._problem = ''
            self.on_status('Spotify playback reading recovered.')
        track = spotify_track(snapshot)
        if track is not None:
            track = replace(track, sign_in=sign_in)     # whose song this is, wherever it is handed on
        thumbnail = None
        if track is not None and snapshot.item.artwork and covers is not None:
            covers.remember(track.track_id, snapshot.item.artwork, generation=cover_generation)
            thumbnail = covers.get(track.track_id)
        details = None
        if track is not None:
            details = {'key': (track.title, track.artist, track.album), 'album_artist': '',
                       'position_ms': snapshot.progress_ms or 0, 'duration_ms': track.duration_ms,
                       'updated': time.time(), 'playing': track.playing, 'thumbnail': thumbnail,
                       'provider': 'spotify', 'cover_generation': cover_generation}
        self._cover_wait = ((session, track.track_id, details) if track is not None and thumbnail is None
                            and snapshot.item.artwork else None)
        self._publish(session, track, details, generation, observation=(sign_in, observed_at, snapshot))
        feed = getattr(session, 'feed', None)
        busy = (track is not None and track.playing) or bool(getattr(feed, 'demand', False))
        return SPOTIFY_POLL_SECONDS if busy else SPOTIFY_IDLE_SECONDS

    def _publish(self, session, track, details, generation=None, observation=None) -> None:
        with self._lock:
            if self._stopped or session is not self.session:
                return          # closing, or switched while reading: this answer belongs to nobody now
            if generation is not None and generation != self._generation:
                return          # followed again while reading (Spotify, Apple Music, Spotify): stale
            # The same song under another sign-in is news: the window forgot it with the earlier one.
            changed = track != self._last or getattr(track, 'sign_in', '') != getattr(self._last, 'sign_in', '')
            self._last = track
            feed = getattr(session, 'feed', None) if observation is not None else None
            if feed is not None:
                self._attach(session)       # the worker uses this monitor's reads from now on
        if feed is not None:
            sign_in, observed_at, snapshot = observation
            feed.publish(session, sign_in, generation, observed_at, snapshot)
        if changed:
            self.on_track(track, session=session)
        if self.on_details is not None:
            self.on_details(details, session=session)


def _sign_in_of(session) -> str:
    sign_in_id = getattr(session, 'sign_in_id', None)
    try:
        return (sign_in_id() if callable(sign_in_id) else '') or ''
    except Exception:
        return ''
