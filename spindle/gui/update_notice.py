"""Settings, Support: the update check's notice, its switch and what it found (spindle.updates).

The order protects the streamer's choice. Nothing is asked until this notice, with its switch beside
it, has been on screen in this profile (a new one or an upgraded one), and even then only from the
next start, so there is always a whole run in which to turn it off before the first request. The
result is shown here and nowhere else: whoever never opens Support is never checked for, and misses
nothing they would have seen.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from .. import __version__, updates
from ..settings import data_dir
from .widgets import Switch, button

TITLE = 'Check for updates'
NOTICE = ('When Spindle starts, at most once a day, it asks GitHub for the number of the newest release. GitHub sees '
          'your IP address and your Spindle version. Nothing about your channel, your viewers or your music is sent, '
          'and nothing is downloaded or installed. The first check waits until you have seen this and started '
          'Spindle again.')
FROM_SOURCE = 'This copy of Spindle runs from source, so it does not check.'
NOT_YET = 'Nothing has been sent yet. The first check is the next time Spindle starts.'
NOT_SAVED = 'Could not save this choice to disk yet. Spindle tries again when it closes.'


class UpdateSection(QObject):
    """The two rows in the Support group. ``open_url`` is replaced by tests."""

    _arrived = Signal(str)          # from the checker's thread

    def __init__(self, ctx, group, row_class, parent=None):
        super().__init__(parent)
        self.ctx, self.group, self.settings = ctx, group, ctx.settings
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self._unsaved = False
        self.switch = Switch()
        self.switch.setChecked(self.settings.update_check_enabled is True)
        self.switch.toggled.connect(self._toggled)
        self.row = group.add(row_class(TITLE, NOTICE, self.switch, fixed='update version release github network'))
        self.open_button = button('Open release page', icon='open', tip='Opens the release on GitHub in your browser')
        self.open_button.clicked.connect(self._open)
        self.found_row = group.add(row_class('Update available', 'update version release', self.open_button))
        self.version = ''
        folder = data_dir()
        self._never_asked = not updates.attempted(folder)
        self.checker = updates.UpdateChecker(folder, self._allowed, self._arrived.emit)
        self._arrived.connect(self._found, Qt.ConnectionType.QueuedConnection)
        self.destroyed.connect(self.checker.stop)
        # Seen means whole and on screen for a moment, not scrolled past.
        self.dwell = QTimer(self, singleShot=True, interval=1000)
        self.dwell.timeout.connect(self._seen)
        self.row.installEventFilter(self)
        self._show(updates.remembered(folder))

    def _allowed(self) -> bool:
        """Read by the checker's thread too: plain values only."""
        return (updates.automatic_checks_allowed() and self.settings.update_check_enabled is True
                and self.settings.update_notice_seen is True)

    def start(self) -> bool:
        """Called once, when Spindle starts."""
        started = self.checker.start()
        if started:
            self._show(self.version)                     # from here on a request may have left
        return started

    def stop(self) -> None:
        """Called when Spindle closes: a late answer goes nowhere, and nothing waits for it."""
        self.checker.stop()
        self.dwell.stop()
        if self._unsaved:
            self._save()

    # ------------------------------------------------------------------ the notice

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Paint and self.settings.update_notice_seen is not True \
                and not self.dwell.isActive() and self._on_screen():
            self.dwell.start()
        return False

    def _on_screen(self) -> bool:
        """The whole explanation and its switch can be seen."""
        return self.row.isVisible() and not self.row.window().isMinimized() and all(
            w.visibleRegion().boundingRect().contains(w.rect()) for w in (self.row.description_label, self.switch))

    def _seen(self):
        if self._on_screen():
            self.settings.update_notice_seen = True
            self._save()
            self._show(self.version)

    def _toggled(self, on: bool):
        self.settings.update_check_enabled = bool(on)
        self.settings.update_notice_seen = True          # whoever uses the switch has seen it
        if not on:
            self.checker.stop()                          # for this run, also if it is turned on again
        self._save()
        self._show(self.version)

    def _save(self):
        try:
            self.settings.save()
            self._unsaved = False
        except OSError:
            self._unsaved = True

    # ------------------------------------------------------------------ what was found

    def _found(self, version: str):
        if not self.checker.stopped:                     # turned off while the answer was on its way here
            self._show(version)

    def _show(self, version: str):
        self.version = version
        on = self.settings.update_check_enabled is True
        self.found_row.suppressed = not (version and on)
        if version:
            self.found_row.reword(f'Spindle {version} is available', f'You have {__version__}. Its page on GitHub '
                                  'says what changed and has the download. Spindle does not install it for you.')
        if self._unsaved:
            detail = NOT_SAVED
        elif not on:
            detail = ''
        elif not updates.automatic_checks_allowed():
            detail = FROM_SOURCE
        else:
            detail = NOT_YET if self._never_asked and self.checker.thread is None else ''
        self.row.set_detail(detail)
        page = getattr(self.ctx, 'settings_page', None)
        self.group.filter(page.search.text().strip().lower() if page is not None else '')

    def _open(self):
        url = updates.release_url(self.version)
        if url:
            self.open_url(url)
