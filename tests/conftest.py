import gc
import os
import sys

import pytest

# Every Qt test renders offscreen: no window ever appears on the desktop.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# A build machine may run a Windows contrast theme: tests draw the normal theme unless a test
# chooses the contrast theme itself (tests/test_stage2_compact_a11y.py does).
os.environ.setdefault('SPINDLE_HIGH_CONTRAST', '0')

# Spindle's Reduce motion follows Windows' "Animation effects", which build machines often turn
# off. Tests run as if it were on, so they behave the same everywhere; a test about reduced
# motion chooses it in its own preferences.
import spindle.gui.system as _system  # noqa: E402
_system.system_reduces_motion = lambda: False

# Python's collector, left alone, runs on any thread at any moment, and that can end the process while Qt
# deletes a dialog or changes a style (spindle/gui/collector.py). Here it runs between two tests only.
gc.disable()


@pytest.fixture(autouse=True)
def _private_data_folder(tmp_path_factory, monkeypatch):
    """Spindle keeps settings and history in the Spindle folder under LOCALAPPDATA. Point every test at a
    throwaway folder, so a test that saves settings never touches the developer's real
    profile. A test that sets LOCALAPPDATA itself still wins."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path_factory.mktemp('localappdata')))


@pytest.fixture(autouse=True)
def _no_real_apple_music_background_bridge(monkeypatch):
    """Background delivery is on by default, so a test window starts with it on. A test must never
    operate the real Apple Music window on the machine running the tests: reaching the real
    background bridge (no fake factory given) fails the test instead."""
    from spindle.native_queue import NativeQueueBridge
    original = NativeQueueBridge.background_bridge

    def guarded(self):
        if getattr(self, 'background_factory', None) is None and getattr(self, '_background', None) is None:
            raise AssertionError('A test reached the real Apple Music background bridge; give it a fake.')
        return original(self)
    monkeypatch.setattr(NativeQueueBridge, 'background_bridge', guarded)


class _MemoryKeyring:
    """A keyring that lives in this test only. Windows Credential Manager is shared by every
    profile on the PC, so no test may read, write or delete there."""

    def __init__(self):
        self.items = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        import keyring.errors
        if (service, username) not in self.items:
            raise keyring.errors.PasswordDeleteError(username)
        del self.items[(service, username)]


@pytest.fixture(autouse=True)
def _no_real_credential_manager():
    """Every test gets its own in-memory keyring (a test may still install its own fake)."""
    import keyring
    import keyring.backend

    class Backend(_MemoryKeyring, keyring.backend.KeyringBackend):
        priority = 1

        def __init__(self):
            keyring.backend.KeyringBackend.__init__(self)
            _MemoryKeyring.__init__(self)
    previous = keyring.get_keyring()
    keyring.set_keyring(Backend())
    try:
        yield
    finally:
        keyring.set_keyring(previous)


@pytest.fixture(autouse=True)
def _deliver_deferred_deletes():
    """``deleteLater()`` is only honoured by a running event loop, and tests have none: without this
    every window a test tore down would stay in memory until the run ends."""
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.fixture(autouse=True)
def _close_windows_left_open(_deliver_deferred_deletes, _private_data_folder, _no_real_credential_manager,
                             _no_real_apple_music_background_bridge):
    """A window a test leaves open goes on living in the one process that runs the whole suite, and
    follows every later change of the system's theme: hundreds of them made each such change take
    minutes. So each is closed after its test, by the window's own shutdown, while the throwaway folder
    and keyring are still in place. (That closing keeps nothing is tested in test_v100_teardown.py.)"""
    yield
    if 'spindle.ui' not in sys.modules:
        return
    import shiboken6
    from PySide6.QtWidgets import QApplication

    def spindles(kind):                 # by name: a test may have put something else in the class's place
        return any(k.__module__ == 'spindle.ui' and k.__name__ == 'SpindleWindow' for k in kind.__mro__)
    for window in QApplication.topLevelWidgets() if QApplication.instance() is not None else ():
        if spindles(type(window)) and shiboken6.isValid(window):
            window.shutdown()
            window.hide()
            window.deleteLater()


def _owned_widgets():
    """The widgets without a parent that Python deletes, dead ones a collection has yet to find included."""
    if 'PySide6.QtWidgets' not in sys.modules:
        return []
    import shiboken6
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return []
    return [widget for widget in QApplication.topLevelWidgets() if shiboken6.ownedByPython(widget)]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """A closed window's parts refer to each other, so the widgets among them that have no parent live until
    Python's collector runs: the palette worker of a later test destroyed them while Qt was going through
    its list of widgets, and the process crashed. So they go here, on the interface thread, once the test
    and its fixtures have let go of them. Also when the test made none: one that was still in use after an
    earlier test may have been let go of in this one."""
    result = yield
    if _owned_widgets() or gc.get_count()[0] > gc.get_threshold()[0]:
        gc.collect()            # about 20 ms
    return result


@pytest.fixture(autouse=True)
def _no_real_update_check(monkeypatch):
    """No test may ask GitHub for the newest release. The check runs on its own thread and is silent
    about failures, so reaching the real connection is also remembered and fails the test at its end."""
    from spindle import updates
    reached = []

    def refuse(deadline):
        reached.append('reached')
        raise AssertionError('A test tried to ask GitHub about updates; give it a fake transport.')
    monkeypatch.setattr(updates, '_connect', refuse)
    yield reached
    assert reached == [], 'A test tried to ask GitHub about updates; give it a fake transport.'


@pytest.fixture(scope='session')
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
