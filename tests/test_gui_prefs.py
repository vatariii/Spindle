"""Appearance preferences live apart from the core settings and keep explicit choices."""
import json

from spindle.gui.prefs import UiPrefs
from spindle.settings import Settings


def test_defaults_match_the_brief(tmp_path):
    prefs = UiPrefs.load(tmp_path)
    assert prefs.animated_artwork is True
    assert prefs.motion_quality == 'smart'
    assert prefs.motion_when_paused == 'freeze'
    assert prefs.atmosphere == 'cinematic'
    assert prefs.listen_atmosphere == 'fluid'
    assert prefs.listen_layout == 'editorial'
    assert prefs.reduce_motion == 'system'
    assert prefs.artwork_notice_seen is False
    assert prefs.compact_animation is True


def test_an_explicit_off_survives_reload_and_upgrade(tmp_path):
    prefs = UiPrefs.load(tmp_path)
    prefs.animated_artwork = False
    prefs.atmosphere = 'subtle'
    prefs.save(tmp_path)
    raw = json.loads((tmp_path / 'ui.json').read_text(encoding='utf-8'))
    raw['some_future_key'] = 1           # a newer or older build wrote extra keys
    (tmp_path / 'ui.json').write_text(json.dumps(raw), encoding='utf-8')
    again = UiPrefs.load(tmp_path)
    assert again.animated_artwork is False and again.atmosphere == 'subtle'


def test_invalid_values_fall_back_without_losing_the_rest(tmp_path):
    (tmp_path / 'ui.json').write_text(json.dumps({'motion_quality': 'ultra', 'animated_artwork': False}),
                                      encoding='utf-8')
    prefs = UiPrefs.load(tmp_path)
    assert prefs.motion_quality == 'smart' and prefs.animated_artwork is False


def test_corrupt_file_loads_defaults(tmp_path):
    (tmp_path / 'ui.json').write_text('{not json', encoding='utf-8')
    assert UiPrefs.load(tmp_path).animated_artwork is True


def test_core_settings_file_is_untouched(tmp_path):
    settings = Settings()
    settings.save(tmp_path)
    before = (tmp_path / 'settings.json').read_text(encoding='utf-8')
    prefs = UiPrefs.load(tmp_path)
    prefs.animated_artwork = False
    prefs.save(tmp_path)
    assert (tmp_path / 'settings.json').read_text(encoding='utf-8') == before


def test_upgrade_keeps_explicit_atmosphere_choices(tmp_path):
    """0.7.0-alpha.1 saved the default look as "rich"; it becomes Cinematic. Explicit choices are kept."""
    import json
    for saved, expected in (('rich', 'cinematic'), ('off', 'off'), ('subtle', 'subtle'), ('nonsense', 'cinematic')):
        (tmp_path / 'ui.json').write_text(json.dumps({'atmosphere': saved, 'animated_artwork': False}),
                                          encoding='utf-8')
        prefs = UiPrefs.load(tmp_path)
        assert prefs.atmosphere == expected
        assert prefs.animated_artwork is False          # an explicit off is never switched back on
        assert prefs.listen_atmosphere == 'fluid'       # a new setting takes its default
