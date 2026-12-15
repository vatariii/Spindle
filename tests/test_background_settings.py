"""Settings migration, UI wiring and prohibited-call checks for the alpha."""
import json
import os
import re
from pathlib import Path

import pytest

from spindle.settings import Settings

ALPHA_DIR = Path(__file__).resolve().parents[1] / 'spindle' / 'uia2'


def test_background_delivery_is_on_by_default():
    # Owner decision for 0.8.0: on from the first launch, until the streamer turns it off.
    settings = Settings()
    assert settings.background_delivery_alpha is True
    assert settings.protect_foreground is True
    assert settings.effective_background_alpha is True
    assert settings.effective_focus_handoff is False


def test_a_new_profile_starts_with_background_delivery_on(tmp_path):
    settings = Settings.load(tmp_path)                       # no settings.json yet: first launch
    assert settings.background_delivery_alpha is True and settings.effective_background_alpha is True


def test_a_saved_choice_to_turn_it_off_is_kept(tmp_path):
    # A 0.7.0 profile always saved this key; whoever turned it off keeps it off after upgrading.
    (tmp_path / 'settings.json').write_text(json.dumps({
        'native_queue_enabled': True, 'protect_foreground': True, 'background_delivery_alpha': False,
        'strict_focus_guard_v054_initialized': True, 'auto_queue_v2_initialized': True,
    }), encoding='utf-8')
    settings = Settings.load(tmp_path)
    assert settings.background_delivery_alpha is False
    assert settings.protect_foreground is True


def test_an_old_profile_that_chose_compatibility_mode_keeps_it(tmp_path):
    # Background delivery and compatibility mode exclude each other; an explicit choice wins.
    (tmp_path / 'settings.json').write_text(json.dumps({
        'native_queue_enabled': True, 'protect_foreground': False, 'allow_focus_handoff': True,
        'strict_focus_guard_v054_initialized': True, 'auto_queue_v2_initialized': True,
    }), encoding='utf-8')
    settings = Settings.load(tmp_path)
    assert settings.background_delivery_alpha is False and settings.effective_focus_handoff is True


def test_a_profile_that_never_had_the_choice_starts_with_it_on(tmp_path):
    # Older profiles (before background delivery existed) never chose: they get the default.
    (tmp_path / 'settings.json').write_text(json.dumps({
        'native_queue_enabled': True, 'protect_foreground': True,
        'strict_focus_guard_v054_initialized': True, 'auto_queue_v2_initialized': True,
    }), encoding='utf-8')
    settings = Settings.load(tmp_path)
    assert settings.background_delivery_alpha is True
    assert settings.protect_foreground is True


def test_alpha_choice_persists(tmp_path):
    Settings(background_delivery_alpha=True).save(tmp_path)
    assert Settings.load(tmp_path).background_delivery_alpha is True


def test_alpha_never_enables_focus_handoff():
    settings = Settings(allow_focus_handoff=True, protect_foreground=False,
                        background_delivery_alpha=True)
    assert settings.effective_focus_handoff is False


def test_alpha_requires_automatic_requests_enabled():
    assert not Settings(background_delivery_alpha=True, native_queue_enabled=False).effective_background_alpha


PROHIBITED = {
    'SendInput', 'keybd_event', 'mouse_event', 'SetForegroundWindow', 'BringWindowToTop',
    'SwitchToThisWindow', 'AllowSetForegroundWindow', 'ShowWindow', 'ShowWindowAsync',
    'SetActiveWindow', 'SetFocus', 'DoDefaultAction', 'GetLegacyIAccessiblePattern',
    'PostMessageW', 'SendMessageW', 'PostMessage', 'SendMessage', 'AttachThreadInput',
    'SetWindowPos', 'Select', 'AddToSelection', 'Expand',
}


def _code_identifiers(path):
    """Identifiers used in code; docstrings, strings and comments are ignored."""
    import io
    import tokenize
    with path.open('rb') as handle:
        return {tok.string for tok in tokenize.tokenize(handle.readline) if tok.type == tokenize.NAME}


@pytest.mark.parametrize('path', sorted(ALPHA_DIR.glob('*.py')), ids=lambda p: p.name)
def test_alpha_package_has_no_injection_activation_or_msaa_calls(path):
    used = _code_identifiers(path) & PROHIBITED
    assert not used, f'{path.name} uses {sorted(used)}'


def test_alpha_write_calls_are_the_validated_patterns_only():
    """Every mutating UIA call in the backend is a validated pattern.

    Toggle is used only to open and close Playing Next (controlled run on
    Nov 23, 2026); it appears exactly twice, in those two places.
    """
    code = (ALPHA_DIR / 'backend.py').read_text(encoding='utf-8')
    writes = set(re.findall(r'\.(Invoke|SetValue|ScrollIntoView|Toggle|Select|Expand|SetScrollPercent)\(', code))
    assert writes == {'Invoke', 'SetValue', 'ScrollIntoView', 'Toggle', 'SetScrollPercent'}
    assert code.count('toggle.Toggle()') == 2 and code.count('.Toggle(') == 2
    # Scrolling Playing Next: once to the bottom, once to put it back (validated live).
    assert code.count('.SetScrollPercent(') == 2


def test_only_play_next_and_add_to_queue_can_ever_be_invoked():
    """Decided Nov 23, 2026: requests use Play Next, one at a time.

    The menu items Spindle may invoke are exactly 'play next' and 'add to
    queue', matched by equality; never the plain 'Play "<title>"' item, which
    would start the song immediately.
    """
    from spindle.uia2.backend import menu_label
    assert {menu_label('next'), menu_label('end'), menu_label('anything else')} == {'play next', 'add to queue'}
    code = (ALPHA_DIR / 'backend.py').read_text(encoding='utf-8')
    assert 'if label != label_wanted:' in code  # exact match only, no prefix matching


def test_settings_dialog_wires_alpha_checkbox(tmp_path, monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from PySide6.QtWidgets import QApplication
    from spindle.ui import SettingsDialog
    app = QApplication.instance() or QApplication([])
    settings = Settings()
    dialog = SettingsDialog(settings)
    assert dialog.background_alpha.isChecked()             # on by default
    dialog.protect_foreground.setChecked(False)
    dialog.allow_focus_handoff.setChecked(True)
    assert not dialog.background_alpha.isChecked()         # mutually exclusive
    dialog.background_alpha.setChecked(True)
    assert not dialog.allow_focus_handoff.isChecked()      # mutually exclusive
    dialog.accept()
    assert settings.background_delivery_alpha is True
    assert settings.effective_focus_handoff is False
    saved = json.loads((tmp_path / 'Spindle' / 'settings.json').read_text(encoding='utf-8'))
    assert saved['background_delivery_alpha'] is True
    dialog.deleteLater()
    app.processEvents()
