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

Neither of the two steps that end a sign-in (a new Client ID, "Disconnect and delete") runs while a request
is being sent. The interface thread never waits for that: called with ``on_done``, as Settings does, they say
what they wait for (``waiting``), delivery starts no other send, and a timer tries again until the send has
ended or WAIT_LIMIT has passed. Closing Spindle meanwhile drops the step: nothing was changed.

A saved sign-in that Windows Credential Manager refuses to delete is never used again: its Client
ID is remembered in the settings (``spotify_undeleted_sign_ins``) and Spindle tries to delete it at
every start until it is gone, or until a new sign-in for that Client ID replaces it.

Nothing here reads or keeps the streamer's Spotify profile, and nothing is sent anywhere but
Spotify's own Web API.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from .providers.runtime import INTERFACE_WAIT, requests_held
from .providers.session import ProviderSession, ProviderSwitchBlocked, display_name

log = logging.getLogger('spindle.music_service')

APPLE = 'apple_music'
SPOTIFY = 'spotify'

SCRIPT_WAIT = 5.0           # a caller without on_done (scripts, tests) is blocked this long at most
WAIT_LIMIT = 30.0           # how long Settings waits for the request being sent before it gives up
RETRY_MS = 100              # how often it looks whether that request has ended
STAND_ASIDE = 2.0           # delivery starts no other send for this long after each look


class _SignInBusy(ProviderSwitchBlocked):
    """The sign-in is being renewed with Spotify at this moment."""


@dataclass
class _Waiting:
    step: Callable              # step(wait) -> (sentence, on_done is called later); raises ProviderSwitchBlocked
    on_done: Callable
    sentence: str
    ends: float                 # time.monotonic()


@dataclass(frozen=True)
class SpotifyState:
    set_up: bool                # a valid Client ID is saved
    client_id: str
    connection: str             # 'connected', 'pending', 'signed_out' or 'not_set_up'
    message: str                # the last thing worth saying (a sign-in error, a result)
    active: bool                # requests go to Spotify now
    remembers: bool             # the sign-in is kept in Windows Credential Manager
    redirect_uri: str
    waiting: str = ''           # what a disconnect or a new Client ID is waiting for, if it is

    @property
    def headline(self) -> str:
        if not self.set_up:
            return 'Not set up. Add your Spotify app\'s Client ID below.'
        return {'connected': 'Connected to Spotify.',
                'pending': 'Waiting for you to allow Spindle in the browser…',
                'signed_out': 'Not signed in to Spotify.'}.get(self.connection, 'Not signed in to Spotify.')


class MusicService(QObject):
    changed = Signal()          # the Spotify state changed (emitted from any thread; connect queued)
    compacted = Signal(object)          # the database file was compacted after a deletion (worker thread)
    compaction_retried = Signal()       # an earlier unfinished compaction finished (worker thread)

    def __init__(self, window, account=None, account_factory=None, forget=None):
        super().__init__(window)
        self.window = window
        self._factory = account_factory
        self._forget = forget
        self.account = None
        self.session = None
        self.message = ''
        self._delete_reports = []
        self._pending = None                # the step waiting for a request that is being sent (_Waiting)
        self._again = QTimer(self, interval=RETRY_MS)
        self._again.timeout.connect(self._try_again)
        self.compacted.connect(self._compaction_done)
        self.compaction_retried.connect(self._compaction_retried)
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

    # One step with intake and delivery -------------------------------------------------------
    @property
    def waiting(self) -> str:
        """What a disconnect or a new Client ID is waiting for, in plain words, or ''."""
        return self._pending.sentence if self._pending is not None else ''

    def _when_free(self, step, on_done, then: str) -> str:
        """Run ``step`` between two sends. Without ``on_done`` the caller is blocked until it can (SCRIPT_WAIT
        at most). With it, a step that cannot run now is tried again from a timer: returns the sentence that says
        so, and ``on_done(sentence)`` tells how it ended."""
        if self._pending is not None:
            return self._pending.sentence
        try:
            return step(SCRIPT_WAIT if on_done is None else INTERFACE_WAIT)[0]
        except ProviderSwitchBlocked as exc:
            if on_done is None:
                return str(exc)
            if isinstance(exc, _SignInBusy):
                sentence = f'Spindle is renewing its Spotify sign-in. It {then} as soon as that is finished.'
            else:
                name = display_name(self.active)
                sentence = (f'{"An" if name[:1] in "AEIOU" else "A"} {name} request is being sent. Spindle {then} as '
                            'soon as it is finished.')
        self._pending = _Waiting(step, on_done, sentence, time.monotonic() + WAIT_LIMIT)
        self.window.auto_queue.stand_aside(STAND_ASIDE)
        self._again.start()
        self.changed.emit()
        return sentence

    def _try_again(self) -> None:
        pending, worker = self._pending, self.window.auto_queue
        if pending is None:
            self._again.stop()
            return
        late = time.monotonic() >= pending.ends
        worker.stand_aside(STAND_ASIDE)
        if worker._attempt_lock.locked() and not late:
            return                              # still being sent
        self._pending = None                    # the step may tell others, and they may ask
        try:
            # Only the last look waits: one that did so every time would take half of the interface thread.
            sentence, told_later = pending.step(INTERFACE_WAIT if late else 0)
        except ProviderSwitchBlocked as exc:
            if not late:
                self._pending = pending
                return
            sentence, told_later = str(exc), False
        except Exception as exc:                # reported as any other error, but the streamer is told too
            self._tell(pending.on_done, f'Spindle could not finish this ({type(exc).__name__}). Look at what is '
                                        'shown here now, then try again.')
            raise
        finally:
            if self._pending is None:
                self._again.stop()
                worker.stand_aside(0)
                self.changed.emit()
        if not told_later:
            self._tell(pending.on_done, sentence)

    @staticmethod
    def _tell(on_done, sentence: str) -> None:
        try:
            on_done(sentence)
        except Exception:
            log.exception('Could not show how a change of the Spotify connection ended.')

    @staticmethod
    def _end_sign_in(account, wait: float, before=None):
        """Sign ``account`` out, after ``before()``. Raises _SignInBusy, with nothing done, while its sign-in is
        being renewed (signing out would wait for Spotify's answer)."""
        if not account.auth.hold(wait):
            raise _SignInBusy('Spindle is renewing its Spotify sign-in right now. Nothing was changed. Try again in '
                              'a moment.')
        try:
            if before is not None:
                before()
            return account.disconnect()
        finally:
            account.auth.let_go()

    def _exclusive(self, action, fallback=None, wait: float = SCRIPT_WAIT):
        """Run ``action`` as one step with intake and delivery (and switch to ``fallback`` in the same
        step). Returns (result, summary); raises ProviderSwitchBlocked when a request is being sent for
        longer than ``wait`` seconds."""
        window = self.window
        runtime = window.runtime
        if runtime is not None:
            result, summary = runtime.exclusive(action, fallback=fallback, wait=wait)
            if summary is not None and runtime.is_current(summary.generation):
                window._report_listener_failures(summary.listener_failures)
            return result, summary
        with requests_held(window.engine, window.auto_queue, wait) as held:
            if not held:
                raise ProviderSwitchBlocked('A request is being sent right now. Nothing was changed. Try again in a '
                                            'moment.')
            return action(), None

    def close(self) -> None:
        """Spindle is closing. What the account still finishes (a sign-in, a cover) is told to nobody, and a
        disconnect or a new Client ID still waiting for a send does not happen: nothing was changed."""
        self._pending = None
        self._again.stop()
        account = self.account
        if account is not None:
            account.close()
            account.on_change = lambda: None
            account.covers.on_ready = None

    # What Settings shows ------------------------------------------------------------------
    @property
    def active(self) -> str:
        return self.window._active_session().name

    def state(self) -> SpotifyState:
        from .providers.spotify.account import REDIRECT_URI
        account = self.account
        if account is None:
            return SpotifyState(False, '', 'not_set_up', self.message, False, False, REDIRECT_URI, self.waiting)
        return SpotifyState(True, account.client_id, account.connection(), account.last_message or self.message,
                            self.active == SPOTIFY, account.remembers_sign_in, account.redirect_uri, self.waiting)

    # Client ID ----------------------------------------------------------------------------
    def set_client_id(self, value: str, on_done=None) -> str:
        """Save a new Client ID (or remove it with ''). Returns a sentence for Settings.

        In one step with intake and delivery: the sign-in saved for the previous Client ID is deleted
        (if Credential Manager refuses, it is never used again and Spindle keeps trying), and every
        waiting Spotify request taken for the previous app is set aside: it is never sent through
        another app unless the streamer chooses to.

        While a request is being sent nothing is changed. Without ``on_done`` (scripts, tests) this then
        waits up to SCRIPT_WAIT seconds. With it, it returns at once with a sentence saying what it waits
        for (``waiting``), and ``on_done(sentence)`` is called on the interface thread when it is over."""
        then = 'saves' if (value or '').strip() else 'removes'
        return self._when_free(lambda wait: (self._set_client_id(value, wait), False), on_done,
                               f'{then} the Client ID')

    def _set_client_id(self, value: str, wait: float) -> str:
        """One try. Raises ProviderSwitchBlocked, with nothing changed, while a request is being sent."""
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
                done['cleared'] = self._end_sign_in(old, wait).stored   # the previous Client ID's sign-in
            elif current:
                done['cleared'] = self._forget_saved(current)
            done['set_aside'] = self.window.store.set_aside_other_sign_ins(
                SPOTIFY, 'spotify@none', 'Taken for a different Spotify app (Client ID). Nothing was sent. Wake it '
                                         'to send it with the sign-in in use now, or remove it.')
        try:
            self._exclusive(change, wait=wait)
        except QueueError as exc:
            return str(exc)
        if old is not None:
            old.close()
            if self.session is not None:
                self.session.feed.forget()      # its last reads name the session: a circle that kept both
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
        if self.waiting:
            return self.waiting         # that sign-in would be deleted, or belong to the wrong app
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
    def disconnect_and_delete(self, on_done=None) -> str:
        """Delete every Spotify request on this PC, sign out and delete the saved sign-in, and send
        requests to Apple Music again, as one step with intake and delivery: no Spotify request can
        be taken or sent between them. Nothing is changed while a request is being sent: with
        ``on_done`` this returns at once with a sentence saying so (``waiting``) and tries again until
        that send has ended or WAIT_LIMIT has passed; without it, it is refused after SCRIPT_WAIT
        seconds. If the requests cannot be deleted, nothing is changed. If the saved sign-in
        cannot be deleted, the requests are still deleted, the sign-in is never used again, and
        Spindle keeps trying to delete it.

        The database file is then compacted (the deleted rows rewritten away, the write-ahead log
        emptied, upgrade backups cleaned). With ``on_done`` that runs on a worker thread: this returns
        at once with a sentence saying so, and ``on_done(sentence)`` is called on the interface thread
        with the full report, or with why nothing was changed if it had to wait first. Without it (scripts,
        tests) it runs here. Anything that could not be
        done is said, and tried again the next time Spindle starts."""
        account = self.account
        if account is None:
            return 'Spotify is not set up.'

        def step(wait):
            if self.account is not account:
                return 'The Spotify Client ID was changed meanwhile, so nothing was deleted. Try again.', False
            return self._disconnect_and_delete(account, on_done, wait)
        return self._when_free(step, on_done, 'disconnects')

    def _disconnect_and_delete(self, account, on_done, wait: float) -> tuple:
        """One try: (sentence, whether on_done follows with the full report). Raises ProviderSwitchBlocked, with
        nothing changed, while a request is being sent."""
        import sqlite3
        window = self.window
        done = {}

        def delete():
            keeper = getattr(window, 'points', None) or window.store      # points of paid requests are decided too
            done['deleted'] = keeper.delete_provider(SPOTIFY)     # first: if it fails, nothing changed

        def action():
            done['unlinked'] = self._end_sign_in(account, wait, before=delete)
        fallback = window.apple_session if self.active == SPOTIFY else None
        switched = None
        try:
            _result, switched = self._exclusive(action, fallback=fallback, wait=wait)
        except ProviderSwitchBlocked as exc:
            if 'unlinked' not in done:
                raise
            window.log(f'Could not switch back to Apple Music: {exc}')
        except sqlite3.Error as exc:
            if 'deleted' in done:
                raise
            return (f'Spindle could not delete the Spotify requests ({type(exc).__name__}). Nothing was changed: '
                    'you are still signed in. Try again.'), False
        window.forget_spotify_words()
        self.session.feed.forget()
        unlinked = done['unlinked']
        from .providers.spotify.tokens import Cleared
        self._note_cleared(account.client_id, gone=unlinked.stored is not Cleared.FAILED)
        window.settings.music_service = APPLE
        window.settings.compaction_pending = True          # cleared once the file is compacted
        window.settings.save()
        if switched is None or switched.listener_failures:
            # Otherwise the switch back to Apple Music has already redrawn everything, after the deletion.
            window.refresh_queue(unseen_too=True)
        # The interface's read-only connection is closed while the file is rewritten; it opens again
        # on the next read, which sees the requests already deleted.
        history = getattr(window, 'history', None)
        if history is not None:
            history.close()
        report = (account, unlinked, done['deleted'])
        if on_done is None:
            return self._finish_delete(report, self._compact_safely()), False
        self._delete_reports.append((report, on_done))
        window.start_worker(lambda: self.compacted.emit(self._compact_safely()), 'SpindleCompact')
        n = done['deleted']
        self.message = (self._signed_out(unlinked) + f' Deleted {n} Spotify request{"s" if n != 1 else ""} from this '
                        'PC. Cleaning them out of the database file now…')
        account.last_message = self.message
        self.changed.emit()
        return self.message, True

    @staticmethod
    def _signed_out(unlinked) -> str:
        return unlinked.message.split(' To revoke')[0].replace('Signed out', 'Signed out of Spotify', 1)

    def _compact_safely(self) -> dict:
        try:
            return self.window.store.compact(SPOTIFY)
        except Exception as exc:                          # reported, never raised on a worker thread
            return {'compacted': False, 'wal_cleared': False, 'error': type(exc).__name__, 'backups': 0,
                    'backup_failures': 0}

    def _compaction_done(self, outcome) -> None:
        """On the interface thread, when the worker thread has compacted the file."""
        if not self._delete_reports:
            return
        report, on_done = self._delete_reports.pop(0)
        self._tell(on_done, self._finish_delete(report, outcome))

    def _finish_delete(self, report, outcome) -> str:
        account, unlinked, n = report
        clean = outcome.get('compacted') and outcome.get('wal_cleared')
        if clean:
            self.window.settings.compaction_pending = False
            try:
                self.window.settings.save()
            except OSError:
                log.warning('Settings could not be saved after compacting the database.')
        parts = [self._signed_out(unlinked),
                 f'Deleted {n} Spotify request{"s" if n != 1 else ""} from this PC'
                 + (f', including {outcome["backups"]} backup file{"s" if outcome["backups"] != 1 else ""}'
                    if outcome.get('backups') else '') + '.']
        if outcome.get('backup_failures'):
            parts.append(f'{outcome["backup_failures"]} backup file(s) could not be changed; they are in Spindle\'s '
                         'data folder (requests.db.*.bak) and can be deleted by hand.')
        if not clean:
            parts.append('The requests are deleted, but Spindle could not yet clean them out of its database file '
                         f'({outcome.get("error") or "unknown reason"}), so traces may remain inside it. It tries '
                         'again the next time it starts.')
        parts.append('To remove Spindle\'s access at Spotify as well, open your Spotify account\'s Apps page.')
        self.message = ' '.join(parts)
        if self.account is not None:
            self.account.last_message = self.message
        self.changed.emit()
        return self.message

    def compact_if_pending(self) -> None:
        """At start: finish cleaning the database file if an earlier deletion could not (worker thread)."""
        if not getattr(self.window.settings, 'compaction_pending', False):
            return

        def run():
            outcome = self._compact_safely()
            if outcome.get('compacted') and outcome.get('wal_cleared'):
                self.compaction_retried.emit()
        self.window.start_worker(run, 'SpindleCompact')

    def _compaction_retried(self) -> None:
        self.window.settings.compaction_pending = False
        try:
            self.window.settings.save()
        except OSError:
            pass
        self.window.log('Spindle finished cleaning deleted Spotify requests out of its database file.')

    def prune(self) -> int:
        """Delete finished Spotify requests past their retention (spindle.queue_store)."""
        try:
            return self.window.store.prune_spotify()
        except Exception:
            return 0
