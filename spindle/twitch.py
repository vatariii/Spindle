"""Twitch public-client Device Code OAuth, EventSub WebSocket and chat replies.

Spindle authenticates the broadcaster to post as themselves. Twitch public
clients must NOT ship a client secret; Twitch does not support OAuth PKCE.
Tokens are stored in the OS credential vault by keyring, never source control.
"""
from __future__ import annotations
import asyncio
from urllib.parse import quote
import json
import re
from collections import deque
from email.utils import parsedate_to_datetime
import math
import sys
import time
import warnings
import webbrowser
from threading import Event, Lock, RLock

import keyring
import keyring.errors
import websockets

# requests also loads a library that guesses the encoding of an answer that names none: 3 to 5 MB, kept as
# long as Spindle runs. Twitch and Spotify answer in UTF-8, and that is what requests takes without it.
sys.modules.setdefault('charset_normalizer', None)
with warnings.catch_warnings():
    warnings.filterwarnings('ignore', 'Unable to find acceptable character detection')
    import requests

from .models import Said

SCOPES = 'user:read:chat user:write:chat'
KEYRING_SERVICE = 'Spindle Twitch'
# Reconnect waits after a dropped connection: 5 s, doubling to at most 2 minutes,
# back to 5 s once a connection is welcomed again.
RECONNECT_FIRST_SECONDS = 5
RECONNECT_MAX_SECONDS = 120
# Chat commands wait here, in the order they arrived, while one worker handles them, so a
# slow catalog search never stops Spindle reading from Twitch. When it is full, a command
# is dropped and said so, never answered as if it were taken.
COMMAND_QUEUE_SIZE = 256
# Twitch closes a session it hears nothing from; Spindle does the same the other way. After
# the welcome, any message (a keepalive included) is due within keepalive_timeout_seconds:
# with no word for that long plus this margin, the connection is taken as dead.
KEEPALIVE_DEFAULT_SECONDS = 10
KEEPALIVE_MARGIN_SECONDS = 5
# How long a new connection may take to say welcome.
WELCOME_TIMEOUT_SECONDS = 30
# Channel Points (spindle.channel_points): how often the redemptions waiting to be completed or
# refunded are sent to Twitch, and unclear ones read back.
REWARDS_SYNC_SECONDS = 5
# With Channel Points on: when Twitch could not say whether the stream is live, how long until it is
# asked again (doubling), and how often in all, before paid requests are answered without it.
LIVE_RETRY_SECONDS = 30
LIVE_TRIES = 4
WAIT_MAX_SECONDS = 900      # a longer wait is a wrong clock, or too long to sit out
RETRY_AFTER_MAX_SECONDS = 24 * 3600     # a Retry-After is kept to, but never for longer than this
_TOKEN_URL = 'https://id.twitch.tv/oauth2/token'
_HELIX_URL = 'https://api.twitch.tv/helix/'
_EVENTSUB_URL = 'wss://eventsub.wss.twitch.tv/ws'
_REDEMPTION_ADD = 'channel.channel_points_custom_reward_redemption.add'
# Whether the stream is live, for the 'Only while live' setting. Neither needs a permission.
_STREAM_ONLINE, _STREAM_OFFLINE = 'stream.online', 'stream.offline'
_COMMANDS = frozenset({'!song', '!np', '!sr', '!request', '!queue', '!unrequest', '!remove', '!block', '!unblock'})
# Helix calls repeated once after a 401 and a token refresh. A 401 means Twitch refused the
# call before acting on it, so the repeat cannot double anything: GETs are safe, Twitch
# keeps one subscription per type and session, and a refused chat message was never posted.
# A chat message is never repeated after a timeout or connection error, when it may have
# gone out.
_RETRY_AFTER_401 = {('GET', None), ('POST', 'eventsub/subscriptions'), ('POST', 'chat/messages')}


_CLIENT_ID = re.compile(r'[A-Za-z0-9]{20,64}')
# How often the saved login was deleted, by Client ID: a connection made before that may still be
# renewing its token, and must not save the login again.
_forgotten: dict[str, int] = {}
_login_lock = Lock()
# Guards which connection last said whether the stream is live (the engine's is shared by all).
_live_lock = Lock()


def _user_agent() -> str:
    from . import __version__
    return f'Spindle/{__version__} (Twitch chat song requests)'


def client_id_problem(value) -> str:
    """'' when ``value`` is empty (no Client ID) or shaped like a Twitch Client ID; otherwise the
    sentence to show. Only the shape is checked here; Twitch itself says whether it is valid."""
    value = (value or '').strip()
    if not value or _CLIENT_ID.fullmatch(value):
        return ''
    return ('That is not a Twitch Client ID. Copy the "Client ID" of your application from the Twitch '
            'developer console: letters and digits only. Nothing was saved.')


def saved_login_exists(client_id: str) -> bool:
    """Whether a Twitch login is saved in Windows Credential Manager for this Client ID."""
    client_id = (client_id or '').strip()
    if not client_id:
        return False
    try:
        return keyring.get_password(KEYRING_SERVICE, client_id) is not None
    except Exception:
        return False


def forget_saved_login(client_id: str) -> bool:
    """Delete the Twitch login saved for this Client ID, then check it is gone. True when no
    login is left for it."""
    client_id = (client_id or '').strip()
    if not client_id:
        return True
    with _login_lock:
        _forgotten[client_id] = _forgotten.get(client_id, 0) + 1
        try:
            keyring.delete_password(KEYRING_SERVICE, client_id)
        except keyring.errors.PasswordDeleteError:
            pass                            # nothing was saved
        except Exception:
            return False
    try:
        return keyring.get_password(KEYRING_SERVICE, client_id) is None
    except Exception:
        return False


class TwitchError(RuntimeError):
    status = 0                  # the HTTP status, when Twitch answered
    wait = None                 # the seconds Twitch asked to wait, when it did

    @property
    def passing(self) -> bool:
        """Twitch was busy or broken, or asked to slow down: worth asking again later."""
        return self.status == 429 or self.status >= 500


class TwitchAuthError(TwitchError):
    """The Twitch login was revoked, expired or lacks permission: reconnecting cannot fix it."""


class TwitchUnauthorized(TwitchAuthError):
    """HTTP 401. On a Helix call it can be only an expired access token: refreshing it once
    tells that apart from a revoked login."""


class TwitchLoginRevoked(TwitchAuthError):
    """The refresh token was refused: only signing in again helps."""


def asked_wait(headers, status: int) -> float | None:
    """The seconds an answer asks to wait: Retry-After (seconds or a date), or for a 429 the time in
    Ratelimit-Reset. None when it names none that can be used (a reset time further away than a rate
    limit lasts is this PC's clock, not a limit)."""
    headers = headers or {}
    raw = headers.get('Retry-After')
    if raw is not None:
        try:
            wait = float(raw)
        except (TypeError, ValueError):
            try:
                wait = parsedate_to_datetime(str(raw)).timestamp() - time.time()
            except (TypeError, ValueError, IndexError, OverflowError):
                wait = -1.0
        if math.isfinite(wait) and wait >= 0:
            return min(wait, RETRY_AFTER_MAX_SECONDS)
    if status == 429:
        try:
            wait = float(headers.get('Ratelimit-Reset') or 0) - time.time()
        except (TypeError, ValueError):
            return None
        if 0 < wait <= WAIT_MAX_SECONDS:
            return wait
    return None


class TwitchClient:
    def __init__(self, client_id, engine, on_status, on_message, on_device_code=None, rewards=None,
                 extra_scopes: str = '', ask_extra_scopes: bool = False):
        """``rewards``: a spindle.channel_points.ChannelPoints when the streamer turned Channel Points
        on, else None (nothing about rewards is subscribed to or asked for). ``extra_scopes`` is the
        one Channel Points scope; it is only requested at sign-in when ``ask_extra_scopes`` is True
        (the streamer clicked to allow it), so nobody else is ever asked to sign in again."""
        self.client_id = client_id.strip()
        self.rewards = rewards
        self.extra_scopes = (extra_scopes or '').strip()
        self.ask_extra_scopes = bool(ask_extra_scopes and self.extra_scopes)
        self.granted_scopes = None      # what the login actually allows, once known
        self.broadcaster_type = None    # 'affiliate', 'partner' or '' once known
        self.engine = engine
        self.on_status = on_status
        self.on_message = on_message
        self.on_device_code = on_device_code or (lambda code, url: None)
        self.running = False
        self._stopped = False           # stop() was called: this client never runs again
        self._leaving = Event()         # the same, for a sign-in waiting on its own thread
        self._forgotten = _forgotten.get(self.client_id, 0)
        self.token = None
        self.user_id = None
        self.user_name = None
        self._token_lock = RLock()
        self._seen = deque(maxlen=600)
        self._seen_set = set()
        # Do not reject broadcaster commands; filter Spindle's own replies by ID.
        self._sent_ids = deque(maxlen=600)
        self._sent_id_set = set()
        self._session = None            # one requests.Session for every call, closed on exit
        self._session_lock = RLock()
        self._loop = None               # the event loop run() is on, so stop() can wake it
        self._receiver = None           # the task reading from Twitch
        self._worker = None             # the task handling chat commands in order
        self._commands = None
        self._fatal = None              # a revoked login found while handling a command
        self._rewards_sync = None       # the task completing and refunding Channel Points redemptions
        self._session_id = None         # the EventSub session subscriptions are made on (None: not now)
        self._connection = 0            # one more for each session that has to be set up
        self._set_up = False            # everything was subscribed on it (as far as Twitch let it)
        self._stream_watched = False    # stream.online/offline are subscribed on that session, and it was read
        self._watch_lock = Lock()       # one thread at a time sets up the live state; the next three are its own
        self._watch_connection = 0
        self._stream_subs = set()       # of the two, those subscribed on that session
        self._live_tries = 0
        self._live_at = None            # when Twitch is asked again whether the stream is live (monotonic)
        # One thread at a time makes the redemption subscriptions fit the chosen reward. Never taken by
        # the interface or the reading loop. The next three are its own.
        self._reward_lock = Lock()
        self._reward_session = None     # the Channel Points session they are for
        self._reward_subs = {}          # reward id -> subscription id ('' when Twitch did not name it)
        self._reward_unsure = False     # an answer was lost: read which exist before making another
        self._following = set()         # tasks that do that, kept until they end
        self._lined_up = set()          # recorded redemptions waiting in the line now

    def _save_token(self):
        with _login_lock:
            if _forgotten.get(self.client_id, 0) == self._forgotten:    # else Disconnect deleted it meanwhile
                keyring.set_password(KEYRING_SERVICE, self.client_id, json.dumps(self.token))

    def _load_token(self):
        raw = keyring.get_password(KEYRING_SERVICE, self.client_id)
        return json.loads(raw) if raw else None

    def _http(self):
        with self._session_lock:
            if self._session is None:
                self._session = requests.Session()
                headers = getattr(self._session, 'headers', None)
                if headers is not None:
                    headers['User-Agent'] = _user_agent()
            return self._session

    def _close_http(self):
        with self._session_lock:
            session, self._session = self._session, None
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    @staticmethod
    def _request(method, url, session=None, **kwargs):
        response = (session or requests).request(method, url, timeout=15, **kwargs)
        if response.status_code >= 400:
            try:
                message = response.json().get('message', '')
            except ValueError:
                message = ''
            text = f'Twitch returned HTTP {response.status_code}: {message or response.text[:100]}'
            pending = any(word in text.lower() for word in ('authorization_pending', 'slow_down'))
            if response.status_code == 401:
                error = TwitchUnauthorized(text)
            elif response.status_code == 403 or (
                    response.status_code == 400 and url.startswith(_TOKEN_URL) and not pending):
                # Revoked, expired or missing permission: only a new login helps.
                error = TwitchAuthError(text)
            else:
                error = TwitchError(text)
            error.status = response.status_code
            error.wait = asked_wait(getattr(response, 'headers', None), response.status_code)
            raise error
        return response.json() if response.status_code != 204 else {}

    @staticmethod
    def _with_expiry(data):
        return {**data, 'expires_at': time.time() + int(data.get('expires_in', 3600))}

    def _refresh(self):
        if not self.token or not self.token.get('refresh_token'):
            raise TwitchError('Twitch login needs to be renewed.')
        data = self._request('POST', _TOKEN_URL, session=self._http(), data={
            'grant_type': 'refresh_token',
            'refresh_token': self.token['refresh_token'],
            'client_id': self.client_id,
        })
        self.token = self._with_expiry(data)
        self._save_token()  # rotating refresh token; must persist immediately

    def authorize(self):
        if not self.client_id:
            raise TwitchError('Enter your Twitch Application Client ID in Settings first.')
        try:
            self.token = self._load_token()
        except Exception as exc:
            raise TwitchError('Could not access your OS credential vault. No token was stored.') from exc
        from .channel_points import requested_scopes
        scopes = requested_scopes(SCOPES, self.extra_scopes if self.ask_extra_scopes else '')
        wanted = set(scopes.split())
        if self.token:
            try:
                data = self._request('GET', 'https://id.twitch.tv/oauth2/validate', session=self._http(),
                                     headers={'Authorization': f'Bearer {self.token["access_token"]}'})
                granted = set(data.get('scopes') or [])
                if data.get('client_id') == self.client_id and set(SCOPES.split()).issubset(granted):
                    self.granted_scopes = granted
                    if wanted <= granted:
                        return
                    # The streamer asked to allow Channel Points and this login does not: only a new
                    # sign-in can add a scope (a refresh never does).
                    self.token = None
            except (TwitchError, KeyError):
                pass
        if self.token:
            try:
                self._refresh()
                granted = self._token_scopes()
                if granted is None or not self.ask_extra_scopes or wanted <= granted:
                    self.granted_scopes = granted
                    return
            except TwitchError:
                self.on_status('Stored Twitch login expired. Please authorize again.')

        # Device Code Flow, supported for registered Twitch PUBLIC client apps.
        self._still_wanted()
        details = self._request('POST', 'https://id.twitch.tv/oauth2/device', session=self._http(), data={
            'client_id': self.client_id, 'scopes': scopes,
        })
        code, url = details['user_code'], details['verification_uri']
        self._still_wanted()                # stopped while Twitch answered: no code, and no browser, is opened
        self.on_device_code(code, url)
        self.on_status(f'Authorize Twitch in your browser. Your code is {code}.')
        webbrowser.open(url)
        deadline = time.monotonic() + min(int(details.get('expires_in', 1800)), 1800)
        interval = max(5, int(details.get('interval', 5)))
        while self.running and time.monotonic() < deadline:
            self._wait_for_answer(interval)
            self._still_wanted()            # stopped while waiting: Twitch is not asked for a login any more
            try:
                data = self._request('POST', _TOKEN_URL, session=self._http(), data={
                    'client_id': self.client_id,
                    'scopes': scopes,
                    'device_code': details['device_code'],
                    'grant_type': 'urn:ietf:params:oauth:grant-type:device_code',
                })
            except TwitchError as exc:
                error = str(exc).lower()
                if 'authorization_pending' in error:
                    continue
                if 'slow_down' in error:
                    interval += 5
                    continue
                if 'access_denied' in error or 'expired' in error:
                    raise TwitchError('Twitch authorization was denied or expired.') from exc
                raise
            self.token = self._with_expiry(data)
            self._save_token()
            self.granted_scopes = self._token_scopes()
            return
        raise TwitchError('Twitch authorization timed out or was canceled.')

    def _wait_for_answer(self, seconds):
        """Between two looks for the streamer's answer in the browser; stop() ends it at once."""
        self._leaving.wait(seconds)

    def _still_wanted(self):
        if self._stopped:
            raise TwitchError('Twitch authorization was canceled.')

    def _token_scopes(self):
        """The scopes a token response lists (Twitch sends them as 'scope'), or None if it does not."""
        scope = (self.token or {}).get('scope')
        if isinstance(scope, str):
            return set(scope.split())
        if isinstance(scope, (list, tuple)):
            return set(scope)
        return None

    def _headers(self):
        with self._token_lock:
            if self.token and self.token.get('expires_at', 0) < time.time() + 90:
                self._refresh()
            if not self.token:
                raise TwitchError('Twitch is not authenticated.')
            return {'Client-Id': self.client_id,
                    'Authorization': f'Bearer {self.token["access_token"]}'}

    def _refresh_after_401(self, refused_headers):
        """Refresh the access token Twitch refused, once however many calls were refused
        with it: a call that waited for the lock finds the token already renewed."""
        with self._token_lock:
            current = self.token and f'Bearer {self.token.get("access_token")}'
            if current and current != refused_headers.get('Authorization'):
                return                              # another call refreshed it meanwhile
            if not self.token or not self.token.get('refresh_token'):
                raise TwitchLoginRevoked('Twitch refused the login and there is nothing to renew it with.')
            try:
                self._refresh()
            except TwitchAuthError as exc:
                raise TwitchLoginRevoked(f'Twitch refused to renew the login: {exc}') from exc

    def _helix(self, method, endpoint, body=None):
        url = _HELIX_URL + endpoint
        headers = self._headers()
        try:
            return self._request(method, url, session=self._http(), headers=headers, json=body)
        except TwitchUnauthorized:
            # Usually an access token that expired early. A revoked login shows when the
            # refresh is refused (TwitchLoginRevoked); there is no second refresh or loop.
            self._refresh_after_401(headers)
            if (method, None) not in _RETRY_AFTER_401 and (method, endpoint) not in _RETRY_AFTER_401:
                raise TwitchError('Twitch refused the call with an expired login. '
                                  'The login was renewed; the call was not repeated.') from None
        return self._request(method, url, session=self._http(), headers=self._headers(), json=body)

    async def _send(self, message):
        # Twitch Send Chat Message accepts up to 500 chars. Leave room for future prefixes.
        result = await asyncio.to_thread(self._helix, 'POST', 'chat/messages', {
            'broadcaster_id': self.user_id,
            'sender_id': self.user_id,
            'message': message[:480],
        })
        receipts = result.get('data') or []
        if not receipts:
            raise TwitchError('Twitch did not confirm that the chat reply was sent.')
        receipt = receipts[0]
        if not receipt.get('is_sent', False):
            reason = receipt.get('drop_reason') or {}
            raise TwitchError('Twitch rejected the chat reply: ' + str(reason.get('message') or 'chat restrictions'))
        self._remember_sent(receipt.get('message_id'))

    def _first_seen(self, message_id):
        if not message_id or message_id in self._seen_set:
            return False
        if len(self._seen) == self._seen.maxlen:
            self._seen_set.discard(self._seen.popleft())
        self._seen.append(message_id)
        self._seen_set.add(message_id)
        return True

    def _remember_sent(self, message_id):
        if not message_id or message_id in self._sent_id_set:
            return
        if len(self._sent_ids) == self._sent_ids.maxlen:
            self._sent_id_set.discard(self._sent_ids.popleft())
        self._sent_ids.append(message_id)
        self._sent_id_set.add(message_id)

    @staticmethod
    def _command_of(event):
        """The chat command an event carries ('!sr', ...), or '' for ordinary chat."""
        message = ((event.get('message') or {}).get('text') or '').strip()
        command = message.split(maxsplit=1)[0].casefold() if message else ''
        return command if command in _COMMANDS else ''

    async def _process_chat_event(self, event):
        """Handle broadcaster and viewer commands without echoing bot replies."""
        message = ((event.get('message') or {}).get('text') or '').strip()
        command = self._command_of(event)
        if not command:
            return
        if event.get('message_id') in self._sent_id_set:
            return
        sender_id = str(event.get('chatter_user_id') or '')
        if not sender_id:
            self.on_status('Received a chat command without a sender ID; ignored.')
            return
        sender_name = event.get('chatter_user_name') or 'viewer'
        badges = {badge.get('set_id') for badge in event.get('badges', [])}
        # Trust Twitch's authenticated sender ID, not the visible username.
        # Mods remain moderators but do not inherit broadcaster exemptions.
        is_broadcaster = bool(self.user_id and sender_id == self.user_id)
        is_moderator = is_broadcaster or bool({'moderator', 'broadcaster'} & badges)
        # Roles for request limits, from Twitch's badges only (a founder is a subscriber).
        roles = frozenset(({'subscriber'} if {'subscriber', 'founder'} & badges else set())
                          | ({'vip'} if 'vip' in badges else set()))
        self.on_message(f'Received from @{sender_name}: {message}')
        try:
            response = await asyncio.to_thread(
                self.engine.handle, sender_id, sender_name, message,
                is_moderator, is_broadcaster, roles,
            )
        except Exception as exc:
            self.on_status(f'Could not process {command}: {str(exc)[:160]}')
            return
        if not response:
            return
        try:
            await self._send(response)
        except Exception as exc:
            self.on_status(f'Command processed, but Twitch reply failed: {str(exc)[:160]}')
            if isinstance(exc, TwitchLoginRevoked):
                raise                       # the worker stops the client: nothing else can work
        else:
            self.on_message(Said(f'Replied to @{sender_name}: {response}', getattr(response, 'spotify_since', None)))

    async def _pause(self, seconds):
        """Wait before reconnecting; returns early once stop() is called."""
        end = time.monotonic() + seconds
        while self.running and time.monotonic() < end:
            await asyncio.sleep(min(0.25, max(0.0, end - time.monotonic())))

    # ---------------------------------------------------------------- receiving and handling

    def _admit(self, event):
        """Put a chat command in line for the worker, in arrival order. Ordinary chat is
        not queued. A full line drops the command and says so; nothing is answered for it."""
        command = self._command_of(event)
        if not command:
            return
        try:
            self._commands.put_nowait(event)
        except asyncio.QueueFull:
            name = event.get('chatter_user_name') or 'a viewer'
            self.on_status(f'Spindle is overloaded: {command} from @{name} was dropped and not processed. '
                           'They can send it again in a moment.')

    def _admit_redemption(self, message_id, event):
        """Put a Channel Points redemption in the same line as chat commands, so the two are handled
        in the order they came. A full line drops it and says so; it stays open in Twitch."""
        try:
            self._commands.put_nowait(('redemption', message_id, event))
        except asyncio.QueueFull:
            name = event.get('user_name') or 'a viewer'
            self.on_status(f'Spindle is overloaded: a Channel Points request from @{name} was not processed. It '
                           "stays open in your Twitch reward queue.")

    async def _process_redemption(self, kind, message_id, event):
        rewards = self.rewards
        if rewards is None:
            return
        if kind == 'resume':
            text = await asyncio.to_thread(rewards.admit_recorded, event, broadcaster_id=str(self.user_id or ''))
        else:
            name = event.get('user_name') or event.get('user_login') or 'viewer'
            self.on_message(f'Channel Points from @{name}: {str(event.get("user_input") or "")[:200]}')
            text = await asyncio.to_thread(rewards.process, event, message_id, broadcaster_user_id=self.user_id,
                                           client=self)
        if not text:
            return
        try:
            await self._send(text)
        except Exception as exc:
            self.on_status(f'Channel Points request processed, but Twitch reply failed: {str(exc)[:160]}')
            if isinstance(exc, TwitchLoginRevoked):
                raise
        else:
            self.on_message(Said(f'Replied: {text}', getattr(text, 'spotify_since', None)))

    def _subscribe_rewards(self, session_id):
        """Set Channel Points up on a new session: subscribe to the chosen reward's redemptions. A
        refusal turns them off with a sentence saying why, until the next connection or another choice;
        chat is never affected (only a refused login is)."""
        rewards = self.rewards
        # Decisions shown before this connection are refused from here on.
        if not rewards.session_started(str(self.user_id or ''), self, client_id=self.client_id,
                                       granted_scopes=self.granted_scopes, broadcaster_type=self.broadcaster_type):
            return                          # stopped meanwhile: another connection may have its place
        self._session_id = session_id
        state = rewards.eligibility()
        if not state.can_admit and state.state != 'off':
            self.on_status(f'Channel Points: {state.sentence}')
        self._follow_reward(welcome=True)

    def follow_reward(self) -> None:
        """The chosen reward, or whether its redemptions can be taken, changed while connected: make the
        subscriptions fit now rather than at the next connection. Safe from any thread; does nothing
        when not connected (a new connection, or one being moved, does it once it is welcomed)."""
        loop = self._loop
        if self.rewards is None or not self.running or loop is None or not self._session_id:
            return

        def start():
            task = loop.create_task(self._follow_now())
            self._following.add(task)
            task.add_done_callback(self._following.discard)
        try:
            loop.call_soon_threadsafe(start)
        except RuntimeError:
            pass                                # the loop has already closed

    async def _follow_now(self):
        try:
            await asyncio.to_thread(self._follow_reward)
        except TwitchLoginRevoked as exc:
            self._login_gone(exc)
        except Exception as exc:
            self.on_status(f'Channel Points could not be set up: {str(exc)[:160]}')
            self.rewards.follow_later(self, None, None)     # not left at 'setting up' for ever

    def _follow_reward(self, welcome=False):
        """End with exactly one redemption subscription on this session, for the chosen reward, and tell
        ``rewards`` once Twitch confirmed it. What is there already is never subscribed again; after an
        answer that was lost, Twitch is asked which exist first. The reward left behind is unsubscribed
        last: its recorded redemptions are still taken and settled. When Twitch is busy, the rest waits
        as long as it asked to and is tried again from ``_keep_up``."""
        rewards = self.rewards
        with self._reward_lock:
            chosen = rewards.reward_to_follow(self)
            if chosen is None or not self._session_id or not rewards.follow_begins():
                return
            session, reward_id = chosen
            if self._reward_session != session:
                self._reward_session, self._reward_subs, self._reward_unsure = session, {}, False
            try:
                if rewards.eligibility().can_admit and not self._subscribe_reward(session, reward_id, welcome):
                    return
                self._drop_other_rewards(session, reward_id)
            except TwitchLoginRevoked:
                raise
            except (TwitchError, requests.RequestException) as exc:     # while letting go of another reward
                if not isinstance(exc, TwitchError) or exc.status >= 500:
                    self._reward_unsure = True      # it may be gone: never taken as subscribed without asking
                rewards.follow_later(self, session, getattr(exc, 'wait', None),
                                     asked=getattr(exc, 'status', 0) == 429 or getattr(exc, 'wait', None) is not None)
                return
            rewards.follow_done()

    def _subscribe_reward(self, session, reward_id, welcome) -> bool:
        """The chosen reward's subscription. False when it does not exist now; ``rewards`` was told why."""
        from .channel_points import subscription_body
        rewards, session_id = self.rewards, self._session_id
        try:
            if self._reward_unsure:
                self._reward_subs, self._reward_unsure = self._listed_rewards(session_id), False
            if reward_id not in self._reward_subs:
                if not rewards.verify_reward(self, self.user_id):
                    return False
                try:
                    answer = self._helix('POST', 'eventsub/subscriptions',
                                         subscription_body(self.user_id, reward_id, session_id))
                except TwitchError as exc:
                    if exc.status != 409:
                        raise
                    # It exists already: on this session, or it would not bring anything here.
                    listed = self._listed_rewards(session_id)
                    if reward_id not in listed:
                        raise
                    answer = {'data': [{'id': listed[reward_id]}]}
                data = answer.get('data') or [{}]
                self._reward_subs[reward_id] = str(data[0].get('id') or '')
        except TwitchLoginRevoked:
            raise
        except (TwitchError, requests.RequestException) as exc:
            lost = not isinstance(exc, TwitchError)
            self._reward_unsure = self._reward_unsure or lost or exc.status >= 500
            if self._session_id != session_id:
                return False                    # the session was moved or lost meanwhile: done again on the next welcome
            if lost or exc.passing:
                rewards.follow_later(self, session, getattr(exc, 'wait', None), reward_id=reward_id,
                                     asked=not lost and (exc.status == 429 or exc.wait is not None))
            else:
                rewards.disable('Channel Points requests are off: Twitch refused the subscription '
                                f'({str(exc)[:120]}). Chat requests keep working.', self,
                                session=session, reward_id=reward_id)
            return False
        rewards.reward_followed(self, session, reward_id, announce=not welcome)
        return True

    def _drop_other_rewards(self, session, reward_id):
        listed = None
        for other in [r for r in list(self._reward_subs) if r != reward_id]:
            if self.rewards.reward_to_follow(self) != (session, reward_id):
                return                          # another choice since: its own turn comes next
            self.rewards.reward_dropped(self, other)
            subscription = self._reward_subs.get(other)
            if subscription is None:
                continue                        # Twitch ended it meanwhile
            if not subscription:
                listed = self._listed_rewards(self._session_id) if listed is None else listed
                subscription = listed.get(other)
            if subscription:
                try:
                    self._helix('DELETE', 'eventsub/subscriptions?id=' + quote(subscription, safe=''))
                except TwitchError as exc:
                    if exc.status != 404:       # 404: it is gone already
                        raise
            self._reward_subs.pop(other, None)

    def _listed_rewards(self, session_id) -> dict:
        """The redemption subscriptions Twitch has on this session: reward id -> subscription id."""
        answer = self._helix('GET', 'eventsub/subscriptions?status=enabled') or {}
        return {str((item.get('condition') or {}).get('reward_id') or ''): str(item.get('id') or '')
                for item in answer.get('data') or () if isinstance(item, dict)
                and item.get('type') == _REDEMPTION_ADD
                and (item.get('transport') or {}).get('session_id') == session_id}

    def _reward_revoked(self, payload):
        """Twitch ended a redemption subscription. The one of a reward left behind changes nothing."""
        condition = ((payload.get('payload') or {}).get('subscription') or {}).get('condition') or {}
        reward_id = str(condition.get('reward_id') or '')
        self._reward_subs.pop(reward_id, None)
        if reward_id and reward_id != self.rewards.settings.channel_points_reward_id:
            return
        self.rewards.permission_lost(
            'Twitch ended the Channel Points subscription (the permission or the reward '
            'changed). Chat requests keep working.', self)

    def _end_rewards(self):
        """This connection is gone (dropped, stopped or refused): Channel Points write nothing for it
        any more. Not called when Twitch moves the session to another server."""
        if self.rewards is not None:
            self.rewards.session_ended(self)

    def _set_live(self, live, given_up=False):
        """Tell the engine whether the stream is live (None: not known, so 'Only while live' waits;
        ``given_up``: and Twitch will not say on this connection, so a paid request does not wait).
        A connection that was stopped cannot change what a newer one found out."""
        if not hasattr(self.engine, 'stream_live'):
            return
        with _live_lock:
            said_by = getattr(self.engine, 'stream_live_from', None)
            if ((live is not None or given_up) and self._stopped) or (live is None and said_by not in (None, self)):
                return
            self.engine.stream_live_from = None if live is None else self
            self.engine.live_given_up = bool(given_up)
            if self.engine.stream_live is not live:
                self.engine.stream_live = live

    def _wants_stream(self) -> bool:
        return bool(getattr(getattr(self.engine, 'settings', None), 'live_only', False))

    def _watch_stream(self, session_id):
        """Follow the stream going live and offline on this session, then read once whether it is
        live now. Subscribing first leaves no gap. Twitch is read once per connection, never polled,
        and only while 'Only while live' is on. A refusal leaves chat working; only 'Only while
        live' then waits, and says why. With Channel Points on, a busy Twitch is asked a few times
        more (``_keep_up``), because paid requests wait for the answer."""
        with self._watch_lock:
            if self._watch_connection != self._connection:
                self._watch_connection, self._stream_watched = self._connection, False
                self._stream_subs, self._live_tries = set(), 0
            if self._stream_watched or not session_id:
                return
            self._live_at = None
            try:
                for kind in (_STREAM_ONLINE, _STREAM_OFFLINE):
                    if kind in self._stream_subs:
                        continue
                    try:
                        self._helix('POST', 'eventsub/subscriptions', {
                            'type': kind, 'version': '1',
                            'condition': {'broadcaster_user_id': self.user_id},
                            'transport': {'method': 'websocket', 'session_id': session_id},
                        })
                    except TwitchError as exc:
                        if exc.status != 409:   # 409: it exists on this session already
                            raise
                    self._stream_subs.add(kind)
                answer = self._helix('GET', 'streams?user_id=' + quote(str(self.user_id), safe='')) or {}
            except TwitchLoginRevoked:
                raise
            except TwitchError as exc:
                self._live_unanswered(exc)
                return
            if self._session_id is None:
                return                          # the connection was lost meanwhile: read again on the next
            self._stream_watched = True
            streams = answer.get('data') if isinstance(answer, dict) else None
            self._set_live(bool(streams) and any(
                isinstance(item, dict) and item.get('type') == 'live' for item in streams))

    def _live_unanswered(self, exc):
        """Twitch did not say whether the stream is live. Asked again only for paid requests, a few times;
        after that they are answered as chat requests are, and Spindle's own reward returns the points."""
        if self._session_id is None:
            return                              # the connection was lost or is being moved: asked again on the next
        self._live_tries += 1
        wait = getattr(exc, 'wait', None)
        if wait is None:
            wait = LIVE_RETRY_SECONDS * 2 ** (self._live_tries - 1)
        again = (self.rewards is not None and getattr(exc, 'passing', True) and self._live_tries < LIVE_TRIES
                 and wait <= WAIT_MAX_SECONDS)
        self._live_at = time.monotonic() + wait if again else None
        self._set_live(None, given_up=not again)
        if not self._wants_stream():
            return
        if self._live_tries == 1:
            self.on_status('Spindle cannot tell whether the stream is live '
                           f'({str(exc)[:120]}), so viewers\' requests are refused until it can. Chat keeps working.')
        elif not again:
            self.on_status('Twitch still does not say whether the stream is live, so Channel Points requests are '
                           'refused too.')

    def watch_stream(self) -> None:
        """'Only while live' was turned on while connected: start following the stream now rather
        than at the next connection. Safe from any thread; does nothing when not connected."""
        loop, session_id = self._loop, self._session_id
        if not self.running or loop is None or not session_id or self._stream_watched:
            return

        try:
            loop.call_soon_threadsafe(lambda: loop.create_task(asyncio.to_thread(self._look_whether_live)))
        except RuntimeError:
            pass                                # the loop has already closed

    def _look_whether_live(self):
        """``_watch_stream`` outside a welcome, where a failure must not end the connection."""
        try:
            self._watch_stream(self._session_id)
        except TwitchLoginRevoked as exc:       # shows on the next chat call too
            self._set_live(None)
            self.on_status(f'Spindle cannot tell whether the stream is live: {str(exc)[:160]}')
        except Exception as exc:                # the network: it may work the next time
            self._live_unanswered(exc)

    async def _sync_rewards(self):
        """Complete or refund redemptions as their songs are confirmed or removed, until stopped."""
        while True:
            try:
                await asyncio.to_thread(self.rewards.sync_once, self)
                await self._keep_up()
            except Exception as exc:
                self.on_status(f'Channel Points could not be updated: {str(exc)[:160]}')
            await asyncio.sleep(REWARDS_SYNC_SECONDS)

    async def _keep_up(self):
        """What this connection still owes Channel Points: an answer Twitch could not give yet, once it
        is time to ask again, and the paid requests that waited for one."""
        if not self._set_up:
            return
        if self._live_at is not None and time.monotonic() >= self._live_at and self._wants_stream():
            await asyncio.to_thread(self._look_whether_live)
        if self.rewards.follow_due():
            await self._follow_now()
        self._line_up(self.rewards.released())

    async def _resume_recorded(self):
        """Redemptions recorded earlier (before Spindle stopped, the connection dropped or an admission
        failed) but neither admitted nor refused yet: once each, before anything that arrives now."""
        items = await asyncio.to_thread(self.rewards.resume, str(self.user_id or ''))
        self._line_up([item.key for item in items])

    def _line_up(self, keys):
        for key in keys:
            if key in self._lined_up:
                continue                        # still in the line since the last connection
            try:
                self._commands.put_nowait(('resume', '', key))
            except asyncio.QueueFull:
                return                          # the rest wait for the next connection
            self._lined_up.add(key)

    async def _work(self):
        """Handle queued chat commands one at a time, oldest first. Survives reconnects; ends
        only when cancelled."""
        while True:
            event = await self._commands.get()
            try:
                if isinstance(event, tuple):
                    if event[0] == 'resume':
                        self._lined_up.discard(event[2])
                    await self._process_redemption(*event)
                else:
                    await self._process_chat_event(event)
            except TwitchLoginRevoked as exc:
                self._login_gone(exc)
                return
            except Exception as exc:
                self.on_status(f'Could not process a chat command: {str(exc)[:160]}')
            finally:
                self._commands.task_done()

    def _login_gone(self, exc):
        """A refused login found outside the reading loop: nothing else can work, so the client ends."""
        self._fatal = exc
        self.running = False
        if self._receiver is not None:
            self._receiver.cancel()

    def _report_revoked(self):
        # Retrying cannot fix a revoked or invalid login: stop and ask for a new one. The
        # interface offers Reconnect Twitch, which signs in again.
        self.on_status('Twitch connection failed: the Twitch login was revoked or has expired. '
                       'Click Reconnect Twitch to sign in again.')
        self.running = False

    async def _listen(self):
        """Read from Twitch and handle chat commands until stop() or a revoked login."""
        self._fatal = None
        self._commands = asyncio.Queue(maxsize=COMMAND_QUEUE_SIZE)
        worker = self._worker = asyncio.create_task(self._work(), name='Twitch commands')
        if self.rewards is not None:
            self._rewards_sync = asyncio.create_task(self._sync_rewards(), name='Twitch Channel Points')
        receiver = self._receiver = asyncio.create_task(self._receive(), name='Twitch EventSub')
        if not self.running:
            receiver.cancel()                       # stop() came before the task existed
        try:
            await receiver
        except asyncio.CancelledError:
            if self.running and self._fatal is None:
                raise                               # cancelled from outside: pass it on
        finally:
            self._receiver = None
            worker.cancel()
            sync, self._rewards_sync = self._rewards_sync, None
            if sync is not None:
                sync.cancel()
            await asyncio.gather(worker, *([sync] if sync is not None else []), return_exceptions=True)
            self._worker = None
            left = 0
            while not self._commands.empty():
                self._commands.get_nowait()
                left += 1
            if left:
                self.on_status(f'{left} chat command{"s" if left != 1 else ""} left unprocessed '
                               'because Spindle left Twitch chat.')
        if self._fatal is not None:
            self._report_revoked()

    async def _receive(self):
        connection_url = _EVENTSUB_URL
        reuse_subscription = False
        delay = RECONNECT_FIRST_SECONDS
        while self.running:
            try:
                async with websockets.connect(connection_url, ping_interval=20, ping_timeout=20) as ws:
                    self.on_status('Connecting to Twitch EventSub…')
                    reconnecting = False
                    messages = ws.__aiter__()
                    timeout = WELCOME_TIMEOUT_SECONDS
                    while True:
                        try:
                            raw = await asyncio.wait_for(messages.__anext__(), timeout)
                        except StopAsyncIteration:
                            break                   # Twitch closed the connection
                        except asyncio.TimeoutError:
                            raise TwitchError(f'Twitch went quiet for {timeout:g} s; '
                                              'the connection looks dead.') from None
                        if not self.running:
                            return
                        payload = json.loads(raw)
                        metadata = payload.get('metadata', {})
                        msg_type = metadata.get('message_type')
                        if msg_type == 'session_welcome':
                            session = payload['payload']['session']
                            timeout = self._keepalive_timeout(session)
                            self._session_id = session.get('id')
                            if not reuse_subscription:
                                self._connection += 1
                                self._stream_watched = False
                                self._live_at = None
                                await asyncio.to_thread(self._helix, 'POST', 'eventsub/subscriptions', {
                                    'type': 'channel.chat.message', 'version': '1',
                                    'condition': {'broadcaster_user_id': self.user_id,
                                                  'user_id': self.user_id},
                                    'transport': {'method': 'websocket', 'session_id': session['id']},
                                })
                                if self._wants_stream():
                                    await asyncio.to_thread(self._watch_stream, session['id'])
                                if self.rewards is not None:
                                    await asyncio.to_thread(self._subscribe_rewards, session['id'])
                                    await self._resume_recorded()
                                self._set_up = True
                            else:                   # what was chosen while Twitch moved the session
                                if self._wants_stream():
                                    self.watch_stream()
                                self.follow_reward()
                            reuse_subscription = False
                            delay = RECONNECT_FIRST_SECONDS
                            self.on_status(f'Connected to Twitch chat as @{self.user_name}')
                        elif msg_type == 'session_keepalive':
                            continue                # proof of life; the timer starts again
                        elif msg_type == 'notification' and metadata.get('subscription_type') == 'channel.chat.message':
                            # Twitch may deliver a message twice, also across a reconnect.
                            if not self._first_seen(metadata.get('message_id')):
                                continue
                            self._admit(payload.get('payload', {}).get('event', {}))
                        elif (msg_type == 'notification' and self.rewards is not None
                              and metadata.get('subscription_type') == _REDEMPTION_ADD):
                            # Twitch may deliver a redemption twice too; the ledger also refuses
                            # one it has seen in an earlier session (spindle.channel_points).
                            if not self._first_seen(metadata.get('message_id')):
                                continue
                            self._admit_redemption(metadata.get('message_id') or '',
                                                   payload.get('payload', {}).get('event', {}))
                        elif msg_type == 'notification' and metadata.get('subscription_type') in (
                                _STREAM_ONLINE, _STREAM_OFFLINE):
                            self._set_live(metadata.get('subscription_type') == _STREAM_ONLINE)
                        elif msg_type == 'session_reconnect':
                            new_url = payload.get('payload', {}).get('session', {}).get('reconnect_url')
                            if new_url and new_url.startswith('wss://eventsub.wss.twitch.tv/'):
                                connection_url = new_url
                                reuse_subscription = True
                                reconnecting = True
                                self._session_id = None     # nothing new is subscribed on the one being left
                                break
                            raise TwitchError('Twitch sent an invalid reconnect URL.')
                        elif msg_type == 'revocation':
                            revoked = (metadata.get('subscription_type')
                                       or payload.get('payload', {}).get('subscription', {}).get('type'))
                            if revoked in (_STREAM_ONLINE, _STREAM_OFFLINE):
                                self._set_live(None, given_up=True)     # not known until the next connection
                                continue
                            if self.rewards is not None and revoked == _REDEMPTION_ADD:
                                self._reward_revoked(payload)
                                continue
                            raise TwitchAuthError('Twitch chat permission was revoked.')
                    if reconnecting:
                        continue
                    raise TwitchError('Twitch closed the connection.')
            except TwitchAuthError:
                self._end_rewards()
                self._report_revoked()
                return
            except Exception as exc:
                self._session_id, self._set_up = None, False
                self._end_rewards()
                self.on_status(f'Twitch disconnected: {str(exc)[:160]} Reconnecting in {delay} s.')
                connection_url = _EVENTSUB_URL
                reuse_subscription = False
                self._set_live(None)        # unknown while disconnected; read again on welcome
            if self.running:
                await self._pause(delay)
                delay = min(delay * 2, RECONNECT_MAX_SECONDS)

    @staticmethod
    def _keepalive_timeout(session):
        try:
            seconds = float(session.get('keepalive_timeout_seconds') or KEEPALIVE_DEFAULT_SECONDS)
        except (TypeError, ValueError):
            seconds = KEEPALIVE_DEFAULT_SECONDS
        if seconds <= 0:
            seconds = KEEPALIVE_DEFAULT_SECONDS
        return seconds + KEEPALIVE_MARGIN_SECONDS

    async def run(self):
        self.running = True
        if self._stopped:                   # stopped before its thread got here (Reconnect clicked twice)
            self.running = False
            return
        self._loop = asyncio.get_running_loop()
        try:
            await asyncio.to_thread(self.authorize)
            identity = await asyncio.to_thread(self._helix, 'GET', 'users')
            user = identity['data'][0]
            self.user_id, self.user_name = user['id'], user['login']
            # The broadcaster is never a viewer the blocklist can stop.
            getattr(self.engine, 'broadcaster_ids', set()).add(str(self.user_id))
            self.broadcaster_type = str(user.get('broadcaster_type') or '')
            await self._listen()
        except asyncio.CancelledError:
            if self.running:
                raise
        except TwitchLoginRevoked:
            self._report_revoked()
        except Exception as exc:
            self.on_status(f'Twitch connection failed: {str(exc)[:180]}')
        finally:
            self.running = False
            self._end_rewards()
            self._loop = None
            self._set_live(None)
            self._close_http()

    def stop(self):
        """Leave chat. Safe from any thread: the reader is woken at once, the command worker
        is cancelled, and run() returns and closes the HTTP session."""
        self._stopped = True
        self.running = False
        self._leaving.set()
        self._end_rewards()
        loop, receiver = self._loop, self._receiver
        if loop is not None and receiver is not None:
            try:
                loop.call_soon_threadsafe(receiver.cancel)
            except RuntimeError:
                pass                                # the loop has already closed
