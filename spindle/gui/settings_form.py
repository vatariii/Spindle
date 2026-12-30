"""The core settings, one form shared by the Settings page and the Settings dialog.

Same fields, same ranges, same defaults and the same rules as before the
redesign (game-safe mode, compatibility mode and background delivery stay
mutually exclusive in exactly the same way). Only the presentation changed.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLineEdit, QSpinBox, QWidget

from . import fonts
from .widgets import Segmented, Switch
from ..matching import ALLOW, explicit_policy as policy_of

ALPHA_NOTE = (
    "Background delivery uses Apple Music's accessibility controls with focus changes turned off. Keep Apple "
    'Music open; it can be minimized. If Playing Next is closed or the search box is collapsed, Spindle opens them '
    'for the request and closes them again. Requests go in one at a time with Play Next, so each plays right after '
    'the current song, even with a long playlist playing; the next one goes in when the previous one starts. It '
    'stays on until you turn it off here. If Apple Music comes to the front during a request, Spindle stops that '
    'attempt safely and tries again shortly. This is not a guarantee for every game or anti-cheat system.'
)
GAME_SAFE_NOTE = (
    'Game-safe mode does not operate Apple Music while another app has focus. Requests wait and resume '
    'automatically when you switch back to Apple Music. This prevents UI Automation from taking focus during a '
    'game. Compatibility mode can insert while gaming, but may interrupt gameplay. Requests never require approval.'
)
TWITCH_NOTE = ('Connect a Twitch application registered as a Public Client. Spindle never needs a client secret. '
               'Register at dev.twitch.tv/console/apps; Device Code authorization runs in your browser.')
BROADCASTER_NOTE = ('The broadcaster has unlimited requests and no cooldown. Viewer and moderator limits still apply.')
ROLE_NOTE = ('Taken from the badges Twitch sends with each message, never from what a viewer types. A VIP who is '
             'also a subscriber gets the VIP value where one is set. The broadcaster has no limits. Channel Points '
             "redemptions carry no badges, so they follow everyone's limits.")
PRECEDENCE_NOTE = ('Which limits a request follows, from the badges Twitch sends with each message (never from what a '
                   'viewer types), first match wins: the broadcaster has no request limit or cooldown; a VIP uses the '
                   'VIP values; a subscriber uses the subscriber values; everyone else, moderators included, uses '
                   'the values above. "Same as everyone" uses everyone\'s value, and a VIP who is also a subscriber '
                   'falls back to the subscriber value. Song length, explicit songs and the blocklist apply to '
                   'everyone, the broadcaster included.')
# What each explicit-song choice does with each music service's labels (spindle.matching).
EXPLICIT_EFFECT = {
    ('allow', 'apple_music'): 'Apple Music: every song can be requested.',
    ('allow', 'spotify'): 'Spotify: every song can be requested.',
    ('no_explicit', 'apple_music'): ('Apple Music: songs marked explicit are refused, and so are songs Apple Music '
                                     'gives no label. A clean version of the same song is used when there is one.'),
    ('no_explicit', 'spotify'): ('Spotify: songs Spotify marks explicit are refused. Spotify does not mark songs as '
                                 'clean, so every other song is taken.'),
    ('clean_only', 'apple_music'): 'Apple Music: only songs Apple Music marks clean (clean versions included) are taken.',
    ('clean_only', 'spotify'): ('Spotify does not mark songs as clean, so every Spotify request is refused while this '
                                'is chosen.'),
}


def explicit_effect(policy: str, provider: str) -> str:
    return EXPLICIT_EFFECT.get((policy, provider), EXPLICIT_EFFECT.get((policy, 'apple_music'), ''))


def role_summary(settings) -> str:
    """The limits in force for each kind of viewer, worked out by Settings.limits_for (the same
    function chat requests use), so what is shown is what happens."""
    def say(limits):
        n, wait = limits
        return f'{n} waiting, {wait} s cooldown' if wait else f'{n} waiting, no cooldown'
    parts = [f'Everyone: {say(settings.limits_for(()))}',
             f'subscribers: {say(settings.limits_for(("subscriber",)))}',
             f'VIPs: {say(settings.limits_for(("vip",)))}',
             f'subscribed VIPs: {say(settings.limits_for(("subscriber", "vip")))}',
             'broadcaster: no limit']
    return 'In effect: ' + '; '.join(parts) + '.'


def live_summary(settings, stream_live) -> str:
    """What Only while live does right now, in words that never promise a refused request will wait."""
    if not getattr(settings, 'live_only', False):
        return ''
    if stream_live is True:
        return "Now: the stream is live, so viewers' requests are taken."
    if stream_live is False:
        return "Now: the stream is offline, so viewers' requests are refused."
    return "Now: Spindle cannot tell yet whether the stream is live, so viewers' requests are refused until it can."

LIVE_NOTE = ("Viewers' requests are taken only while Twitch says your stream is live. Offline, they are refused and "
             'chat is told requests open when the stream is live. While Spindle cannot tell yet (just connected, or '
             'Twitch did not answer), they are refused too and chat is told why; nothing is kept to send later, so '
             'viewers ask again. Your own requests, in chat or from Spindle, are always taken.')
SAME = 'Same as everyone'
EXPLICIT_NOTE = ('Uses the explicit label Apple Music or Spotify gives each recording. It does not check lyrics, and '
                 'an unlabelled song can still contain explicit content. Spotify only labels explicit songs, so "Only '
                 'marked clean" refuses every Spotify request. With explicit songs refused, a clean version of the same '
                 'song is used when there is one; another song is never put in its place. Waiting requests that no '
                 'longer qualify are set aside, not sent; songs already sent stay where they are.')

# Role limits: in Settings, -1 means "the same as everyone"; the form shows that as the lowest value.
ROLE_SPINS = ('subscriber_max_per_viewer', 'subscriber_cooldown_seconds', 'vip_max_per_viewer', 'vip_cooldown_seconds')


def _role_to_form(key, value):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return 0 if key.endswith('per_viewer') else -1
    return value


def _role_from_form(key, value):
    if key.endswith('per_viewer'):
        return -1 if value < 1 else value
    return -1 if value < 0 else value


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
        self.enabled.setAccessibleName('Take song requests')
        self.native_queue_enabled = Switch()
        self.native_queue_enabled.setAccessibleName('Automatically add Twitch requests to Apple Music Up Next')
        self.protect_foreground = Switch()
        self.protect_foreground.setAccessibleName('Protect active apps (game-safe mode)')
        self.allow_focus_handoff = Switch()
        self.allow_focus_handoff.setAccessibleName('Compatibility mode')
        self.background_alpha = Switch()
        self.background_alpha.setAccessibleName('Background delivery')
        self.role_spins = {
            'subscriber_max_per_viewer': self._spin(0, 15, '', 'Subscriber requests per viewer', SAME),
            'subscriber_cooldown_seconds': self._spin(-1, 3600, ' sec', 'Subscriber cooldown', SAME),
            'vip_max_per_viewer': self._spin(0, 15, '', 'VIP requests per viewer', SAME),
            'vip_cooldown_seconds': self._spin(-1, 3600, ' sec', 'VIP cooldown', SAME),
        }
        for box in self.role_spins.values():
            box.setMinimumWidth(170)
        self.live_only = Switch()
        self.live_only.setAccessibleName('Only while live')
        self.explicit = Segmented((('allow', 'Allow'), ('no_explicit', 'Refuse marked explicit'),
                                   ('clean_only', 'Only marked clean')), policy_of(settings), 'Explicit songs')
        self.explicit.changed.connect(lambda _v: self.edited.emit())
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
        for w in (self.max_queue, self.per_viewer, self.cooldown, self.duration, *self.role_spins.values()):
            w.valueChanged.connect(lambda _value: self.edited.emit())
        self.client.textEdited.connect(lambda _text: self.edited.emit())
        for w in self.switches():
            w.toggled.connect(lambda _on: self.edited.emit())

    def _spin(self, low, high, suffix, name, special=''):
        box = QSpinBox()
        box.setRange(low, high)
        box.setSuffix(suffix)
        if special:
            box.setSpecialValueText(special)      # shown at the lowest value
        box.setFont(fonts.font('number_small', 13))
        box.setAccessibleName(name)
        box.setAlignment(Qt.AlignmentFlag.AlignRight)
        box.setMinimumWidth(96)
        return box

    def switches(self):
        return (self.enabled, self.native_queue_enabled, self.protect_foreground, self.allow_focus_handoff,
                self.background_alpha, self.live_only)

    def load(self, settings):
        self.settings = settings
        self._show(settings, only_changed=False)

    def _show(self, settings, only_changed: bool):
        widgets = ((self.client, self.max_queue, self.per_viewer, self.cooldown, self.duration)
                   + tuple(self.role_spins.values()) + self.switches())
        wanted = self._values_of(settings)
        current = self._values()
        for w in widgets:
            w.blockSignals(True)
        setters = {
            'twitch_client_id': self.client.setText, 'max_queue': self.max_queue.setValue,
            'max_per_viewer': self.per_viewer.setValue, 'cooldown_seconds': self.cooldown.setValue,
            'max_duration_minutes': self.duration.setValue, 'requests_enabled': self.enabled.setChecked,
            'native_queue_enabled': self.native_queue_enabled.setChecked,
            'protect_foreground': self.protect_foreground.setChecked,
            'background_delivery_alpha': self.background_alpha.setChecked,
            'allow_focus_handoff': self.allow_focus_handoff.setChecked,
            'live_only': self.live_only.setChecked,
            'explicit_policy': self.explicit.set,
            **{key: (lambda v, box=box: box.setValue(v)) for key, box in self.role_spins.items()},
        }
        for key, setter in setters.items():
            if not only_changed or current[key] != wanted[key]:
                setter(wanted[key])
        for w in widgets:
            w.blockSignals(False)
            if isinstance(w, Switch):
                w._pos = 1.0 if w.isChecked() else 0.0
                w.update()
        self._loaded = self._values()

    @staticmethod
    def _values_of(settings) -> dict:
        return {
            'twitch_client_id': settings.twitch_client_id, 'max_queue': settings.max_queue,
            'max_per_viewer': settings.max_per_viewer, 'cooldown_seconds': settings.cooldown_seconds,
            'max_duration_minutes': settings.max_duration_minutes, 'requests_enabled': settings.requests_enabled,
            'native_queue_enabled': settings.native_queue_enabled, 'protect_foreground': settings.protect_foreground,
            'background_delivery_alpha': settings.background_delivery_alpha,
            'allow_focus_handoff': settings.allow_focus_handoff and not settings.protect_foreground,
            'live_only': bool(getattr(settings, 'live_only', False)),
            'explicit_policy': policy_of(settings),
            **{key: _role_to_form(key, getattr(settings, key, -1)) for key in ROLE_SPINS},
        }

    def _values(self) -> dict:
        return {
            'twitch_client_id': self.client.text().strip(), 'max_queue': self.max_queue.value(),
            'max_per_viewer': self.per_viewer.value(), 'cooldown_seconds': self.cooldown.value(),
            'max_duration_minutes': self.duration.value(), 'requests_enabled': self.enabled.isChecked(),
            'native_queue_enabled': self.native_queue_enabled.isChecked(),
            'protect_foreground': self.protect_foreground.isChecked(),
            'background_delivery_alpha': self.background_alpha.isChecked(),
            'allow_focus_handoff': self.allow_focus_handoff.isChecked(),
            'live_only': self.live_only.isChecked(),
            'explicit_policy': self.explicit.value(),
            **{key: box.value() for key, box in self.role_spins.items()},
        }

    def edited_values(self) -> dict:
        """Only the fields changed in the form since it last showed the settings.

        A change made elsewhere meanwhile (a moderator's !sr on/off, background
        delivery pausing itself) is therefore never overwritten by a stale form.
        """
        loaded = getattr(self, '_loaded', None)
        values = self._values()
        if loaded is None:
            return values
        return {k: v for k, v in values.items() if v != loaded[k]}

    def apply_to(self, settings, skip=()):
        """Copy the edited fields into settings as the original dialog's accept() did (without saving).
        Fields named in ``skip`` are left as they are (a Client ID that is not one, for example)."""
        edited = {k: v for k, v in self.edited_values().items() if k not in skip}
        for key, value in edited.items():
            if key in ROLE_SPINS:
                setattr(settings, key, _role_from_form(key, value))
            elif key == 'explicit_policy':
                settings.explicit_policy = value
                settings.allow_explicit = value == ALLOW        # what older versions read
            elif key != 'allow_focus_handoff':
                setattr(settings, key, value)
        if edited.keys() & {'allow_focus_handoff', 'protect_foreground', 'background_delivery_alpha'}:
            settings.allow_focus_handoff = (
                self.allow_focus_handoff.isChecked()
                and not settings.protect_foreground
                and not settings.background_delivery_alpha
            )

    def sync_external(self, settings):
        """Show changes made elsewhere while keeping fields the user is still editing."""
        self.settings = settings
        loaded = getattr(self, '_loaded', None)
        if loaded is None:
            self._show(settings, only_changed=False)
            return
        edited = self.edited_values()
        wanted = self._values_of(settings)
        changed = {k for k, v in wanted.items() if k not in edited and v != loaded[k]}
        if not changed:
            return
        keep = dict(self._values())
        self._show(settings, only_changed=True)          # updates every differing widget
        for key in edited:                               # ...then restores the user's edits
            self._restore(key, keep[key])
        self._loaded = {**loaded, **{k: wanted[k] for k in changed}}

    def _restore(self, key, value):
        widget = {'twitch_client_id': self.client, 'max_queue': self.max_queue, 'max_per_viewer': self.per_viewer,
                  'cooldown_seconds': self.cooldown, 'max_duration_minutes': self.duration,
                  'requests_enabled': self.enabled, 'native_queue_enabled': self.native_queue_enabled,
                  'protect_foreground': self.protect_foreground, 'background_delivery_alpha': self.background_alpha,
                  'allow_focus_handoff': self.allow_focus_handoff, 'live_only': self.live_only,
                  'explicit_policy': self.explicit,
                  **self.role_spins}[key]
        widget.blockSignals(True)
        if key == 'twitch_client_id':
            widget.setText(value)
        elif key == 'explicit_policy':
            widget.set(value)
        elif isinstance(value, bool):
            widget.setChecked(value)
            if isinstance(widget, Switch):
                widget._pos = 1.0 if value else 0.0
                widget.update()
        else:
            widget.setValue(value)
        widget.blockSignals(False)

    def mark_saved(self, settings):
        """After a save: show any change made elsewhere and make the saved values the new baseline."""
        self.settings = settings
        self._show(settings, only_changed=True)

    def differs_from(self, settings) -> bool:
        from copy import copy
        probe = copy(settings)
        self.apply_to(probe)
        return any(getattr(probe, k) != getattr(settings, k) for k in (
            'twitch_client_id', 'max_queue', 'max_per_viewer', 'cooldown_seconds', 'max_duration_minutes',
            'requests_enabled', 'native_queue_enabled', 'protect_foreground', 'background_delivery_alpha',
            'allow_focus_handoff', 'live_only', 'explicit_policy', 'allow_explicit', *ROLE_SPINS))

    # Rows: (group, key, title, description, widget). A row without a widget only explains.
    def rows(self):
        return [
            ('twitch', 'client', 'Twitch Client ID', TWITCH_NOTE, self.client),
            ('rules', 'enabled', 'Take song requests',
             'Off turns every request away. Moderators can also use !sr on and !sr off. Whether viewers use chat, '
             'Channel Points or both is chosen under Channel Points.', self.enabled),
            ('rules', 'live_only', 'Only while live', LIVE_NOTE, self.live_only),
            ('rules', 'max_queue', 'Max pending songs', 'Requests stop being accepted when this many are waiting.',
             self.max_queue),
            ('rules', 'per_viewer', 'Per viewer', 'How many songs one viewer can have waiting at once.',
             self.per_viewer),
            ('rules', 'cooldown', 'Request cooldown', 'Time a viewer waits between requests. ' + BROADCASTER_NOTE,
             self.cooldown),
            ('rules', 'duration', 'Max song length', 'Longer songs are declined in chat.', self.duration),
            ('rules', 'roles', 'Subscriber and VIP limits', PRECEDENCE_NOTE, None),
            ('rules', 'sub_per_viewer', 'Subscribers: per viewer', 'How many songs a subscriber can have waiting. '
             + ROLE_NOTE, self.role_spins['subscriber_max_per_viewer']),
            ('rules', 'sub_cooldown', 'Subscribers: cooldown', 'Time a subscriber waits between requests.',
             self.role_spins['subscriber_cooldown_seconds']),
            ('rules', 'vip_per_viewer', 'VIPs: per viewer', 'How many songs a VIP can have waiting.',
             self.role_spins['vip_max_per_viewer']),
            ('rules', 'vip_cooldown', 'VIPs: cooldown', 'Time a VIP waits between requests.',
             self.role_spins['vip_cooldown_seconds']),
            ('rules', 'explicit', 'Explicit songs', EXPLICIT_NOTE, self.explicit),
            ('delivery', 'native', 'Automatically add Twitch requests to Apple Music Up Next',
             'No approval step: requests go to Apple Music in the order they arrive.', self.native_queue_enabled),
            ('delivery', 'protect', 'Protect active apps (game-safe mode)',
             'Queue when Apple Music regains focus. ' + GAME_SAFE_NOTE, self.protect_foreground),
            ('delivery', 'handoff', 'Compatibility mode',
             'Briefly focus Apple Music if background search fails. Can interrupt a game.', self.allow_focus_handoff),
            ('delivery', 'alpha', 'Background delivery',
             'Add requests while another app is in front. ' + ALPHA_NOTE, self.background_alpha),
        ]

    def preview(self, settings):
        """A copy of ``settings`` with the form's edits applied (never saved): what Spindle would do."""
        from copy import copy
        probe = copy(settings)
        self.apply_to(probe)
        return probe
