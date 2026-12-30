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
                      split_clean_request, is_song_url, apple_song_id)
from .matching import VARIANT_CHOSEN_AT_DELIVERY, admission_refusal, explicit_policy
from .models import Said, Track
from .policy import Blocklist, BlocklistError, credited_names, id_key, normalize, song_key
from .queue_store import QueueStore, QueueError
from .settings import Settings
from .native_queue import NativeQueueBridge, played_track_match
from .request_mode import POINTS, request_mode, use_the_reward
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
# Display names seen in chat, kept so a moderator's !block user @name finds the Twitch user ID.
MAX_NAMES_REMEMBERED = 2000
BLOCK_USAGE = 'Usage: !block artist NAME | !block song (the song playing now) | !block song 2 (a number from !queue) | !block user @name'
UNBLOCK_USAGE = 'Usage: !unblock artist NAME | !unblock song TITLE - ARTIST | !unblock user @name'


# What someone may paste in front of a request where no command is needed (a Channel Points reward).
REQUEST_COMMANDS = frozenset({'!sr', '!request', '!songrequest'})


def request_words(text: str) -> str:
    """The song or link in ``text``, without one request command in front of it. Only a whole first
    word counts, so "!srlive" and a command further on stay part of what was asked for."""
    text = (text or '').strip()
    first, *rest = re.split(r'\s+', text, maxsplit=1)
    return ''.join(rest) if first.casefold() in REQUEST_COMMANDS else text


class Reply(Said):
    """A chat reply that also says, without parsing its text, whether a request was saved
    (``request_id``) or turned away only because nobody knows whether the stream is live
    (``live_unknown``). A saved request's reply also has its parts: the ``song`` ("Title — Artist") and
    what happens ``after``. Behaves as the plain text everywhere else."""
    request_id = None
    live_unknown = False
    song = ''
    after = ''

    def __new__(cls, text: str, request_id=None, song: str = '', after: str = ''):
        reply = super().__new__(cls, text)
        reply.request_id, reply.song, reply.after = request_id, song, after
        return reply


def _names_songs(message: str, is_moderator: bool) -> bool:
    """Whether the answer to this command can name a song. Requests turned on or off, and an artist or a
    viewer blocked, are decisions: they name nothing from a catalog."""
    command, *rest = message.casefold().split() or ['']
    if command in ('!block', '!unblock'):
        return rest[:1] == ['song']
    if command in ('!sr', '!request'):
        return not (is_moderator and rest in (['on'], ['off']))
    return command in ('!song', '!np', '!queue', '!remove')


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
        # The streamer's blocklist (spindle.policy); None only in tests that do not use one.
        self.policy: Blocklist | None = None
        # Whether Twitch says the stream is live: True, False, or None when not known.
        self.stream_live: bool | None = None
        self.live_given_up = False          # ... and not known because Twitch will not say on this connection
        # Whether a redeemed request can be taken now (spindle.channel_points), for the answer viewers
        # get in chat while only Channel Points are taken. None: not known, taken as open.
        self.points_open = None
        self.points_closed = None           # callable: how the reward was closed in Twitch when last seen, or ''
        self._names = {}                    # casefolded display name -> Twitch user ids seen with it
        self.broadcaster_ids = set()        # the channel's own Twitch user id, once known
        self.closed = False                 # Spindle is closing: see close()

    def close(self) -> None:
        """Spindle is closing: from now on a command changes nothing and gets no answer, also one that is
        being searched for at this moment. Never waits. A Channel Points redemption stays recorded and
        is taken at the next start (spindle.channel_points)."""
        self.closed = True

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
               is_moderator=False, is_broadcaster=False, roles=(), *, redeemed=False) -> str | None:
        """``roles``: the viewer's Twitch roles from the badges Twitch sent ('subscriber', 'vip').
        ``redeemed``: the request was paid with Channel Points, not typed in chat (spindle.channel_points).
        An answer that may name a song of Spotify's says so (``Said.spotify_since``)."""
        began, session = time.perf_counter(), self.session
        reply = self._answer(user_id, user_name, message, is_moderator, is_broadcaster, roles, redeemed)
        # The service can change in the middle of a command: either may have been asked for the song.
        if reply and (session.is_spotify or self.session.is_spotify) and _names_songs(message, is_moderator):
            reply = reply if isinstance(reply, Reply) else Reply(reply)
            reply.spotify_since = began
        return reply

    def _answer(self, user_id: str, user_name: str, message: str, is_moderator, is_broadcaster, roles,
                redeemed=False) -> str | None:
        message = message.strip()
        match = re.match(r'^(!\S+)(?:\s+(.*))?$', message, re.DOTALL)
        if not match or self.closed:
            return None
        command = match.group(1).casefold()
        arg = (match.group(2) or '').strip()

        player = self.session.profile.display_name       # 'Apple Music' by default
        apple = self.session.is_apple
        if user_id and user_id != 'local':
            if is_broadcaster:
                self.broadcaster_ids.add(user_id)
            else:
                self._remember(user_id, user_name)

        if command in ('!block', '!unblock'):
            if not is_moderator:
                return None                 # like !remove: nothing is said to someone who cannot use it
            return self._block_command(command, arg, user_name, is_broadcaster)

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
            if self.policy is not None and not is_broadcaster:
                blocked = self.policy.viewer_match(user_id, user_name)
                if blocked:
                    return blocked.message
            if self.settings.live_only and not is_broadcaster and self.stream_live is not True:
                if self.stream_live is False:
                    return 'Song requests open when the stream is live.'
                reply = Reply('Spindle cannot tell yet whether the stream is live, so requests are not being taken. '
                              'Try again once it is live.')
                reply.live_unknown = True
                return reply
            # After the live check: a viewer is never told to redeem while the redemption would be refused.
            if not (redeemed or is_moderator or is_broadcaster) and request_mode(self.settings) == POINTS:
                return use_the_reward(self.settings, self._points_open(), self._reward_closed())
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
                if is_link and self.policy is not None:
                    # A blocked song's link is refused before anything is looked up.
                    blocked = self.policy.link_match(session.name, self._link_id(query))
                    if blocked:
                        return blocked.message
                per_viewer, cooldown = self.settings.limits_for(roles)
                if not is_broadcaster:
                    # Limits first: a request that would be refused costs no catalog search.
                    self.store.check_admission(
                        user_id, max_queue=self.settings.max_queue, max_per_viewer=per_viewer,
                        cooldown_seconds=cooldown, provider=self.session.name)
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
                    if self.closed:
                        return None         # Spindle closed during the search: nothing is saved unanswered
                    if self.session is not session:
                        return 'Spindle just switched music service. Please send your request again.'
                    if self.policy is not None:
                        # Checked with the song found, under the intake lock, so a rule added a moment
                        # ago applies. The broadcaster's requests follow the content rules too.
                        blocked = self.policy.track_match(track.provider, track.track_id, track.title, track.artist)
                        if blocked:
                            return blocked.message
                    # A Spotify request is stamped with the sign-in it is taken under, read here under
                    # the intake lock, and is only ever sent through that sign-in.
                    request_id, position = self.store.add(track, user_id, user_name,
                        max_queue=self.settings.max_queue, max_per_viewer=per_viewer,
                        cooldown_seconds=cooldown,
                        is_broadcaster=is_broadcaster, sign_in_id=getattr(session, 'sign_in_id', lambda: '')())
                self.on_change()
                song = f'{track.title} — {track.artist}'

                def saved(start, after):
                    return Reply(f'{start}: {song}. {after}', request_id, song, after)
                if self.settings.native_queue_enabled and self.deferred_native_delivery:
                    self.on_request_accepted(request_id)
                    if not apple:
                        # "Accepted" is kept for what the service itself says about an add.
                        return saved(f'♫ Request #{request_id} received',
                                     f'Spindle will send it to {player} automatically.')
                    return saved(f'♫ Request #{request_id} accepted',
                                 f'Spindle will add it to {player} automatically.')
                if not apple:
                    return saved('♫ Request saved in Spindle',
                                 f'Not yet sent to {player}. Automatic delivery is off.')
                if self.settings.native_queue_enabled and self.native_queue is not None:
                    delivery = self.native_queue.enqueue(track, first_request=not bool(self.store.queued()))
                    if delivery.verified:
                        self.store.mark_queued(request_id)
                        self.on_change()
                        self.on_status(f'Apple Music Up Next confirmed: {track.title} — {track.artist}')
                        return Reply(f'♫ Added to Apple Music Up Next: {song} (requested by @{user_name})',
                                     request_id, song, 'It is in Apple Music Up Next.')
                    self.on_status(f'Native queue could not be verified: {delivery.reason}')
                    return saved('♫ Request saved in Spindle', 'Could not verify Apple Music Up Next.')
                return saved('♫ Request saved in Spindle',
                             'Not yet in Apple Music Up Next. Automatic queueing is disabled or unavailable.')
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

    def _points_open(self) -> bool:
        try:
            return self.points_open is None or bool(self.points_open())
        except Exception:
            return False

    def _reward_closed(self) -> str:
        try:
            return str(self.points_closed() or '') if self.points_closed is not None else ''
        except Exception:
            return ''

    def _link_id(self, query: str) -> str:
        """The song ID in a link of the active service, or '' (no lookup is made)."""
        if self.session.is_apple:
            return apple_song_id(query) or ''
        try:
            from .providers.spotify.links import track_id
            return track_id(query) or '' if self.session.name == 'spotify' else ''
        except Exception:
            return ''

    def _remember(self, user_id: str, user_name: str) -> None:
        name = (user_name or '').strip().lstrip('@').casefold()
        if not name:
            return
        with self._lock:
            if name not in self._names and len(self._names) >= MAX_NAMES_REMEMBERED:
                self._names.pop(next(iter(self._names)))       # the oldest name seen
            ids = self._names.setdefault(name, [])
            if user_id not in ids:
                ids.append(user_id)

    def viewer_ids_named(self, name: str) -> list[str]:
        """Twitch user IDs seen with this display name: in chat since Spindle started, or on a saved
        request. More than one means the name changed hands (a rename), so it is ambiguous."""
        name = (name or '').strip().lstrip('@').casefold()
        with self._lock:
            ids = list(self._names.get(name, ()))
        for viewer_id in self.store.viewer_ids_named(name):
            if viewer_id not in ids:
                ids.append(viewer_id)
        return [i for i in ids if i and i != 'local' and i not in self.broadcaster_ids]

    def waiting_matching(self, kind: str, key: str, provider: str = '', track_id: str = '') -> list:
        """Requests not yet sent that a new rule would stop at delivery."""
        out = []
        for r in self.store.clearable():
            if kind == 'viewer' and r.viewer_id == key:
                out.append(r)
            elif kind == 'artist' and key in credited_names(r.artist, r.title):
                out.append(r)
            elif kind == 'song' and ((track_id and r.provider == provider and r.track_id == track_id)
                                     or (key and song_key(r.title, r.artist) == key)):
                out.append(r)
        return out

    def request_block_reason(self, request) -> str | None:
        """Why a saved request may not be sent now, or None (the delivery worker asks just before sending,
        and sets the request aside, unsent, if there is a reason). Two things can have changed since it
        was taken: the blocklist, and the explicit-song setting. The broadcaster's own requests follow
        the song and artist rules and the explicit setting, never a viewer rule."""
        if self.policy is not None:
            if request.viewer_id in self.broadcaster_ids:
                match = self.policy.track_match(request.provider, request.track_id, request.title, request.artist)
            else:
                match = self.policy.request_match(request)
            if match:
                return match.message
        policy = explicit_policy(self.settings)
        if policy != 'allow' and not (request.clean_requested and request.provider in VARIANT_CHOSEN_AT_DELIVERY):
            # (A request that asked for the clean version is sent as clean by Apple Music's delivery,
            # which picks the clean row itself and stops for review rather than add the explicit one.)
            track = Track(request.title, request.artist, request.album, request.duration_ms, request.track_id,
                          request.url, explicitness=request.explicitness, clean_requested=request.clean_requested,
                          provider=request.provider)
            if admission_refusal(track, policy, request.provider, self.session.profile.display_name,
                                 request.clean_requested):
                return ('The explicit-song setting changed after it was requested, and this recording no longer '
                        'qualifies.')
        return None

    def _block_command(self, command: str, arg: str, user_name: str, is_broadcaster: bool) -> str:
        if self.policy is None:
            return 'The blocklist is not available right now.'
        words = arg.split()
        if not words or words[0].casefold() not in ('artist', 'song', 'user', 'viewer'):
            return BLOCK_USAGE if command == '!block' else UNBLOCK_USAGE
        kind = {'user': 'viewer'}.get(words[0].casefold(), words[0].casefold())
        rest = words[1:]
        confirm = bool(rest) and rest[-1].casefold() == 'confirm' and command == '!block'
        if confirm:
            rest = rest[:-1]
        value = ' '.join(rest).strip()
        by = 'broadcaster' if is_broadcaster else f'moderator {user_name}'
        try:
            if command == '!unblock':
                return self._unblock(kind, value)
            target = self._block_target(kind, value)
            if isinstance(target, str):
                return target               # a sentence: could not tell what to block
            label, key, provider, track_id, title, artist = target
            existing = (self.policy.find(kind, key) if key else None)
            if existing is None and kind == 'song' and track_id:
                existing = next((r for r in self.policy.rules('song')
                                 if r.provider == provider and r.track_id == track_id), None)
            if existing is not None:
                return f'{existing.phrase().capitalize()} is already blocked.'
            waiting = self.waiting_matching(kind, key, provider, track_id)
            if waiting and not confirm:
                n = len(waiting)
                again = f'{command} {words[0]} {value}'.strip()
                return (f'That would stop {n} waiting request{"s" if n != 1 else ""} from being sent. '
                        f'To block anyway: {again} confirm')
            rule, _added = self.policy.add(kind, label, key=key, provider=provider, track_id=track_id,
                                           added_by=by, title=title, artist=artist)
        except BlocklistError as exc:
            return str(exc)
        self.on_change()
        note = ''
        if waiting:
            n = len(waiting)
            note = f' {n} waiting request{"s" if n != 1 else ""} will not be sent.'
        return f'Blocked {rule.phrase()}.{note} Songs already sent stay where they are.'

    def _block_target(self, kind: str, value: str):
        """(label, key, provider, track_id, title, artist), or a sentence saying what is missing."""
        if kind == 'artist':
            if not value:
                return 'Usage: !block artist NAME'
            return value, normalize(value), '', '', '', ''
        if kind == 'viewer':
            name = value.lstrip('@').strip()
            if not name:
                return 'Usage: !block user @name'
            ids = self.viewer_ids_named(name)
            if not ids and self.store.viewer_ids_named(name):
                return 'The broadcaster cannot be blocked.'
            if not ids:
                return (f'Spindle has not seen @{name} in chat, so it cannot tell who that is. Block them once '
                        'they have chatted, or from Spindle.')
            if len(ids) > 1:
                return (f'More than one Twitch account has used the name @{name}, so Spindle will not guess. '
                        'Block them from Spindle.')
            if self.policy.find('viewer', ids[0]):
                return f'@{name} is already blocked.'
            return name, ids[0], '', '', '', ''
        # A song: the one playing now, or a number from the person's last !queue.
        if not value:
            current = self.get_current()
            if current is None or not current.title:
                return 'Nothing is playing. Use !block song 2 with a number from !queue.'
            return (f'{current.title} — {current.artist}', song_key(current.title, current.artist), current.provider,
                    current.track_id, current.title, current.artist)
        try:
            position = int(value)
        except ValueError:
            return 'Usage: !block song (the song playing now) or !block song 2 (a number from !queue)'
        active = self.store.active(self.session.name)
        if not 1 <= position <= len(active):
            return 'That request position does not exist.'
        r = active[position - 1]
        return f'{r.title} — {r.artist}', song_key(r.title, r.artist), r.provider, r.track_id, r.title, r.artist

    def _unblock(self, kind: str, value: str) -> str:
        if kind == 'artist':
            rule = self.policy.remove('artist', normalize(value)) if value else None
        elif kind == 'viewer':
            name = value.lstrip('@').strip()
            rule = None
            for viewer_id in (self.viewer_ids_named(name) if name else []):
                rule = self.policy.remove('viewer', viewer_id) or rule
            if rule is None and name:
                # A rule whose shown name is this one (they may have been blocked from Spindle).
                found = [r for r in self.policy.rules('viewer') if r.label.casefold() == name.casefold()]
                if len(found) == 1:
                    rule = self.policy.remove('viewer', found[0].key)
        else:
            parts = re.split(r'\s+[-—–]\s+', value, maxsplit=1)
            if not value or len(parts) != 2:
                return 'Usage: !unblock song TITLE - ARTIST'
            rule = self.policy.remove('song', song_key(parts[0], parts[1]))
            if rule is None:
                # A name with no letters or digits: blocked by its song ID, so found by the name shown.
                shown = f'{parts[0]} — {parts[1]}'.casefold()
                found = [r for r in self.policy.rules('song') if r.key == id_key(r.provider, r.track_id)
                         and r.label.casefold() == shown]
                if len(found) == 1:
                    rule = self.policy.remove('song', found[0].key)
        if rule is None:
            return 'That is not on the blocklist.'
        self.on_change()
        return f'Unblocked {rule.phrase()}.'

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
        catalog = self.catalog
        try:
            if clean_requested:
                return catalog.best(query, prefer_clean=True)
            return catalog.best(query)
        except CatalogUnavailable:
            with self._lock:
                if self.catalog is catalog:     # a search that outlived a service change says nothing about the new one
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
