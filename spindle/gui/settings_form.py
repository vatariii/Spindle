"""The core settings, one form shared by the Settings page and the Settings dialog.

Same fields, same ranges, same defaults and the same rules as before the
redesign (game-safe mode, compatibility mode and background delivery stay
mutually exclusive in exactly the same way). Only the presentation changed.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLineEdit, QSpinBox, QWidget

from . import fonts
from .widgets import Switch

ALPHA_NOTE = (
    "Background delivery uses Apple Music's accessibility controls with focus changes turned off. Keep Apple "
    'Music open; it can be minimized. If Playing Next is closed or the search box is collapsed, Spindle opens them '
    'for the request and closes them again. Requests go in one at a time with Play Next, so each plays right after '
    'the current song, even with a long playlist playing; the next one goes in when the previous one starts. If '
    'Apple Music is seen taking focus, Spindle pauses background delivery until you turn it back on. This is not a '
    'guarantee for every game or anti-cheat system.'
)
GAME_SAFE_NOTE = (
    'Game-safe mode does not operate Apple Music while another app has focus. Requests wait and resume '
    'automatically when you switch back to Apple Music. This prevents UI Automation from taking focus during a '
    'game. Compatibility mode can insert while gaming, but may interrupt gameplay. Requests never require approval.'
)
TWITCH_NOTE = ('Connect a Twitch application registered as a Public Client. Spindle never needs a client secret. '
               'Register at dev.twitch.tv/console/apps; Device Code authorization runs in your browser.')
BROADCASTER_NOTE = ('The broadcaster has unlimited requests and no cooldown. Viewer and moderator limits still apply.')


class CoreSettingsForm(QObject):
    """Widgets for every core setting, plus load and apply. Holds no layout of its own."""

    edited = Signal()

    def __init__(self, settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self.client = QLineEdit()
        self.client.setPlaceholderText('Twitch application Client ID')
        self.client.setAccessibleName('Twitch Client ID')
        self.client.setMinimumWidth(280)
        self.max_queue = self._spin(1, 200, '', 'Max pending songs')
        self.per_viewer = self._spin(1, 15, '', 'Requests per viewer')
        self.cooldown = self._spin(0, 3600, ' sec', 'Request cooldown')
        self.duration = self._spin(1, 120, ' min', 'Max song length')
        self.enabled = Switch()
        self.enabled.setAccessibleName('Allow song requests in chat')
        self.native_queue_enabled = Switch()
        self.native_queue_enabled.setAccessibleName('Automatically add Twitch requests to Apple Music Up Next')
        self.protect_foreground = Switch()
        self.protect_foreground.setAccessibleName('Protect active apps (game-safe mode)')
        self.allow_focus_handoff = Switch()
        self.allow_focus_handoff.setAccessibleName('Compatibility mode')
        self.background_alpha = Switch()
        self.background_alpha.setAccessibleName('Background delivery (private alpha)')
        for w in (self.client,):
            w.setFont(fonts.font('body'))
        self.load(settings)
        # The same mutual exclusions as the original Settings dialog.
        self.protect_foreground.toggled.connect(
            lambda enabled: self.allow_focus_handoff.setChecked(False) if enabled else None)
        self.allow_focus_handoff.toggled.connect(
            lambda enabled: self.protect_foreground.setChecked(False) if enabled else None)
        self.background_alpha.toggled.connect(
            lambda enabled: self.allow_focus_handoff.setChecked(False) if enabled else None)
        self.allow_focus_handoff.toggled.connect(
            lambda enabled: self.background_alpha.setChecked(False) if enabled else None)
        # Qt sends the new value with each change; edited carries none, so drop it.
        for w in (self.max_queue, self.per_viewer, self.cooldown, self.duration):
            w.valueChanged.connect(lambda _value: self.edited.emit())
        self.client.textEdited.connect(lambda _text: self.edited.emit())
        for w in self.switches():
            w.toggled.connect(lambda _on: self.edited.emit())

    def _spin(self, low, high, suffix, name):
        box = QSpinBox()
        box.setRange(low, high)
        box.setSuffix(suffix)
        box.setFont(fonts.font('number_small', 13))
        box.setAccessibleName(name)
        box.setAlignment(Qt.AlignmentFlag.AlignRight)
        box.setMinimumWidth(96)
        return box

    def switches(self):
        return (self.enabled, self.native_queue_enabled, self.protect_foreground, self.allow_focus_handoff,
                self.background_alpha)

    def load(self, settings):
        self.settings = settings
        widgets = (self.client, self.max_queue, self.per_viewer, self.cooldown, self.duration) + self.switches()
        for w in widgets:
            w.blockSignals(True)
        self.client.setText(settings.twitch_client_id)
        self.max_queue.setValue(settings.max_queue)
        self.per_viewer.setValue(settings.max_per_viewer)
        self.cooldown.setValue(settings.cooldown_seconds)
        self.duration.setValue(settings.max_duration_minutes)
        self.enabled.setChecked(settings.requests_enabled)
        self.native_queue_enabled.setChecked(settings.native_queue_enabled)
        self.protect_foreground.setChecked(settings.protect_foreground)
        self.allow_focus_handoff.setChecked(settings.allow_focus_handoff and not settings.protect_foreground)
        self.background_alpha.setChecked(settings.background_delivery_alpha)
        for w in widgets:
            w.blockSignals(False)
            if isinstance(w, Switch):
                w._pos = 1.0 if w.isChecked() else 0.0
                w.update()

    def apply_to(self, settings):
        """Copy the form into settings exactly as the original dialog's accept() did (without saving)."""
        settings.twitch_client_id = self.client.text().strip()
        settings.max_queue = self.max_queue.value()
        settings.max_per_viewer = self.per_viewer.value()
        settings.cooldown_seconds = self.cooldown.value()
        settings.max_duration_minutes = self.duration.value()
        settings.requests_enabled = self.enabled.isChecked()
        settings.native_queue_enabled = self.native_queue_enabled.isChecked()
        settings.protect_foreground = self.protect_foreground.isChecked()
        settings.background_delivery_alpha = self.background_alpha.isChecked()
        settings.allow_focus_handoff = (
            self.allow_focus_handoff.isChecked()
            and not settings.protect_foreground
            and not settings.background_delivery_alpha
        )

    def differs_from(self, settings) -> bool:
        from copy import copy
        probe = copy(settings)
        self.apply_to(probe)
        return any(getattr(probe, k) != getattr(settings, k) for k in (
            'twitch_client_id', 'max_queue', 'max_per_viewer', 'cooldown_seconds', 'max_duration_minutes',
            'requests_enabled', 'native_queue_enabled', 'protect_foreground', 'background_delivery_alpha',
            'allow_focus_handoff'))

    # Rows: (group, key, title, description, widget)
    def rows(self):
        return [
            ('twitch', 'client', 'Twitch Client ID', TWITCH_NOTE, self.client),
            ('rules', 'enabled', 'Allow song requests in chat',
             'Viewers can use !sr in chat. Moderators can still turn requests on and off with !sr on/off.', self.enabled),
            ('rules', 'max_queue', 'Max pending songs', 'Requests stop being accepted when this many are waiting.',
             self.max_queue),
            ('rules', 'per_viewer', 'Per viewer', 'How many songs one viewer can have waiting at once.',
             self.per_viewer),
            ('rules', 'cooldown', 'Request cooldown', 'Time a viewer waits between requests. ' + BROADCASTER_NOTE,
             self.cooldown),
            ('rules', 'duration', 'Max song length', 'Longer songs are declined in chat.', self.duration),
            ('delivery', 'native', 'Automatically add Twitch requests to Apple Music Up Next',
             'No approval step: requests go to Apple Music in the order they arrive.', self.native_queue_enabled),
            ('delivery', 'protect', 'Protect active apps (game-safe mode)',
             'Queue when Apple Music regains focus. ' + GAME_SAFE_NOTE, self.protect_foreground),
            ('delivery', 'handoff', 'Compatibility mode',
             'Briefly focus Apple Music if background search fails. Can interrupt a game.', self.allow_focus_handoff),
            ('delivery', 'alpha', 'Background delivery (private alpha)',
             'Add requests while another app is in front. ' + ALPHA_NOTE, self.background_alpha),
        ]
