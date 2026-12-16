"""Which music service requests go to, and the streamer's Spotify connection.

Apple Music is the default and needs nothing set up. Spotify is opt-in: the streamer creates a
free app in Spotify's developer dashboard, pastes its Client ID in Settings and signs in with
their own account (:mod:`spindle.providers.spotify`). This module is what Settings drives:

* the Client ID (changing it deletes the sign-in saved for the previous one),
* sign-in and cancel,
* switching where requests go (through :class:`spindle.providers.runtime.ProviderRuntime`, so
  intake, delivery and the window change together, and only when nothing is unresolved),
* "Disconnect and delete": sign out, delete the saved sign-in, and delete every Spotify request
  from this PC (the database and its upgrade backups), then go back to Apple Music.

Nothing here reads or keeps the streamer's Spotify profile, and nothing is sent anywhere but
Spotify's own Web API.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .providers.session import ProviderSession, ProviderSwitchBlocked, display_name

log = logging.getLogger('spindle.music_service')

APPLE = 'apple_music'
SPOTIFY = 'spotify'


@dataclass(frozen=True)
class SpotifyState:
    set_up: bool                # a valid Client ID is saved
    client_id: str
    connection: str             # 'connected', 'pending', 'signed_out' or 'not_set_up'
    message: str                # the last thing worth saying (a sign-in error, a result)
    active: bool                # requests go to Spotify now
    remembers: bool             # the sign-in is kept in Windows Credential Manager
    redirect_uri: str

    @property
    def headline(self) -> str:
        if not self.set_up:
            return 'Not set up. Add your Spotify app\'s Client ID below.'
        return {'connected': 'Connected to Spotify.',
                'pending': 'Waiting for you to allow Spindle in the browser…',
                'signed_out': 'Not signed in to Spotify.'}.get(self.connection, 'Not signed in to Spotify.')


class MusicService(QObject):
    changed = Signal()          # the Spotify state changed (emitted from any thread; connect queued)

    def __init__(self, window, account=None, account_factory=None):
        super().__init__(window)
        self.window = window
        self._factory = account_factory
        self.account = None
        self.session = None
        self.message = ''
        if account is not None:
            self._adopt(account)
        else:
            self._open(window.settings.spotify_client_id)

    # Accounts -----------------------------------------------------------------------------
    def _make_account(self, client_id: str):
        if self._factory is not None:
            return self._factory(client_id, self._account_changed)
        from .providers.spotify.account import SpotifyAccount
        return SpotifyAccount(client_id, on_change=self._account_changed)

    def _open(self, client_id: str) -> None:
        from .providers.spotify.account import normalize_client_id
        client_id = normalize_client_id(client_id)
        if not client_id:
            return
        try:
            self._adopt(self._make_account(client_id))
        except Exception as exc:        # Credential Manager unusable, for example: Apple Music still works
            log.warning('Spotify could not be prepared: %s', type(exc).__name__)
            self.message = 'Spotify could not be prepared on this PC.'

    def _adopt(self, account) -> None:
        account.on_change = self._account_changed
        self.account = account
        self.session = ProviderSession.spotify(account)

    def _account_changed(self) -> None:
        try:
            self.window.auto_queue.wake()      # a sign-in lets waiting requests go
        except Exception:
            pass
        self.changed.emit()

    def close(self) -> None:
        if self.account is not None:
            self.account.close()

    # What Settings shows ------------------------------------------------------------------
    @property
    def active(self) -> str:
        return self.window._active_session().name

    def state(self) -> SpotifyState:
        from .providers.spotify.account import REDIRECT_URI
        account = self.account
        if account is None:
            return SpotifyState(False, '', 'not_set_up', self.message, False, False, REDIRECT_URI)
        return SpotifyState(True, account.client_id, account.connection(), account.last_message or self.message,
                            self.active == SPOTIFY, account.remembers_sign_in, account.redirect_uri)

    # Client ID ----------------------------------------------------------------------------
    def set_client_id(self, value: str) -> str:
        """Save a new Client ID (or remove it with ''). Returns a sentence for Settings."""
        from .providers.spotify.account import forget_saved_sign_in, normalize_client_id
        value = (value or '').strip()
        client_id = normalize_client_id(value)
        if value and not client_id:
            return ('That is not a Client ID. Copy the 32 letters and digits shown as "Client ID" in your app\'s '
                    'settings in the Spotify developer dashboard.')
        current = self.account.client_id if self.account is not None else ''
        if client_id == current:
            return 'That Client ID is already saved.' if client_id else ''
        if self.active == SPOTIFY:
            return 'Requests go to Spotify now. Switch to Apple Music first, then change the Client ID.'
        if self.account is not None:
            old = self.account
            old.disconnect()            # deletes the sign-in saved for the previous Client ID
            old.close()
            self.account = None
            self.session = None
            self.window.alternate_session = None
        elif current:
            forget_saved_sign_in(current)
        self.window.settings.spotify_client_id = client_id
        self.window.settings.save()
        self.message = ''
        if client_id:
            self._open(client_id)
            if self.session is not None:
                self.window.alternate_session = self.session
                self.window._ensure_runtime()
        self.changed.emit()
        if not client_id:
            return 'Removed the Client ID and the Spotify sign-in saved on this PC.'
        if self.session is None:
            return self.message or 'Spotify could not be prepared on this PC.'
        return 'Saved. Now sign in to Spotify.'

    # Sign-in ------------------------------------------------------------------------------
    def sign_in(self) -> str:
        if self.account is None:
            return 'Add your Spotify app\'s Client ID first.'
        if not self.account.sign_in():
            return 'A sign-in is already waiting in your browser.'
        return ''

    def cancel_sign_in(self) -> None:
        if self.account is not None:
            self.account.cancel_sign_in()

    # Switching ----------------------------------------------------------------------------
    def target(self, name: str):
        if name == APPLE:
            return self.window.apple_session
        if name == SPOTIFY:
            return self.session
        return None

    def switch_summary(self, name: str) -> str:
        """What switching to ``name`` would do, for the confirmation (or why it cannot)."""
        target = self.target(name)
        if target is None:
            return 'Set up Spotify first: add your app\'s Client ID and sign in.'
        if self.window.runtime is None:
            return ''
        return self.window.runtime.summary(target).sentence()

    def switch_to(self, name: str) -> tuple:
        """Send requests to ``name`` ('apple_music' or 'spotify'). Returns (switched, sentence)."""
        target = self.target(name)
        if target is None:
            return False, 'Set up Spotify first: add your app\'s Client ID and sign in.'
        if self.active == name:
            return True, f'Requests already go to {display_name(name)}.'
        self.window._ensure_runtime()
        try:
            self.window.switch_provider(target)
        except ProviderSwitchBlocked as exc:
            return False, str(exc)
        self.window.settings.music_service = name
        self.window.settings.save()
        self.changed.emit()
        return True, f'Requests now go to {display_name(name)}.'

    def restore_choice(self) -> None:
        """At start: go back to Spotify if that is where requests went last time."""
        if self.window.settings.music_service != SPOTIFY or self.session is None:
            return
        ok, sentence = self.switch_to(SPOTIFY)
        if not ok:
            self.window.log(f'Requests stay with Apple Music for now: {sentence}')

    # Disconnect and delete ----------------------------------------------------------------
    def disconnect_and_delete(self) -> str:
        """Sign out, delete the saved sign-in and every Spotify request on this PC, and send requests
        to Apple Music again. Refused only while a request is being sent to Spotify."""
        window = self.window
        worker = window.auto_queue
        if self.account is None:
            return 'Spotify is not set up.'
        if worker._attempt_lock.locked():
            return 'A request is being sent to Spotify right now. Try again in a moment.'
        unlinked = self.account.disconnect()
        purged = None
        with window.engine.intake_lock:
            if worker._attempt_lock.acquire(timeout=5):
                try:
                    purged = window.store.purge_provider(SPOTIFY)
                finally:
                    worker._attempt_lock.release()
        if purged is None:
            return ('Signed out of Spotify, but Spindle was busy sending a request and could not delete the Spotify '
                    'requests yet. Choose Disconnect and delete again.')
        if self.active == SPOTIFY:
            ok, sentence = self.switch_to(APPLE)
            if not ok:
                window.log(f'Could not switch back to Apple Music: {sentence}')
        window.settings.music_service = APPLE
        window.settings.save()
        window.refresh_queue()
        n = purged['deleted']
        signed_out = unlinked.message.split(' To revoke')[0].replace('Signed out', 'Signed out of Spotify', 1)
        parts = [signed_out,
                 f'Deleted {n} Spotify request{"s" if n != 1 else ""} from this PC'
                 + (f', including {purged["backups"]} backup file{"s" if purged["backups"] != 1 else ""}'
                    if purged['backups'] else '') + '.']
        if purged['backup_failures']:
            parts.append(f'{purged["backup_failures"]} backup file(s) could not be changed; they are in Spindle\'s '
                         'data folder (requests.db.*.bak) and can be deleted by hand.')
        parts.append('To remove Spindle\'s access at Spotify as well, open your Spotify account\'s Apps page.')
        self.message = ' '.join(parts)
        self.account.last_message = self.message
        self.changed.emit()
        return self.message

    def prune(self) -> int:
        """Delete finished Spotify requests past their retention (spindle.queue_store)."""
        try:
            return self.window.store.prune_spotify()
        except Exception:
            return 0
