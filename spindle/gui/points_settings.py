"""Settings: how viewers request songs (spindle.request_mode) and the Channel Points reward
(spindle.channel_points).

Chat only unless the streamer chooses otherwise. Nothing here changes the Twitch channel without a click and
a confirmation: allowing the permission means signing in to Twitch again, and creating a reward
adds one reward to the channel. Reading the reward list changes nothing. Twitch calls run on a
worker thread; their results come back to the interface through a signal.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QGridLayout, QListWidget, QListWidgetItem, QSpinBox, QWidget

from . import fonts
from .points_attention import start_worker
from ..request_mode import CHAT, MODES, POINTS, request_mode, set_request_mode
from .widgets import Segmented, Switch, button, flow_row, hbox, plain_tip, text, vbox

MODE_NOTE = ('With Channel Points only, a viewer who asks in chat is told to redeem your reward. You and your '
             'moderators can still request in chat. Turning Channel Points on applies when Spindle next connects to '
             'Twitch.')
EXPLAIN = ('Viewers redeem a reward and type a song; it joins the same queue as !sr and follows the same rules '
           'and blocklist, with Apple Music or Spotify. With a reward Spindle created, Spindle completes the '
           'redemption once Apple Music confirms the song in Playing Next, or Spotify accepts it, and can return the '
           'points when it never placed the song. A reward Spindle did not create is read only: Spindle takes the '
           'request, and you complete or refund it in Twitch. Needs a Twitch Affiliate or Partner channel and one '
           'more Twitch permission.')
REFUND_NOTE = ('Return the points when Spindle provably did not place the song: refused, or removed before it was '
               "sent. Off: those redemptions wait for you in Studio's Channel Points list.")


def points_scope(settings) -> str:
    """The permission to ask for: managing redemptions until a reward Spindle did not create is
    chosen (then reading is enough). Creating a reward and returning points need managing."""
    from ..channel_points import scope_for
    if settings.channel_points_reward_id and not settings.channel_points_reward_managed:
        return scope_for(False)
    return scope_for(True)


def reward_line(reward: dict) -> str:
    who = 'Spindle can complete and refund it' if reward.get('managed') else 'read only: created elsewhere'
    flags = []
    if not reward.get('enabled', True):
        flags.append('turned off in Twitch')
    elif reward.get('paused'):
        flags.append('paused in Twitch')
    if not reward.get('input_required'):
        flags.append('viewers are not asked to type a song')
    if reward.get('skips_queue'):
        flags.append('skips the reward queue, so points cannot be returned')
    tail = f'  ·  {"; ".join(flags)}' if flags else ''
    return f'{reward.get("title") or "Untitled reward"} — {reward.get("cost", 0)} points ({who}){tail}'


# The facts shown about the reward, in order. Never a token, an account or reward ID, or a secret.
FACTS = (('channel', 'Your channel'), ('service', 'Music service'), ('permission', 'Twitch permission'),
         ('reward', 'Reward'), ('owner', 'Who manages it'), ('cost', 'Cost'), ('refund', 'Points if not played'))


def reward_facts(settings, *, provider: str, broadcaster_type=None, granted_scopes=None, reward=None) -> dict:
    """Plain answers for the facts above, from what is known now. ``broadcaster_type`` and
    ``granted_scopes`` None: not known until Twitch is connected. ``reward``: the chosen reward as
    Twitch last listed it in this session, if it was."""
    from ..channel_points import ELIGIBLE_BROADCASTER_TYPES, MANAGE_SCOPE, PLAYERS, has_scope
    facts = {}
    if broadcaster_type is None:
        facts['channel'] = 'Not known until Twitch is connected. Channel Points need an Affiliate or Partner channel.'
    elif broadcaster_type in ELIGIBLE_BROADCASTER_TYPES:
        facts['channel'] = f'{broadcaster_type.capitalize()} channel: Channel Points are available.'
    else:
        facts['channel'] = ('Not an Affiliate or Partner channel, so Channel Points are not available.'
                            + ('' if request_mode(settings) == POINTS else ' Chat requests work.'))
    facts['service'] = (f'{PLAYERS[provider]}: Channel Points requests work.' if provider in PLAYERS else
                        'Channel Points requests do not work with this music service.')
    scope = points_scope(settings)
    what = ('manage redemptions (complete and refund)' if scope == MANAGE_SCOPE else 'read redemptions')
    if granted_scopes is None:
        given = 'known once Twitch is connected'
    else:
        given = 'allowed' if has_scope(granted_scopes, scope) else 'not allowed yet'
    facts['permission'] = f'{what.capitalize()}: {given}.'
    chosen = bool(settings.channel_points_reward_id)
    facts['reward'] = (f'"{settings.channel_points_reward_title or "Untitled reward"}"' if chosen else
                       'None chosen yet.')
    managed = bool(settings.channel_points_reward_managed)
    if not chosen:
        facts['owner'] = 'Choose a reward to see who manages it.'
    elif managed:
        facts['owner'] = 'Created by Spindle, so Spindle can complete its redemptions or return the points.'
    else:
        facts['owner'] = ('Created elsewhere, so read only: Spindle takes the request, and you complete or refund it '
                          'in Twitch.')
    cost = reward.get('cost') if isinstance(reward, dict) else None
    facts['cost'] = (f'{int(cost):,} points' if isinstance(cost, int) and not isinstance(cost, bool) else
                     'Shown after Show my rewards.' if chosen else '')
    skips = isinstance(reward, dict) and bool(reward.get('skips_queue'))
    if not chosen:
        facts['refund'] = ''
    elif skips:
        facts['refund'] = 'This reward skips the reward queue, so its points cannot be returned.'
    elif not managed:
        facts['refund'] = 'Spindle never refunds a reward it did not create. Refund it in Twitch if you want to.'
    elif settings.channel_points_auto_refund:
        facts['refund'] = 'Returned automatically when Spindle provably did not place the song.'
    else:
        facts['refund'] = "Left for you to return or complete, in Studio's Channel Points list."
    return facts


class _Bridge(QObject):
    done = Signal(str, object)          # what finished, its result (or an Exception)


class ChannelPointsSection:
    """Builds its rows into the settings page's Channel Points group."""

    def __init__(self, ctx, group, Row):
        self.ctx = ctx
        self.settings = ctx.settings
        self._busy = False
        self._loading = False
        self._bridge = _Bridge()
        self._bridge.done.connect(self._finished)
        self.mode = Segmented(MODES, request_mode(self.settings), 'How viewers request songs')
        self.mode.changed.connect(self._choose_mode)
        group.add(Row('How viewers request songs', MODE_NOTE, self.mode))
        group.add(Row('How Channel Points requests work', EXPLAIN, None))

        self.auto_refund = Switch()
        self.auto_refund.setAccessibleName('Return points automatically')
        self.auto_refund.toggled.connect(self._toggle_refund)
        group.add(Row('Return points automatically', REFUND_NOTE, self.auto_refund))

        box = QWidget()
        col = vbox(box, (18, 12, 18, 14), 10)
        col.addWidget(text('Reward viewers redeem to request a song', 'body_strong', wrap=True))
        self.state = text('', 'small', 'muted', wrap=True)
        col.addWidget(self.state)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.facts = {}
        for row, (key, label) in enumerate(FACTS):
            name = text(label, 'small', 'faint')
            value = text('', 'small', None, wrap=True)
            grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, row, 1)
            self.facts[key] = (name, value)
        col.addLayout(grid)
        self._rewards = {}              # reward id -> what Twitch listed this session (memory only)
        self._listed_for = None         # the account and Client ID they were listed for (None: not known)
        self._asked_as = None           # the same, for the answer being waited for
        actions_box, actions = flow_row(10)       # wraps at the minimum window size
        self.allow_button = button('Allow on Twitch…', 'primary', icon='twitch')
        self.allow_button.setToolTip('Sign in to Twitch again to give Spindle the Channel Points permission')
        self.allow_button.clicked.connect(self.allow)
        self.reconnect_button = button('Reconnect Twitch')
        self.reconnect_button.setToolTip('Leave chat and connect again, so the Channel Points setting applies now')
        self.reconnect_button.clicked.connect(self.reconnect)
        self.load_button = button('Show my rewards')
        self.load_button.setToolTip('Read the rewards of your channel from Twitch. Nothing is changed.')
        self.load_button.clicked.connect(self.load_rewards)
        self.cost = QSpinBox()
        self.cost.setRange(1, 1_000_000)
        self.cost.setSingleStep(50)
        self.cost.setValue(500)
        self.cost.setSuffix(' points')
        self.cost.setAccessibleName('Cost of the new reward')
        self.cost.setFont(fonts.font('body'))
        self.create_button = button('Create a reward…')
        self.create_button.setToolTip('Add a "Request a song" reward to your channel, after asking')
        self.create_button.clicked.connect(self.create)
        for widget in (self.allow_button, self.reconnect_button, self.load_button):
            actions.addWidget(widget)
        actions.addWidget(self.cost)
        actions.addWidget(self.create_button)
        col.addWidget(actions_box)
        self.list = QListWidget()
        self.list.setAccessibleName('Rewards of your channel')
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setFont(fonts.font('small'))
        self.list.setMaximumHeight(140)
        self.list.setWordWrap(True)                 # a long line wraps rather than being cut off
        self.list.itemActivated.connect(self._choose)
        self.list.itemClicked.connect(self._choose)
        self.list.hide()
        col.addWidget(self.list)
        self.chosen = text('', 'small', 'faint', wrap=True)
        col.addWidget(self.chosen)
        group.extra.addWidget(box)     # its own restyled part, as the Blocklist's box is
        self.refresh()

    # ------------------------------------------------------------------ state

    def _points(self):
        return getattr(self.ctx, 'points', None)

    def _client(self):
        client = getattr(self.ctx, 'twitch', None)
        if client is None or not getattr(client, 'running', False) or not getattr(client, 'user_id', None):
            return None
        return client

    def _account(self):
        """The connected Twitch account and Client ID, or None: rewards belong to both."""
        client = self._client()
        return (str(client.user_id), getattr(client, 'client_id', '')) if client is not None else None

    def refresh(self):
        s = self.settings
        account = self._account()
        if account is not None and self._listed_for is not None and account != self._listed_for:
            self._rewards, self._listed_for = {}, None      # another account's (or app's) rewards
            self.list.clear()
            self.list.hide()
        # Not blockSignals: a Switch draws its knob from its own toggled signal.
        self._loading = True
        try:
            self.mode.set(request_mode(s))
            self.auto_refund.setChecked(bool(s.channel_points_auto_refund))
        finally:
            self._loading = False
        points = self._points()
        state = points.availability() if points is not None else None
        on = bool(s.channel_points_enabled)
        sentence = state.sentence if state is not None else 'Channel Points requests are off.'
        if not on:
            sentence += ' Viewers request songs in chat with !sr.'
        client = getattr(self.ctx, 'twitch', None)
        applied = client is not None and getattr(client, 'rewards', None) is not None
        if on and client is not None and getattr(client, 'running', False) and not applied:
            sentence += ' Reconnect Twitch to start taking them.'
        elif not on and applied:
            sentence += ' Reconnect Twitch to stop taking them now.'
        if on and account is None and not self.list.count():
            sentence += ' Connect Twitch to see your rewards.'
        self.state.setText(sentence)
        from ..channel_points import has_scope
        granted = getattr(client, 'granted_scopes', None) if client is not None else None
        if granted is None and points is not None:
            granted = points.granted_scopes
        # Unknown (not connected yet) shows the button too: with the permission already given,
        # signing in again is skipped and the saved login is used.
        refused = points is not None and points.permission_refused      # taken back since it connected
        allow = on and (granted is None or refused or not has_scope(granted, points_scope(s)))
        self.allow_button.setVisible(allow)
        # Twitch refused something other than the permission: a new connection asks it again.
        turned_off = on and not allow and state is not None and state.state == 'disabled'
        self.reconnect_button.setVisible(client is not None and getattr(client, 'running', False)
                                         and (on != applied or turned_off))
        connected = account is not None
        for widget in (self.load_button, self.create_button, self.cost):
            widget.setVisible(on)
            widget.setEnabled(connected and not self._busy)
        self.auto_refund.setEnabled(on)
        if s.channel_points_reward_id:
            self.chosen.setText(f'Chosen: {s.channel_points_reward_title or "a reward"}'
                                + (' (created by Spindle)' if s.channel_points_reward_managed else ' (read only)'))
        else:
            self.chosen.setText('No reward chosen yet.' if on else '')
        self._show_facts(points, client, granted)

    def _show_facts(self, points, client, granted):
        """What is known about the reward, read only: nothing here saves or asks Twitch."""
        s = self.settings
        provider = points.provider() if points is not None else (
            self.ctx.active_provider() if hasattr(self.ctx, 'active_provider') else 'apple_music')
        kind = getattr(client, 'broadcaster_type', None) if client is not None else None
        if kind is None and points is not None:
            kind = points.broadcaster_type
        facts = reward_facts(s, provider=provider, broadcaster_type=kind, granted_scopes=granted,
                             reward=self._rewards.get(s.channel_points_reward_id))
        for key, (name, value) in self.facts.items():
            sentence = facts.get(key, '')
            value.setText(sentence)
            value.setAccessibleName(f'{name.text()}: {sentence}' if sentence else '')
            name.setVisible(bool(sentence))
            value.setVisible(bool(sentence))

    def _save(self):
        try:
            self.settings.save()
        except OSError:
            self.state.setText('Could not save to disk yet. Change it again in a moment.')
            return False
        return True

    def _choose_mode(self, mode):
        if self._loading or mode == request_mode(self.settings):
            return
        was_on = self.settings.channel_points_enabled
        set_request_mode(self.settings, mode)
        self._save()
        if mode != CHAT and not was_on and self._points() is not None:
            self._points().follow_reward()      # it may have connected while this was off
        self.refresh()
        changed = getattr(self.ctx, 'request_mode_changed', None)
        if callable(changed):
            changed()

    def _toggle_refund(self, on):
        if self._loading:
            return
        self.settings.channel_points_auto_refund = bool(on)
        self._save()
        self.refresh()

    # ------------------------------------------------------------------ owner actions

    def allow(self):
        if not self.ctx.confirm('Allow Channel Points on Twitch?',
                                'Spindle leaves chat for a moment and opens Twitch in your browser, where you sign '
                                'in again and allow one more permission: managing Channel Points redemptions.',
                                'Sign in to Twitch',
                                detail='Spindle uses it only for the reward you choose here: to read its redemptions, '
                                       'and, for a reward Spindle created, to complete them or return the points. '
                                       'You can remove the permission at any time in your Twitch connections.'):
            return
        self.ctx.reconnect_twitch(allow_points=True)
        self.refresh()

    def reconnect(self):
        self.ctx.reconnect_twitch()
        self.refresh()

    def _run(self, what, work):
        if self._busy:
            return
        self._busy = True
        self._asked_as = self._account()
        self.refresh()

        def body():
            try:
                result = work()
            except Exception as exc:     # shown as a sentence; nothing is retried on its own
                result = exc
            try:
                self._bridge.done.emit(what, result)
            except RuntimeError:
                pass                     # the page was destroyed meanwhile
        start_worker(self.ctx, body, f'Channel Points {what}')

    def load_rewards(self):
        client = self._client()
        if client is None:
            self.state.setText('Connect Twitch first.')
            return
        from ..channel_points import list_rewards
        self._run('list', lambda: list_rewards(client, str(client.user_id)))

    def create(self):
        client = self._client()
        if client is None:
            self.state.setText('Connect Twitch first.')
            return
        cost = int(self.cost.value())
        if not self.ctx.confirm('Create a reward on your channel?',
                                f'Spindle adds one reward, "Request a song", costing {cost} points. Viewers type a '
                                'song when they redeem it.',
                                'Create reward',
                                detail='Its redemptions wait in your Twitch reward queue, so Spindle can complete '
                                       'them or return the points. Nothing else on your channel changes, and you can '
                                       'edit or delete the reward in Twitch.'):
            return
        from ..channel_points import create_reward
        self._run('create', lambda: create_reward(client, str(client.user_id), cost=cost))

    def _finished(self, what, result):
        self._busy = False
        asked_as, self._asked_as = self._asked_as, None
        moved = asked_as is not None and asked_as != self._account()      # Twitch was left or changed meanwhile
        if moved and what == 'create' and isinstance(result, dict):
            self.refresh()
            sentence = (f'"{result.get("title")}" was created on the channel that was connected then. The Twitch '
                        'connection changed meanwhile, so it was not chosen here.')
            self.state.setText(sentence)
            self.ctx.log(sentence)
            return
        if moved and what == 'list':
            self.refresh()
            return
        if isinstance(result, Exception):
            self.refresh()
            self.state.setText(str(result)[:300] or 'Twitch could not do that right now. Nothing was changed.')
            return
        if what == 'list':
            self.list.clear()
            self._listed_for = asked_as or self._account()
            self._rewards = {str(r.get('id') or ''): r for r in result if isinstance(r, dict)}
            listed = getattr(self._points(), 'rewards_listed', None)
            if callable(listed):
                listed(self._rewards.values())
            for reward in result:
                item = QListWidgetItem(reward_line(reward))
                item.setToolTip(plain_tip(reward_line(reward)))
                item.setData(Qt.ItemDataRole.UserRole, reward)
                self.list.addItem(item)
            self.list.setVisible(bool(result))
            self.refresh()
            self._show_how()
            if not result:
                self.state.setText('Your channel has no custom rewards yet. Create one here, or in Twitch.')
            return
        if what == 'create':
            if isinstance(result, dict):
                self._rewards[str(result.get('id') or '')] = result
            self._use(result)
            self.ctx.log(f'Created the Channel Points reward "{result.get("title")}".')

    def _choose(self, item):
        reward = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(reward, dict):
            self._use(reward)

    def _use(self, reward: dict):
        points = self._points()
        if points is not None:
            points.choose_reward(reward)
        else:
            s = self.settings
            s.channel_points_reward_id = str(reward.get('id') or '')
            s.channel_points_reward_title = str(reward.get('title') or '')
            s.channel_points_reward_managed = bool(reward.get('managed'))
        self._save()
        self.refresh()
        self._show_how()

    def _show_how(self):
        """Now and Studio say how viewers can request: as it is now."""
        changed = getattr(self.ctx, 'show_how_viewers_request', None)
        if callable(changed):
            changed()
