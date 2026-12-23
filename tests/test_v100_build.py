"""Build provenance, clean packaging, the installer script and the optional signing step.

No test here runs PyInstaller, Inno Setup or a signing tool: they use small git repositories,
invented trees and the installer script as text. The real build is run by hand and by CI.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = '0123456789abcdef0123456789abcdef01234567'


def bake(monkeypatch, sha=SHA, version=None):
    """What a release build's spindle/_build.py does, without a file."""
    import spindle
    module = types.ModuleType('spindle._build')
    module.BUILD_SHA, module.VERSION = sha, spindle.__version__ if version is None else version
    monkeypatch.setitem(sys.modules, 'spindle._build', module)
    monkeypatch.setattr(spindle, '_build', module, raising=False)


# ------------------------------------------------------------------- which build is running

def test_the_source_tree_is_a_development_build_and_carries_no_build_file():
    from spindle import build_info
    tracked = subprocess.run(['git', 'ls-files', 'spindle/_build.py'], cwd=ROOT, capture_output=True, text=True)
    assert tracked.stdout == ''
    assert 'spindle/_build.py' in (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines()
    assert build_info.build_id() == 'development'
    assert build_info.build_line() == 'Development build, run from source'


def test_a_release_build_reports_its_full_commit(monkeypatch):
    from spindle import build_info
    bake(monkeypatch)
    assert build_info.build_id() == SHA
    assert build_info.build_line() == f'Build {SHA}'


@pytest.mark.parametrize('sha, version', [('0123456', None), (SHA.upper(), None), ('', None), (None, None),
                                          (SHA, '0.9.0'), ('C:/Users/someone/build', None)])
def test_a_build_file_that_does_not_fit_is_never_repeated(monkeypatch, sha, version):
    from spindle import build_info
    bake(monkeypatch, sha, version)
    assert build_info.build_id() == 'unknown' and build_info.build_line() == 'Unidentified build'


def test_a_packaged_app_without_a_build_file_does_not_claim_to_be_a_source_run(monkeypatch):
    from spindle import build_info
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert build_info.build_id() == 'unknown'


def test_the_support_bundle_names_the_same_build(monkeypatch):
    from spindle import support_bundle
    app = support_bundle.collect_app()
    assert app['build'] == 'development'
    support_bundle.conform(app, support_bundle.APP_SPEC)
    bake(monkeypatch)
    app = support_bundle.collect_app()
    assert app['build'] == SHA
    support_bundle.conform(app, support_bundle.APP_SPEC)


def test_about_shows_the_version_and_the_build(qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    from spindle import __version__
    from spindle.gui.dialogs import AboutDialog
    for expected in ('Development build, run from source', f'Build {SHA}'):
        dialog = AboutDialog()
        labels = {label.text(): label for label in dialog.findChildren(QLabel)}
        assert any(f'version {__version__}' in text for text in labels)
        assert labels[expected].textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
        dialog.deleteLater()
        bake(monkeypatch)


# ------------------------------------------------------------ one identity for Windows

@pytest.mark.skipif(sys.platform != 'win32', reason='Windows mutexes')
def test_the_running_mutex_is_held_until_the_process_ends():
    """Setup looks for this mutex to know Spindle is open. A name of its own is used here, so a
    Spindle really running on this machine neither helps nor disturbs the test."""
    import ctypes
    from ctypes import wintypes
    name = f'Vatari.Spindle.test.{os.getpid()}'
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def held():
        handle = kernel.OpenMutexW(0x00100000, False, name)      # SYNCHRONIZE
        if handle:
            kernel.CloseHandle(handle)
        return bool(handle)
    assert not held()
    child = subprocess.Popen([sys.executable, '-c', 'import sys; from spindle.running_mutex import hold; '
                              f'print(hold({name!r}), hold({name!r}), flush=True); sys.stdin.read()'],
                             cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().split() == ['True', 'True']
        assert held()
    finally:
        child.stdin.close()
        child.wait(timeout=60)
        child.stdout.close()
    assert not held()


def test_no_mutex_never_stops_spindle_from_starting(monkeypatch):
    from spindle import running_mutex
    monkeypatch.setattr(running_mutex, '_create', lambda name: (_ for _ in ()).throw(OSError('no')))
    assert running_mutex.hold('Vatari.Spindle.test.none') is False


def test_the_packaged_app_holds_the_mutex_before_anything_else():
    source = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert source.index('hold()') < source.index('RESTORE_FLAG in sys.argv') < source.index('launch()')
