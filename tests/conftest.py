import os

import pytest

# Every Qt test renders offscreen: no window ever appears on the desktop.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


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
