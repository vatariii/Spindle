"""1.1.0: the choice of how viewers request songs, on every screen that explains it."""
import pytest

from spindle.gui.onboarding import simulated_lines
from spindle.request_mode import BOTH, CHAT, POINTS, request_mode, set_request_mode
from spindle.settings import Settings
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)
from tests.test_stage1_points_ui import connect


def choose(window, mode):
    window.settings_page.points_section.mode.buttons[mode].setChecked(True)


def test_one_choice_saves_both_settings_and_survives_a_restart(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.show_page('settings')
    section = window.settings_page.points_section
    assert section.mode.value() == CHAT and list(section.mode.buttons) == [CHAT, POINTS, BOTH]
    for mode in (POINTS, BOTH, CHAT, POINTS):
        choose(window, mode)
        pump(qapp)
        assert request_mode(window.settings) == request_mode(Settings.load()) == mode


def test_going_between_points_only_and_both_never_touches_the_connection(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.show_page('settings')
    followed = []
    monkeypatch.setattr(window.points, 'follow_reward', lambda *a, **k: followed.append(1))
    choose(window, POINTS)
    assert followed == [1]
    choose(window, BOTH)
    choose(window, POINTS)
    choose(window, CHAT)
    assert followed == [1]


def test_every_screen_says_how_viewers_request_now(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.twitch_state = 'connected'
    monkeypatch.setattr(window.points, 'open_to_viewers', lambda: True)     # Twitch confirmed the reward
    window.settings.channel_points_reward_id = 'r1'
    window.settings.channel_points_reward_title = 'Pick a song'
    window.show_page('settings')
    choose(window, POINTS)
    pump(qapp)
    assert 'redeem "Pick a song" with Channel Points' in window.now_page.empty_body.text()
    assert '!sr' not in window.now_page.empty_body.text()
    assert dict(window.rules_summary())['Viewers request with'] == 'Channel Points'
    window.show_page('studio')
    pump(qapp)
    assert '!sr' not in window.studio_page.empty.text() and 'Channel Points' in window.studio_page.empty.text()
    window.show_page('settings')
    choose(window, CHAT)
    pump(qapp)
    assert '!sr' in window.now_page.empty_body.text()
    assert 'Viewers request songs in chat with !sr.' in window.settings_page.points_section.state.text()
    assert dict(window.rules_summary())['Viewers request with'] == '!sr in chat'
    assert any('How viewers request songs: Chat only.' in line for line in window.activity)


@pytest.mark.parametrize('player', ['Apple Music', 'Spotify'])
def test_the_guides_example_follows_the_choice(player):
    assert '!sr' in simulated_lines(player, CHAT)[0] and '!sr' not in simulated_lines(player, POINTS)[0]
    assert '!sr' in simulated_lines(player, BOTH)[0] and 'reward' in simulated_lines(player, BOTH)[0]
    assert simulated_lines(player) == simulated_lines(player, CHAT)


def test_the_choice_fits_the_narrowest_window(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.show_page('settings')
    window.resize(window.minimumSize())
    pump(qapp)
    mode = window.settings_page.points_section.mode
    for button in mode.buttons.values():
        assert button.width() >= button.minimumSizeHint().width()
    # Fonts differ here from a real PC, so it is held against the widest choice Settings already has.
    assert mode.sizeHint().width() <= window.settings_page.form.explicit.sizeHint().width()


def test_an_older_version_reads_points_only_as_both():
    s = Settings()
    set_request_mode(s, POINTS)
    assert s.channel_points_enabled is True          # what 1.0.0 looks at
