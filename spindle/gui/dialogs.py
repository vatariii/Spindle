"""Dialogs: settings (compatible with the original), Twitch device code, and About."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QDialog, QLabel, QScrollArea, QWidget

from .. import __version__
from ..build_info import build_line
from . import brand, theme
from .settings_form import CoreSettingsForm
from .widgets import Panel, button, clear_scroll, hbox, rule, text, vbox

GROUP_TITLES = {'twitch': 'Twitch', 'rules': 'Request rules', 'delivery': 'Delivery'}


class SettingsDialog(QDialog):
    """The older modal Settings, kept importable with the same fields, attributes and save behaviour
    for scripts and tests that build it themselves. The window never opens it: its open_settings
    goes to the Settings page, which has every one of these fields."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle('Spindle · Settings')
        self.setMinimumSize(560, 600)
        self.form = CoreSettingsForm(settings, self)
        f = self.form
        # Attribute names kept for existing callers and tests.
        self.client, self.max_queue, self.per_viewer = f.client, f.max_queue, f.per_viewer
        self.cooldown, self.duration, self.enabled = f.cooldown, f.duration, f.enabled
        self.native_queue_enabled, self.protect_foreground = f.native_queue_enabled, f.protect_foreground
        self.allow_focus_handoff, self.background_alpha = f.allow_focus_handoff, f.background_alpha
        outer = vbox(self, (26, 24, 26, 20), 14)
        outer.addWidget(text('Settings', 'page'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        col = vbox(body, (0, 0, 10, 0), 18)
        from .settings_page import Group, Row
        groups = {}
        for key, title in GROUP_TITLES.items():
            groups[key] = Group(key, title, '')
            col.addWidget(groups[key])
        for group_key, _k, title, description, widget in f.rows():
            groups[group_key].add(Row(title, description, widget))
        col.addStretch(1)
        scroll.setWidget(body)
        clear_scroll(scroll)
        outer.addWidget(scroll, 1)
        actions = hbox(spacing=8)
        actions.addStretch(1)
        cancel = button('Cancel')
        save = button('Save changes', 'primary')
        actions.addWidget(cancel)
        actions.addWidget(save)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        outer.addLayout(actions)
        from .system import dark_title_bar
        dark_title_bar(self)

    def accept(self):
        from ..twitch import client_id_problem
        problem = client_id_problem(self.form.client.text())
        if problem:                                  # stays open, nothing saved, the reason beside the field
            self.form.client.setToolTip(problem)
            self.form.client.setFocus()
            return
        self.form.apply_to(self.settings)
        self.settings.save()
        super().accept()


class DeviceCodeDialog(QDialog):
    """Twitch device authorization, with the code large and easy to copy."""

    def __init__(self, code: str, url: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Connect Twitch')
        self.setMinimumWidth(460)
        col = vbox(self, (28, 26, 28, 22), 12)
        col.addWidget(text('Connect Twitch', 'page'))
        col.addWidget(text('Your browser has been opened. Enter this code there and approve access.', 'body', 'muted',
                           wrap=True))
        code_row = hbox(spacing=14)
        code_label = text(code, 'code', selectable=True)
        code_label.setAccessibleName(f'Twitch code {code}')
        code_row.addWidget(code_label)
        copy = button('Copy code', icon='copy')
        copy.clicked.connect(lambda: (QGuiApplication.clipboard().setText(code), copy.setText('Copied')))
        code_row.addWidget(copy)
        code_row.addStretch(1)
        col.addSpacing(6)
        col.addLayout(code_row)
        col.addSpacing(6)
        col.addWidget(text(f'If the browser did not open, go to {url}', 'small', 'muted', wrap=True, selectable=True))
        actions = hbox()
        actions.addStretch(1)
        done = button('Done', 'primary')
        done.clicked.connect(self.accept)
        actions.addWidget(done)
        col.addLayout(actions)
        from .system import dark_title_bar
        dark_title_bar(self)


class Mark(QWidget):
    """The app tile with the Lead-in mark."""

    def __init__(self, size=72, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName('Spindle')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if theme.contrast_tokens() is None:
            brand.paint_tile(p, QRectF(0, 0, self.width(), self.height()))
        else:       # no tile of its own colour there: the mark, straight on the dialog
            side = self.width() * 0.8
            brand.paint_mark(p, QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side),
                             colours=brand.on_window())
        p.end()


class WordmarkLabel(QWidget):
    """The outlined Spindle wordmark, drawn in the dialog's text colour."""

    def __init__(self, cap_px=30, parent=None):
        super().__init__(parent)
        box = brand.lockup_path().boundingRect()
        self._scale = cap_px * 1.3 / box.height()
        self.setFixedSize(int(box.width() * self._scale) + 2, int(box.height() * self._scale) + 2)
        self.setAccessibleName('Spindle')

    def paintEvent(self, event):
        word = brand.lockup_path()
        box = word.boundingRect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self._scale, self._scale)
        p.translate(-box.left(), -box.top())
        p.fillPath(word, self.palette().windowText().color())
        p.end()


ABOUT_PROVIDERS = ('Requests go to Apple Music by default. Spotify is optional: it works only through a Spotify '
                   'developer app you create and own, and is set up in Settings.')
ABOUT_ENDORSEMENT = ('Spindle is an independent app. It is not made, approved or endorsed by Apple, Spotify or '
                     'Twitch.')
ABOUT_LIMITS = ('What Spindle does not do: it never plays, pauses, skips or seeks music, and never changes the '
                'device that plays it. Apple Music delivery uses Windows accessibility controls; it is not a '
                'guarantee for every game or anti-cheat system. Only Apple Music placements are confirmed; Spotify '
                'accepting an add is not proof of where it lands. Channel Points need a Twitch Affiliate '
                'or Partner channel.')
ABOUT_CONTACT = 'Made by Vatari. Questions and support: github.com/vatariii/Spindle'


class AboutDialog(QDialog):
    """Version, both music services, what Spindle does not do, credits and contact. ``on_guide``:
    a way to open the setup guide again (the window gives one)."""

    def __init__(self, parent=None, on_guide=None):
        super().__init__(parent)
        self.setWindowTitle('About Spindle')
        self.setMinimumWidth(520)
        self.setAccessibleName('About Spindle')
        outer = vbox(self, (28, 26, 28, 22), 12)
        head = hbox(spacing=16)
        head.addWidget(Mark(64))
        names = vbox(spacing=2)
        names.addWidget(WordmarkLabel(28))
        names.addWidget(text(f'Twitch song requests for Apple Music and Spotify · version {__version__}',
                             'small', 'muted', wrap=True))
        names.addWidget(text(build_line(), 'small', 'muted', wrap=True, selectable=True))
        head.addLayout(names, 1)
        outer.addLayout(head)
        outer.addSpacing(6)
        outer.addWidget(rule())
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        col = vbox(body, (0, 0, 8, 0), 10)
        for line in (ABOUT_PROVIDERS, ABOUT_ENDORSEMENT, ABOUT_LIMITS):
            col.addWidget(text(line, 'small', 'muted', wrap=True))
        col.addWidget(text(
            'Animated album artwork follows the method documented by Tonearm (github.com/m8tec/tonearm, '
            'GPL-2.0-or-later). Spindle uses its own independent implementation; Tonearm is not included or needed.',
            'small', 'muted', wrap=True))
        col.addWidget(text('The Spindle wordmark is outlined lettering customised from Crimson Text '
                           '(SIL Open Font License 1.1). No font files are included.', 'small', 'muted', wrap=True))
        col.addWidget(text("Album covers belong to their rights holders. Spindle shows the cover of the song playing in "
                           "your own Apple Music, like the Windows media controls do.", 'small', 'muted', wrap=True))
        col.addWidget(text('With Spotify in use, song details and covers come from Spotify and are shown as delivered, '
                           'with credit, through the Spotify developer app you create and own. Spindle is not made, '
                           'approved or endorsed by Spotify.', 'small', 'muted', wrap=True))
        col.addWidget(text(ABOUT_CONTACT, 'small', 'muted', wrap=True, selectable=True))
        col.addStretch(1)
        scroll.setWidget(body)
        clear_scroll(scroll)
        scroll.setMinimumHeight(260)
        outer.addWidget(scroll, 1)
        actions = hbox(spacing=8)
        self.guide_button = None
        if on_guide is not None:
            self.guide_button = button('Open the setup guide', tip='Show the three setup steps on Now again')
            self.guide_button.clicked.connect(lambda: (self.accept(), on_guide()))
            actions.addWidget(self.guide_button)
        actions.addStretch(1)
        close = button('Close', 'primary')
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        outer.addLayout(actions)
        from .system import dark_title_bar
        dark_title_bar(self)


class ConfirmDialog(QDialog):
    """A question with one careful choice. Cancel is the default and has the focus, so Enter,
    Esc or closing the window all leave things as they are; only the confirm button acts."""

    def __init__(self, title: str, body: str, confirm: str, *, detail: str = '', cancel: str = 'Cancel',
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.setMaximumWidth(560)
        col = vbox(self, (28, 26, 28, 22), 12)
        col.addWidget(text(title, 'page'))
        message = text(body, 'body', None, wrap=True)
        col.addWidget(message)
        if detail:
            col.addWidget(text(detail, 'small', 'muted', wrap=True))
        col.addSpacing(6)
        actions = hbox(spacing=8)
        actions.addStretch(1)
        self.confirm_button = button(confirm)
        self.cancel_button = button(cancel, 'primary')
        actions.addWidget(self.confirm_button)
        actions.addWidget(self.cancel_button)
        col.addLayout(actions)
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setDefault(False)
        self.cancel_button.setAutoDefault(True)
        self.cancel_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self.accept)
        self.setAccessibleName(title)
        self.setAccessibleDescription(body)
        from .system import dark_title_bar
        dark_title_bar(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
