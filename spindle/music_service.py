"""Which music service requests go to, and the streamer's Spotify connection.

Apple Music is the default and needs nothing set up. Spotify is opt-in: the streamer creates a
free app in Spotify's developer dashboard, pastes its Client ID in Settings and signs in with
their own account (:mod:`spindle.providers.spotify`). This module is what Settings drives:

* the Client ID (changing it deletes the sign-in saved for the previous one, and sets aside the
  Spotify requests taken for it: they are never sent through another app),
* sign-in and cancel,
* switching where requests go (through :class:`spindle.providers.runtime.ProviderRuntime`, so
  intake, delivery and the window change together, and only when nothing is unresolved),
* "Disconnect and delete": in one step with intake and delivery (nothing can be taken or sent
  meanwhile), delete every Spotify request from this PC (the database and its upgrade backups),
  sign out and delete the saved sign-in, and go back to Apple Music.

A saved sign-in that Windows Credential Manager refuses to delete is never used again: its Client
ID is remembered in the settings (``spotify_undeleted_sign_ins``) and Spindle tries to delete it at
every start until it is gone, or until a new sign-in for that Client ID replaces it.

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

    def __init__(self, window, account=None, account_factory=None, forget=None):
        super().__init__(window)
        self.window = window
        self._factory = account_factory
        self._forget = forget
        self.account = None
        self.session = None
        self.message = ''
        self._retry_undeleted()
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
        if account.client_id in self._undeleted():
            # The sign-in saved for this Client ID could not be deleted earlier: never use it.
            account.auth.ignore_saved()
            self.message = ('A Spotify sign-in saved earlier could not be deleted from Windows Credential Manager. '
                            'Spindle does not use it. Sign in again, or delete "Spindle Spotify" in Credential '
                            'Manager.')
        account.on_change = self._account_changed
        self.account = account
        self.session = ProviderSession.spotify(account)

    def _account_changed(self) -> None:
        account = self.account
        if (account is not None and account.client_id in self._undeleted() and account.connection() == 'connected'
                and account.remembers_sign_in):
            # A new sign-in was saved in the same Credential Manager entry, replacing the one that could
            # not be deleted.
            self._note_cleared(account.client_id, gone=True)
        try:
            self.window.auto_queue.wake()      # a sign-in lets waiting requests go
        except Exception:
            pass
        self.changed.emit()

    # Saved sign-ins that could not be deleted ----------------------------------------------
    def _forget_saved(self, client_id: str):
        if self._forget is not None:
            return self._forget(client_id)
        from .providers.spotify.account import forget_saved_sign_in
        return forget_saved_sign_in(client_id)

    def _undeleted(self) -> list:
        value = getattr(self.window.settings, 'spotify_undeleted_sign_ins', [])
        return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []

    def _note_cleared(self, client_id: str, gone: bool) -> None:
        """Remember (or forget) that the sign-in saved for ``client_id`` could not be deleted."""
        before = self._undeleted()
        after = sorted(set(before) - {client_id}) if gone else sorted(set(before) | {client_id})
        if after != sorted(before):
            self.window.settings.spotify_undeleted_sign_ins = after
            try:
                self.window.settings.save()
            except OSError:
                log.warning('Settings could not be saved after a Spotify sign-in change.')

    def _retry_undeleted(self) -> None:
        """At start: try again to delete every saved sign-in that could not be deleted before."""
        from .providers.spotify.tokens import Cleared
        for client_id in self._undeleted():
            try:
                cleared = self._forget_saved(client_id)
            except Exception:
                cleared = Cleared.FAILED
            if cleared is not Cleared.FAILED:
                self._note_cleared(client_id, gone=True)

    def _exclusive(self, action, fallback=None):
        """Run ``action`` as one step with intake and delivery (and switch to ``fallback`` in the same
        step). Returns (result, summary); raises ProviderSwitchBlocked when a request is being sent."""
        window = self.window
        runtime = window.runtime
        if runtime is not None:
            result, summary = runtime.exclusive(action, fallback=fallback)
            if summary is not None and runtime.is_current(summary.generation):
                window._report_listener_failures(summary.listener_failures)
            return result, summary
        worker = window.auto_queue
        with window.engine.intake_lock:
            if not worker._attempt_lock.acquire(timeout=5):
                raise ProviderSwitchBlocked('A request is being sent right now. Nothing was changed. Try again in a '
                                            'moment.')
            try:
                return action(), None
            finally:
                worker._attempt_lock.release()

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
        """Save a new Client ID (or remove it with ''). Returns a sentence for Settings.

        In one step with intake and delivery: the sign-in saved for the previous Client ID is deleted
        (if Credential Manager refuses, it is never used again and Spindle keeps trying), and every
        waiting Spotify request taken for the previous app is set aside: it is never sent through
        another app unless the streamer chooses to."""
        from .providers.spotify.account import normalize_client_id
        from .providers.spotify.tokens import Cleared
        from .queue_store import QueueError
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
        old = self.account
        done = {}

        def change():
            if old is not None:
                done['cleared'] = old.disconnect().stored   # the sign-in saved for the previous Client ID
            elif current:
                done['cleared'] = self._forget_saved(current)
            done['set_aside'] = self.window.store.set_aside_other_sign_ins(
                SPOTIFY, 'spotify@none', 'Taken for a different Spotify app (Client ID). Nothing was sent. Wake it '
                                         'to send it with the sign-in in use now, or remove it.')
        try:
            self._exclusive(change)
        except (ProviderSwitchBlocked, QueueError) as exc:
            return str(exc)
        if old is not None:
            old.close()
            self.account = None
            self.session = None
            self.window.alternate_session = None
        cleared = done.get('cleared')
        if current and cleared is not None:
            self._note_cleared(current, gone=cleared is not Cleared.FAILED)
        self.window.settings.spotify_client_id = client_id
        self.window.settings.save()
        self.message = ''
        if client_id:
            self._open(client_id)
            if self.session is not None:
                self.window.alternate_session = self.session
                self.window._ensure_runtime()
        self.changed.emit()
        if done.get('set_aside'):
            self.window.refresh_queue()
        notes = []
        if cleared is Cleared.FAILED:
            notes.append('The sign-in saved for the previous Client ID could not be deleted from Windows Credential '
                         'Manager. Spindle will not use it, and tries to delete it again each time it starts.')
        n = len(done.get('set_aside') or ())
        if n:
            notes.append(f'{n} waiting Spotify request{"s" if n != 1 else ""} taken for the previous app '
                         f'{"were" if n != 1 else "was"} set aside; nothing was sent.')
        tail = (' ' + ' '.join(notes)) if notes else ''
        if not client_id:
            if cleared is Cleared.FAILED:
                return 'Removed the Client ID.' + tail
            return 'Removed the Client ID and the Spotify sign-in saved on this PC.' + tail
        if self.session is None:
            return (self.message or 'Spotify could not be prepared on this PC.') + tail
        return 'Saved. Now sign in to Spotify.' + tail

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
        """Delete every Spotify request on this PC, sign out and delete the saved sign-in, and send
        requests to Apple Music again, as one step with intake and delivery: no Spotify request can
        be taken or sent between them. Refused, with nothing changed, while a request is being sent
        to Spotify. If the requests cannot be deleted, nothing is changed. If the saved sign-in
        cannot be deleted, the requests are still deleted, the sign-in is never used again, and
        Spindle keeps trying to delete it."""
        import sqlite3
        from .providers.spotify.tokens import Cleared
        window = self.window
        account = self.account
        if account is None:
            return 'Spotify is not set up.'
        done = {}

        def action():
            done['purged'] = window.store.purge_provider(SPOTIFY)    # first: if it fails, nothing changed
            done['unlinked'] = account.disconnect()
        fallback = window.apple_session if self.active == SPOTIFY else None
        try:
            self._exclusive(action, fallback=fallback)
        except ProviderSwitchBlocked as exc:
            if 'unlinked' not in done:
                return str(exc)
            window.log(f'Could not switch back to Apple Music: {exc}')
        except sqlite3.Error as exc:
            if 'purged' in done:
                raise
            return (f'Spindle could not delete the Spotify requests ({type(exc).__name__}). Nothing was changed: '
                    'you are still signed in. Try again.')
        purged, unlinked = done['purged'], done['unlinked']
        self._note_cleared(account.client_id, gone=unlinked.stored is not Cleared.FAILED)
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
