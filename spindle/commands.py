"""Pure Twitch command logic. All responses distinguish request queue from the player.

The engine works through a provider session (spindle.providers.session). Apple Music is the
default and its replies are unchanged; a synthetic provider is only ever installed by tests
and developer tools.
"""
import re
import time
from dataclasses import replace
from threading import Lock, RLock
from .catalog import (Catalog, CatalogError, CatalogUnavailable, MAX_LINK_CHARS, MAX_REQUEST_CHARS, norm,
                      split_clean_request, is_song_url)
from .matching import admission_refusal, explicit_policy
from .models import Track
from .queue_store import QueueStore, QueueError
from .settings import Settings
from .native_queue import NativeQueueBridge, played_track_match
from .providers.session import ProviderSession, ensure_usable, looks_like_link
from .uia2.matching import MAX_QUERY_CHARS


# After a viewer's search finds nothing, that viewer waits this long before
# searching again (others are unaffected; the broadcaster never waits). A
# successful request never starts it, so request limits are unchanged.
SEARCH_RETRY_SECONDS = 10
# After Apple's catalog fails to answer, viewers' searches pause this long so
# an outage or rate limit is not hammered by every waiting viewer.
CATALOG_PAUSE_SECONDS = 15
# !remove N refers to the list that person last saw with !queue, kept this long.
LISTING_KEEP_SECONDS = 30 * 60


class Reply(str):
    """A chat reply that also says, without parsing its text, whether a request was saved
    (``request_id``). Behaves as the plain text everywhere else."""
    request_id = None

    def __new__(cls, text: str, request_id=None):
        reply = super().__new__(cls, text)
        reply.request_id = request_id
        return reply


def _a(name: str) -> str:
    """'an Apple Music', 'a Synthetic test provider'."""
    return ('an ' if name[:1].upper() in 'AEIOU' else 'a ') + name


class CommandEngine:
    def __init__(self, store: QueueStore, catalog: Catalog | None, settings: Settings, on_change=None,
                 native_queue: NativeQueueBridge | None = None, on_status=None,
                 provider_session: ProviderSession | None = None):
        self.store = store
        # Apple Music unless a caller (a test or developer tool) installs another session.
        self.session = (ensure_usable(provider_session) if provider_session
                        else ProviderSession.apple(catalog, native_queue))
        self.catalog = self.session.catalog
        # Held from the provider check to the saved request, and by a provider switch, so a
        # request is always saved for the provider it was looked up in.
        self.intake_lock = Lock()
        self.settings = settings
        self.on_change = on_change or (lambda: None)
        self._current: Track | None = None
        self._lock = RLock()
        self.native_queue = native_queue
        self.on_status = on_status or (lambda message: None)
        # The last song seen *playing*. Kept across pauses and moments with no
        # song so that A -> paused -> B still counts as a change to B.
        self._previous_playing_key = None
        self._failed_search = {}            # viewer id -> time of their last search that found nothing
        self._catalog_paused_until = 0.0
        self._listings = {}                 # user id -> (time, request ids in their last !queue order)
        # When the desktop app runs, the background worker handles delivery.
        # Keep direct native delivery for existing headless integration tests.
        self.deferred_native_delivery = False
        self.on_request_accepted = lambda request_id: None

    def set_current(self, current: Track | None):
        # Clear successfully queued songs only on a *new* playing-track transition.
        with self._lock:
            previous = self._previous_playing_key
            key = ((norm(current.title), norm(current.artist))
                   if current and current.playing and norm(current.title) else None)
            self._current = current
            if key is not None:
                self._previous_playing_key = key
        if previous and key and previous != key and current.provider == 'apple_music':
            # A track can start playing before Windows exposes its queued
            # row. Count the playback transition as completion even when
            # Add to Queue previously had an uncertain verification outcome.
            # Apple Music only: for an append-only provider a matching song playing is evidence,
            # not proof, and the delivery worker records it as such (never as played here).
            for requested in self.store.queued('apple_music') + self.store.verifying('apple_music'):
                if played_track_match(requested.title, requested.artist, current):
                    if self.store.change(requested.id, 'played'):
                        self.on_change()
                    break

    def use_session(self, session: ProviderSession) -> None:
        """Take requests for another provider from now on. Call with ``intake_lock`` held (the
        provider runtime does), so no request in progress is saved under the wrong provider."""
        self.session = ensure_usable(session)
        self.catalog = session.catalog
        with self._lock:
            self._current = None
            self._previous_playing_key = None
            self._catalog_paused_until = 0.0
            self._listings.clear()

    def get_current(self) -> Track | None:
        with self._lock:
            return self._current

    def handle(self, user_id: str, user_name: str, message: str,
               is_moderator=False, is_broadcaster=False) -> str | None:
        message = message.strip()
        match = re.match(r'^(!\S+)(?:\s+(.*))?$', message, re.DOTALL)
        if not match:
            return None
        command = match.group(1).casefold()
        arg = (match.group(2) or '').strip()

        player = self.session.profile.display_name       # 'Apple Music' by default
        apple = self.session.is_apple

        if command in ('!song', '!np'):
            current = self.get_current()
            if not current:
                return f'{player} is not connected or no track is available right now.'
            if not current.playing:
                return f'{player} is paused. Last track: {current.formatted}.'
            return f'♫ Now playing: {current.title} — {current.artist}'

        if command == '!queue':
            active = self.store.active(self.session.name)
            now = time.monotonic()
            with self._lock:
                if len(self._listings) > 200:
                    self._listings = {k: v for k, v in self._listings.items()
                                      if now - v[0] < LISTING_KEEP_SECONDS}
                self._listings[user_id] = (now, [p.id for p in active])
            if not active:
                return 'No song requests in Spindle right now.'
            excerpt = ' | '.join(f'{i+1}. {p.title} — {p.artist}' for i,p in enumerate(active[:3]))
            verified = sum(p.status == 'queued' for p in active)
            # Apple Music rows are verified in Playing Next; an append-only provider only
            # acknowledges the add, which is not proof of where it went.
            state = f'verified in {player}' if apple else f'sent to {player}'
            return f'♫ Requests: {len(active)} total, {verified} {state}. {excerpt}' + (' | more in Spindle' if len(active) > 3 else '')

        if command in ('!sr', '!request'):
            session = self.session
            if arg.casefold() in ('on', 'off') and is_moderator:
                self.settings.requests_enabled = arg.casefold() == 'on'
                self.settings.save()
                self.on_change()
                return 'Song requests are now ' + ('enabled.' if self.settings.requests_enabled else 'disabled.')
            if not self.settings.requests_enabled:
                return 'Song requests are currently closed.'
            if not arg:
                return f'Usage: !sr AMEN Beyoncé (or paste a direct {player} song link).'
            try:
                query, clean_requested = split_clean_request(arg)
                if not query:
                    return 'Usage: !sr AMEN Beyoncé (add "(clean)" for the clean version).'
                is_link = self._is_own_link(query)
                if not is_link and looks_like_link(query):
                    # A link from another service is never searched for or converted.
                    return (f'That link is not from {player}. Paste {_a(player)} song link, or type the title and '
                            'artist.')
                if is_link and len(query) > MAX_LINK_CHARS:
                    return f'That link is too long to be {_a(player)} song link.'
                if not is_link and len(query) > MAX_REQUEST_CHARS:
                    return (f'That request is too long. Use the song title and artist (up to {MAX_REQUEST_CHARS} '
                            f'characters) or paste {_a(player)} song link.')
                if not is_broadcaster:
                    # Limits first: a request that would be refused costs no catalog search.
                    self.store.check_admission(
                        user_id, max_queue=self.settings.max_queue, max_per_viewer=self.settings.max_per_viewer,
                        cooldown_seconds=self.settings.cooldown_seconds, provider=self.session.name)
                    held = self._search_hold(user_id)
                    if held:
                        return held
                # Explicit-content policy (B2), from the provider's explicit flag; never a lyrics check.
                # Checked at admission only: requests already waiting or sent are never changed when
                # the streamer switches the filter on (they were accepted under the policy then).
                policy = explicit_policy(self.settings)
                # With the filter on, the catalog prefers a clean recording of the same song.
                track = self._lookup(query, clean_requested or policy != 'allow', user_id, is_broadcaster)
                if track.provider != session.name:
                    return f'That song is not from {player}.'      # never sent across providers
                refusal = admission_refusal(track, policy, session.name, player, clean_requested)
                if refusal:
                    return refusal
                if (clean_requested or track.explicitness == 'cleaned' and is_link
                        or track.explicitness == 'cleaned' and policy != 'allow'):
                    # A direct link to a clean recording is an explicit choice too, and a clean edition
                    # admitted under the filter is delivered as clean (Apple Music's delivery picks the
                    # clean or explicit row from this flag, not from the catalog ID).
                    track = replace(track, clean_requested=True)
                if track.duration_ms > self.settings.max_duration_minutes * 60_000 and track.duration_ms > 0:
                    return f'{track.title} is longer than the {self.settings.max_duration_minutes}-minute request limit.'
                if (apple and self.settings.effective_background_alpha
                        and len(f'{track.title.strip()} {track.artist.strip()}') > MAX_QUERY_CHARS):
                    # Background delivery searches Apple Music for the title and artist,
                    # which it cannot do past this length; the request would never go in.
                    return (f'{track.title} — {track.artist} has a title and artist too long for Spindle to search '
                            'in Apple Music, so it cannot be requested while background delivery is on.')
                with self.intake_lock:
                    if self.session is not session:
                        return 'Spindle just switched music service. Please send your request again.'
                    # A Spotify request is stamped with the sign-in it is taken under, read here under
                    # the intake lock, and is only ever sent through that sign-in.
                    request_id, position = self.store.add(track, user_id, user_name,
                        max_queue=self.settings.max_queue, max_per_viewer=self.settings.max_per_viewer,
                        cooldown_seconds=self.settings.cooldown_seconds,
                        is_broadcaster=is_broadcaster, sign_in_id=getattr(session, 'sign_in_id', lambda: '')())
                self.on_change()
                if self.settings.native_queue_enabled and self.deferred_native_delivery:
                    self.on_request_accepted(request_id)
                    if not apple:
                        # "Accepted" is kept for what the service itself says about an add.
                        return Reply(f'♫ Request #{request_id} received: {track.title} — {track.artist}. '
                                     f'Spindle will send it to {player} automatically.', request_id)
                    return Reply(
                        f'♫ Request #{request_id} accepted: {track.title} — {track.artist}. '
                        f'Spindle will add it to {player} automatically.', request_id)
                if not apple:
                    return Reply(f'♫ Request saved in Spindle: {track.title} — {track.artist}. Not yet sent to '
                                 f'{player}. Automatic delivery is off.', request_id)
                if self.settings.native_queue_enabled and self.native_queue is not None:
                    delivery = self.native_queue.enqueue(track, first_request=not bool(self.store.queued()))
                    if delivery.verified:
                        self.store.mark_queued(request_id)
                        self.on_change()
                        self.on_status(f'Apple Music Up Next confirmed: {track.title} — {track.artist}')
                        return Reply(f'♫ Added to Apple Music Up Next: {track.title} — {track.artist} '
                                     f'(requested by @{user_name})', request_id)
                    self.on_status(f'Native queue could not be verified: {delivery.reason}')
                    return Reply(f'♫ Request saved in Spindle: {track.title} — {track.artist}. Could not verify '
                                 'Apple Music Up Next.', request_id)
                return Reply(
                    f'♫ Request saved in Spindle: {track.title} — {track.artist}. '
                    'Not yet in Apple Music Up Next. '
                    'Automatic queueing is disabled or unavailable.', request_id)
            except (CatalogError, QueueError) as exc:
                return str(exc)

        if command == '!unrequest':
            if self.store.remove_own(user_id, self.session.name):
                self.on_change()
                return f'@{user_name}, your latest pending request was removed.'
            return f'@{user_name}, you have no pending requests to remove.'

        if command == '!remove' and is_moderator:
            try:
                position = int(arg)
            except ValueError:
                return 'Usage: !remove 2 (the number shown by !queue)'
            active = self.store.active(self.session.name)   # the same list and numbers as !queue
            with self._lock:
                listing = self._listings.get(user_id)
            if listing and time.monotonic() - listing[0] < LISTING_KEEP_SECONDS:
                # The number means the request this person saw at that place in their
                # last !queue, even if the list has moved since; never a different one.
                shown = listing[1]
                if not 1 <= position <= len(shown):
                    return 'That request position does not exist.'
                target = next((p for p in active if p.id == shown[position - 1]), None)
                if target is None:
                    return (f'Request {position} from your last !queue is no longer waiting (it was played or '
                            'removed). Check !queue again.')
            else:
                # No recent !queue from this person: the numbers Spindle shows now.
                if not 1 <= position <= len(active):
                    return 'That request position does not exist.'
                target = active[position - 1]
            if target.status != 'pending':
                return (f'Request {position} ({target.title}) has already been sent to {player}, so it was '
                        'not removed. The streamer can remove it in Spindle.')
            if not self.store.remove_pending(target.id):
                return 'That request changed just now. Check !queue again.'
            self.on_change()
            return f'Removed request {position}: {target.title} — {target.artist}.'

        return None

    def _is_own_link(self, query: str) -> bool:
        if self.session.is_apple:
            return is_song_url(query)
        is_link = getattr(self.catalog, 'is_link', None)
        return bool(is_link and is_link(query))

    def _search_hold(self, user_id: str) -> str | None:
        """A reason to refuse a viewer's search without calling the catalog, or None."""
        now = time.monotonic()
        with self._lock:
            if now < self._catalog_paused_until:
                if not self.session.is_apple:
                    return f'{self.session.profile.display_name} search is not responding right now. Try again in a moment.'
                return "Apple's catalog is not responding right now. Try again in a moment."
            failed = self._failed_search.get(user_id)
            if failed is not None and now - failed < SEARCH_RETRY_SECONDS:
                return f'Please wait {int(SEARCH_RETRY_SECONDS - (now - failed)) + 1}s before searching again.'
        return None

    def _lookup(self, query: str, clean_requested: bool, user_id: str, is_broadcaster: bool):
        try:
            if clean_requested:
                return self.catalog.best(query, prefer_clean=True)
            return self.catalog.best(query)
        except CatalogUnavailable:
            with self._lock:
                self._catalog_paused_until = time.monotonic() + CATALOG_PAUSE_SECONDS
            raise
        except CatalogError:
            if not is_broadcaster:
                now = time.monotonic()
                with self._lock:
                    if len(self._failed_search) > 500:     # bounded: forget searches long past
                        self._failed_search = {k: v for k, v in self._failed_search.items()
                                               if now - v < SEARCH_RETRY_SECONDS}
                    self._failed_search[user_id] = now
            raise
