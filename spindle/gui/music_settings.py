"""Settings: where requests go (Apple Music or Spotify), and the streamer's own Spotify app.

Everything here is driven through ``ctx.music`` (:class:`spindle.music_service.MusicService`).
The Spotify part says plainly what it is: the streamer's own Spotify developer app, not
something Spotify provides or endorses, with a short privacy note and a way to delete
everything Spindle keeps from Spotify.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QLineEdit, QWidget

from . import fonts
from .widgets import Panel, Segmented, button, hbox, text, vbox

SERVICES = (('apple_music', 'Apple Music'), ('spotify', 'Spotify'))

DISCLOSURE = ('Spotify support uses a free Spotify developer app that you create and own; Spindle has no Spotify app '
              'of its own. Spindle is not made, approved or endorsed by Spotify. Spotify\'s developer terms limit '
              'how apps may be used, including on public streams, and apps in development mode work only for the '
              'Spotify accounts you add to them (Spotify Premium is needed to queue songs). Check that your use '
              'fits Spotify\'s terms before you go live with it.')

STEPS = ('1. Open the Spotify developer dashboard and sign in with your Spotify account.\n'
         '2. Create an app. Under Redirect URIs add exactly the address below, and tick Web API.\n'
         '3. In the app\'s settings, copy the Client ID (you never need the client secret).\n'
         '4. Paste the Client ID here, save it, then choose Sign in to Spotify.')

PRIVACY = ('What Spindle keeps from Spotify: your sign-in, in Windows Credential Manager on this PC; the songs viewers '
           'request while Spotify is in use, in Spindle\'s request list on this PC, deleted 5 days after each request '
           'finishes; for Channel Points, also the viewer\'s name and words, deleted 5 days after the points are '
           'settled; and covers, in memory only. Spindle asks Spotify only for permission to read and add to your '
           'playback queue: never your profile, e-mail, playlists, library or listening history. Spindle posts song '
           'titles and artists from Spotify in your Twitch chat when it answers Channel Points requests and chat '
           'commands such as !sr, !queue and !song, and !song '
           'names whatever is playing on your Spotify, including songs you chose yourself. Twitch shows those '
           'messages in your channel and keeps them under its own terms. Nothing else from Spotify leaves this PC. '
           'Disconnect and delete removes the sign-in and every Spotify request from this PC. A redemption whose points '
           'are not settled yet keeps the viewer\'s name until 5 days after they are. It cannot remove messages already posted in '
           'chat.')


def _safely(check) -> bool:
    try:
        return bool(check())
    except Exception:
        return False


def _said(words) -> str:
    """The words, or '' when they cannot be read now (the confirmation is still shown)."""
    try:
        return str(words() or '')
    except Exception:
        return ''


class MusicSection(QWidget):
    """The 'Music service' group's contents: the choice, and the Spotify setup panel."""

    def __init__(self, ctx, group, row_type, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        current = ctx.active_provider() if hasattr(ctx, 'active_provider') else 'apple_music'
        self.choice = Segmented(SERVICES, current if current in dict(SERVICES) else 'apple_music',
                                'Requests go to')
        self.choice.changed.connect(self._choose)
        group.add(row_type('Requests go to', 'Apple Music places each request with Play Next and confirms it in '
                           'Playing Next. Spotify adds each request to your Spotify queue; Spotify acknowledges it, '
                           'which is not proof of where it lands.', self.choice))

        panel = Panel()
        col = vbox(panel, (18, 16, 18, 16), 10)
        col.addWidget(text('Spotify, with your own Spotify app', 'body_strong'))
        # Where things stand comes first, above anything to fill in: the connection, then the last
        # thing worth saying (a refused switch, a disconnect that could not finish), kept until it
        # no longer applies.
        self.state = text('', 'body', None, wrap=True)
        col.addWidget(self.state)
        self.note = text('', 'small', 'muted', wrap=True, selectable=True)
        col.addWidget(self.note)

        # How to set it up: needed once, so it folds away while it does not matter.
        steps = QWidget()
        scol = vbox(steps, (0, 0, 0, 0), 10)
        scol.addWidget(text(DISCLOSURE, 'small', 'muted', wrap=True))
        scol.addWidget(text(STEPS, 'small', None, wrap=True))
        links = hbox(spacing=10)
        self.dashboard_button = button('Open the developer dashboard', icon='open')
        self.dashboard_button.clicked.connect(self._open_dashboard)
        links.addWidget(self.dashboard_button)
        self.redirect = QLineEdit()
        self.redirect.setReadOnly(True)
        self.redirect.setFont(fonts.font('small'))
        self.redirect.setAccessibleName('Redirect URI to add in your Spotify app')
        links.addWidget(self.redirect, 1)
        self.copy_button = button('Copy', icon='copy')
        self.copy_button.setAccessibleName('Copy the redirect URI')
        self.copy_button.clicked.connect(self._copy_redirect)
        links.addWidget(self.copy_button)
        scol.addLayout(links)
        from .settings_page import Disclosure
        self.steps = Disclosure('How to set up your Spotify app', steps, expanded=False)
        col.addWidget(self.steps)
        self.endorsement = text('Spindle is not made, approved or endorsed by Spotify.', 'caption', 'faint', wrap=True)
        col.addWidget(self.endorsement)

        idrow = hbox(spacing=10)
        self.client_id = QLineEdit()
        self.client_id.setPlaceholderText('Client ID (32 letters and digits)')
        self.client_id.setAccessibleName('Spotify Client ID')
        self.client_id.setFont(fonts.font('body'))
        self.client_id.setMaxLength(64)
        self.client_id.returnPressed.connect(self._save_client_id)
        idrow.addWidget(self.client_id, 1)
        self.save_button = button('Save Client ID')
        self.save_button.clicked.connect(self._save_client_id)
        idrow.addWidget(self.save_button)
        col.addLayout(idrow)

        actions = hbox(spacing=10)
        self.sign_in_button = button('Sign in to Spotify', 'primary')
        self.sign_in_button.clicked.connect(self._sign_in)
        self.cancel_button = button('Cancel sign-in')
        self.cancel_button.clicked.connect(self._cancel)
        self.disconnect_button = button('Disconnect and delete Spotify data')
        self.disconnect_button.clicked.connect(self._disconnect)
        self.revoke_button = button('Spotify account apps page')
        self.revoke_button.setToolTip('Open your Spotify account\'s Apps page, where you can remove the access you '
                                      'gave to your app.')
        self.revoke_button.clicked.connect(self._open_revoke)
        for b in (self.sign_in_button, self.cancel_button, self.disconnect_button, self.revoke_button):
            actions.addWidget(b)
        actions.addStretch(1)
        col.addLayout(actions)
        privacy = text(PRIVACY, 'caption', 'faint', wrap=True)
        self.privacy = Disclosure('What Spindle keeps from Spotify', privacy, expanded=False)
        col.addWidget(self.privacy)
        group.extra.addWidget(panel)
        self.panel = panel
        self._fold_for = None             # the state the instructions were last folded for
        self._saving = False              # a new Client ID is what waits (else: a disconnect)
        self.refresh()

    # ------------------------------------------------------------------ state

    def _show_waiting(self, sentence: str):
        """A disconnect or a new Client ID waits for a request that is being sent: its button says so. The
        button stays enabled, so the keyboard focus stays where it is; a click meanwhile changes nothing."""
        saving = self._saving and bool(sentence)
        for b, at_rest, busy, waits in (
                (self.disconnect_button, 'Disconnect and delete Spotify data', 'Disconnecting…',
                 bool(sentence) and not saving),
                (self.save_button, 'Save Client ID', 'Saving…', saving)):
            words = busy if waits else at_rest
            if b.text() != words:           # a screen reader is told once, not at every refresh
                b.setAccessibleName(words)
                b.setText(words)
                b.setAccessibleDescription(sentence if waits else '')
        self.client_id.setReadOnly(bool(sentence))

    def _state_key(self, music, state):
        return (music.active, state.connection, state.client_id, state.set_up)

    def _hold_note(self, sentence: str, still_applies=None):
        """Show a sentence (a refused switch's reason) that later refreshes keep until the music
        service's state changes, ``still_applies()`` turns false, or the streamer does something
        else here."""
        music = getattr(self.ctx, 'music', None)
        self._held = ((sentence, self._state_key(music, music.state()), still_applies)
                      if music is not None and sentence else None)
        self.note.setText(sentence)
        self.note.setVisible(bool(sentence))

    def refresh(self):
        music = getattr(self.ctx, 'music', None)
        if music is None:
            self.choice.setEnabled(False)
            self.panel.setVisible(False)
            return
        state = music.state()
        self.choice.setEnabled(True)
        self.choice.set(music.active)
        self.redirect.setText(state.redirect_uri)
        self._show_waiting(state.waiting)
        if not self.client_id.hasFocus() and not (state.waiting and self._saving):
            self.client_id.setText(state.client_id)
        self.client_id.setEnabled(not state.active)
        self.save_button.setEnabled(not state.active)
        self.state.setText(state.headline + (' Requests go to Spotify.' if state.active else ''))
        held = getattr(self, '_held', None)
        if held is not None and (held[1] != self._state_key(music, state)
                                 or (held[2] is not None and not _safely(held[2]))):
            held = self._held = None          # the state changed: the held reason no longer applies
        message = state.waiting or (held[0] if held is not None else state.message)
        self.note.setText(message)
        self.note.setVisible(bool(message))
        self._fold(music, state)
        pending = state.connection == 'pending'
        self.sign_in_button.setVisible(state.set_up and state.connection == 'signed_out')
        self.cancel_button.setVisible(pending)
        self.disconnect_button.setVisible(state.set_up)
        self.revoke_button.setVisible(state.set_up)

    def _fold(self, music, state):
        """Open the setup instructions only while they matter: Spotify chosen but not connected.
        While Apple Music is in use (or Spotify works) they fold away; the streamer can always open
        them, and their own choice stands until the music service or the connection changes."""
        key = (music.active, state.set_up, state.connection)
        if key == self._fold_for:
            return
        self._fold_for = key
        self.steps.user_choice = None
        self.steps.set_expanded(state.active and state.connection != 'connected')

    def open_setup(self):
        """Show the setup instructions (the streamer asked for Spotify before it was set up)."""
        self.steps.set_expanded(True)

    # ------------------------------------------------------------------ actions

    def _choose(self, value: str):
        music = self.ctx.music
        if value == music.active:
            return
        if value == 'spotify' and music.session is None:
            self.choice.set(music.active)
            self.note.setText('Set up Spotify first: add your app\'s Client ID below and sign in.')
            self.note.setVisible(True)
            self.open_setup()
            return
        summary = music.switch_summary(value)
        name = dict(SERVICES)[value]
        if not self.ctx.confirm(f'Send requests to {name}?', summary or f'Requests will go to {name}.',
                                f'Switch to {name}',
                                detail='Your music keeps playing. Nothing is moved, converted or deleted.'):
            self.choice.set(music.active)
            return
        ok, sentence = music.switch_to(value)
        self._held = None
        self.refresh()
        self.choice.set(music.active)
        if ok:
            self.note.setText(sentence)
            self.note.setVisible(bool(sentence))
        else:
            self._hold_note(sentence, lambda: self._still_refused(value))   # stays until something changes

    def _still_refused(self, value: str) -> bool:
        music = self.ctx.music
        target = music.target(value)
        runtime = getattr(self.ctx, 'runtime', None)
        if target is None or runtime is None:
            return True
        return bool(runtime.summary(target).blocked)

    def _save_client_id(self):
        music = self.ctx.music
        if music.waiting:
            return                             # it says what it waits for already
        self._held = None
        self._saving = True                    # if it has to wait
        sentence = music.set_client_id(self.client_id.text(), on_done=self._client_id_done)
        self.client_id.clearFocus()
        self._client_id_done(sentence)

    def _client_id_done(self, sentence):
        self._saving = bool(self.ctx.music.waiting)
        self.refresh()
        if sentence and not self._saving:
            self._hold_note(sentence)          # e.g. what was set aside, or why nothing was changed

    def _sign_in(self):
        self._held = None
        sentence = self.ctx.music.sign_in()
        self.refresh()
        if sentence:
            self.note.setText(sentence)
            self.note.setVisible(True)

    def _cancel(self):
        self.ctx.music.cancel_sign_in()

    def _disconnect(self):
        if self.ctx.music.waiting:
            return                             # it says what it waits for already
        points = getattr(self.ctx, 'points', None)
        paid = _said(lambda: points.delete_note('spotify')) if points is not None else ''
        if not self.ctx.confirm('Disconnect Spotify and delete its data?',
                                'Spindle signs out of Spotify, deletes the saved sign-in and deletes every Spotify '
                                'request on this PC, waiting or finished, from the request list and its backups. '
                                'Requests go to Apple Music again.',
                                'Disconnect and delete',
                                detail='This cannot be undone. Songs already in your Spotify queue stay there. Your '
                                       'Client ID is kept so you can sign in again.' + paid):
            return
        # While a request is being sent it says so and tries again by itself. The file is cleaned on a
        # worker thread; the full report replaces the first sentence when it is.
        self._saving = False
        sentence = self.ctx.music.disconnect_and_delete(on_done=self._deleted)
        self._deleted(sentence)

    def _deleted(self, sentence):
        self._held = None
        self.refresh()
        if self.ctx.music.waiting:
            return                             # shown while it lasts; what comes of it replaces it
        self._hold_note(sentence)              # e.g. a sign-in Credential Manager refused to delete

    def _copy_redirect(self):
        QGuiApplication.clipboard().setText(self.redirect.text())
        self.copy_button.setText('Copied')

    def _open_dashboard(self):
        from ..providers.spotify.account import DASHBOARD_URL
        QDesktopServices.openUrl(QUrl(DASHBOARD_URL))

    def _open_revoke(self):
        from ..providers.spotify.account import REVOKE_URL
        QDesktopServices.openUrl(QUrl(REVOKE_URL))
