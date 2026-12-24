"""Python's garbage collector runs on whichever thread happens to allocate, also a worker's, and at any
moment, also inside a Qt call. A widget that only a dead reference cycle still holds is then destroyed
there. Destroyed while Qt walks its list of widgets (app.setStyleSheet does), it crashes the process: that
ended a run of this suite on 23 December 2026.

So Spindle leaves the collector no widget, and the tests and tools, which close many windows in one
process, collect what those leave on the interface thread, between two events. (Where the app itself
collects, and why, is in test_v100_collector_app.py.)"""
import gc
import sys
import threading
import weakref
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

from spindle import ui

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import contrast_check as check  # noqa: E402


@pytest.fixture(scope='module', autouse=True)
def _only_collections_asked_for():
    """No collection by chance: what is collected here, something asked for."""
    was = gc.isenabled()
    gc.disable()
    yield
    if was:
        gc.enable()


class Dead(QWidget):
    """A widget without a parent that nothing but itself refers to."""

    def __init__(self, died):
        super().__init__()
        self.me = self
        self.destroyed.connect(lambda *_: died.append(threading.current_thread() is threading.main_thread()),
                               Qt.ConnectionType.DirectConnection)


class Witness(QWidget):
    """Calls back when Qt tells it that the style changed: Qt is going through its list of widgets then."""

    def __init__(self, on_style):
        super().__init__()
        self.on_style = on_style

    def changeEvent(self, event):
        if event.type() == QEvent.Type.StyleChange:
            self.on_style()
        super().changeEvent(event)


left_behind = {}


def test_a_window_left_open_by_a_test(qapp):
    """The first half: conftest.py closes this window, and nothing here lets go of its parts."""
    window = ui.SpindleWindow(start_services=False)
    died = []
    Dead(died)
    left_behind.update(died=died, parts=[weakref.ref(part) for part in (
        window, window.bus, window.settings_page.music_section, window.settings_page.blocklist_section._watcher)])


def test_is_gone_before_the_next_test_starts():
    """Its bus, the watchers and the parentless widgets among its parts are not there for a worker to find."""
    if not left_behind:
        pytest.skip('the test before this one did not run')
    assert [part() is None for part in left_behind['parts']] == [True] * 4
    assert left_behind['died'] == [True]                # destroyed once, on the interface thread


def test_a_widget_still_in_use_when_its_test_ends(qapp):
    """Something may hold on to a widget for longer than the test that made it."""
    left_behind.update(held_died=[])
    left_behind.update(held=Dead(left_behind['held_died']))


def test_and_let_go_of_by_a_later_test():
    if 'held' not in left_behind:
        pytest.skip('the test before this one did not run')
    assert left_behind['held_died'] == []               # in use: it was left alone
    del left_behind['held']


def test_is_gone_too_before_the_next_test_starts():
    """This test and the one before it made no widget: it is found all the same."""
    if 'held_died' not in left_behind:
        pytest.skip('the test two before this one did not run')
    assert left_behind['held_died'] == [True]


def test_no_collection_while_a_stage_opens(qapp, tmp_path):
    """Opening a stage sets the application's style and font, and Qt goes through its list of widgets for
    each. What an earlier stage left is gone by then: contrast_check.py opens several in one process."""
    died, seen, font = [], [], qapp.font()
    witness = Witness(lambda: seen.append((list(died), gc.isenabled())))
    Dead(died)
    gc.enable()
    try:
        check.Stage(tmp_path, None).close()
    finally:
        gc.disable()
        qapp.setFont(font)
    witness.deleteLater()
    assert seen and set(map(str, seen)) == {str(([True], False))}


@pytest.mark.parametrize('fails', ['opening', 'closing'])
def test_a_stage_that_fails_gives_everything_back(qapp, tmp_path, monkeypatch, fails):
    """Otherwise the collector stays off, and the system's answers replaced, for the rest of the process."""
    from spindle.gui import system
    font, answers = qapp.font(), system.high_contrast

    def broken(*_a, **_k):
        raise OSError('broken')
    gc.enable()
    try:
        with pytest.raises(OSError, match='broken'):
            if fails == 'opening':
                monkeypatch.setattr(check.Stage, '_stop_the_clock', broken)
                check.Stage(tmp_path, None)
            stage = check.Stage(tmp_path, None)
            shutdown = stage.sim.shutdown
            monkeypatch.setattr(stage.sim, 'shutdown', lambda world: (shutdown(world), broken()))
            stage.close()
        assert (gc.isenabled(), system.high_contrast is answers) == (True, True)
    finally:
        gc.disable()
        qapp.setFont(font)
        qapp.setStyleSheet('')


def test_no_collection_while_a_stage_changes_the_style(qapp, tmp_path):
    """The stage of the contrast checks clears the application's style sheet when it closes. By then every
    dead widget is gone, and no thread can start a collection before it is done."""
    gc.enable()
    died, seen, font = [], [], qapp.font()
    try:
        stage = check.Stage(tmp_path, None)
        during = gc.isenabled()
        witness = Witness(lambda: seen.append((list(died), gc.isenabled())))
        Dead(died)
        seen.clear()
        stage.close()
        after = gc.isenabled()
    finally:
        gc.disable()
        qapp.setFont(font)
    witness.deleteLater()
    assert seen and set(map(str, seen)) == {str(([True], False))}
    assert (during, after) == (False, True)


def _unreachable(kind):
    """The live objects of a kind that a collection would destroy now (they are, afterwards)."""
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        gc.collect()
    finally:
        gc.set_debug(0)
    found = [type(o).__name__ for o in gc.garbage
             if isinstance(o, kind) and shiboken6.isValid(o) and shiboken6.ownedByPython(o)]
    gc.garbage.clear()
    gc.collect()
    return found


def test_spindle_leaves_the_collector_no_qt_object(qapp, tmp_path):
    """What Spindle takes off the screen, Qt deletes in its next pass (deleteLater), so there is never a
    widget, menu, action, timer or animation for a worker's collection to destroy. Looked at both before
    that pass and after it."""
    font = qapp.font()
    stage = check.Stage(tmp_path, None)
    win = stage.win

    def rules_again():
        win.studio_page._rules_shown = None
        win.studio_page._refresh_delivery()

    def providers_again():
        win.pages['stats']._providers = None
        win.pages['stats'].refresh()

    def compact_again():
        for open_ in (win.open_mini, win.open_micro, win.show_dashboard):
            open_()
            stage.pump(0.02)
        win.set_pref('compact_animation', win.prefs.compact_animation)

    def closed(surface):
        def run():
            stage.show(surface)
            stage.leave()
        return run
    def points_cases():
        stage.show('studio-points')
        section = win.studio_page.points_attention
        section.collapse()                  # its rows go
        section.expand()                    # and are made again
        made.append(len(section.rows))
        stage.leave()
    made = []
    actions = {'rules': rules_again, 'provider choice': providers_again, 'compact players': compact_again,
               **{name: closed(name) for name in ('studio-points', 'now-guide-twitch', 'dialog-confirm', 'dialog-about',
                                                  'dialog-support', 'dialog-error', 'menu', 'menu-player')}}
    actions['points cases'] = points_cases
    actions['closing'] = win.shutdown
    left = {}
    try:
        gc.collect()
        Dead([])
        assert _unreachable(QObject) == ['Dead']        # it would be seen
        for name, act in actions.items():
            act()
            left[name] = _unreachable(QObject)
            stage.pump(0.02)
            left[name + ', a pass later'] = _unreachable(QObject)
    finally:
        stage.close()
        qapp.setFont(font)
    assert made and made[0] > 0
    assert {name: found for name, found in left.items() if found} == {}
