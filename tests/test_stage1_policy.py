"""Stage 1, B1 and B3: the blocklist, moderator commands, role limits and the live-only gate.

Everything is synthetic: made-up songs, viewers and IDs, a stub catalog, and a temporary profile.
"""
import json
import threading

import pytest

from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.policy import Blocklist, BlocklistError, credited_names, normalize
from spindle.queue_store import QueueStore
from spindle.settings import Settings


def song(title, artist, track_id, provider='apple_music'):
    return Track(title, artist, 'Album', 180_000, track_id, f'https://music.apple.com/us/song/x/{track_id}'
                 if provider == 'apple_music' else '', provider=provider)


SONGS = {
    'halo beyonce': song('Halo', 'Beyoncé', '100001'),
    'halo other': song('Halo', 'Another Band', '100002'),
    'duet': song('Duet Song', 'Beyoncé & JAY-Z', '100003'),
    'feature': song('Party (feat. JAY-Z)', 'Someone Else', '100004'),
    'halo halo': song('Halo Halo', 'Snack Band', '100005'),
    'kana': song('ガラス', 'バンド', '100006'),
    'kana2': song('カラス', 'バンド', '100007'),
}


class StubCatalog:
    def __init__(self):
        self.searches = []

    def best(self, query, prefer_clean=False):
        self.searches.append(query)
        if query.startswith('https://'):
            tid = query.rstrip('/').rsplit('/', 1)[-1]
            return next(t for t in SONGS.values() if t.track_id == tid)
        return SONGS[query]


@pytest.fixture
def setup(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    blocklist = Blocklist(tmp_path)
    catalog = StubCatalog()
    settings = Settings(native_queue_enabled=False, cooldown_seconds=0, max_per_viewer=5)
    engine = CommandEngine(store, catalog, settings)
    engine.policy = blocklist
    yield engine, store, blocklist, catalog, settings
    store.close()


# ---------------------------------------------------------------------- normalisation and matching

def test_normalize_folds_case_width_latin_accents_and_punctuation_only():
    assert normalize('Beyoncé') == normalize('BEYONCE') == 'beyonce'
    assert normalize('ＢＥＹＯＮＣＥ') == 'beyonce'                   # full-width
    assert normalize("Don't  Stop") == normalize('dont stop')
    assert normalize('AC/DC') == normalize('AC-DC') == 'ac dc'
    # Japanese voicing marks are part of the letter: ガ and カ stay different.
    assert normalize('ガラス') != normalize('カラス')
    assert normalize('!!!') == ''


def test_artist_rules_match_whole_credits_never_substrings(tmp_path):
    b = Blocklist(tmp_path)
    b.add('artist', 'JAY-Z')
    assert b.track_match('apple_music', '1', 'Duet Song', 'Beyoncé & JAY-Z')       # one name in the credit
    assert b.track_match('apple_music', '2', 'Party (feat. JAY-Z)', 'Someone Else')  # featured in the title
    assert not b.track_match('apple_music', '3', 'Song', 'JAY-Zed')                 # not a substring
    assert not b.track_match('apple_music', '4', 'JAY-Z Tribute', 'Cover Band')     # a title is not an artist
    b.add('artist', 'Halo')
    assert not b.track_match('apple_music', '5', 'Halo', 'Beyoncé')
    assert 'jay z' in credited_names('Beyoncé, Kendrick & JAY-Z feat. Someone')


def test_identical_titles_across_artists_and_providers(tmp_path):
    b = Blocklist(tmp_path)
    b.add('song', 'Halo — Beyoncé', provider='apple_music', track_id='100001', title='Halo', artist='Beyoncé')
    assert b.track_match('apple_music', '100001', 'Halo', 'Beyoncé')
    assert not b.track_match('apple_music', '100002', 'Halo', 'Another Band')        # same title, other artist
    # The same song from another service: its ID means nothing there, but the exact title and artist match.
    assert b.track_match('spotify', 'ZZZZZZZZZZZZZZZZZZZZZZ', 'Halo', 'Beyonce')
    # An ID is only ever compared within its own service.
    assert not b.track_match('spotify', '100001', 'Other', 'Someone')
    assert not b.track_match('apple_music', '999', 'Halo Halo', 'Snack Band')


def test_non_latin_rules_do_not_overblock(tmp_path):
    b = Blocklist(tmp_path)
    b.add('song', 'ガラス — バンド', title='ガラス', artist='バンド')
    assert b.track_match('apple_music', 'x', 'ガラス', 'バンド')
    assert not b.track_match('apple_music', 'y', 'カラス', 'バンド')


# ---------------------------------------------------------------------- storage

def test_rules_persist_atomically_with_reason_and_provenance(tmp_path):
    b = Blocklist(tmp_path)
    b.add('artist', 'Loud Band', reason='too loud', added_by='moderator mod1')
    again = Blocklist(tmp_path)
    [rule] = again.rules()
    assert (rule.kind, rule.label, rule.reason, rule.added_by) == ('artist', 'Loud Band', 'too loud', 'moderator mod1')
    assert not list(tmp_path.glob('blocklist.*.tmp'))
    data = json.loads((tmp_path / 'blocklist.json').read_text(encoding='utf-8'))
    assert data['version'] == 1 and set(data['rules'][0]) >= {'kind', 'key', 'label', 'reason', 'added_by'}


def test_adding_twice_keeps_one_rule_and_remove_and_search(tmp_path):
    b = Blocklist(tmp_path)
    assert b.add('artist', 'Beyoncé')[1] is True
    assert b.add('artist', 'BEYONCE')[1] is False
    assert len(b.rules()) == 1
    assert [r.label for r in b.search('beyon')] == ['Beyoncé']
    assert b.remove('artist', normalize('beyonce')) is not None
    assert b.rules() == [] and Blocklist(tmp_path).rules() == []


def test_unreadable_file_is_kept_aside_not_overwritten(tmp_path):
    (tmp_path / 'blocklist.json').write_text('{not json', encoding='utf-8')
    b = Blocklist(tmp_path)
    assert b.rules() == [] and 'could not be read' in b.load_problem
    kept = list(tmp_path.glob('blocklist.unreadable-*.json'))
    assert len(kept) == 1 and kept[0].read_text(encoding='utf-8') == '{not json'


def test_concurrent_edits_from_many_threads_all_land(tmp_path):
    b = Blocklist(tmp_path)

    def add(n):
        for i in range(20):
            b.add('artist', f'Band {n}-{i}')
    threads = [threading.Thread(target=add, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(b.rules()) == 120 and len(Blocklist(tmp_path).rules()) == 120


def test_the_request_box_cannot_be_blocked_as_a_viewer(tmp_path):
    with pytest.raises(BlocklistError):
        Blocklist(tmp_path).add('viewer', 'Streamer', key='local')


# ---------------------------------------------------------------------- the engine

def test_blocked_viewer_is_refused_before_any_search(setup):
    engine, store, blocklist, catalog, _ = setup
    blocklist.add('viewer', 'pest', key='v-pest')
    assert 'blocked' in engine.handle('v-pest', 'pest', '!sr halo beyonce')
    assert catalog.searches == [] and store.pending() == []


def test_blocked_song_link_is_refused_before_lookup(setup):
    engine, store, blocklist, catalog, _ = setup
    blocklist.add('song', 'Halo — Beyoncé', provider='apple_music', track_id='100001', title='Halo', artist='Beyoncé')
    reply = engine.handle('v1', 'fan', '!sr https://music.apple.com/us/song/halo/100001')
    assert 'blocklist' in reply and catalog.searches == []


def test_blocked_artist_is_refused_after_resolution_for_viewers_and_streamer(setup):
    engine, store, blocklist, catalog, _ = setup
    blocklist.add('artist', 'JAY-Z')
    assert 'JAY-Z is on the streamer' in engine.handle('v1', 'fan', '!sr duet')
    # The request box (the streamer) is exempt from limits, not from content rules: same answer.
    assert 'JAY-Z is on the streamer' in engine.handle('local', 'Streamer', '!sr feature',
                                                      is_moderator=True, is_broadcaster=True)
    assert store.pending() == []
    assert 'Request saved' in engine.handle('v1', 'fan', '!sr halo other')


def test_local_and_chat_get_the_same_content_answer(setup):
    engine, _store, blocklist, _catalog, _ = setup
    blocklist.add('song', 'Halo — Beyoncé', title='Halo', artist='Beyoncé')
    chat = engine.handle('v1', 'fan', '!sr halo beyonce')
    local = engine.handle('local', 'Streamer', '!sr halo beyonce', is_moderator=True, is_broadcaster=True)
    assert chat == local and 'blocklist' in chat


def test_rule_added_between_lookup_and_save_still_applies(setup):
    engine, store, blocklist, catalog, _ = setup
    original = catalog.best

    def best_then_block(query, prefer_clean=False):
        track = original(query, prefer_clean)
        blocklist.add('artist', 'Beyoncé')           # a moderator blocks while the search runs
        return track
    catalog.best = best_then_block
    assert 'blocklist' in engine.handle('v1', 'fan', '!sr halo beyonce')
    assert store.pending() == []


# ---------------------------------------------------------------------- moderator commands

def test_block_commands_are_moderator_only(setup):
    engine, _store, blocklist, _catalog, _ = setup
    assert engine.handle('v1', 'fan', '!block artist Beyoncé') is None
    assert engine.handle('v1', 'fan', '!unblock artist Beyoncé') is None
    assert blocklist.rules() == []


def test_moderator_block_and_unblock_artist_with_provenance(setup):
    engine, _store, blocklist, _catalog, _ = setup
    assert engine.handle('m1', 'mod1', '!block artist Beyoncé', is_moderator=True) == (
        'Blocked artist Beyoncé. Songs already sent stay where they are.')
    assert blocklist.rules()[0].added_by == 'moderator mod1'
    assert 'already blocked' in engine.handle('m1', 'mod1', '!block artist beyonce', is_moderator=True)
    assert engine.handle('m1', 'mod1', '!unblock artist BEYONCE', is_moderator=True) == 'Unblocked artist Beyoncé.'
    assert 'not on the blocklist' in engine.handle('m1', 'mod1', '!unblock artist Beyoncé', is_moderator=True)


def test_block_usage_is_explicit(setup):
    engine, *_ = setup
    assert engine.handle('m1', 'mod1', '!block', is_moderator=True).startswith('Usage: !block artist')
    assert engine.handle('m1', 'mod1', '!block nonsense', is_moderator=True).startswith('Usage: !block artist')
    assert engine.handle('m1', 'mod1', '!unblock song Halo', is_moderator=True) == 'Usage: !unblock song TITLE - ARTIST'


def test_blocking_what_would_stop_waiting_requests_needs_confirm(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.handle('v1', 'fan', '!sr halo beyonce')
    engine.handle('v2', 'fan2', '!sr duet')
    reply = engine.handle('m1', 'mod1', '!block artist Beyoncé', is_moderator=True)
    assert reply == 'That would stop 2 waiting requests from being sent. To block anyway: !block artist Beyoncé confirm'
    assert blocklist.rules() == []
    reply = engine.handle('m1', 'mod1', '!block artist Beyoncé confirm', is_moderator=True)
    assert reply.startswith('Blocked artist Beyoncé. 2 waiting requests will not be sent.')
    assert len(store.pending()) == 2                        # nothing removed now: stopped at delivery


def test_block_user_uses_the_twitch_id_and_follows_a_rename(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.handle('v-9', 'oldname', '!queue')               # seen in chat
    assert engine.handle('m1', 'mod1', '!block user @OldName', is_moderator=True).startswith('Blocked viewer @OldName')
    # They rename: the rule follows the ID and shows the new name.
    assert 'blocked' in engine.handle('v-9', 'newname', '!sr halo beyonce')
    assert blocklist.rules('viewer')[0].label == 'newname'
    assert engine.handle('m1', 'mod1', '!unblock user @newname', is_moderator=True) == 'Unblocked viewer @newname.'


def test_block_user_refuses_unknown_and_ambiguous_names(setup):
    engine, store, blocklist, _catalog, _ = setup
    assert 'has not seen @ghost' in engine.handle('m1', 'mod1', '!block user @ghost', is_moderator=True)
    engine.handle('v-a', 'samename', '!queue')
    engine.handle('v-b', 'SameName', '!queue')              # the name changed hands
    assert 'More than one Twitch account' in engine.handle('m1', 'mod1', '!block user samename', is_moderator=True)
    assert blocklist.rules() == []


def test_the_broadcaster_cannot_be_blocked(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.handle('b-1', 'thestreamer', '!sr halo other', is_moderator=True, is_broadcaster=True)
    reply = engine.handle('m1', 'mod1', '!block user @thestreamer', is_moderator=True)
    assert reply == 'The broadcaster cannot be blocked.' and blocklist.rules() == []


def test_block_song_by_queue_number_and_unblock_by_title(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.handle('v1', 'fan', '!sr halo other')
    engine.handle('m1', 'mod1', '!queue', is_moderator=True)
    assert engine.handle('m1', 'mod1', '!block song 1 confirm', is_moderator=True).startswith(
        'Blocked song Halo — Another Band. 1 waiting request will not be sent.')
    assert engine.handle('m1', 'mod1', '!unblock song Halo - Another Band', is_moderator=True) == (
        'Unblocked song Halo — Another Band.')


def test_block_song_playing_now(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.set_current(Track('Halo', 'Beyoncé', track_id='100001', playing=True))
    assert engine.handle('m1', 'mod1', '!block song', is_moderator=True).startswith('Blocked song Halo — Beyoncé.')
    assert blocklist.track_match('apple_music', '100001', 'x', 'y')


# ---------------------------------------------------------------------- delivery revalidation

def test_request_blocked_after_it_was_taken_is_set_aside_at_delivery_not_sent(setup):
    from spindle.auto_queue import AutoQueueService

    engine, store, blocklist, _catalog, _ = setup
    engine.handle('v1', 'fan', '!sr halo beyonce')
    blocklist.add('artist', 'Beyoncé')
    sent = []
    native = type('Native', (), {'enqueue': lambda self, *a, **k: sent.append(a)})()
    worker = AutoQueueService(store, native, lambda: True)
    worker.policy_check = engine.request_block_reason
    worker.run_once()
    [r] = store.pending()
    assert r.delivery_phase == 'set_aside' and 'Blocked after it was requested' in r.last_reason
    assert sent == [] and store.verifying() == []


def test_sent_or_uncertain_requests_are_never_changed_by_a_new_rule(setup):
    from spindle.auto_queue import AutoQueueService

    engine, store, blocklist, _catalog, _ = setup
    engine.handle('v1', 'fan', '!sr halo beyonce')
    [r] = store.pending()
    token = store.claim(r.id, 'uia2')
    store.mark_add_in_flight(r.id, token, {})
    blocklist.add('artist', 'Beyoncé')
    worker = AutoQueueService(store, None, lambda: True)
    worker.policy_check = engine.request_block_reason
    assert worker._blocked_now(store.verifying()[0]) is False
    assert store.verifying()[0].delivery_phase == 'add_in_flight'


def test_broadcaster_requests_are_not_stopped_by_a_viewer_rule(setup):
    engine, store, blocklist, _catalog, _ = setup
    engine.broadcaster_ids.add('b-1')
    engine.handle('b-1', 'thestreamer', '!sr halo other', is_moderator=True, is_broadcaster=True)
    # Added from a file or a version that did not know the broadcaster: still never stops their requests.
    blocklist.add('viewer', 'thestreamer', key='b-1')
    assert engine.request_block_reason(store.pending()[0]) is None
    blocklist.add('artist', 'Another Band')
    assert 'blocklist' in engine.request_block_reason(store.pending()[0])      # content rules still apply


# ---------------------------------------------------------------------- B3: roles, live gate, clear pending

def test_role_limits_default_to_everyone_and_follow_precedence():
    s = Settings(max_per_viewer=2, cooldown_seconds=90)
    assert s.limits_for(()) == s.limits_for({'subscriber'}) == s.limits_for({'vip'}) == (2, 90)
    s.subscriber_max_per_viewer, s.subscriber_cooldown_seconds = 3, 30
    s.vip_max_per_viewer = 5
    assert s.limits_for({'subscriber'}) == (3, 30)
    assert s.limits_for({'vip'}) == (5, 90)
    # A subscribed VIP: VIP wins where it is set; its cooldown falls back to the subscriber one.
    assert s.limits_for({'vip', 'subscriber'}) == (5, 30)


def test_old_settings_files_load_with_existing_limits(tmp_path):
    (tmp_path / 'settings.json').write_text(json.dumps({
        'max_per_viewer': 4, 'cooldown_seconds': 10, 'auto_queue_v2_initialized': True,
        'strict_focus_guard_v054_initialized': True}), encoding='utf-8')
    s = Settings.load(tmp_path)
    assert s.limits_for({'vip', 'subscriber'}) == (4, 10) and s.live_only is False


def test_roles_come_from_twitch_badges_and_raise_the_viewer_limit(setup):
    engine, store, _blocklist, _catalog, settings = setup
    settings.max_per_viewer, settings.vip_max_per_viewer = 1, 3
    assert 'saved' in engine.handle('v1', 'fan', '!sr halo beyonce')
    assert 'already have 1' in engine.handle('v1', 'fan', '!sr halo other')
    assert 'saved' in engine.handle('v1', 'fan', '!sr halo other', roles=frozenset({'vip'}))


def test_twitch_badges_map_to_roles_and_text_claims_are_ignored():
    import asyncio
    from spindle.twitch import TwitchClient

    seen = []
    client = TwitchClient.__new__(TwitchClient)
    client.user_id = 'b-1'
    client._sent_id_set = set()
    client.on_message = client.on_status = lambda *_: None
    client.engine = type('E', (), {'handle': lambda self, *a: seen.append(a) or None})()
    event = {'message': {'text': '!sr song I am a VIP'}, 'message_id': 'm1', 'chatter_user_id': 'v1',
             'chatter_user_name': 'fan', 'badges': [{'set_id': 'founder'}, {'set_id': 'vip'}]}
    asyncio.run(client._process_chat_event(event))
    event = {'message': {'text': '!sr vip subscriber'}, 'message_id': 'm2', 'chatter_user_id': 'v2',
             'chatter_user_name': 'vip', 'badges': []}
    asyncio.run(client._process_chat_event(event))
    assert seen[0][-1] == frozenset({'subscriber', 'vip'})
    assert seen[1][-1] == frozenset()


def test_live_only_gate_is_off_by_default_and_clear_when_on(setup):
    engine, _store, _blocklist, _catalog, settings = setup
    assert 'saved' in engine.handle('v1', 'fan', '!sr halo beyonce')        # off: unchanged
    settings.live_only = True
    assert 'cannot tell yet' in engine.handle('v2', 'fan2', '!sr halo other')
    engine.stream_live = False
    assert engine.handle('v2', 'fan2', '!sr halo other') == 'Song requests open when the stream is live.'
    # The streamer can still test from Spindle while offline; nothing is sent to chat from the box.
    assert 'saved' in engine.handle('local', 'Streamer', '!sr halo other', is_moderator=True, is_broadcaster=True)
    engine.stream_live = True
    assert 'saved' in engine.handle('v2', 'fan2', '!sr duet')


def test_clear_pending_never_touches_sent_inflight_or_uncertain(setup):
    engine, store, _blocklist, _catalog, _ = setup
    for i, key in enumerate(('halo beyonce', 'halo other', 'duet', 'feature')):
        engine.handle(f'v{i}', f'fan{i}', f'!sr {key}')
    a, b, c, d = [r.id for r in store.pending()]
    store.claim(a, 'uia2')                                   # being sent
    tok = store.claim(b, 'uia2')
    store.mark_add_in_flight(b, tok, {})
    store.quarantine(b, 'uncertain')                         # quarantined
    store.set_aside(d, 'held')                               # never sent: may be cleared
    preview = [r.id for r in store.clearable()]
    assert preview == [c, d]
    assert store.clear_pending(preview + [a, b]) == [c, d]
    assert {r.id for r in store.verifying()} == {a, b}
    assert store.pending() == []


def test_clear_pending_loses_a_race_with_a_claim_safely(setup):
    engine, store, *_ = setup
    engine.handle('v1', 'fan', '!sr halo beyonce')
    [r] = store.clearable()
    store.claim(r.id, 'uia2')                               # the worker claims after the preview
    assert store.clear_pending([r.id]) == []
    assert store.verifying()[0].id == r.id


# ---------------------------------------------------------------------- F-15: the explicit setting at delivery

def test_explicit_setting_turned_on_sets_aside_waiting_explicit_requests_at_delivery(setup):
    from spindle.auto_queue import AutoQueueService

    engine, store, _blocklist, _catalog, settings = setup
    explicit = Track('Loud', 'Band', 'Album', 180_000, '200001', 'https://music.apple.com/us/song/x/200001',
                     explicitness='explicit')
    clean_asked = Track('Loud Clean', 'Band', 'Album', 180_000, '200002', 'https://music.apple.com/us/song/x/200002',
                        explicitness='explicit', clean_requested=True)
    store.add(explicit, 'v1', 'fan', cooldown_seconds=0)
    store.add(clean_asked, 'v2', 'fan2', cooldown_seconds=0)
    first, second = store.pending()
    assert engine.request_block_reason(first) is None                  # allowed: nothing changes
    settings.allow_explicit = False
    assert 'explicit-song setting changed' in engine.request_block_reason(first)
    # Apple Music's delivery picks the clean row for a request that asked for it: still sendable.
    assert engine.request_block_reason(second) is None
    worker = AutoQueueService(store, type('N', (), {'enqueue': lambda *a, **k: None})(), lambda: True)
    worker.policy_check = engine.request_block_reason
    worker.run_once()
    held = next(r for r in store.pending() if r.id == first.id)
    assert held.delivery_phase == 'set_aside' and 'explicit-song setting' in held.last_reason


def test_explicit_setting_round_trips_and_keeps_allow_explicit_for_older_versions(qapp, tmp_path):
    from spindle.gui.settings_form import CoreSettingsForm

    s = Settings()
    form = CoreSettingsForm(s)
    assert form.explicit.value() == 'allow'
    form.explicit.buttons['clean_only'].click()
    form.apply_to(s)
    assert (s.explicit_policy, s.allow_explicit) == ('clean_only', False)
    s.save(tmp_path)
    again = Settings.load(tmp_path)
    assert (again.explicit_policy, again.allow_explicit) == ('clean_only', False)
    form.mark_saved(s)                       # what the page does after a save
    form.explicit.buttons['allow'].click()
    form.apply_to(s)
    assert (s.explicit_policy, s.allow_explicit) == ('allow', True)
