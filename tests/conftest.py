import os

import pytest

# Every Qt test renders offscreen: no window ever appears on the desktop.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# Spindle's Reduce motion follows Windows' "Animation effects", which build machines often turn
# off. Tests run as if it were on, so they behave the same everywhere; a test about reduced
# motion chooses it in its own preferences.
import spindle.gui.system as _system  # noqa: E402
_system.system_reduces_motion = lambda: False


@pytest.fixture(autouse=True)
def _private_data_folder(tmp_path_factory, monkeypatch):
    """Spindle keeps settings and history in the Spindle folder under LOCALAPPDATA. Point every test at a
    throwaway folder, so a test that saves settings never touches the developer's real
    profile. A test that sets LOCALAPPDATA itself still wins."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path_factory.mktemp('localappdata')))


@pytest.fixture(scope='session')
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
