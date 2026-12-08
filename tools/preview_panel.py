"""The developer control panel of the desktop preview, and its simulated dialogs.

Imported by tools/provider_preview.py only after it has pointed LOCALAPPDATA at a throwaway
profile. Everything here drives the simulated world in tools/preview_sim.py; the Spindle window
it controls is the real one.
"""
from __future__ import annotations

import sys

if getattr(sys, 'frozen', False):
    raise ImportError('The development preview never runs in a packaged build.')

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QLineEdit, QListWidget, QScrollArea, QVBoxLayout,
                               QWidget)

from spindle.gui import theme
from spindle.gui.provider_health import CONNECTION_WORDS, describe
from spindle.gui.system import dark_title_bar
from spindle.gui.widgets import Panel, Segmented, button, clear_scroll, hbox, text, vbox
from spindle.providers.fake import FAULTS
from spindle.providers.runtime import ProviderSwitchBlocked

import preview_sim as sim

APPLE_POINTS = (
    'Play Next: each request goes right after the current song, in the order it came in.',
    'Spindle confirms every request in Apple Music’s Playing Next before it says it’s in.',
    'Works with the Apple Music app on this PC. No sign-in.',
)
SYNTHETIC_POINTS = (
    'Add to queue: requests go to the end of the provider’s queue, so the order is approximate.',
    'The provider only accepts an add. Spindle can’t confirm where it went or that it played.',
    'Simulated, for development only. Needs a simulated approval; no account is involved.',
)
SPOTIFY_NOTE = 'Spotify — design reference only, not available in Spindle'


def shown_path(folder) -> str:
    """A path as the panel shows it: the user's home folder is written as %USERPROFILE%, so a
    screenshot of the panel never carries the Windows account name."""
    from pathlib import Path
    folder, home = str(folder), str(Path.home())
    if folder.lower().startswith(home.lower()):
        return '%USERPROFILE%' + folder[len(home):]
    return folder


def _extra_css(tokens) -> str:
    accent = theme.css(tokens.accent)
    return f'''
QWidget#previewPanel {{ background: {theme.css(tokens.base)}; }}
QFrame[choice="true"] {{ background: {theme.css(theme.TEXT, 0.035)}; border: 1px solid {theme.css(theme.TEXT, 0.10)};
    border-radius: 12px; }}
QFrame[choice="true"]:hover {{ border-color: {theme.css(theme.TEXT, 0.24)}; }}
QFrame[choice="true"][selected="true"] {{ border: 1px solid {accent}; background: {theme.css(tokens.accent, 0.10)}; }}
QFrame[choice="true"]:focus {{ border: 1px solid {accent}; }}
QFrame[choice="true"][disabled="true"] {{ background: transparent; border: 1px dashed {theme.css(theme.TEXT, 0.14)}; }}
QComboBox {{ background: {theme.css(tokens.base, 0.55)}; border: 1px solid {theme.css(theme.TEXT, 0.18)};
    border-radius: 8px; padding: 6px 10px; }}
QComboBox QAbstractItemView {{ background: {theme.css(tokens.base)}; selection-background-color: {theme.css(tokens.accent, 0.3)}; }}
QListWidget {{ background: transparent; border: none; }}
'''


def styled(window, widget):
    window.style_dialog(widget)
    widget.setStyleSheet(widget.styleSheet() + _extra_css(window.tokens()))
    return widget


# --------------------------------------------------------------------------- onboarding

class ChoiceCard(QFrame):
    """One provider to choose: click, Space or Enter selects it."""

    chosen = Signal(str)

    def __init__(self, key: str, title: str, points: tuple, *, enabled: bool = True, note: str = ''):
        super().__init__()
        self.key = key
        self.setProperty('choice', True)
        self.setProperty('selected', False)
        self.setProperty('disabled', not enabled)
        self.setEnabled(enabled)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if enabled else Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(title if enabled else note or title)
        col = vbox(self, (16, 14, 16, 14), 6)
        col.addWidget(text(title, 'section', None if enabled else 'faint'))
        for point in points:
            col.addWidget(text(point, 'small', 'muted' if enabled else 'faint', wrap=True))
        if note:
            col.addWidget(text(note, 'small', 'faint', wrap=True))
        if enabled:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_selected(self, on: bool):
        self.setProperty('selected', on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if self.isEnabled():
            self.chosen.emit(self.key)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.chosen.emit(self.key)
            return
        super().keyPressEvent(event)


class ProviderChoiceDialog(QDialog):
    """First run: where requests go. Apple Music is selected; Skip keeps it."""

    def __init__(self, world, parent=None):
        super().__init__(parent)
        self.world = world
        self.choice = 'apple_music'
        self.step = 0
        self.setWindowTitle('Where should requests go?')
        self.setFixedWidth(600)
        col = vbox(self, (28, 26, 28, 22), 14)
        self.heading = text('Where should requests go?', 'page')
        self.lede = text('Pick the music player Spindle sends song requests to. You can change it later in the '
                         'developer panel.', 'body', 'muted', wrap=True)
        col.addWidget(self.heading)
        col.addWidget(self.lede)
        self.cards_box = QWidget()
        cards = vbox(self.cards_box, spacing=10)
        self.cards = {
            'apple_music': ChoiceCard('apple_music', 'Apple Music (recommended)', APPLE_POINTS),
            'synthetic': ChoiceCard('synthetic', world.synthetic_session.profile.display_name, SYNTHETIC_POINTS),
        }
        for card in self.cards.values():
            card.chosen.connect(self.select)
            cards.addWidget(card)
        self.spotify = ChoiceCard('spotify', 'Spotify', (), enabled=False, note=SPOTIFY_NOTE)
        cards.addWidget(self.spotify)
        col.addWidget(self.cards_box)
        self.summary = text('', 'body', None, wrap=True)
        self.summary.hide()
        col.addWidget(self.summary)
        col.addSpacing(4)
        actions = hbox(spacing=8)
        self.back = button('Back')
        self.skip = button('Skip', 'quiet', tip='Keep Apple Music')
        self.next = button('Continue', 'primary')
        actions.addWidget(self.back)
        actions.addStretch(1)
        actions.addWidget(self.skip)
        actions.addWidget(self.next)
        col.addLayout(actions)
        self.back.clicked.connect(self.go_back)
        self.skip.clicked.connect(self.skip_choice)
        self.next.clicked.connect(self.go_on)
        self.next.setDefault(True)
        self.select('apple_music')
        self.show_step()
        dark_title_bar(self)

    def select(self, key: str):
        self.choice = key
        for k, card in self.cards.items():
            card.set_selected(k == key)

    def show_step(self):
        first = self.step == 0
        self.cards_box.setVisible(first)
        self.summary.setVisible(not first)
        self.back.setEnabled(not first)
        self.skip.setVisible(first)
        self.next.setText('Continue' if first else 'Use this provider')
        QTimer.singleShot(0, self.adjustSize)       # wrapped lines settle at the fixed width first
        if first:
            self.heading.setText('Where should requests go?')
            self.lede.setText('Pick the music player Spindle sends song requests to. You can change it later in '
                              'the developer panel.')
            self.cards[self.choice].setFocus()
        else:
            apple = self.choice == 'apple_music'
            name = 'Apple Music' if apple else self.world.synthetic_session.profile.display_name
            self.heading.setText(f'Use {name}')
            self.lede.setText('What changes:')
            self.summary.setText(' '.join(APPLE_POINTS if apple else SYNTHETIC_POINTS) + (
                '' if apple else ' Next, approve access in the simulated consent window.'))

    def go_back(self):
        self.step = 0
        self.show_step()

    def skip_choice(self):
        self.choice = 'apple_music'
        self.accept()

    def go_on(self):
        if self.step == 0:
            self.step = 1
            self.show_step()
            return
        self.accept()


class ConsentDialog(QDialog):
    """The simulated approval a provider would show in a browser. No fields to fill in: nothing
    is typed, sent or stored."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'Allow access to {name}? (simulated)')
        self.setFixedWidth(540)
        col = vbox(self, (28, 26, 28, 22), 12)
        col.addWidget(text(f'Allow Spindle to use {name}?', 'page', wrap=True))
        col.addWidget(text('Spindle (development preview) would be able to:', 'body', None, wrap=True))
        for line in ('See what’s playing and on which device', 'See your queue', 'Add songs to your queue'):
            col.addWidget(text('·  ' + line, 'body', 'muted', wrap=True))
        col.addWidget(text('Simulated. No account, password, browser or network is involved.', 'small', 'faint',
                           wrap=True))
        actions = hbox(spacing=8)
        actions.addStretch(1)
        self.deny = button('Deny')
        self.approve = button('Approve', 'primary')
        actions.addWidget(self.deny)
        actions.addWidget(self.approve)
        col.addLayout(actions)
        self.deny.clicked.connect(self.reject)
        self.approve.clicked.connect(self.accept)
        dark_title_bar(self)


class SwitchDialog(QDialog):
    """What a switch would do, from ProviderRuntime.summary(). Blocked switches can't be confirmed."""

    def __init__(self, world, target, parent=None):
        super().__init__(parent)
        self.world = world
        self.target = target
        name = target.profile.display_name
        summary = world.runtime.summary(target)
        self.blocked = summary.blocked
        self.reconnect = summary.reconnect
        heading = ('Can’t switch yet' if self.blocked else f'Reconnect {name}?' if self.reconnect
                   else f'Switch to {name}?')
        self.setWindowTitle(heading)
        self.setFixedWidth(540)
        col = vbox(self, (28, 26, 28, 22), 12)
        col.addWidget(text(heading, 'page', wrap=True))
        self.sentence = text(summary.sentence(), 'body', None, wrap=True)
        col.addWidget(self.sentence)
        if not self.blocked:
            col.addWidget(text('Requests already in a player stay there. Held requests are kept, not sent anywhere '
                               'else.', 'small', 'muted', wrap=True))
        actions = hbox(spacing=8)
        actions.addStretch(1)
        if self.blocked:
            self.look = button('Open Needs a look')
            self.look.clicked.connect(self._look)
            self.close_button = button('Close', 'primary')
            self.close_button.clicked.connect(self.reject)
            self.confirm_button = None
            actions.addWidget(self.look)
            actions.addWidget(self.close_button)
        else:
            self.confirm_button = button('Reconnect' if self.reconnect else 'Switch')
            self.close_button = button('Cancel', 'primary')
            self.confirm_button.setAutoDefault(False)
            self.close_button.setDefault(True)
            self.confirm_button.clicked.connect(self.accept)
            self.close_button.clicked.connect(self.reject)
            actions.addWidget(self.confirm_button)
            actions.addWidget(self.close_button)
        col.addLayout(actions)
        dark_title_bar(self)

    def _look(self):
        self.world.window.show_studio_tab('look')
        self.world.window.raise_()
        self.reject()


# --------------------------------------------------------------------------- the panel

def section(title: str, caption: str = ''):
    box = Panel()
    col = vbox(box, (16, 14, 16, 14), 8)
    col.addWidget(text(title, 'section'))
    if caption:
        col.addWidget(text(caption, 'small', 'muted', wrap=True))
    return box, col


class PreviewPanel(QWidget):
    """Developer controls beside the real window. Idle, it does nothing: one 1 s timer runs only
    while the provider has asked Spindle to wait, and one single-shot timer ends the playing song."""

    def __init__(self, world, *, interactive: bool = True):
        super().__init__()
        self.world = world
        self.interactive = interactive      # False in tests and screenshots: dialogs are not run
        self.setWindowTitle('Spindle preview controls')
        self.setObjectName('previewPanel')
        self.setMinimumWidth(400)
        self.resize(420, 860)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        scroll.setWidget(body)
        clear_scroll(scroll)
        outer.addWidget(scroll)
        col = vbox(body, (18, 18, 18, 18), 12)

        col.addWidget(text('Development preview', 'page'))
        col.addWidget(text(f'{sim.PREVIEW_LABEL}. No network, no Twitch, no accounts.', 'small', 'muted',
                           wrap=True))
        folder = shown_path(world.folder)
        where = text('', 'small', 'faint', selectable=True)
        where.setText('Profile: ' + where.fontMetrics().elidedText(folder, Qt.TextElideMode.ElideMiddle, 300))
        where.setToolTip(folder)
        col.addWidget(where)

        # Scenario ---------------------------------------------------------------------------
        box, c = section('Scenario', 'Resets the queue, the players and the provider in place.')
        self.scenario = QComboBox()
        for key, (title, _desc) in sim.SCENARIOS.items():
            self.scenario.addItem(title, key)
        self.scenario.setAccessibleName('Scenario')
        self.scenario_note = text('', 'small', 'muted', wrap=True)
        row = hbox(spacing=8)
        row.addWidget(self.scenario, 1)
        self.reset = button('Reset', 'primary', tip='Set up this scenario again')
        row.addWidget(self.reset)
        c.addLayout(row)
        c.addWidget(self.scenario_note)
        self.scenario.currentIndexChanged.connect(self._scenario_note)
        self.reset.clicked.connect(lambda: self.apply(self.scenario.currentData()))
        col.addWidget(box)

        # Provider and connection: choose, confirm, connect, then deliver ---------------------
        box, c = section('Provider and connection',
                         'Choosing the other provider shows what the switch does before anything changes.')
        self.provider_line = text('', 'body', None, wrap=True)
        c.addWidget(self.provider_line)
        self.provider_choice = Segmented([('apple_music', 'Apple Music (simulated)'),
                                          ('synthetic', world.synthetic_session.profile.display_name)],
                                         'apple_music', 'Active provider')
        self.provider_choice.changed.connect(self._choose_provider)
        c.addWidget(self.provider_choice)
        row = hbox(spacing=8)
        self.choose = button('Run onboarding…', 'quiet', tip='The first-run provider choice, as a new user sees it')
        row.addWidget(self.choose)
        row.addStretch(1)
        c.addLayout(row)
        self.choose.clicked.connect(self.onboarding)
        c.addWidget(text('Synthetic connection', 'small', 'muted'))
        self.access_line = text('', 'body', None, wrap=True)
        self.access_line.setAccessibleName('Connection')
        c.addWidget(self.access_line)
        self.deliver_line = text('', 'small', None, wrap=True)
        self.deliver_line.setAccessibleName('Can deliver now')
        c.addWidget(self.deliver_line)
        self.recovery_line = text('', 'small', 'wait', wrap=True)
        c.addWidget(self.recovery_line)
        row = hbox(spacing=8)
        self.connect_button = button('Connect…')
        self.disconnect_button = button('Disconnect')
        self.expire_button = button('Expire access')
        row.addWidget(self.connect_button)
        row.addWidget(self.disconnect_button)
        row.addWidget(self.expire_button)
        row.addStretch(1)
        c.addLayout(row)
        self.connect_button.clicked.connect(self.connect_provider)
        self.disconnect_button.clicked.connect(lambda: self.set_access('signed_out', 'Disconnected.'))
        self.expire_button.clicked.connect(lambda: self.set_access('expired', 'Access expired.'))
        c.addWidget(text('Device', 'small', 'muted'))
        self.device = Segmented([('active', 'Active'), ('none', 'No device'), ('restricted', 'Restricted')],
                                'active', 'Playback device')
        self.device.changed.connect(self.set_device)
        c.addWidget(self.device)
        row = hbox(spacing=8)
        self.quota = button('Wait 30 s on next add', tip='The provider answers the next add with "too many requests" '
                                                         'and asks Spindle to wait 30 s')
        self.quota.clicked.connect(self.quota_wait)
        self.quota_read = button('Wait 30 s on next read', tip='The next playback or queue read answers "too many '
                                                               'requests"')
        self.quota_read.clicked.connect(self.quota_read_wait)
        row.addWidget(self.quota)
        row.addWidget(self.quota_read)
        row.addStretch(1)
        c.addLayout(row)
        self.wait_line = text('', 'small', 'wait', wrap=True)
        c.addWidget(self.wait_line)
        self.retry_row = QWidget()
        r = hbox(self.retry_row, spacing=8)
        self.retry_note = text('', 'small', 'muted', wrap=True)
        self.retry = button('Retry now', tip='Safe: the provider proved nothing was added')
        self.retry.clicked.connect(self.retry_waiting)
        r.addWidget(self.retry_note, 1)
        r.addWidget(self.retry)
        c.addWidget(self.retry_row)
        self.refresh_row = QWidget()
        r = hbox(self.refresh_row, spacing=8)
        r.addWidget(text('Part of the window did not update after the last switch. The switch stands.', 'small',
                         'muted', wrap=True), 1)
        self.refresh_window = button('Refresh', tip='Tell the window the active provider again')
        self.refresh_window.clicked.connect(lambda: (world.window.refresh_provider_view(), self.refresh()))
        r.addWidget(self.refresh_window)
        c.addWidget(self.refresh_row)
        col.addWidget(box)

        # Playback and time ------------------------------------------------------------------
        box, c = section('Playback and time')
        row = hbox(spacing=8)
        self.advance = button('Next song', tip='The playing song ends (Ctrl+N)')
        self.pause = button('Pause / resume')
        self.stop = button('Play nothing')
        for b in (self.advance, self.pause, self.stop):
            row.addWidget(b)
        row.addStretch(1)
        c.addLayout(row)
        row = hbox(spacing=8)
        self.clock30 = button('+30 s')
        self.clock5m = button('+5 min')
        row.addWidget(text('Advance clock', 'small', 'muted'))
        row.addWidget(self.clock30)
        row.addWidget(self.clock5m)
        row.addStretch(1)
        c.addLayout(row)
        self.clock_line = text('', 'small', 'faint', wrap=True)
        c.addWidget(self.clock_line)
        self.advance.clicked.connect(self.next_song)
        self.pause.clicked.connect(self.toggle_pause)
        self.stop.clicked.connect(self.play_nothing)
        self.clock30.clicked.connect(lambda: self.advance_clock(30))
        self.clock5m.clicked.connect(lambda: self.advance_clock(300))
        c.addWidget(text('Next add', 'small', 'muted'))
        row = hbox(spacing=8)
        self.fault = QComboBox()
        self.fault.setAccessibleName('Next add fault')
        row.addWidget(self.fault, 1)
        self.fault_button = button('Arm')
        self.fault_button.clicked.connect(self.arm_fault)
        row.addWidget(self.fault_button)
        c.addLayout(row)
        col.addWidget(box)

        # Chat ---------------------------------------------------------------------------------
        box, c = section('Scripted chat', 'Lines go through Spindle’s real command handling. No Twitch.')
        row = hbox(spacing=8)
        self.user = QLineEdit('quietfox')
        self.user.setAccessibleName('Viewer name')
        self.user.setMaximumWidth(130)
        self.message = QLineEdit()
        self.message.setPlaceholderText('!sr static bloom')
        self.message.setAccessibleName('Chat message')
        self.send = button('Send', 'primary')
        row.addWidget(self.user)
        row.addWidget(self.message, 1)
        row.addWidget(self.send)
        c.addLayout(row)
        self.quick_buttons = []
        for pair in (('!sr static bloom', '!sr long way round'), ('!queue', '!song', '!sr weather vane')):
            quick = hbox(spacing=6)
            for line in pair:
                b = button(line, 'quiet', tip='Send this line as the viewer above')
                b.clicked.connect(lambda _=False, m=line: self.chat(m))
                quick.addWidget(b)
                self.quick_buttons.append(b)
            quick.addStretch(1)
            c.addLayout(quick)
        self.replies = QListWidget()
        self.replies.setWordWrap(True)
        self.replies.setMinimumHeight(140)
        self.replies.setAccessibleName('Replies')
        c.addWidget(self.replies)
        self.send.clicked.connect(lambda: self.chat(self.message.text()))
        self.message.returnPressed.connect(lambda: self.chat(self.message.text()))
        col.addWidget(box)
        col.addStretch(1)

        self._tick = QTimer(self, interval=1000)
        self._tick.timeout.connect(self.refresh)
        self._song_end = QTimer(self, singleShot=True)
        self._song_end.timeout.connect(self.next_song)
        QShortcut(QKeySequence('Ctrl+N'), self, activated=self.next_song)
        styled(world.window, self)
        dark_title_bar(self)
        world.window.atmosphere.settled.connect(lambda: styled(world.window, self))
        world.window.bus.queue_changed.connect(self._queue_changed)
        world.window.bus.status.connect(self._queue_changed)     # waits and refusals arrive as status lines
        self._queue_timer = QTimer(self, singleShot=True, interval=0)
        self._queue_timer.timeout.connect(self.refresh)
        self._scenario_note()
        self.refresh()

    def dispose(self):
        """Stop listening to the window and stop every timer (tests and screenshots build several)."""
        self._tick.stop()
        self._song_end.stop()
        self._queue_timer.stop()
        for signal in (self.world.window.bus.queue_changed, self.world.window.bus.status):
            try:
                signal.disconnect(self._queue_changed)
            except (RuntimeError, TypeError):
                pass
        self.close()
        self.deleteLater()

    # ----------------------------------------------------------------------------- helpers
    def _queue_changed(self):
        self._queue_timer.start()

    def _scenario_note(self, *_):
        key = self.scenario.currentData()
        self.scenario_note.setText(sim.SCENARIOS[key][1])

    def _ask(self, dialog) -> bool:
        styled(self.world.window, dialog)
        if not self.interactive:
            return False
        return bool(dialog.exec())

    def say(self, message: str):
        self.world.window.log(message)

    @property
    def synthetic_active(self) -> bool:
        return not self.world.active().is_apple

    def apply(self, key: str):
        self.scenario.setCurrentIndex(self.scenario.findData(key))
        sim.apply_scenario(self.world, key)
        self._schedule_song_end()
        self.refresh()
        if key == 'first_launch' and self.interactive:
            QTimer.singleShot(250, self.onboarding)

    # ----------------------------------------------------------------------------- provider
    def onboarding(self):
        dialog = ProviderChoiceDialog(self.world, self.world.window)
        if not self._ask(dialog):
            return
        self.use(dialog.choice)

    def use(self, choice: str):
        w = self.world
        target = w.apple_session if choice == 'apple_music' else w.synthetic_session
        if target is not w.active():
            if not self._switch_to(target):
                return
        if choice == 'synthetic' and w.provider.access != 'connected':
            self.connect_provider()

    def switch_dialog(self):
        w = self.world
        target = w.apple_session if self.synthetic_active else w.synthetic_session
        self._switch_to(target)

    def _choose_provider(self, choice: str):
        """The selector: the switch summary first; the selector goes back if it is cancelled or refused."""
        active = 'synthetic' if self.synthetic_active else 'apple_music'
        if choice != active:
            self.use(choice)
        self.refresh()

    def _switch_to(self, target) -> bool:
        dialog = SwitchDialog(self.world, target, self.world.window)
        if dialog.blocked:
            self._ask(dialog)
            return False
        if not self._ask(dialog):
            return False
        try:
            self.world.window.switch_provider(target)
        except ProviderSwitchBlocked as exc:
            self.say(str(exc))
            return False
        self._after_playback_change()
        return True

    # ----------------------------------------------------------------------------- connection
    def connect_provider(self):
        """Connect, approve or reconnect through the simulated consent. An approval is a new session
        for the same provider: while it is active, that is a reconnect through the runtime, which
        keeps every request where it is and any wait the provider asked for."""
        p = self.world.provider
        name = self.world.synthetic_session.profile.display_name
        before = p.connection()
        p.set_access('connecting')
        self.refresh()
        approved = self._ask(ConsentDialog(name, self.world.window))
        if not approved:
            self.set_access('refused', f'Access to {name} was denied. Nothing was connected.')
            return
        if before in ('signed_out', 'expired', 'denied'):
            try:
                self.world.reconnect()          # a renewed sign-in: a new session for the same provider
            except ProviderSwitchBlocked as exc:
                self.say(str(exc))
        self.set_access('connected', f'Connected to {name} (simulated).')

    def set_access(self, state: str, message: str):
        self.world.provider.set_access(state)
        self.say(message)
        if state == 'connected':
            self.world.worker.wake()
        self._after_playback_change()

    def set_device(self, state: str):
        self.world.provider.set_device(state)
        self.say({'active': 'Playback device active.', 'none': 'No active playback device.',
                  'restricted': 'The playback device does not take remote requests.'}[state])
        if state == 'active':
            self.world.worker.wake()
        self._after_playback_change()

    def quota_wait(self):
        self.world.provider.fail_next('rate_limited')
        self.say('The provider will answer the next add with "too many requests" (wait 30 s).')
        self.world.worker.wake()
        QTimer.singleShot(400, self.refresh)

    def quota_read_wait(self):
        self.world.provider.fail_next('read_rate_limited')
        self.say('The provider will answer the next read with "too many requests" (wait 30 s).')
        self.world.worker.wake()
        QTimer.singleShot(400, self.refresh)

    def deliver_state(self):
        """Connected is not the same as able to deliver: the simulated truth, in the window's words."""
        w = self.world
        p = w.provider
        health = dict(w.worker.health()) if self.synthetic_active else {}
        health['device'] = p.device_state()
        health['paused_for'] = w.synthetic_session.paused_for(w.clock)
        health['pause_reason'] = w.synthetic_session.pause_reason
        return describe(w.synthetic_session, health, connection=p.connection(),
                        native_enabled=w.settings.native_queue_enabled)

    def _safe_retry_rows(self):
        """Waiting requests the provider proved it never added (refused or never sent)."""
        w = self.world
        if (not self.synthetic_active or w.provider.connection() != 'connected'
                or w.synthetic_session.paused_for(w.clock) > 0):
            return []
        return [r for r in w.store.deliverable('synthetic')
                if r.delivery_outcome in ('not_sent', 'rejected') and r.id in w.worker.next_retry]

    def retry_waiting(self):
        rows = self._safe_retry_rows()
        if rows:
            self.world.worker.wake(rows[0].id)
            self.say(f'Retrying request #{rows[0].id} now. The provider had proved nothing was added.')
        QTimer.singleShot(400, self.refresh)

    # ----------------------------------------------------------------------------- playback
    def next_song(self):
        w = self.world
        if w.active().is_apple:
            w.apple_bridge.advance()
        else:
            w.provider.advance()
        self._after_playback_change()

    def toggle_pause(self):
        w = self.world
        (w.apple_bridge if w.active().is_apple else w.provider).toggle_pause()
        self._after_playback_change()

    def play_nothing(self):
        w = self.world
        (w.apple_bridge if w.active().is_apple else w.provider).play(None)
        self._after_playback_change()

    def advance_clock(self, seconds: int):
        self.world.clock.advance(seconds)
        self.say(f'Preview clock moved {seconds} s ahead (waits and retries only; songs keep real time).')
        self.world.worker.wake()
        self.refresh()

    def arm_fault(self):
        fault = self.fault.currentData()
        if not fault:
            return
        w = self.world
        if w.active().is_apple:
            w.apple_bridge.fail_next(fault)
        else:
            w.provider.fail_next(fault)
        self.say(f'The next add will fail like this: {self.fault.currentText()}.')

    def _after_playback_change(self):
        self.world.publish()
        self.world.worker.wake()
        self._schedule_song_end()
        self.refresh()

    def _schedule_song_end(self):
        track, position, _key = self.world.monitor.current() if self.world.monitor else (None, 0, '')
        self._song_end.stop()
        if track is not None and track.playing and track.duration_ms > 0:
            self._song_end.start(max(1000, track.duration_ms - position))

    # ----------------------------------------------------------------------------- chat
    def chat(self, message: str):
        message = message.strip()
        if not message:
            return
        user = self.user.text().strip() or 'quietfox'
        reply = self.world.chat(user, message)
        self.replies.insertItem(0, f'@{user}: {message}\n→ {reply}')
        while self.replies.count() > 40:
            self.replies.takeItem(self.replies.count() - 1)
        if message == self.message.text().strip():
            self.message.clear()

    # ----------------------------------------------------------------------------- state
    def refresh(self):
        w = self.world
        active = w.active()
        synthetic = not active.is_apple
        held = sum(w.store.held_counts(active.name).values())
        self.provider_line.setText(f'Requests go to {active.profile.display_name}.'
                                   + (f' {held} held for another provider.' if held else ''))
        self.provider_choice.set('synthetic' if synthetic else 'apple_music')
        p = w.provider
        state = p.connection()
        device = {'active': 'device active', 'none': 'no active device', 'restricted': 'restricted device'}[
            p.device_state()]
        self.access_line.setText(f'{CONNECTION_WORDS.get(state, state)}, {device}.'
                                 + ('' if synthetic else ' (Not the active provider.)'))
        report = self.deliver_state()
        if not synthetic:
            self.deliver_line.setText('Can deliver now: not the active provider; requests go to Apple Music.')
            self.recovery_line.hide()
        else:
            self.deliver_line.setText('Can deliver now: yes.' if report.can_deliver
                                      else f'Can deliver now: no ({report.blocker}).')
            self.recovery_line.setText('' if report.can_deliver else report.remedy)
            self.recovery_line.setVisible(not report.can_deliver)
        self.connect_button.setText({'pending': 'Approve…', 'expired': 'Reconnect…', 'denied': 'Reconnect…'}.get(
            state, 'Connect…'))
        self.connect_button.setEnabled(state != 'connected')
        self.disconnect_button.setEnabled(state == 'connected')
        self.expire_button.setEnabled(state == 'connected')
        self.device.set(p.device_state())
        self.refresh_row.setVisible(bool(getattr(w.window, 'provider_refresh_needed', False)))
        wait = w.synthetic_session.paused_for(w.clock)
        if wait > 0:
            self.wait_line.setText(f'The provider asked Spindle to wait: {int(wait) + 1} s left. Nothing is sent or '
                                   'read until then.')
            self.wait_line.show()
            if not self._tick.isActive():
                self._tick.start()
        else:
            self.wait_line.hide()
            self._tick.stop()
        rows = self._safe_retry_rows()
        self.retry_row.setVisible(bool(rows))
        if rows:
            self.retry_note.setText(f'Request #{rows[0].id} is waiting to try again. The provider proved nothing '
                                    'was added, so retrying is safe.')
        faults = (('', 'Choose a failure…'), ('lost', 'Added, answer lost'), ('missing', 'No exact match')) \
            if active.is_apple else (('', 'Choose a failure…'),) + tuple((f, f.replace('_', ' ').capitalize())
                                                                         for f in FAULTS)
        if [self.fault.itemData(i) for i in range(self.fault.count())] != [f for f, _ in faults]:
            self.fault.clear()
            for key, label in faults:
                self.fault.addItem(label, key)
        offset = int(w.clock.offset)
        self.clock_line.setText(f'Clock ahead by {offset} s.' if offset else 'Clock at real time.')
