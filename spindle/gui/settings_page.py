"""The Settings page: grouped, searchable, and backward compatible.

Core settings (Twitch, request rules, delivery) are edited through the shared
CoreSettingsForm and saved only with "Save changes", exactly as the dialog
did. Appearance and artwork settings apply at once and live in ui.json.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QWidget)

from . import fonts, icons
from .settings_form import CoreSettingsForm
from .widgets import Panel, Segmented, Switch, button, clear_scroll, hbox, text, vbox

# (key, title, icon, description), in the order shown. Other sections add their own groups here and
# build into them with ``XSection(ctx, group, Row)``.
GROUPS = (('music', 'Music service', 'play', 'Where requests go: Apple Music, or Spotify with your own Spotify app.'),
          ('twitch', 'Twitch', 'twitch', 'Connect Spindle to your channel.'),
          ('delivery', 'Delivery', 'shield', 'How requests reach your music service.'),
          ('rules', 'Request rules', 'rules', 'Who can request, how often and how long songs can be.'),
          ('blocklist', 'Blocklist', 'close', 'Artists, songs and viewers whose requests are not taken.'),
          ('points', 'Channel Points', 'twitch', 'Song requests viewers redeem with channel points. Off by default.'),
          ('appearance', 'Appearance', 'appearance', 'How Spindle looks, and how the current cover behaves.'),
          ('export', 'Local integrations', 'open', 'Files for OBS text sources and other apps on this PC. Off by default.'),
          ('diagnostics', 'Support', 'folder', 'A support bundle you can share, reports for troubleshooting, '
                                               'updates and credits. Reports stay on this PC.'))


class Row(QWidget):
    """One setting: its name, what it does, and its control on the right. A row without a control
    only explains, and its words use the full width. ``set_detail`` adds a line that states what
    the setting does right now (worked out, never a promise)."""

    def __init__(self, title: str, description: str, control: QWidget | None, fixed: str = '', parent=None):
        super().__init__(parent)
        self.search_text = (title + ' ' + description + ' ' + fixed).lower()
        line = hbox(self, (18, 14, 18, 14), 24)
        col = vbox(spacing=3)
        t = text(title, 'body_strong', wrap=True)
        col.addWidget(t)
        self.title_label, self.description_label, self._fixed = t, None, fixed
        self.detail_label = None
        self._col = col
        self._narrow = control is not None or bool(fixed)
        if description:
            d = text(description, 'small', 'muted', wrap=True)
            if control is not None or fixed:
                d.setMaximumWidth(560)      # leaves the control room; an explanation row reads full width
            col.addWidget(d)
            self.description_label = d
        line.addLayout(col, 1)
        if control is not None:
            line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            if not control.accessibleName():
                control.setAccessibleName(title)
        elif fixed:
            line.addWidget(text(fixed, 'small', 'faint'), 0, Qt.AlignmentFlag.AlignVCenter)

    def set_detail(self, value: str) -> None:
        if self.detail_label is None:
            if not value:
                return
            self.detail_label = text('', 'small', None, wrap=True)
            if self._narrow:
                # Wrapped labels in one column must share a width, or Qt sizes them for the wider one.
                self.detail_label.setMaximumWidth(560)
            self._col.addWidget(self.detail_label)
        self.detail_label.setText(value)
        self.detail_label.setAccessibleName(f'{self.title_label.text()}: {value}')
        self.detail_label.setVisible(bool(value))

    def reword(self, title: str, description: str) -> None:
        """Say the same setting in another service's words (search follows the new words)."""
        self.title_label.setText(title)
        if self.description_label is not None:
            self.description_label.setText(description)
        if self.detail_label is not None:
            self.set_detail(self.detail_label.text())       # its name begins with the title
        self.search_text = (title + ' ' + description + ' ' + self._fixed).lower()


class Disclosure(QWidget):
    """A heading that shows or hides what is under it (instructions that matter only sometimes).
    Keyboard: Tab to the heading, Space or Enter to open or close it."""

    toggled = Signal(bool)

    def __init__(self, title: str, body: QWidget, expanded: bool = False, parent=None):
        super().__init__(parent)
        col = vbox(self, (0, 0, 0, 0), 8)
        self.title = title
        self.button = QPushButton()
        self.button.setProperty('kind', 'quiet')
        self.button.setCheckable(True)
        self.button.setFont(fonts.font('body_strong'))
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setStyleSheet('text-align: left;')
        self.button.toggled.connect(self._toggled)
        col.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self.body = body
        col.addWidget(body)
        self.user_choice = None           # set once the streamer opens or closes it themselves
        self.button.clicked.connect(lambda on: setattr(self, 'user_choice', bool(on)))
        self.set_expanded(expanded)

    def _toggled(self, on: bool):
        self.body.setVisible(on)
        self.button.setText(('▾  ' if on else '▸  ') + self.title)
        self.button.setAccessibleName(self.title + (' (open)' if on else ' (closed)'))
        self.button.setAccessibleDescription('Hides the instructions' if on else 'Shows the instructions')
        self.toggled.emit(on)

    def set_expanded(self, on: bool) -> None:
        if self.button.isChecked() != on:
            self.button.setChecked(on)
        else:
            self._toggled(on)

    @property
    def expanded(self) -> bool:
        return self.button.isChecked()


# The delivery rows that act on Apple Music only, and the main switch's words per service.
APPLE_ONLY_DELIVERY = ('protect', 'handoff', 'alpha')
NATIVE_WORDS = {
    True: ('Automatically add Twitch requests to Apple Music Up Next',
           'No approval step: requests go to Apple Music in the order they arrive.'),
    False: ('Automatically add Twitch requests to {name}',
            'No approval step: requests are added to your {name} queue in the order they arrive. Apple Music\'s '
            'own delivery options return when requests go to Apple Music again.'),
}


class Group(QWidget):
    def __init__(self, key, title, description, parent=None):
        super().__init__(parent)
        self.key = key
        col = vbox(self, (0, 0, 0, 0), 6)
        col.addWidget(text(title, 'group'))
        if description:
            col.addWidget(text(description, 'small', 'muted', wrap=True))
        col.addSpacing(8)
        self.panel = Panel()
        self.rows_box = vbox(self.panel, (0, 4, 0, 4), 0)
        col.addWidget(self.panel)
        self.extra = vbox(spacing=10)
        col.addLayout(self.extra)
        self.rows = []

    def add(self, row: Row):
        if self.rows:
            line = QFrame()
            line.setProperty('rule', True)
            line.setContentsMargins(18, 0, 18, 0)
            self.rows_box.addWidget(line)
            row.separator = line
        else:
            row.separator = None
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def style_parts(self):
        """A large group gets the album colours as its labels and rows, one at a time. The panel
        and the lines between rows use fixed colours, so they never need restyling."""
        if len(self.findChildren(QWidget)) <= 30:
            return [self]
        heading = [w for w in self.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                   if w is not self.panel]
        return heading + list(self.rows)

    def filter(self, query: str) -> bool:
        any_shown = False
        for row in self.rows:
            # A row hidden for the active provider (Apple Music's inspection) stays hidden in searches.
            show = (not query or query in row.search_text) and not getattr(row, 'suppressed', False)
            row.setVisible(show)
            if row.separator is not None:
                row.separator.setVisible(show)
            any_shown |= show
        first = next((r for r in self.rows if r.isVisible()), None)
        if first is not None and first.separator is not None:
            first.separator.setVisible(False)
        self.setVisible(any_shown or not query)
        return any_shown


class SettingsPage(QWidget):
    saved = Signal()
    _cache_measured = Signal(object)     # (bytes, albums) or None, from a worker thread

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._measuring = False
        self._measure_again = False
        self._cache_measured.connect(self._show_cache_usage)
        prefs = ctx.prefs
        outer = hbox(self, (40, 30, 36, 0), 36)
        nav = vbox(spacing=4)
        nav.addWidget(text('Settings', 'page'))
        nav.addSpacing(14)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search settings')
        self.search.setAccessibleName('Search settings')
        self.search.setFont(fonts.font('body'))
        self.search.setClearButtonEnabled(True)
        glass = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        icons.give(glass, 'search', 0.55, role='plain')
        self.search.textChanged.connect(self._filter)
        nav.addWidget(self.search)
        nav.addSpacing(10)
        self.nav_group = QButtonGroup(self)
        self.nav_buttons = {}
        for key, title, icon, _d in GROUPS:
            b = QPushButton('  ' + title)
            b.setProperty('nav', True)
            b.setCheckable(True)
            b.setFont(fonts.font('body'))
            icons.give(b, icon, 0.75, role='plain')
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.scroll_to(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            nav.addWidget(b)
        nav.addStretch(1)
        nav_wrap = QWidget()
        nav_wrap.setLayout(nav)
        nav_wrap.setFixedWidth(250)
        outer.addWidget(nav_wrap)
        self.nav_wrap = nav_wrap

        right = vbox(spacing=0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.body = vbox(body, (0, 4, 18, 40), 34)
        self.scroll.setWidget(body)
        clear_scroll(self.scroll)
        right.addWidget(self.scroll, 1)

        self.form = CoreSettingsForm(ctx.settings, self)
        self.groups = {}
        for key, title, _icon, description in GROUPS:
            group = Group(key, title, description)
            self.groups[key] = group
            self.body.addWidget(group)
        self.body.addStretch(1)
        self.form_rows = {}
        for group_key, key, title, description, widget in self.form.rows():
            row = Row(title, description, widget)
            self.form_rows[key] = row
            self.groups[group_key].add(row)
        self.form.edited.connect(self._show_rule_details)

        # Twitch extras.
        twitch = self.groups['twitch']
        self.twitch_state = text('', 'small', 'muted')
        self.connect_button = button('Connect Twitch', 'primary', icon='twitch')
        self.connect_button.clicked.connect(self._connect)
        self.disconnect_button = button('Disconnect Twitch', 'ghost')
        self.disconnect_button.setToolTip('Leave chat and delete the Twitch login saved on this PC')
        self.disconnect_button.clicked.connect(lambda: self.ctx.disconnect_twitch())
        row = hbox(spacing=12)
        row.addWidget(self.connect_button)
        row.addWidget(self.twitch_state, 1)
        row.addWidget(self.disconnect_button)
        twitch.extra.addLayout(row)

        # Music service: Apple Music or Spotify (the streamer's own Spotify app).
        from .music_settings import MusicSection
        self.music_section = MusicSection(ctx, self.groups['music'], Row)

        # Blocklist: the same rules moderators change with !block and !unblock.
        from .blocklist_settings import BlocklistSection
        self.blocklist_section = BlocklistSection(ctx, self.groups['blocklist'], Row)

        # Channel Points: off unless turned on; nothing changes on Twitch without a confirmed click.
        from .points_settings import ChannelPointsSection
        self.points_section = ChannelPointsSection(ctx, self.groups['points'], Row)

        # Local integrations: files for OBS and other local apps; off by default, Apple Music only.
        from .export_settings import ExportSection
        self.export_section = ExportSection(ctx, self.groups['export'], Row)

        # Appearance (applies at once).
        appearance = self.groups['appearance']
        self.animated = Switch()
        self.animated.setChecked(prefs.animated_artwork)
        self.animated.toggled.connect(lambda on: self._pref('animated_artwork', on))
        appearance.add(Row('Animated artwork', "Plays the album's motion cover for the current song when Apple Music "
                           'has one. Covers without motion stay still.', self.animated))
        self.quality = Segmented((('smart', 'Smart'), ('balanced', 'Balanced'), ('maximum', 'Maximum')),
                                 prefs.motion_quality, 'Motion quality')
        self.quality.changed.connect(lambda v: self._pref('motion_quality', v))
        appearance.add(Row('Motion quality', 'Smart picks the smallest video that still looks sharp at the size the '
                           'cover is shown, and moves to a sharper one when a larger cover opens. Balanced always uses '
                           '1080p; Maximum uses the sharpest Apple offers.', self.quality))
        self.paused = Segmented((('freeze', 'Freeze'), ('loop', 'Keep looping')), prefs.motion_when_paused,
                                'When music is paused')
        self.paused.changed.connect(lambda v: self._pref('motion_when_paused', v))
        appearance.add(Row('When music is paused', 'Freezing keeps the cover on its current frame instead of looping.',
                           self.paused))
        self.compact = Switch()
        self.compact.setChecked(prefs.compact_animation)
        self.compact.toggled.connect(lambda on: self._pref('compact_animation', on))
        appearance.add(Row('Mini and micro player covers', 'Animate the cover in the mini and micro players too. '
                           'They share the one video already playing.', self.compact))
        appearance.add(Row('When Spindle is minimized or hidden', 'Video decoding stops until a cover is visible again.',
                           None, 'Always paused'))
        appearance.add(Row('Up next, history and activity covers', 'Only the current song can move. Everything else '
                           'shows its still cover.', None, 'Always still'))
        choices = (('off', 'Off'), ('static', 'Static'), ('subtle', 'Subtle'), ('cinematic', 'Cinematic'),
                   ('fluid', 'Fluid'))
        self.atmosphere = Segmented(choices, prefs.atmosphere, 'Dashboard atmosphere')
        self.atmosphere.changed.connect(lambda v: self._pref('atmosphere', v))
        appearance.add(Row('Dashboard atmosphere', 'Colours from the current cover fill the background of the '
                           'dashboard and its pages. Cinematic is darker and drifts very slowly; Fluid is vivid; '
                           'Subtle uses the least motion; Static never moves. Status colours never change.',
                           self.atmosphere))
        self.listen_atmosphere = Segmented(choices, prefs.listen_atmosphere, 'Listen atmosphere')
        self.listen_atmosphere.changed.connect(lambda v: self._pref('listen_atmosphere', v))
        appearance.add(Row('Listen atmosphere', 'The full-window Listen view. Fluid lets the album\'s colours drift '
                           'slowly across the screen, with or without an animated cover. Moving backgrounds pause '
                           'whenever the window is hidden, minimized or covered.', self.listen_atmosphere))
        self.listen_layout = Segmented((('editorial', 'Side by side'), ('centered', 'Centered')), prefs.listen_layout,
                                       'Listen layout')
        self.listen_layout.changed.connect(lambda v: self._pref('listen_layout', v))
        appearance.add(Row('Listen layout', 'Side by side puts the cover beside the song, as in a magazine spread. '
                           'Centered puts the song and progress beneath the cover.', self.listen_layout))
        self.reduce = Segmented((('system', 'Follow Windows'), ('on', 'On'), ('off', 'Off')), prefs.reduce_motion,
                                'Reduce motion')
        self.reduce.changed.connect(lambda v: self._pref('reduce_motion', v))
        appearance.add(Row('Reduce motion', 'Follows the Windows animation effects setting. When on, covers and '
                           'backgrounds stay still and changes happen without movement.', self.reduce))
        privacy = Panel()
        pcol = hbox(privacy, (18, 16, 18, 16), 14)
        shield = QLabel()
        icons.give(shield, 'shield', 0.75, 18, role='label')
        pcol.addWidget(shield, 0, Qt.AlignmentFlag.AlignTop)
        pinner = vbox(spacing=10)
        pinner.addWidget(text(
            "To find motion covers, Spindle sends the current song's artist and album name to artwork.m8tec.top, an "
            "independent artwork lookup service that isn't run by Apple or Spindle, and, when that service can't find "
            "an album, to Apple's public iTunes catalog. Covers for requests in the list come from Apple's catalog by "
            "song ID, the same catalog Spindle already uses to find requested songs. Your Twitch account, viewers' "
            "names, Apple ID, queue and listening history are never sent. Videos come from Apple's servers and are kept "
            "on this PC, so replays don't look anything up again. Turning off Animated artwork stops the artwork "
            'service lookups.', 'small', 'muted', wrap=True))
        crow = hbox(spacing=12)
        self.clear_button = button('Clear motion cache')
        self.clear_button.clicked.connect(self._clear_cache)
        self.cache_label = text('', 'small', 'faint')
        crow.addWidget(self.clear_button)
        crow.addWidget(self.cache_label, 1)
        pinner.addLayout(crow)
        self.motion_status = text('', 'caption', 'faint', wrap=True)
        pinner.addWidget(self.motion_status)
        pcol.addLayout(pinner, 1)
        appearance.extra.addWidget(privacy)

        # Support: the support bundle, Apple Music inspection, the diagnostics folder and About.
        diagnostics = self.groups['diagnostics']
        self.inspect_button = button('Inspect Apple Music', icon='inspect')
        self.inspect_button.setToolTip('Save a read-only, privacy-redacted report of Apple Music controls. '
                                       'Nothing is uploaded automatically.')
        self.inspect_row = diagnostics.add(Row('Inspect Apple Music', 'Saves a read-only, privacy-redacted report of '
                                               'Apple Music controls and opens its folder. Nothing is uploaded.',
                                               self.inspect_button))
        # Provider diagnostics, in place of the row above while another provider is active.
        self.provider_row = QWidget()
        self.provider_box = vbox(self.provider_row, (18, 14, 18, 14), 0)
        self.provider_row.hide()
        diagnostics.rows_box.insertWidget(0, self.provider_row)
        self.support_button = button('Save a support bundle…', icon='shield')
        self.support_button.setAccessibleName('Save a support bundle')
        self.support_button.setToolTip('See what it holds, then choose where to save it. Nothing is sent.')
        self.support_row = diagnostics.add(Row(
            'Support bundle', 'A small file with version, settings switches, connection states, counts and error '
                              'codes, for when you ask for help. You see exactly what it holds and choose where it '
                              'goes. No songs, viewers, IDs or sign-ins. Nothing is sent.', self.support_button,
            fixed='support bundle zip share help crash'))
        self.folder_button = button('Open folder', icon='folder')
        diagnostics.add(Row('Diagnostics folder', 'Inspection reports and delivery attempt records stay on this PC.',
                            self.folder_button))
        self.about_button = button('About Spindle', icon='about')
        diagnostics.add(Row('About Spindle', 'Version, credits and notices.', self.about_button))
        from .update_notice import UpdateSection
        self.updates = UpdateSection(ctx, diagnostics, Row, self)

        # Core settings save on their own shortly after an edit (and at once when
        # leaving the page or closing Spindle), like the appearance settings.
        self.saved_note = text('Changes are saved automatically.', 'caption', 'faint')
        self.saved_note.setContentsMargins(12, 14, 0, 0)
        nav.insertWidget(nav.count() - 1, self.saved_note)     # under the section list, above the stretch
        self._unsaved = False
        self._save_timer = QTimer(self, singleShot=True, interval=700)
        self._save_timer.timeout.connect(self._save)
        self._retry_timer = QTimer(self, singleShot=True, interval=5000)     # the page's own: it ends with the window
        self._retry_timer.timeout.connect(self._retry_save)
        self._note_timer = QTimer(self, singleShot=True, interval=2500)
        self._note_timer.timeout.connect(lambda: self.saved_note.setText('Changes are saved automatically.'))
        right.addSpacing(16)
        outer.addLayout(right, 1)
        self.form.edited.connect(self._edited)
        self.nav_buttons[GROUPS[0][0]].setChecked(True)
        self._show_rule_details()
        self.scroll.verticalScrollBar().valueChanged.connect(self._sync_nav)

    # ------------------------------------------------------------------ behaviour

    def _pref(self, name, value):
        self.ctx.set_pref(name, value)

    def _connect(self):
        self.flush()                  # a Client ID typed a moment ago is saved before connecting
        self.ctx.connect_twitch()

    def _edited(self):
        if self.form.differs_from(self.ctx.settings):
            self._save_timer.start()
        else:
            self._save_timer.stop()

    def _save(self):
        """Save the core settings exactly as the dialog's Save did, then apply them."""
        self._save_timer.stop()
        if not self.form.differs_from(self.ctx.settings) and not self._unsaved:
            return
        from ..twitch import client_id_problem
        problem = client_id_problem(self.form.client.text())
        if problem:
            # Never saved: a Client ID cut short or pasted with something else would only fail later.
            self.twitch_state.setText(problem)
            if not (set(self.form.edited_values()) - {'twitch_client_id'}) and not self._unsaved:
                return
        self.form.apply_to(self.ctx.settings, skip=('twitch_client_id',) if problem else ())
        self.form.mark_saved(self.ctx.settings)
        try:
            self.ctx.settings.save()
        except OSError:
            # Another writer (a moderator's !sr on/off) held the file for a moment: try once more.
            try:
                self.ctx.settings.save()
            except OSError:
                # Applied now, written later: Spindle tries again shortly and on close.
                self._unsaved = True
                self._retry_timer.start()
                self.saved_note.setText('Could not save to disk yet; Spindle will try again.')
                self._note_timer.start()
                self.saved.emit()     # apply them anyway, as the dialog's Save would have
                return
        self._unsaved = False
        self.saved_note.setText('Saved')
        self._note_timer.start()
        self.saved.emit()

    def flush(self):
        """Save an edit that is still waiting for its short delay (or one that failed to save)."""
        if self._save_timer.isActive() or self._unsaved:
            self._save()

    def _retry_save(self):
        if self._unsaved:
            self._save()

    @property
    def pending(self) -> bool:
        return self._save_timer.isActive()

    def reload(self):
        """Show settings changed elsewhere; an edit still waiting to save is kept and saved as usual."""
        if self.pending:
            self.form.sync_external(self.ctx.settings)
        else:
            self.form.load(self.ctx.settings)

    def sync_from_settings(self):
        """Show a change made elsewhere (a moderator's !sr on/off), keeping any edit waiting to save."""
        self.reload()

    def hideEvent(self, event):
        self.flush()
        super().hideEvent(event)

    def show_apple_diagnostics(self, shown: bool, name: str = 'Apple Music'):
        self.inspect_row.suppressed = not shown
        self.inspect_row.setVisible(shown)
        self.provider_row.setVisible(not shown and self.provider_box.count() > 0)
        # Delivery speaks of the service in use; Apple Music's own options wait while it is not.
        title, description = NATIVE_WORDS[shown]
        native = self.form_rows.get('native')
        if native is not None:
            native.reword(title.format(name=name), description.format(name=name))
            self.form.native_queue_enabled.setAccessibleName(title.format(name=name))
        for key in APPLE_ONLY_DELIVERY:
            row = self.form_rows.get(key)
            if row is not None:
                row.suppressed = not shown
        self._filter(self.search.text() if hasattr(self, 'search') else '')

    def set_provider_panel(self, panel):
        self.provider_box.addWidget(panel)
        # Built ahead of a switch, it waits with its row until another provider is active.
        self.provider_row.setVisible(getattr(self.inspect_row, 'suppressed', False))

    def refresh_music(self):
        self.music_section.refresh()
        self._show_rule_details()

    def _show_rule_details(self):
        """Under the request rules: what the limits, Only while live and the explicit choice do right now,
        worked out from the form as it stands (the same functions requests use). Reads only."""
        from .settings_form import explicit_effect, live_summary, role_summary
        probe = self.form.preview(self.ctx.settings)
        rows = self.form_rows
        if 'roles' in rows:
            rows['roles'].set_detail(role_summary(probe))
        if 'live_only' in rows:
            engine = getattr(self.ctx, 'engine', None)
            rows['live_only'].set_detail(live_summary(probe, getattr(engine, 'stream_live', None)))
        if 'explicit' in rows:
            provider = self.ctx.active_provider() if hasattr(self.ctx, 'active_provider') else 'apple_music'
            rows['explicit'].set_detail(explicit_effect(self.form.explicit.value(), provider))

    def refresh(self):
        self.flush()
        self.music_section.refresh()
        self.form.load(self.ctx.settings)
        state, connected = self.ctx.twitch_summary()
        self.twitch_state.setText(state)
        self.connect_button.setVisible(not connected)
        self.disconnect_button.setVisible(connected or self.ctx.twitch_has_login())
        self.points_section.refresh()
        self._show_rule_details()
        self.motion_status.setText('Current cover: ' + self.ctx.session.status())
        QTimer.singleShot(0, self._update_cache_label)

    def style_parts(self):
        """What gets the album colours, one part at a time: the navigation column and each settings
        group (everything album-coloured is inside them; the scroll area around them is clear).
        Restyling costs per widget, about 34 ms for the whole page at once."""
        parts = [self.nav_wrap]
        for i in range(self.body.count()):
            widget = self.body.itemAt(i).widget()
            if widget is not None:
                parts.append(widget)
        return parts

    def _update_cache_label(self):
        """Measure the cache on a worker thread (it reads the size of every cached file) and show
        the result when it arrives. Requests made while a measurement runs share one more after it."""
        if self._measuring:
            self._measure_again = True
            return
        self._measuring = True

        def measure():
            try:
                result = self.ctx.motion_cache_usage()
            except Exception:
                result = None
            try:
                self._cache_measured.emit(result)
            except RuntimeError:
                pass     # the page was destroyed meanwhile
        if not self.ctx.run_in_background(measure):
            self._measuring = False

    def _show_cache_usage(self, result):
        self._measuring = False
        if result is not None:
            used, albums = result
            self.cache_label.setText(f'{used / 1048576:.0f} MB used by {albums} album{"s" if albums != 1 else ""}'
                                     if albums else 'No animated covers cached yet')
        if self._measure_again:
            self._measure_again = False
            self._update_cache_label()

    def _clear_cache(self):
        self.ctx.clear_motion_cache()
        self._update_cache_label()

    def _filter(self, value):
        query = value.strip().lower()
        for group in self.groups.values():
            group.filter(query)

    def scroll_to(self, key):
        group = self.groups[key]
        self.scroll.verticalScrollBar().setValue(group.y())
        self.nav_buttons[key].setChecked(True)

    def _sync_nav(self, value):
        current = None
        for key, group in self.groups.items():
            if group.isVisible() and group.y() <= value + 40:
                current = key
        if current:
            self.nav_buttons[current].setChecked(True)
