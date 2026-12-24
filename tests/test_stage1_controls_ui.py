"""Stage 1, B1 and B3 in the window: request controls, Clear Pending, the blocklist section and role limits.

Offscreen, in a throwaway profile; background services are not started.
"""
import pytest

from spindle.models import Track
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)

SONGS = [Track(f'Song {i}', f'Artist {i}', 'Album', 180_000, str(1000 + i),
               url=f'https://music.apple.com/us/song/x/{1000 + i}') for i in range(7)]


def add(window, track, viewer='fan'):
    request_id, _ = window.store.add(track, viewer, viewer, cooldown_seconds=0, max_per_viewer=10)
    return request_id


def test_controls_say_what_they_do_and_pause_intake_without_stopping_sending(qapp, window):
    studio = window.studio_page
    window._update_signals()
    assert studio.intake_state.text() == 'Taking requests'
    assert studio.intake_button.text() == 'Pause requests'
    studio.intake_button.click()
    pump(qapp)
    assert window.settings.requests_enabled is False
    assert window.settings.native_queue_enabled is True          # intake only
    assert studio.intake_state.text() == 'Requests paused' and studio.intake_button.text() == 'Open requests'
    assert studio.intake_state.property('tone') == 'wait'      # paused never reads as healthy
    assert window.engine.handle('v1', 'fan', '!sr anything') == 'Song requests are currently closed.'
    assert window.settings_page.form.enabled.isChecked() is False   # Settings shows the same state
    studio.intake_button.click()
    assert window.settings.requests_enabled is True


def test_pause_sending_keeps_intake_open(qapp, window):
    studio = window.studio_page
    window._update_signals()
    studio.sending_button.click()
    pump(qapp)
    assert window.settings.native_queue_enabled is False and window.settings.requests_enabled is True
    assert studio.sending_button.text() == 'Resume sending'
    assert studio.sending_button.accessibleName() == 'Resume sending to Apple Music'
    assert studio.intake_state.property('tone') == 'ok'
    studio.sending_button.click()
    assert window.settings.native_queue_enabled is True


def test_clear_waiting_previews_asks_and_never_touches_sent_requests(qapp, window, monkeypatch):
    ids = [add(window, t, f'v{i}') for i, t in enumerate(SONGS[:3])]
    token = window.store.claim(ids[0], 'uia2')                   # being sent
    window.store.mark_add_in_flight(ids[0], token, {})
    window._update_signals()
    assert window.studio_page.clear_button.text() == 'Clear 2 waiting…'
    asked = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, confirm, detail='': asked.append((title, body)) or False)
    assert window.clear_waiting() == []                          # cancelled: nothing removed
    assert len(window.store.pending()) == 2
    title, body = asked[0]
    assert title == 'Clear 2 waiting requests?' and 'Song 1 — Artist 1' in body and 'Song 0' not in body
    cleared = []
    window.cleared_listeners.append(cleared.extend)
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    assert window.clear_waiting() == ids[1:]
    assert cleared == ids[1:]
    assert window.store.pending() == [] and [r.id for r in window.store.verifying()] == [ids[0]]
    window._update_signals()
    assert not window.studio_page.clear_button.isEnabled()


def test_blocklist_section_adds_finds_and_removes(qapp, window):
    window.show_page('settings')
    section = window.settings_page.blocklist_section
    section.entry.setText('Loud Band')
    section.reason.setText('too loud')
    section.add()
    assert section.state.text() == 'Blocked artist Loud Band.'
    assert section.model.rowCount() == 1 and 'too loud' in section.model.lines()[0]
    assert window.blocklist.rules()[0].added_by == 'Spindle'
    section.find.setText('nothing like it')
    assert section.model.rowCount() == 0
    section.find.clear()
    assert section.select_rule('artist', 'loud band')
    section.remove_selected()
    assert window.blocklist.rules() == [] and section.count.text() == 'Nothing blocked'


def test_blocklist_section_song_and_viewer_need_enough_to_be_exact(qapp, window):
    section = window.settings_page.blocklist_section
    section.kind.buttons['song'].click()
    section.entry.setText('Only A Title')
    section.add()
    assert section.state.text() == 'Type the song as: title - artist.'
    section.entry.setText('Song 1 - Artist 1')
    section.add()
    assert window.blocklist.track_match('apple_music', 'x', 'Song 1', 'Artist 1')
    section.kind.buttons['viewer'].click()
    section.entry.setText('@nobody')
    section.add()
    assert 'has not seen @nobody' in section.state.text()
    add(window, SONGS[2], 'v-77')                                 # seen on a request
    window.store.conn.execute("UPDATE song_requests SET viewer_name='Regular' WHERE viewer_id='v-77'")
    window.store.conn.commit()
    section.entry.setText('regular')
    section.add()
    assert section.state.text().startswith('Blocked viewer @regular.')
    assert window.blocklist.find('viewer', 'v-77') is not None


def test_a_chat_block_shows_up_in_settings(qapp, window):
    section = window.settings_page.blocklist_section
    window.show_page('settings')       # Stage 2: the list is drawn while it can be seen
    window.engine.handle('m1', 'mod1', '!block artist Chat Band', is_moderator=True)
    pump(qapp)
    assert section.model.rowCount() == 1 and 'moderator mod1' in section.model.lines()[0]


def test_many_changes_in_a_row_rebuild_the_list_once(qapp, window, monkeypatch):
    # The stress run found each change queued its own full rebuild: 2,000 rules took seconds.
    section = window.settings_page.blocklist_section
    window.show_page('settings')       # Stage 2: hidden, nothing is redrawn (test_stage2_settings)
    pump(qapp)
    rebuilds = []
    original = section.refresh
    monkeypatch.setattr(section, 'refresh', lambda: (rebuilds.append(1), original()))
    for i in range(40):
        window.blocklist.add('artist', f'Bulk Band {i}', added_by='test')
    pump(qapp)
    assert len(rebuilds) == 1
    assert section.model.rowCount() == 40
    window.blocklist.add('artist', 'One More Band', added_by='test')      # a later change still shows
    pump(qapp)
    assert len(rebuilds) == 2 and section.model.rowCount() == 41


def test_role_limit_fields_round_trip_same_as_everyone(qapp, window):
    form = window.settings_page.form
    assert form.role_spins['vip_max_per_viewer'].text() == 'Same as everyone'
    assert form.role_spins['vip_cooldown_seconds'].text() == 'Same as everyone'
    form.role_spins['vip_max_per_viewer'].setValue(4)
    form.role_spins['subscriber_cooldown_seconds'].setValue(0)       # no cooldown is a real value
    form.live_only.setChecked(True)
    form.apply_to(window.settings)
    s = window.settings
    assert (s.vip_max_per_viewer, s.vip_cooldown_seconds) == (4, -1)
    assert (s.subscriber_max_per_viewer, s.subscriber_cooldown_seconds) == (-1, 0)
    assert s.live_only is True
    assert s.limits_for({'vip', 'subscriber'}) == (4, 0)


def test_rule_summary_names_roles_live_gate_and_blocklist(qapp, window):
    s = window.settings
    s.vip_max_per_viewer, s.live_only = 5, True
    window.blocklist.add('artist', 'Someone')
    rows = dict(window.rules_summary())
    assert rows['VIPs'] == f'5 waiting, {s.cooldown_seconds} s cooldown'
    assert 'Subscribers' not in rows
    assert rows['Only while live'] == 'not known yet: viewers are refused'
    assert rows['Blocked'] == '1 artist'


def test_clear_waiting_never_says_unsent_of_a_request_sent_again(qapp, window, monkeypatch):
    """Its first add was uncertain, so the song may be in Apple Music already."""
    ids = [add(window, t, f'v{i}') for i, t in enumerate(SONGS[:2])]
    token = window.store.claim(ids[0], 'uia2')
    assert window.store.mark_add_in_flight(ids[0], token, [])
    assert window.store.mark_uncertain(ids[0], token, 'timed out')
    assert window.store.quarantine(ids[0], 'could not tell')
    assert window.store.retry_uncertain(ids[0], acknowledge_duplicate_risk=True)
    said = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, *a, **k: said.append(body) and False)
    window.clear_waiting()
    assert 'not been sent' not in said[0] and '1 may already be in Apple Music from an earlier try' in said[0]
