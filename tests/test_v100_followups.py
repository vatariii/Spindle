"""Defects found while reviewing the Stage 3 work, each reproduced before it was fixed."""
import os
import subprocess
import sys

import pytest

from spindle import settings
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.policy import Blocklist
from spindle.queue_store import QueueStore

FIRST = {'title': '???', 'artist': '!!!', 'provider': 'apple_music', 'track_id': 'song-1'}
SECOND = {'title': '...', 'artist': '!!!', 'provider': 'apple_music', 'track_id': 'song-2'}


# A name with no letters or digits has no comparable form, so such a song is blocked by its ID alone.

def test_a_song_blocked_by_its_id_alone_is_still_blocked_after_a_restart(tmp_path):
    Blocklist(tmp_path).add('song', '', **FIRST)
    again = Blocklist(tmp_path)
    assert again.link_match('apple_music', 'song-1') is not None
    again.add('artist', 'Paper Comets')                 # and the next save keeps it in the file
    assert Blocklist(tmp_path).link_match('apple_music', 'song-1') is not None


def test_two_songs_blocked_by_id_are_told_apart_when_one_is_removed_or_changed(tmp_path):
    blocklist = Blocklist(tmp_path)
    blocklist.add('song', '', **FIRST)
    second, _ = blocklist.add('song', '', **SECOND)
    blocklist.edit('song', second.key, reason='too loud')
    assert [r.reason for r in blocklist.rules('song')] == ['', 'too loud']
    assert blocklist.remove('song', second.key).track_id == 'song-2'
    assert blocklist.link_match('apple_music', 'song-1') is not None
    assert blocklist.link_match('apple_music', 'song-2') is None


def test_a_rule_saved_without_a_name_by_an_earlier_version_is_read(tmp_path):
    (tmp_path / 'blocklist.json').write_text(
        '{"version": 1, "rules": [{"kind": "song", "key": "", "label": "x", "provider": "apple_music",'
        ' "track_id": "song-1"}, {"kind": "song", "key": "", "label": "nothing to match"}]}', encoding='utf-8')
    rules = Blocklist(tmp_path).rules()
    assert [r.track_id for r in rules] == ['song-1'] and rules[0].key


def test_a_moderator_can_unblock_a_song_blocked_by_its_id_alone(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    engine = CommandEngine(store, object(), settings.Settings(), )
    engine.policy = Blocklist(tmp_path)
    engine.set_current(Track('???', '!!!', '', playing=True, track_id='song-1'))
    try:
        assert 'Blocked' in engine.handle('m', 'mod', '!block song', is_moderator=True)
        assert 'Unblocked' in engine.handle('m', 'mod', '!unblock song ??? - !!!', is_moderator=True)
        assert engine.policy.rules() == []
        assert 'not on the blocklist' in engine.handle('m', 'mod', '!unblock song ??? - !!!', is_moderator=True)
    finally:
        store.close()


def test_saving_settings_into_a_folder_that_refuses_files_is_an_answer_not_a_loop(tmp_path, monkeypatch):
    # tempfile.mkstemp takes a refusal for a name clash on Windows and tries two billion times.
    tries = []

    def refused(*args, **kwargs):
        tries.append(args)
        if len(tries) > 5:
            raise SystemExit('still trying')
        raise PermissionError(13, 'Permission denied')
    monkeypatch.setattr(os, 'open', refused)
    with pytest.raises(PermissionError):
        settings.write_atomically(tmp_path / 'settings.json', '{}')
    assert len(tries) == 1


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows permissions')
def test_saving_settings_without_write_permission_on_this_pc(tmp_path):
    folder = tmp_path / 'profile'
    folder.mkdir()
    who = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    subprocess.run(['icacls', str(folder), '/deny', f'{who}:(WD)'], check=True, capture_output=True)
    try:
        code = ('import sys; from spindle.settings import write_atomically\n'
                'try: write_atomically(sys.argv[1], "{}")\nexcept PermissionError: print("refused")')
        done = subprocess.run([sys.executable, '-c', code, str(folder / 'settings.json')], capture_output=True,
                              text=True, timeout=20)
        assert done.stdout.strip() == 'refused'
    finally:
        subprocess.run(['icacls', str(folder), '/remove:d', who], check=True, capture_output=True)


def test_a_finished_request_shows_when_it_finished_not_when_it_was_asked_for():
    from types import SimpleNamespace
    from spindle.gui import data
    row = SimpleNamespace(id=1, title='A', artist='B', album='', url='', track_id='1', duration_ms=1, viewer_name='v',
                          viewer_id='v', status='played', delivery_phase='verified', last_reason='', observation='',
                          provider='apple_music', created_at='2026-12-23T20:50:00+00:00',
                          updated_at='2026-12-23T21:07:00+00:00')
    view = data.past_view(row)
    assert (view.created, view.settled) == (data.local_time(row.created_at), data.local_time(row.updated_at))
    assert view.settled != view.created
    row.updated_at = ''                         # an old row that never recorded it: no time is claimed
    assert data.past_view(row).settled == ''


def test_small_players_say_why_a_waiting_request_is_not_next():
    from types import SimpleNamespace
    from spindle.gui.modes import nothing_next

    def says(*keys):
        return nothing_next(SimpleNamespace(request_views=lambda: [SimpleNamespace(key=k) for k in keys]))
    assert says() == 'No requests waiting'
    assert says('off', 'off', 'look') == '2 waiting, sending paused'
    assert says('held') == '1 held for the other service'
    assert says('look') == '1 needs a look'
    assert says('look', 'look') == '2 need a look'
