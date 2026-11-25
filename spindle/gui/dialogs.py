"""Dialogs: settings (compatible with the original), Twitch device code, and About."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QDialog, QLabel, QScrollArea, QWidget

from .. import __version__
from . import brand, fonts
from .settings_form import CoreSettingsForm
from .widgets import Panel, button, clear_scroll, hbox, rule, text, vbox

GROUP_TITLES = {'twitch': 'Twitch', 'rules': 'Request rules', 'delivery': 'Delivery'}


class SettingsDialog(QDialog):
    """The Settings dialog, restyled. Same fields, attributes and save behaviour as before."""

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
    def __init__(self, size=72, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        brand.paint_tile(p, QRectF(0, 0, self.width(), self.height()))
        p.end()


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('About Spindle')
        self.setMinimumWidth(480)
        col = vbox(self, (28, 26, 28, 22), 12)
        head = hbox(spacing=16)
        head.addWidget(Mark(64))
        names = vbox(spacing=2)
        word = text('Spindle', 'wordmark')
        word.setFont(fonts.font('wordmark', 30))
        names.addWidget(word)
        names.addWidget(text(f'Apple Music for Twitch · version {__version__}', 'small', 'muted'))
        head.addLayout(names, 1)
        col.addLayout(head)
        col.addSpacing(6)
        col.addWidget(rule())
        col.addWidget(text(
            'Animated album artwork follows the method documented by Tonearm (github.com/m8tec/tonearm, '
            'GPL-2.0-or-later). Spindle uses its own independent implementation; Tonearm is not included or needed.',
            'small', 'muted', wrap=True))
        col.addWidget(text('The wordmark uses Inter Display by Rasmus Andersson, under the SIL Open Font License 1.1.',
                           'small', 'muted', wrap=True))
        col.addWidget(text("Album covers belong to their rights holders. Spindle shows the cover of the song playing in "
                           "your own Apple Music, like the Windows media controls do.", 'small', 'muted', wrap=True))
        actions = hbox()
        actions.addStretch(1)
        close = button('Close', 'primary')
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        col.addLayout(actions)
        from .system import dark_title_bar
        dark_title_bar(self)
