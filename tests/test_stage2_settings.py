"""Stage 2, B5 and D2: Settings categories, the blocklist list (drawn only while it can be seen, as a
Qt item model), request-rule explanations, Spotify's folded instructions and the Channel Points facts.

Offscreen, in throwaway profiles; background services are not started. No network, no real accounts.
"""
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint

from spindle.models import Track
from spindle.policy import Rule
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)


def wait_for(qapp, condition, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def bulk(blocklist, n, prefix='Bulk Artist'):
    """n artist rules in one write (as a large blocklist.json loads), then one change notice."""
    with blocklist._lock:
        for i in range(n):
            label = f'{prefix} {i:04d}'
            blocklist._rules.append(Rule('artist', label.casefold(), label, added_by='test'))
        blocklist._save()
        blocklist.revision += 1
    blocklist._changed()


def visible_texts(widget):
    from tests.test_stage4_ui import visible_texts as texts
    return texts(widget)


# ------------------------------------------------------------------------------------- groups

def test_groups_come_in_the_streamers_order(qapp, window):
    from spindle.gui.settings_page import GROUPS
    keys = [g[0] for g in GROUPS]
    assert keys[:7] == ['music', 'twitch', 'delivery', 'rules', 'blocklist', 'points', 'appearance']
    assert 'diagnostics' in keys
    page = window.settings_page
    body = [page.body.itemAt(i).widget() for i in range(page.body.count()) if page.body.itemAt(i).widget()]
    assert [g.key for g in body] == keys                          # the page shows them in that order
    titles = dict((g[0], g[1]) for g in GROUPS)
    assert titles['appearance'] == 'Appearance'
    assert page.nav_buttons['music'].isChecked()                  # the first group is the current one


def test_an_explanation_row_uses_the_full_width(qapp, window):
    window.show_page('settings')
    pump(qapp)
    row = window.settings_page.form_rows['roles']
    assert row.description_label.maximumWidth() > 10_000          # no control beside it: not squeezed
    assert window.settings_page.form_rows['max_queue'].description_label.maximumWidth() == 560


# ------------------------------------------------------------------------------------- D2: hidden list

def test_a_hidden_blocklist_is_not_redrawn_and_is_drawn_once_when_shown(qapp, window):
    section = window.settings_page.blocklist_section
    assert window.stack.currentWidget() is not window.settings_page
    bulk(window.blocklist, 2000)
    pump(qapp)
    before = (section.refreshes, section.model.resets, section.model.row_changes, section.model.rowCount())
    inserted = []
    section.model.rowsInserted.connect(lambda *a: inserted.append(a))
    for i in range(30):                                           # a run of moderator !block commands
        window.engine.handle('m1', 'mod1', f'!block artist Late Band {i}', is_moderator=True)
    done = threading.Event()

    def from_chat_thread():
        for i in range(20):
            window.blocklist.add('artist', f'Thread Band {i}', added_by='moderator mod2')
        done.set()
    threading.Thread(target=from_chat_thread).start()
    assert done.wait(10)
    pump(qapp, 0.2)
    # The policy changed at once; nothing was drawn while Settings was hidden.
    assert len(window.blocklist.rules()) == 2050
    assert window.blocklist.track_match('apple_music', '', 'x', 'Late Band 29') is not None
    assert (section.refreshes, section.model.resets, section.model.row_changes, section.model.rowCount()) == before
    assert inserted == [] and section.stale
    window.show_page('settings')
    pump(qapp)
    assert section.refreshes == before[0] + 1                     # one update when shown
    assert section.model.rowCount() == 2050 and not section.stale
    assert section.count.text().startswith('2,050 rules: 2,050 artists')
    shown = section.refreshes
    window.show_page('now')
    pump(qapp)
    window.show_page('settings')                                  # nothing changed meanwhile: no update
    pump(qapp)
    assert section.refreshes == shown


def test_the_hidden_list_is_also_skipped_while_a_settings_search_hides_the_group(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    window.settings_page.search.setText('motion quality')        # the Blocklist group is filtered out
    pump(qapp)
    assert not section.box.isVisible()
    before = section.refreshes
    window.blocklist.add('artist', 'Search Hidden Band', added_by='test')
    pump(qapp)
    assert section.refreshes == before and section.stale
    window.settings_page.search.setText('')
    pump(qapp)
    assert section.refreshes == before + 1 and section.model.rowCount() == 1


def test_counts_and_selection_hold_after_concurrent_adds_from_chat_threads(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    bl = window.blocklist
    bl.add('artist', 'Zulu Keepers', added_by='test')
    pump(qapp)
    assert section.select_rule('artist', 'zulu keepers')
    start = threading.Barrier(4)

    def chat(t):
        start.wait()
        for i in range(25):
            bl.add('artist', f'Concurrent {t}-{i:02d}', added_by=f'moderator m{t}')
    threads = [threading.Thread(target=chat, args=(t,)) for t in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    assert wait_for(qapp, lambda: section.model.rowCount() == 101)
    assert section.count.text() == '101 rules: 101 artists'
    assert [r.label for r in section.selected_rules()] == ['Zulu Keepers']    # still the same rule
    assert len(set(section.model.lines())) == 101


def test_a_big_change_resets_once_and_puts_the_selection_and_top_row_back(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    for i in range(0, 400, 2):                                    # every other name
        window.blocklist._rules.append(Rule('artist', f'band {i:04d}', f'Band {i:04d}'))
    window.blocklist._changed()
    pump(qapp)
    section.view.resize(section.view.width(), 200)
    assert section.select_rule('artist', 'band 0300')
    section.view.scrollTo(section.model.index(80), section.view.ScrollHint.PositionAtTop)
    top = section.view.indexAt(QPoint(4, 4)).data()
    assert top == 'Artist: Band 0160'
    resets = section.model.resets
    with window.blocklist._lock:                                  # fill every gap: 200 separate runs
        for i in range(1, 400, 2):
            window.blocklist._rules.append(Rule('artist', f'band {i:04d}', f'Band {i:04d}'))
    window.blocklist._changed()
    pump(qapp)
    assert section.model.resets == resets + 1 and section.model.rowCount() == 400
    assert [r.label for r in section.selected_rules()] == ['Band 0300']
    after_top = section.view.indexAt(QPoint(4, 4)).data()
    assert after_top == top


def test_a_small_change_moves_rows_without_a_reset(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    bulk(window.blocklist, 300)
    pump(qapp)
    assert section.select_rule('artist', 'bulk artist 0150')
    resets = section.model.resets
    window.blocklist.add('artist', 'Aaa First Band', added_by='test')
    window.blocklist.remove('artist', 'bulk artist 0010')
    pump(qapp)
    assert section.model.resets == resets                         # row inserts and removals only
    assert section.model.rowCount() == 300
    assert [r.label for r in section.selected_rules()] == ['Bulk Artist 0150']


# ------------------------------------------------------------------------------------- B5: blocklist

def test_filter_by_kind_and_normalized_search(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    bl = window.blocklist
    bl.add('artist', 'Beyoncé', reason='asked', added_by='test')
    bl.add('song', '', title='Halo', artist='Beyoncé', added_by='test')
    bl.add('viewer', 'spam_account_77', key='v-77', reason='spam', added_by='test')
    pump(qapp)
    assert section.count.text() == '3 rules: 1 artist, 1 song, 1 viewer'
    section.show_kind.buttons['song'].click()
    pump(qapp)
    assert section.model.lines() == ['Song: Halo — Beyoncé  ·  added by test']
    assert 'showing 1' in section.count.text()
    section.show_kind.buttons['all'].click()
    section.find.setText('BEYONCE')                               # accents and capitals ignored
    assert [line.split(':')[0] for line in section.model.lines()] == ['Artist', 'Song']
    assert section.exact.text() == 'Blocked exactly as typed: artist Beyoncé.'
    section.find.setText('halo - beyonce')
    assert 'song Halo — Beyoncé' in section.exact.text()
    section.find.setText('spam')                                  # the reason is searched too
    assert section.model.lines()[0].startswith('Viewer: spam_account_77')
    section.find.setText('nothing like this')
    assert section.model.rowCount() == 0 and not section.empty.isHidden()
    assert 'No rules match' in section.empty.text()


def test_duplicates_are_refused_and_the_existing_rule_is_shown(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    section.entry.setText('Loud Band')
    section.reason.setText('too loud')
    section.add()
    section.entry.setText('  LOUD   band ')
    section._check_duplicate()
    assert section.state.text() == 'Artist Loud Band is already blocked.'      # said while typing
    section.reason.setText('another reason')
    section.add()
    assert section.state.text() == 'Artist Loud Band is already blocked. Nothing was added.'
    rules = window.blocklist.rules()
    assert len(rules) == 1 and rules[0].reason == 'too loud'                   # nothing changed
    assert [r.label for r in section.selected_rules()] == ['Loud Band']


def test_validation_and_length_limits(qapp, window):
    section = window.settings_page.blocklist_section
    section.add()
    assert section.state.text() == 'Type what to block first.'
    section.entry.setText('!!!')
    section.add()
    assert section.state.text() == 'Type an artist name.' and window.blocklist.rules() == []
    assert section.entry.maxLength() == 200 and section.reason.maxLength() == 200


def test_the_broadcaster_cannot_be_blocked(qapp, window):
    section = window.settings_page.blocklist_section
    window.engine.handle('b-1', 'TheStreamer', '!song', is_broadcaster=True)   # seen as the broadcaster
    window.store.add(Track('Mine', 'Me', 'A', 180_000, '42', url='https://music.apple.com/us/song/x/42'),
                     'b-1', 'TheStreamer', cooldown_seconds=0, max_per_viewer=10, is_broadcaster=True)
    section.kind.buttons['viewer'].click()
    section.entry.setText('@TheStreamer')
    section.add()
    assert section.state.text().startswith('The broadcaster cannot be blocked.')
    assert window.blocklist.rules('viewer') == []
    window.twitch = SimpleNamespace(user_name='channelowner', running=False, user_id=None, rewards=None,
                                    granted_scopes=None, broadcaster_type=None, stop=lambda: None)
    try:
        section.entry.setText('ChannelOwner')                      # the signed-in login, never seen in chat
        section.add()
        assert section.state.text().startswith('The broadcaster cannot be blocked.')
    finally:
        window.twitch = None


def test_edit_changes_one_rule_in_one_write_and_refuses_a_duplicate(qapp, window, monkeypatch):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    bl = window.blocklist
    bl.add('artist', 'Typo Bnad', reason='loud', added_by='mod')
    bl.add('artist', 'Other Band', added_by='mod')
    bl.add('viewer', 'some_viewer', key='v-9', added_by='mod')
    pump(qapp)
    writes = []
    original = bl._save
    monkeypatch.setattr(bl, '_save', lambda: (writes.append(1), original()))
    assert section.select_rule('artist', 'typo bnad')
    section.start_edit()
    assert section.add_button.text() == 'Save rule' and not section.kind.isEnabled()
    section.entry.setText('Typo Band')
    section.reason.setText('too loud')
    section.add()                                                  # Enter or the button saves the edit
    assert writes == [1]
    assert bl.find('artist', 'typo bnad') is None
    edited = bl.find('artist', 'typo band')
    assert edited.reason == 'too loud' and edited.added_by == 'mod'
    assert bl.track_match('apple_music', '', 'x', 'Typo Band') and not bl.track_match('apple_music', '', 'x', 'Typo Bnad')
    assert section.state.text() == 'Saved artist Typo Band.' and section.add_button.text() == 'Block'
    assert [r.label for r in section.selected_rules()] == ['Typo Band']
    section.start_edit()
    section.entry.setText('other band')
    section.save_edit()
    assert section.state.text() == 'Artist other band is already blocked.' and writes == [1]
    section.cancel_edit()
    assert section.select_rule('viewer', 'v-9')
    section.start_edit()
    assert section.entry.isReadOnly()                              # a viewer rule follows the account
    section.reason.setText('spam')
    section.save_edit()
    assert bl.find('viewer', 'v-9').reason == 'spam' and bl.find('viewer', 'v-9').label == 'some_viewer'


def test_unblocking_several_asks_first(qapp, window, monkeypatch):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.blocklist_section
    for name in ('A Band', 'B Band', 'C Band'):
        window.blocklist.add('artist', name, added_by='test')
    pump(qapp)
    section.view.selectAll()
    assert section.remove_button.text() == 'Unblock 3 selected'
    asked = []
    monkeypatch.setattr(window, 'confirm', lambda title, *a, **k: asked.append(title) or False)
    section.remove_selected()
    assert asked == ['Unblock 3 rules?'] and len(window.blocklist.rules()) == 3
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    section.remove_selected()
    assert window.blocklist.rules() == [] and section.count.text() == 'Nothing blocked'
    assert 'Nothing blocked yet' in section.empty.text()


# ------------------------------------------------------------------------------------- request rules

def test_role_limits_show_the_precedence_actually_in_force(qapp, window):
    page = window.settings_page
    form = page.form
    form.per_viewer.setValue(2)
    form.cooldown.setValue(60)
    form.role_spins['subscriber_max_per_viewer'].setValue(3)
    form.role_spins['vip_max_per_viewer'].setValue(5)
    form.role_spins['vip_cooldown_seconds'].setValue(0)
    detail = page.form_rows['roles'].detail_label.text()
    assert 'Everyone: 2 waiting, 60 s cooldown' in detail
    assert 'subscribers: 3 waiting, 60 s cooldown' in detail       # "Same as everyone" cooldown
    assert 'VIPs: 5 waiting, no cooldown' in detail
    assert 'subscribed VIPs: 5 waiting, no cooldown' in detail
    assert 'broadcaster: no limit' in detail
    assert 'first match wins' in page.form_rows['roles'].description_label.text()


def test_only_while_live_never_says_a_refused_request_waits(qapp, window):
    page = window.settings_page
    page.form.live_only.setChecked(True)
    row = page.form_rows['live_only']
    for live, word in ((None, 'cannot tell yet'), (False, 'offline'), (True, 'is live')):
        window.engine.stream_live = live
        page._show_rule_details()
        assert word in row.detail_label.text()
        assert 'wait' not in row.detail_label.text().replace('awaits', '')
    window.engine.stream_live = None
    page._show_rule_details()
    assert 'refused' in row.detail_label.text()
    assert 'refused' in row.description_label.text() and 'nothing is kept to send later' in row.description_label.text()
    page.form.live_only.setChecked(False)
    assert row.detail_label.isHidden()


def test_explicit_choices_say_what_they_do_with_the_service_in_use(qapp, window):
    page = window.settings_page
    row = page.form_rows['explicit']
    page.form.explicit.buttons['clean_only'].click()
    assert row.detail_label.text().startswith('Apple Music: only songs Apple Music marks clean')
    page.form.explicit.buttons['no_explicit'].click()
    assert 'gives no label' in row.detail_label.text()
    from spindle.gui.settings_form import explicit_effect
    assert 'every Spotify request is refused' in explicit_effect('clean_only', 'spotify')


def test_a_refresh_never_saves_settings(qapp, window, monkeypatch):
    saves = []
    monkeypatch.setattr(window.settings, 'save', lambda *a, **k: saves.append(1))
    window.settings.channel_points_enabled = True                  # changed elsewhere, not by the page
    page = window.settings_page
    window.show_page('settings')
    pump(qapp)
    page.refresh()
    page.refresh_music()
    page.reload()
    page.sync_from_settings()
    page.points_section.refresh()
    page.blocklist_section.refresh()
    page.music_section.refresh()
    page._show_rule_details()
    window.show_page('now')
    pump(qapp, 0.9)                                                # past the edit-save delay
    assert saves == [] and not page.pending


# ------------------------------------------------------------------------------------- music service

def test_spotify_setup_is_folded_while_apple_music_is_in_use(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.music_section
    assert not section.steps.expanded and section.steps.body.isHidden()
    assert section.steps.button.accessibleName() == 'How to set up your Spotify app (closed)'
    assert section.client_id.isVisible()                           # the field itself stays
    assert section.state.text().startswith('Not set up')
    # The state line says "below": it now sits above the Client ID field.
    assert section.state.mapTo(section.panel, section.state.rect().topLeft()).y() < \
        section.client_id.mapTo(section.panel, section.client_id.rect().topLeft()).y()
    assert section.note.mapTo(section.panel, section.note.rect().topLeft()).y() < \
        section.client_id.mapTo(section.panel, section.client_id.rect().topLeft()).y()
    section._choose('spotify')                                     # not set up: refused, and it says how
    assert section.steps.expanded and 'Set up Spotify first' in section.note.text()
    section.steps.button.click()                                   # the streamer can fold it again
    section.refresh()
    assert not section.steps.expanded


from test_v090_spotify import spotify_window  # noqa: E402,F401  (fixture)


def test_refusal_and_disconnect_notes_persist_through_refreshes(spotify_window):
    w, made, pump_ = spotify_window
    music, section = w.music, w.settings_page.music_section
    music.set_client_id('0123456789abcdef0123456789abcdef')
    made['account']._sign_in(threading.Event())
    assert music.switch_to('spotify')[0]
    w.settings_page.refresh_music()
    assert not section.steps.expanded                              # connected: setup folded away
    made['api'].fail_next('lost_after_write')
    made['api'].fail_next('read_failed', times=50)
    w.engine.handle('ada', 'ada', '!sr copper rain')
    w.auto_queue.run_once()
    w.confirm = lambda *a, **k: True
    section._choose('apple_music')
    reason = section.note.text()
    assert reason and w._active_session().is_spotify
    for _ in range(3):
        w._music_changed()
        w.settings_page.refresh()
        pump_()
    assert section.note.text() == reason and not section.note.isHidden()
    section._deleted('Signed out of Spotify. Credential Manager would not delete the saved sign-in.')
    w.settings_page.refresh()
    section.refresh()
    assert section.note.text().startswith('Signed out of Spotify. Credential Manager')


# ------------------------------------------------------------------------------------- Channel Points

def test_points_settings_show_ownership_scope_cost_and_refunds_without_ids_or_tokens(qapp, window):
    window.show_page('settings')
    pump(qapp)
    section = window.settings_page.points_section
    s = window.settings
    s.channel_points_enabled = True
    s.channel_points_auto_refund = True
    secret_token, account_id, reward_id = 'tok-SECRET-123', '98765432', 'r-hidden-0001'
    window.twitch = SimpleNamespace(running=True, user_id=account_id, user_name='channelowner', token=secret_token,
                                    rewards=window.points, granted_scopes={'channel:manage:redemptions'},
                                    broadcaster_type='affiliate', stop=lambda: None)
    try:
        section._finished('list', [{'id': reward_id, 'title': 'Request a song', 'cost': 750, 'managed': True,
                                    'enabled': True, 'input_required': True, 'skips_queue': False},
                                   {'id': 'r-other-0002', 'title': 'Hydrate', 'cost': 100, 'managed': False,
                                    'enabled': True, 'input_required': False, 'skips_queue': True}])
        section._choose(section.list.item(0))
        facts = {k: v.text() for k, (_n, v) in section.facts.items()}
        assert facts['channel'] == 'Affiliate channel: Channel Points are available.'
        assert facts['permission'] == 'Manage redemptions (complete and refund): allowed.'
        assert facts['reward'] == '"Request a song"'
        assert facts['owner'].startswith('Created by Spindle')
        assert facts['cost'] == '750 points'
        assert facts['refund'].startswith('Returned automatically')
        section._choose(section.list.item(1))
        facts = {k: v.text() for k, (_n, v) in section.facts.items()}
        assert facts['owner'].startswith('Created elsewhere, so read only')
        assert facts['refund'] == 'This reward skips the reward queue, so its points cannot be returned.'
        assert facts['permission'] == 'Read redemptions: allowed.'
        shown = visible_texts(window.settings_page)
        for secret in (secret_token.lower(), account_id, reward_id, 'r-other-0002',
                       window.settings.twitch_client_id.lower() or 'no-client-id-set'):
            assert secret not in shown
    finally:
        window.twitch = None


def test_points_facts_say_what_is_not_known_yet(qapp, window):
    section = window.settings_page.points_section
    section.refresh()
    facts = {k: v.text() for k, (_n, v) in section.facts.items()}
    assert facts['channel'].startswith('Not known until Twitch is connected')
    assert facts['permission'].endswith('known once Twitch is connected.')
    assert facts['reward'] == 'None chosen yet.' and facts['cost'] == '' and facts['refund'] == ''
    assert section.facts['cost'][1].isHidden()


# ------------------------------------------------------------------------------------- policy helpers

def test_policy_edit_is_atomic_and_keeps_matching_semantics(tmp_path, monkeypatch):
    from spindle.policy import Blocklist, BlocklistError
    bl = Blocklist(tmp_path)
    bl.add('song', '', title='Halo', artist='Beyonce', provider='apple_music', track_id='111', added_by='mod')
    rev = bl.revision
    monkeypatch.setattr(bl, '_save', lambda: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(BlocklistError):
        bl.edit('song', 'halo␟beyonce', title='Halo', artist='Beyoncé Knowles')
    assert bl.find('song', 'halo␟beyonce').track_id == '111' and bl.revision == rev     # unchanged
    monkeypatch.undo()
    edited = bl.edit('song', 'halo␟beyonce', title='Halo', artist='Beyoncé Knowles')
    assert edited.key == 'halo␟beyonce knowles' and edited.track_id == '' and bl.revision == rev + 1
    assert bl.link_match('apple_music', '111') is None         # the old song ID went with the old song
    assert bl.track_match('spotify', 'x', 'HALO', 'beyonce knowles') is not None
    reloaded = Blocklist(tmp_path)
    assert [r.label for r in reloaded.rules()] == ['Halo — Beyoncé Knowles']
    revision, rules = reloaded.snapshot()
    rules[0].label = 'changed'                                  # a snapshot is a copy
    assert reloaded.rules()[0].label == 'Halo — Beyoncé Knowles'
