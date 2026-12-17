"""Spindle's keyboard shortcuts: one table, registered on the window it belongs to and listed
in the Keyboard shortcuts window (F1).

Every shortcut is a QShortcut scoped to one Spindle window (Qt.WindowShortcut): it works only
while that window is the active one, so it never reaches, or is taken from, a game or another
app. Spindle registers no system-wide hotkey and installs no keyboard hook. The compact players
never take keyboard focus (the game keeps it); their keyboard route is the tray icon's menu.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QVBoxLayout

from . import fonts
from .widgets import button, text

# (keys, what it does, where it works)
DASHBOARD = (
    ('Ctrl+1', 'Show Now', 'Dashboard'),
    ('Ctrl+2', 'Show the Studio', 'Dashboard'),
    ('Ctrl+3', 'Show Activity', 'Dashboard'),
    ('Ctrl+4', 'Show Stats', 'Dashboard'),
    ('Ctrl+5', 'Show Settings', 'Dashboard'),
    ('Ctrl+,', 'Show Settings', 'Dashboard'),
    ('Ctrl+K', 'Go to the request box on Now', 'Dashboard'),
    ('Ctrl+Shift+L', 'Open Listen', 'Dashboard'),
    ('Ctrl+Shift+M', 'Switch to the mini player', 'Dashboard'),
    ('F1', 'Show these shortcuts', 'Dashboard'),
)
LISTEN = (
    ('Esc', 'Back to the dashboard', 'Listen'),
    ('F11', 'Full screen on or off', 'Listen'),
    ('Tab', 'Move between Listen\'s controls', 'Listen'),
)
GENERAL = (
    ('Tab / Shift+Tab', 'Move to the next or previous control', 'Every window'),
    ('Enter or Space', 'Use the focused button', 'Every window'),
    ('Esc', 'Close a dialog or menu without choosing', 'Every window'),
    ('Win+B, then Enter', 'Reach Spindle\'s tray icon menu (players, requests that need you, '
                          'the current song\'s link)', 'Windows'),
)
ALL = DASHBOARD + LISTEN + GENERAL


def register(window, actions: dict) -> list:
    """Create one window-scoped QShortcut for each DASHBOARD entry that has an action in
    ``actions`` (keys -> callable). Returns the shortcuts made."""
    made = []
    for keys, _what, _where in DASHBOARD:
        handler = actions.get(keys)
        if handler is None:
            continue
        shortcut = QShortcut(QKeySequence(keys), window)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(handler)
        made.append(shortcut)
    return made


class ShortcutsDialog(QDialog):
    """The keyboard shortcuts, as a plain list (Esc or Close closes it)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Keyboard shortcuts')
        self.setAccessibleName('Keyboard shortcuts')
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 22)
        col.setSpacing(10)
        col.addWidget(text('Keyboard shortcuts', 'section'))
        note = text('They work while a Spindle window is in front, never in a game. Spindle sets no '
                    'system-wide hotkeys.', 'small', 'muted', wrap=True)
        col.addWidget(note)
        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(6)
        row = 0
        for heading, entries in (('Dashboard', DASHBOARD), ('Listen', LISTEN), ('Everywhere', GENERAL)):
            title = text(heading, 'body_strong')
            grid.addWidget(title, row, 0, 1, 2)
            row += 1
            for keys, what, _where in entries:
                key = QLabel(keys)
                key.setFont(fonts.font('number_small', 14))
                key.setTextFormat(Qt.TextFormat.PlainText)
                label = text(what, 'body', wrap=True)
                key.setBuddy(label)
                label.setAccessibleName(f'{keys}: {what}')
                grid.addWidget(key, row, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(label, row, 1)
                row += 1
        col.addLayout(grid)
        close = button('Close')
        close.setDefault(True)
        close.clicked.connect(self.accept)
        col.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.close_button = close
        self.setMinimumWidth(520)
