"""Support: the support bundle preview, and what happens when Spindle hits an unexpected error.

The support bundle dialog shows what the bundle holds (the categories, what is never included, and
the exact text of support.json), takes an optional comment, and saves only where the streamer
chooses. Cancel writes nothing. Nothing is ever sent. Saving runs on its own thread: a disk may be
slow, and a file another program holds for a moment is tried again.

The crash handler sits in front of Python's own ``sys.excepthook`` and ``threading.excepthook``.
It always calls the hook that was there before first, so the error is reported exactly as it
always was (the traceback on stderr, pytest's own reporting in tests); it never swallows or hides
an error and never claims Spindle recovered. Then it records a sanitized error code (the exception
class and where in Spindle's code: no message, no path, no value) and offers a dialog: copy safe
diagnostics, save a support bundle, and either keep Spindle open or quit, or, when Spindle could
not start at all, close. There is no Restart: a second Spindle cannot be started safely while this
one still holds the request database (the single-instance lock exists to prevent exactly that), so
the dialog says to open Spindle again instead. The dialog is shown once per error code and never
while another is open; repeats are only counted. ``dialog_factory`` is injectable for tests.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLayout, QPlainTextEdit, QScrollArea, QWidget

from .. import support_bundle as sb
from .widgets import Panel, button, clear_scroll, hbox, text, vbox

CATEGORIES = (
    ('app', 'Spindle version and build', 'The version number and, in a release build, its build code.'),
    ('platform', 'Windows and Qt versions', 'Windows version and build number, processor type, Qt and PySide '
                                            'versions, and how many screens there are and their scaling. No PC '
                                            'or user name.'),
    ('providers', 'Connection states', 'Which music service is in use, and whether Twitch and Spotify are set up '
                                       'and connected, as states only.'),
    ('settings', 'Settings switches and limits', 'On or off choices and numbers, such as the queue limit and '
                                                 'cooldowns. Whether a Client ID is set, never the ID itself.'),
    ('appearance', 'Appearance choices', 'Atmosphere, motion and compact player choices. No window positions or '
                                         'screen names.'),
    ('local_export', 'Local export switches', 'Whether writing song information to files is on, whether you confirmed '
                                              'your rights, and whether progress and viewer names are on. Not the '
                                              'folder, and nothing from the files.'),
    ('requests', 'Request counts', 'How many requests are in each delivery state, and how many sending attempts '
                                   'and checks they took. No songs and no viewers.'),
    ('channel_points', 'Channel Points counts', 'How many redemptions are in each state, including those waiting '
                                                'to be completed or refunded. No viewers, rewards or IDs.'),
    ('errors', 'Recent error codes', "Codes that name where an error happened in Spindle's code, with times. No "
                                     'error messages.'),
    ('diagnostics', 'Diagnostic timings', 'How long Spindle took to start and to inspect Apple Music, and how many '
                                          'reports are kept. Not the reports themselves.'),
)
NEVER_INCLUDED = ('Never included: song titles, artists, links or covers; viewer names or IDs; Twitch or Spotify '
                  'IDs, Client IDs, sign-ins or tokens; the request database and its backups; logs, error '
                  'messages and Inspect Apple Music reports; file paths; PC, user, network or device names.')
COMMENT_HINT = ('Optional. What happened, and what were you doing? It is saved in the bundle exactly as you write '
                'it, so leave out names, links and passwords.')


def _field(widget):
    """A visible edge for a text box (the app stylesheet styles line edits only), 3:1 against the dialog."""
    from .theme import TEXT, css
    widget.setStyleSheet(f'QPlainTextEdit {{ border: 1px solid {css(TEXT, 0.4)}; border-radius: 8px; padding: 6px; }}'
                         f'QPlainTextEdit:focus {{ border: 1px solid {css(TEXT, 0.85)}; }}')


def _mono(widget):
    font = QFont('Consolas')
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(9.5)
    widget.setFont(font)


def choose_save_path(parent, suggested: Path) -> str:
    """The standard Save dialog (it asks before replacing a file). '' when the streamer cancels."""
    path, _filter = QFileDialog.getSaveFileName(parent, 'Save support bundle', str(suggested),
                                                'Support bundle (*.zip)')
    return path


class SupportBundleDialog(QDialog):
    """Preview, comment, choose where, save. Cancel (or Esc, or closing) writes nothing.

    ``collect`` returns the payload (support_bundle.collect); it is read once, when the dialog
    opens, so what is shown is exactly what is saved. ``choose_path(parent, suggested)`` returns
    the destination or '' (tests replace it); ``on_saved(path)`` is told about a saved bundle.

    The file work runs on a worker thread and its result comes back here (``save_finished`` follows).
    Cancel while saving asks the worker to stop and closes once it has; a second Cancel closes at once."""

    save_finished = Signal()
    _written = Signal(object, str)          # the saved path or None, and what went wrong

    def __init__(self, collect, *, choose_path=None, on_saved=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Save a support bundle')
        self.setAccessibleName('Save a support bundle')
        self.setMinimumSize(560, 560)
        self.resize(680, 780)
        self.choose_path = choose_path or choose_save_path
        self.on_saved = on_saved
        self.saved_path: Path | None = None
        self.saving = False
        self._closing = False
        self._refocus = False
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._written.connect(self._save_done, Qt.ConnectionType.QueuedConnection)
        self.payload = collect()
        col = vbox(self, (28, 26, 28, 22), 10)
        col.addWidget(text('Save a support bundle', 'page'))
        col.addWidget(text('A support bundle is a small file you can attach when you ask for help. Spindle saves it '
                           'only where you choose and never sends it anywhere.', 'body', None, wrap=True))
        cats = Panel()
        ccol = vbox(cats, (16, 12, 16, 12), 6)
        ccol.addWidget(text('What it includes', 'body_strong'))
        for key, title, description in CATEGORIES:
            available = bool(self.payload.get(key, {}).get('available'))
            label = text(f'{title}: {description}' + ('' if available else ' (Not available right now, so left out.)'),
                         'small', None if available else 'muted', wrap=True)
            ccol.addWidget(label)
        never = text(NEVER_INCLUDED, 'small', 'muted', wrap=True)
        ccol.addWidget(never)
        # The categories and the exact contents scroll together, so nothing is squeezed on a small screen.
        body = QWidget()
        bcol = vbox(body, (0, 0, 10, 0), 10)
        bcol.addWidget(cats)
        bcol.addWidget(text('Exactly what will be saved', 'body_strong'))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName('Contents of the support bundle')
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        _mono(self.preview)
        _field(self.preview)
        self.preview.setMinimumHeight(240)
        bcol.addWidget(self.preview, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        clear_scroll(scroll)
        col.addWidget(scroll, 1)
        comment_label = text('Comment', 'body_strong')
        col.addWidget(comment_label)
        self.comment = QPlainTextEdit()
        self.comment.setPlaceholderText(COMMENT_HINT)
        self.comment.setAccessibleName('Comment, optional')
        self.comment.setAccessibleDescription(COMMENT_HINT)
        self.comment.setTabChangesFocus(True)
        self.comment.setFixedHeight(74)
        _field(self.comment)
        self.comment.textChanged.connect(self._comment_changed)
        col.addWidget(self.comment)
        self.status = text('', 'small', None, wrap=True, selectable=True)
        self.status.setAccessibleName('Result')
        self.status.hide()
        col.addWidget(self.status)
        actions = hbox(spacing=8)
        self.folder_button = button('Open folder', icon='folder')
        self.folder_button.clicked.connect(self._open_folder)
        self.folder_button.hide()
        actions.addWidget(self.folder_button)
        actions.addStretch(1)
        self.cancel_button = button('Cancel')
        self.save_button = button('Save…', 'primary')
        self.save_button.setAccessibleName('Save the support bundle')
        self.save_button.setToolTip('Choose where to save it. Nothing is sent.')
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.save_button)
        col.addLayout(actions)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.choose_and_save)
        self.save_button.setDefault(True)
        self._render_preview()
        from .system import dark_title_bar
        dark_title_bar(self)

    # ------------------------------------------------------------------ behaviour

    def comment_text(self) -> str:
        return sb.clean_comment(self.comment.toPlainText())

    def _comment_changed(self):
        raw = self.comment.toPlainText()
        if len(raw) > sb.MAX_COMMENT_CHARS:
            cursor = self.comment.textCursor()
            self.comment.blockSignals(True)
            self.comment.setPlainText(raw[:sb.MAX_COMMENT_CHARS])
            self.comment.blockSignals(False)
            cursor.setPosition(sb.MAX_COMMENT_CHARS)
            self.comment.setTextCursor(cursor)
        self._render_preview()

    def preview_text(self) -> str:
        shown = f'{sb.SUPPORT_FILE}\n' + sb.dumps(self.payload)
        comment = self.comment_text()
        if comment:
            shown += f'\n\n{sb.COMMENT_FILE} (your comment, as written)\n' + comment
        return shown

    def _render_preview(self):
        bar = self.preview.verticalScrollBar()
        keep = bar.value()
        self.preview.setPlainText(self.preview_text())
        bar.setValue(keep)

    def choose_and_save(self) -> bool:
        """Ask where, then start saving. False when nothing was started."""
        if self.saving:
            return False
        suggested = sb.default_folder() / sb.default_file_name()
        chosen = self.choose_path(self, suggested)
        if not chosen:
            return False                    # the streamer cancelled the Save dialog: nothing written
        return self.save_to(chosen)

    def save_to(self, destination) -> bool:
        """Start saving to ``destination`` on a worker thread. False when a save is already under way."""
        if self.saving:
            return False
        self.saving = True
        self._closing = False
        self._stop = stop = threading.Event()
        self._refocus = self.save_button.hasFocus()
        self.save_button.setEnabled(False)
        self._say('Saving…', None)
        payload, comment = self.payload, self.comment_text()

        def body():
            path, problem = None, 'Spindle could not save the support bundle. Nothing was saved.'
            try:
                path = sb.write_bundle(destination, payload, comment, sleep=stop.wait, stopped=stop.is_set)
            except sb.BundleError as exc:
                problem = str(exc)
            finally:                        # any other error still goes to the crash handler
                try:
                    self._written.emit(path, '' if path is not None else problem)
                except RuntimeError:
                    pass                    # the dialog is gone
        self._worker = threading.Thread(target=body, daemon=True, name='Support bundle')
        self._worker.start()
        return True

    def _save_done(self, path, problem: str):
        self.saving = False
        self.save_button.setEnabled(True)
        if self._refocus:
            self.save_button.setFocus(Qt.FocusReason.OtherFocusReason)      # back where the keyboard was
        closing, self._closing = self._closing, False
        if path is None:
            self._say(problem, 'bad')
            if closing:
                super().reject()
        else:                               # saved, even if Cancel came a moment later: say so, stay open
            self.saved_path = path
            self._say(f'Saved {path.name} in {path.parent}. Nothing was sent.', 'ok')
            self.folder_button.show()
            self.cancel_button.setText('Close')
            self.cancel_button.setAccessibleName('Close')
            self.save_button.setText('Save again…')
            self.save_button.setAccessibleName('Save the support bundle again')
            if self.on_saved is not None:
                self.on_saved(path)
        self.save_finished.emit()

    def reject(self):
        if self.saving:
            self._stop.set()                # no further try to put the file in place
            if not self._closing:
                self._closing = True
                self._say('Stopping…', None)
                return
        super().reject()

    def _say(self, message: str, tone: str | None):
        self.status.setText(message)
        self.status.setProperty('tone', tone)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.show()
        self.status.setAccessibleDescription(message)

    def _open_folder(self):
        if self.saved_path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved_path.parent)))


class CrashDialog(QDialog):
    """Says plainly that something failed, shows its code, and offers safe next steps.

    ``fatal``: Spindle could not start, so the only way on is to close. Otherwise Spindle is still
    running; the streamer chooses to keep it open or quit. ``choice`` is 'keep', 'quit' or 'close'."""

    def __init__(self, code: str, *, fatal: bool, copy_text, save_bundle=None, parent=None):
        super().__init__(parent)
        self.code = code
        self.fatal = fatal
        self.choice = 'close' if fatal else 'keep'
        self._copy_text = copy_text
        self._save_bundle = save_bundle
        title = 'Spindle could not start' if fatal else 'Something in Spindle failed'
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        col = vbox(self, (28, 26, 28, 22), 12)
        col.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)   # tall enough for every wrapped line
        col.addWidget(text(title, 'page'))
        if fatal:
            body = ('Spindle stopped while starting because of an unexpected error. It will close. You can open it '
                    'again; if the same thing happens, save a support bundle and include it when you ask for help.')
        else:
            body = ('An unexpected error happened inside Spindle. Spindle is still open, but the part that failed '
                    'may not work until you quit and open Spindle again. Requests Spindle already took are kept on '
                    'this PC.')
        self.setAccessibleDescription(body)
        col.addWidget(text(body, 'body', None, wrap=True))
        code_label = text('Error code: ' + code, 'small', None, wrap=True, selectable=True)
        code_label.setAccessibleName('Error code ' + code)
        _mono(code_label)
        col.addWidget(code_label)
        col.addWidget(text("The code names where the error happened in Spindle's code. It has no song, viewer or "
                           'account details, and nothing has been sent anywhere.', 'small', 'muted', wrap=True))
        self.status = text('', 'small', 'muted', wrap=True)
        self.status.hide()
        col.addWidget(self.status)
        col.addSpacing(4)
        tools = hbox(spacing=8)
        self.copy_button = button('Copy safe diagnostics', icon='copy')
        self.copy_button.setToolTip('Copies the same facts a support bundle holds, without a comment.')
        self.copy_button.clicked.connect(self.copy)
        tools.addWidget(self.copy_button)
        self.save_button = button('Save support bundle…')
        self.save_button.clicked.connect(self.save)
        self.save_button.setVisible(save_bundle is not None)
        tools.addWidget(self.save_button)
        tools.addStretch(1)
        col.addLayout(tools)
        actions = hbox(spacing=8)
        actions.addStretch(1)
        if fatal:
            self.close_button = button('Close', 'primary')
            self.close_button.clicked.connect(lambda: self._choose('close'))
            actions.addWidget(self.close_button)
            self.quit_button = self.keep_button = None
            default = self.close_button
        else:
            self.quit_button = button('Quit Spindle')
            self.quit_button.clicked.connect(lambda: self._choose('quit'))
            self.keep_button = button('Keep Spindle open', 'primary')
            self.keep_button.clicked.connect(lambda: self._choose('keep'))
            actions.addWidget(self.quit_button)
            actions.addWidget(self.keep_button)
            self.close_button = None
            default = self.keep_button
        default.setDefault(True)
        default.setAutoDefault(True)
        self._default = default
        col.addLayout(actions)
        from .system import dark_title_bar
        dark_title_bar(self)

    def showEvent(self, event):
        super().showEvent(event)
        self._default.setFocus(Qt.FocusReason.OtherFocusReason)

    def copy(self) -> str:
        value = self._copy_text()
        QGuiApplication.clipboard().setText(value)
        self.status.setText('Copied. Paste it into your message if you want to share it.')
        self.status.show()
        return value

    def save(self):
        if self._save_bundle is not None:
            self._save_bundle(self)

    def _choose(self, choice: str):
        self.choice = choice
        self.accept()

    def reject(self):
        # Esc or closing the window: keep things as they are (stay open), or close when Spindle cannot run.
        self.choice = 'close' if self.fatal else 'keep'
        super().reject()


def default_dialog_factory(code: str, *, fatal: bool, handler: 'CrashHandler') -> str:
    window = handler.window()
    dialog = CrashDialog(code, fatal=fatal, copy_text=handler.safe_text, save_bundle=handler.save_bundle,
                         parent=window if isinstance(window, QWidget) else None)
    if window is not None and hasattr(window, 'style_dialog'):
        window.style_dialog(dialog)
    dialog.exec()
    choice = dialog.choice
    dialog.deleteLater()
    return choice


class CrashHandler(QObject):
    """Records and offers help for errors nothing else handled; see the module notes.

    ``window()`` returns the Spindle window, or None while it does not exist yet (an error then
    means Spindle could not start). ``dialog_factory(code, fatal=, handler=)`` shows the dialog
    and returns 'keep', 'quit' or 'close'. ``quit()`` is called for 'quit' (by default the window
    is closed, which quits Spindle exactly as its Quit command does)."""

    _from_thread = Signal(str)

    MAX_DIALOGS = 5

    def __init__(self, *, window=None, dialog_factory=None, quit=None, parent=None):
        super().__init__(parent)
        self.window = window or (lambda: None)
        self.dialog_factory = dialog_factory or default_dialog_factory
        self._quit = quit
        self.codes: list[str] = []          # every code this run, in order (repeats too)
        self.offered: list[str] = []        # codes a dialog was shown for
        self._showing = False
        self._previous = None
        self._previous_thread = None
        self._from_thread.connect(self._offer, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------------ hooks

    def install(self) -> 'CrashHandler':
        self._previous = sys.excepthook
        self._previous_thread = threading.excepthook
        sys.excepthook = self.excepthook
        threading.excepthook = self.thread_excepthook
        return self

    def uninstall(self) -> None:
        if sys.excepthook == self.excepthook and self._previous is not None:
            sys.excepthook = self._previous
        if threading.excepthook == self.thread_excepthook and self._previous_thread is not None:
            threading.excepthook = self._previous_thread

    def excepthook(self, exc_type, exc, tb):
        # The hook that was there before runs first, unchanged: the error is reported as it always was.
        (self._previous or sys.__excepthook__)(exc_type, exc, tb)
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            return
        code = sb.record_error(sb.error_code(exc_type, exc, tb))
        self.codes.append(code)
        self._offer(code)

    def thread_excepthook(self, args):
        (self._previous_thread or threading.__excepthook__)(args)
        if args.exc_type is None or issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
            return
        code = sb.record_error(sb.error_code(args.exc_type, args.exc_value, args.exc_traceback))
        self.codes.append(code)
        self._from_thread.emit(code)          # shown on the interface thread, never from a worker

    # ------------------------------------------------------------------ the dialog

    def _offer(self, code: str):
        app = QApplication.instance()
        if app is None:
            return                            # no interface to show anything in; the error was still reported
        if QThread.currentThread() is not app.thread():
            self._from_thread.emit(code)
            return
        if self._showing or code in self.offered or len(self.offered) >= self.MAX_DIALOGS:
            return                            # counted in the support bundle, not shown again
        window = self.window()
        fatal = window is None
        self.offered.append(code)
        self._showing = True
        try:
            choice = self.dialog_factory(code, fatal=fatal, handler=self)
        finally:
            self._showing = False
        if choice == 'quit' and not fatal:
            (self._quit or window.close)()

    def safe_text(self) -> str:
        """The support bundle's support.json, without a comment, for the clipboard."""
        return sb.dumps(sb.collect(self.window()))

    def save_bundle(self, parent=None):
        window = self.window()
        if window is not None and hasattr(window, 'save_support_bundle'):
            window.save_support_bundle(parent=parent)
            return
        dialog = SupportBundleDialog(lambda: sb.collect(None), parent=parent)
        dialog.exec()
        dialog.deleteLater()


def install_crash_handler(app=None, *, window=None, dialog_factory=None) -> CrashHandler:
    """Install the crash handler for this run (launch() does this once). Returns it."""
    handler = CrashHandler(window=window, dialog_factory=dialog_factory, parent=app)
    return handler.install()
