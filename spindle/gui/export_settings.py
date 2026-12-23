"""Settings: Local integrations (spindle.local_export), and the feed that keeps the files current.

ExportFeed belongs to the window. It turns what the window already shows (the current song, its
timing, the request list and who asked) into the exporter's picture, at most once per pass of the
event loop, and once a second for the playing position only while that is chosen and a song plays.
Nothing here reads the disk or the database on the interface thread, except checking a folder the
streamer has just picked.

ExportSection builds the rows of the "Local integrations" settings group.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QCheckBox, QFileDialog, QSpinBox, QWidget

from . import fonts
from .widgets import Switch, button, hbox, text, vbox
from ..local_export import APPLE, ExportConfig, LocalExport, build_state
from ..settings import data_dir

EXPLAIN = ('Spindle can keep a few small files up to date for OBS and other apps on this PC: now_playing.txt (the '
           'song and artist), queue.txt (what plays next), requester.txt (who asked, only if you turn on viewer '
           'names) and state.json (everything, for apps that read JSON). In OBS, add a Text source, tick "Read from '
           'file" and choose one of the text files; OBS shows the new text as songs change. Nothing is sent '
           'anywhere: no network, no server, no images. Apple Music only: while another music service is in use, '
           'the files stay blank and nothing from it is written.')
LICENCE = ('Writing these files does not give you the right to broadcast music or to show song details on stream. '
           'That depends on your music licences and the rules of the platform you stream on.')
RIGHTS_TITLE = 'I have checked that I may show this song information on my stream'
RIGHTS_NOTE = ('Spindle cannot check this for you. Until you confirm it, real song data is unavailable: the files '
               'only say so, and Write sample still shows invented songs so you can set up OBS.')
NAMES_NOTE = ("Adds the Twitch name of the viewer who asked for each song (requester.txt, queue.txt and "
              'state.json). Anything in these files can end up on stream. Off by default.')


class ExportFeed(QObject):
    """The window's side of local export: builds pictures and tells the exporter about switches."""

    status_changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.export = LocalExport(private_dirs=(data_dir(),), on_change=self._writer_changed)
        self._soon = QTimer(self, singleShot=True, interval=0)
        self._soon.timeout.connect(self.publish_now)
        self._ticker = QTimer(self, interval=1000)          # the playing position, only while it is exported
        self._ticker.timeout.connect(self.publish_now)
        self.apply_prefs()

    # -------------------------------------------------------------- what the window tells it

    def provider(self) -> str:
        """The provider intake and delivery use now. The runtime is the authority, not a label."""
        window = self.window
        session = window._active_session() if hasattr(window, '_active_session') else window.provider_session
        return getattr(session, 'name', '') or ''

    def apply_prefs(self) -> None:
        self.export.configure(ExportConfig.from_prefs(self.window.prefs))
        self.export.set_provider(self.provider())
        self.changed()
        self.status_changed.emit()

    def changed(self) -> None:
        """Something shown changed (song, timing, requests): publish on the next pass."""
        if self.export.config.enabled:
            self._soon.start()
        else:
            self._ticker.stop()

    def invalidate(self) -> None:
        """A provider switch committed (any thread): drop pending writes and blank the files."""
        self.export.invalidate()

    def provider_changed(self) -> None:
        self.export.set_provider(self.provider())
        self.changed()
        self.status_changed.emit()

    def music_changed(self) -> None:
        """The Spotify connection changed (signed in, out, deleted). Only matters while another
        provider is active, and then the files are blank already: they are blanked again."""
        if self.provider() != APPLE:
            self.export.invalidate('provider_not_supported')
        self.changed()

    def publish_now(self) -> None:
        config = self.export.config
        if not config.enabled:
            self._ticker.stop()
            return
        window = self.window
        generation = self.export.generation
        state = build_state(provider=self.provider(), track=window.track, details=window.details,
                            requests=window.request_views(), attribution=window.attribution_now, config=config)
        self.export.publish(state, generation)
        tick = bool(config.progress and config.rights_confirmed and state.get('status') == 'playing'
                    and state.get('now_playing'))
        if tick and not self._ticker.isActive():
            self._ticker.start()
        elif not tick:
            self._ticker.stop()

    def shutdown(self) -> None:
        self._soon.stop()
        self._ticker.stop()
        self.export.shutdown()

    def _writer_changed(self):
        try:
            self.status_changed.emit()          # from the writer thread: delivered on the interface thread
        except RuntimeError:
            pass                                # the window is gone


def _left(row):
    """A row with words only: they use the row's width, like rows with a control beside them."""
    if row.description_label is not None:
        row.description_label.setMaximumWidth(16777215)
        row.description_label.setMinimumWidth(0)
    return row


class _OnShow(QObject):
    """Calls back when the widget it watches is shown."""

    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show:
            self._callback()
        return False


class ExportSection:
    """Builds its rows into the settings page's Local integrations group."""

    def __init__(self, ctx, group, Row):
        self.ctx = ctx
        self.feed = ctx.export_feed
        self._loading = False
        self._stale = False
        self._shown = _OnShow(self._show)
        for title, words in (('What local export does', EXPLAIN), ('Not a broadcast licence', LICENCE)):
            _left(group.add(Row(title, words, None)))

        self.enabled = Switch()
        self.enabled.setAccessibleName('Write song information to files')
        self.enabled.toggled.connect(lambda on: self._set('export_enabled', on))
        group.add(Row('Write song information to files', 'Off by default. The files are written only while '
                      'Spindle is open; when it closes they are blanked, and turning this off removes them.',
                      self.enabled))

        self.rights = QCheckBox('Confirmed')
        self.rights.setFont(fonts.font('body'))
        self.rights.setAccessibleName(RIGHTS_TITLE)
        self.rights.setAccessibleDescription(RIGHTS_NOTE)
        self.rights.toggled.connect(lambda on: self._set('export_rights_confirmed', on))
        group.add(Row(RIGHTS_TITLE, RIGHTS_NOTE, self.rights))

        self.fields = {}
        for name, title, note in (
                ('export_now_playing', 'Song and artist', 'The current song in now_playing.txt and state.json.'),
                ('export_album', 'Album', 'Adds the album to state.json.'),
                ('export_progress', 'Progress', 'Adds the song length and how far it has played to state.json, '
                                                'updated at most once a second while a song plays.'),
                ('export_queue', 'Up next', 'The waiting requests in queue.txt and state.json (state.json lists '
                                            'up to 25). Titles, artists and where each one is; nothing else.'),
                ('export_requesters', 'Viewer names', NAMES_NOTE)):
            switch = Switch()
            switch.setAccessibleName(title)
            switch.toggled.connect(lambda on, n=name: self._set(n, on))
            self.fields[name] = switch
            group.add(Row(title, note, switch))
        self.lines = QSpinBox()
        self.lines.setRange(1, 25)
        self.lines.setFont(fonts.font('body'))
        self.lines.setAccessibleName('Songs listed in queue.txt')
        self.lines.valueChanged.connect(lambda value: self._set('export_queue_lines', int(value)))
        group.add(Row('Songs listed in queue.txt', 'How many waiting requests the text file shows.', self.lines))

        box = QWidget()
        box.installEventFilter(self._shown)
        col = vbox(box, (18, 12, 18, 14), 8)
        col.addWidget(text('Folder', 'body_strong'))
        self.folder_label = text('No folder chosen yet.', 'small', 'muted', wrap=True, selectable=True)
        self.folder_label.setAccessibleName('Export folder')
        col.addWidget(self.folder_label)
        line = hbox(spacing=10)
        self.choose_button = button('Choose folder…', icon='folder')
        self.choose_button.setToolTip('Pick the folder; Spindle writes into a "Spindle export" folder inside it')
        self.choose_button.clicked.connect(self.choose_folder)
        self.copy_button = button('Copy path', icon='copy')
        self.copy_button.setToolTip('Copy the location of the export files')
        self.copy_button.clicked.connect(self.copy_path)
        self.open_button = button('Open folder', icon='open')
        self.open_button.setToolTip('Open the export folder in File Explorer')
        self.open_button.clicked.connect(self.open_folder)
        for widget in (self.choose_button, self.copy_button, self.open_button):
            line.addWidget(widget)
        line.addStretch(1)
        col.addLayout(line)
        col.addSpacing(8)
        col.addWidget(text('Export status', 'body_strong'))
        self.state = text('', 'small', 'muted', wrap=True)
        self.state.setAccessibleName('Export status')
        col.addWidget(self.state)
        self.last = text('', 'small', 'faint', wrap=True)
        self.last.setAccessibleName('Last update')
        col.addWidget(self.last)
        self.problem = text('', 'small', 'muted', wrap=True)
        self.problem.setAccessibleName('Last problem')
        col.addWidget(self.problem)
        actions = hbox(spacing=10)
        self.sample_button = button('Write sample')
        self.sample_button.setToolTip('Write invented songs to the files, to set up OBS without real data')
        self.sample_button.clicked.connect(self.write_sample)
        self.remove_button = button('Remove files')
        self.remove_button.setToolTip("Remove Spindle's own export files from the folder")
        self.remove_button.clicked.connect(self.remove_files)
        self.reset_button = button('Reset')
        self.reset_button.setToolTip('Turn export off, return every choice to its default and remove the files')
        self.reset_button.clicked.connect(self.reset)
        for widget in (self.sample_button, self.remove_button, self.reset_button):
            actions.addWidget(widget)
        actions.addStretch(1)
        col.addLayout(actions)
        group.extra.addWidget(box)
        self._said = ''
        self._ready = False
        self.feed.status_changed.connect(self.refresh)
        self.refresh()
        self._ready = True

    # -------------------------------------------------------------- state

    def _prefs(self):
        return self.ctx.prefs

    def _set(self, name, value):
        if self._loading:
            return
        self._said = ''
        self.ctx.set_pref(name, value)
        self.feed.apply_prefs()

    def _show(self):
        if self._stale:
            self.refresh()

    def refresh(self):
        if not self.state.isVisible() and self._ready:
            self._stale = True             # hidden page: redrawn when it is shown, not on every write
            return
        self._stale = False
        prefs = self._prefs()
        self._loading = True
        try:
            self.enabled.setChecked(bool(prefs.export_enabled))
            self.rights.setChecked(bool(prefs.export_rights_confirmed))
            for name, switch in self.fields.items():
                switch.setChecked(bool(getattr(prefs, name)))
            self.lines.setValue(int(prefs.export_queue_lines))
        finally:
            self._loading = False
        export = self.feed.export
        folder = export.folder()
        problem = export.folder_problem(prefs.export_folder) if prefs.export_folder else ''
        self.folder_label.setText(str(folder) if folder is not None else (problem or 'No folder chosen yet.'))
        self.copy_button.setEnabled(folder is not None)
        self.open_button.setEnabled(folder is not None)
        self.sample_button.setEnabled(folder is not None)
        status = export.status()
        self.remove_button.setEnabled(bool(prefs.export_folder or status.left))     # also one no longer chosen
        self.lines.setEnabled(bool(prefs.export_queue))
        provider = self.feed.provider()
        if not prefs.export_enabled:
            sentence = 'Off. Nothing is written.'
        elif folder is None:
            sentence = problem or 'Choose a folder to start.'
        elif provider != APPLE:
            sentence = ('Paused: local export works with Apple Music only. The files are blank while another music '
                        'service is in use, and nothing from it is written.')
        elif not prefs.export_rights_confirmed:
            sentence = ('Real song data is unavailable until you confirm above that you have checked your rights. '
                        'The files say so; Write sample shows invented songs.')
        else:
            sentence = 'On. The files change as soon as the song or the request list does.'
        self.state.setText(self._said or sentence)
        if status.last_update is not None:
            when = status.last_update.astimezone().strftime('%H:%M:%S')
            what = {'sample': 'invented sample', 'stopped': 'blank, Spindle closing',
                    'suspended': 'blank'}.get(status.last_status, 'song information')
            self.last.setText(f'Last written at {when} ({what}).')
        else:
            self.last.setText('Nothing written yet.')
        issues = [m for m in (status.last_error, status.cleanup_error) if m]
        self.problem.setText(' '.join(issues) if issues else status.note)

    # -------------------------------------------------------------- owner actions

    def choose_folder(self):
        start = self._prefs().export_folder or ''
        chosen = QFileDialog.getExistingDirectory(None, 'Choose a folder for the export files', start)
        if not chosen:
            return
        problem = self.feed.export.folder_problem(chosen)
        if problem:
            self._said = problem          # not saved: the folder in use stays as it was
            self.state.setText(problem)
            return
        self._set('export_folder', chosen)
        self.refresh()

    def copy_path(self):
        folder = self.feed.export.folder()
        if folder is not None:
            QGuiApplication.clipboard().setText(str(folder))
            self._said = 'Path copied.'
            self.refresh()

    def open_folder(self):
        folder = self.feed.export.folder()
        if folder is None:
            return
        if not folder.is_dir():
            self._said = 'Nothing has been written there yet. Turn export on, or write a sample.'
            self.refresh()
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def write_sample(self):
        problem = self.feed.export.write_sample()
        self._said = problem or 'Writing a sample with invented songs.'
        self.refresh()

    def remove_files(self):
        spared = self.feed.export.remove_files()
        self._said = ('Removing the files left in the earlier folder. The ones in use stay.' if spared
                      else "Removing Spindle's export files.")
        self.refresh()

    def reset(self):
        if not self.ctx.confirm('Reset local export?',
                                'Export turns off, the folder and every choice return to their defaults, and Spindle '
                                'removes its own export files.', 'Reset',
                                detail='Other files in that folder are never touched.'):
            return
        from .prefs import UiPrefs
        defaults = UiPrefs()
        for name in ('export_enabled', 'export_folder', 'export_rights_confirmed', 'export_now_playing',
                     'export_album', 'export_progress', 'export_queue', 'export_queue_lines', 'export_requesters'):
            setattr(self.ctx.prefs, name, getattr(defaults, name))
        self.feed.export.remove_files()        # the folder in use until now, before forgetting it
        self.ctx.save_prefs()
        self.feed.apply_prefs()
        self._said = 'Reset. Export is off.'
        self.refresh()

