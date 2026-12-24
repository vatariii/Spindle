"""A part of the window that is taken out again is never seen as a window of its own.

Qt shows what is added to a layout a moment later. A part added and taken out in the same moment was already
on its own by then: Qt showed it as a small window, and that window took the focus.

Offscreen, in a throwaway profile. Nothing reaches the network or an account.
"""
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from test_gui_shell import pump, window  # noqa: F401  (window is a fixture)
from test_v100_soak_memory import cases, section, shown_keys  # noqa: F401  (section is a fixture)


class Shown(QObject):
    """Every widget that was shown as a window while this looks."""

    def __init__(self, app):
        super().__init__()
        self.seen = []
        app.installEventFilter(self)

    def eventFilter(self, what, event):
        if event.type() == QEvent.Type.Show and isinstance(what, QWidget) and what.isWindow():
            self.seen.append(type(what).__name__)
        return False


def test_a_part_added_and_taken_out_at_once_is_never_a_window(qapp):
    from spindle.gui.widgets import discard, vbox
    parent = QWidget()
    column = vbox(parent)
    parent.show()
    pump(qapp)
    look = Shown(qapp)
    try:
        part = QPushButton('Gone')
        column.addWidget(part)
        discard(part)
        pump(qapp)
    finally:
        qapp.removeEventFilter(look)
    assert look.seen == []


def test_channel_points_rows_made_twice_in_one_moment_open_no_window(qapp, window, section):  # noqa: F811
    window.show()
    window.activateWindow()
    keys = cases(window, range(3))
    section.expand()
    pump(qapp)
    section.toggle_button.setFocus()
    look = Shown(qapp)
    try:
        for word in ('one', 'two', 'three'):            # each makes the rows again, before Qt has shown them
            window.points.ledger.note(keys[0], f'Something new, {word}.')
            window.points_feed.reload()
        pump(qapp)
    finally:
        qapp.removeEventFilter(look)
    assert look.seen == [] and shown_keys(section) == keys
    assert section.toggle_button.hasFocus() and QApplication.activeWindow() is window


def test_the_app_takes_parts_out_in_one_way_only():
    source = Path(__file__).resolve().parent.parent / 'spindle'
    found = [path.relative_to(source).as_posix() for path in sorted(source.rglob('*.py'))
             for _ in re.finditer(r'\.setParent\(None\)', path.read_text(encoding='utf-8'))]
    assert found == ['gui/widgets.py']
