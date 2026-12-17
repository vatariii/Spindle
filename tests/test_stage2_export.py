"""Stage 2: local file export for OBS text sources and other local apps (spindle.local_export).

Invented songs and viewers only. Most tests drive the exporter without its thread (run_pending)
and with a fake clock, so every step is deterministic; the atomic-replacement test uses the real
writer thread against a reader thread. Nothing reaches the network.
"""
import errno
import json
import os
import shutil
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from spindle import local_export as le
from spindle.local_export import (CHILD_FOLDER, MANIFEST, NOW_PLAYING, QUEUE, REQUESTER, STATE, ExportConfig,
                                  LocalExport, build_state, folder_problem)
from spindle.models import Track

SONG = Track('Harbour Lights', 'Wren Calloway', 'Quiet Pier', 201000, '9001', playing=True,
             url='https://music.apple.com/us/song/x/9001')
DETAILS = {'key': ('Harbour Lights', 'Wren Calloway', 'Quiet Pier'), 'position_ms': 30000, 'duration_ms': 201000,
           'updated': None, 'playing': True, 'thumbnail': b'\x89PNGnot-an-image'}
VIEWER = SimpleNamespace(kind='viewer', who='@tidewatcher', detail='Requested in Twitch chat at 20:14')
NOBODY = SimpleNamespace(kind='none', who='', detail='')


def view(title, artist='Some Artist', key='line', viewer='tidewatcher', provider='apple_music', **extra):
    return SimpleNamespace(key=key, title=title, artist=artist, who='@' + viewer if viewer else '', viewer=viewer,
                           provider=provider, **extra)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Wall:
    def __init__(self):
        self.now = datetime(2026, 12, 16, 20, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def chosen(tmp_path):
    folder = tmp_path / 'stream files'
    folder.mkdir()
    return folder


@pytest.fixture
def ex():
    clock, wall = Clock(), Wall()
    export = LocalExport(threaded=False, clock=clock, wall=wall, sleep=lambda s: None,
                         private_dirs=(os.environ['LOCALAPPDATA'],))
    export.clock, export.wall = clock, wall
    return export


def on(folder, **choices):
    return ExportConfig(enabled=True, folder=str(folder), rights_confirmed=True, **choices)


def publish(export, track=SONG, details=DETAILS, requests=(), attribution=VIEWER, provider='apple_music'):
    generation = export.generation
    state = build_state(provider=provider, track=track, details=details, requests=list(requests),
                        attribution=attribution, config=export.config, now=time.time())
    return export.publish(state, generation)


def out(folder):
    return Path(folder) / CHILD_FOLDER


def read(folder, name):
    return (out(folder) / name).read_text(encoding='utf-8')


def state_of(folder):
    return json.loads(read(folder, STATE))


def every_byte(folder):
    """Every byte of every file under the chosen folder (manifest and leftovers included)."""
    blob = b''
    for root, _dirs, files in os.walk(folder):
        for name in files:
            blob += Path(root, name).read_bytes() + b'\0' + name.encode('utf-8') + b'\0'
    return blob


def temps(folder):
    return [n for n in os.listdir(out(folder)) if n.endswith('.tmp')] if out(folder).exists() else []


# --------------------------------------------------------------------------- defaults and privacy

def test_export_is_off_by_default_and_writes_nothing(ex, chosen):
    from spindle.gui.prefs import UiPrefs
    prefs = UiPrefs()
    config = ExportConfig.from_prefs(prefs)
    assert not config.enabled and not config.rights_confirmed and not config.requesters and config.folder == ''
    assert not publish(ex)                        # off: nothing is even queued
    ex.configure(replace(config, folder=str(chosen)))
    assert not publish(ex)
    ex.run_pending()
    assert not out(chosen).exists() and ex.writes == {}


def test_export_preferences_load_safely(tmp_path):
    from spindle.gui.prefs import UiPrefs
    (tmp_path / 'ui.json').write_text(json.dumps({'export_enabled': 'yes', 'export_queue_lines': 900,
                                                  'export_requesters': 1, 'export_folder': 7}), encoding='utf-8')
    prefs = UiPrefs.load(tmp_path)
    assert prefs.export_enabled is False and prefs.export_requesters is False
    assert prefs.export_queue_lines == 25 and prefs.export_folder == ''


def test_viewer_names_are_off_by_default_and_opt_in_on_their_own(ex, chosen):
    ex.configure(on(chosen, album=True, progress=True))
    publish(ex, requests=[view('Copper Rain', viewer='tidewatcher')])
    ex.run_pending()
    assert b'tidewatcher' not in every_byte(chosen)
    assert not (out(chosen) / REQUESTER).exists()
    state = state_of(chosen)
    assert state['now_playing']['requester'] is None and state['queue'][0]['requester'] is None
    assert state['now_playing']['is_request'] is True

    ex.configure(replace(ex.config, requesters=True))
    publish(ex, requests=[view('Copper Rain', viewer='tidewatcher')])
    ex.run_pending()
    assert read(chosen, REQUESTER) == 'tidewatcher'
    assert 'requested by tidewatcher' in read(chosen, QUEUE)
    assert state_of(chosen)['queue'][0]['requester'] == 'tidewatcher'

    # Turned off again: the exporter itself takes the names out, before the window publishes again.
    ex.configure(replace(ex.config, requesters=False))
    ex.run_pending()
    assert b'tidewatcher' not in every_byte(chosen)
    assert not (out(chosen) / REQUESTER).exists()


def test_no_ids_links_paths_tokens_or_images_in_any_file(ex, chosen, monkeypatch):
    private = os.environ['LOCALAPPDATA']
    song = Track('Night Ferry', 'Odile Brandt', 'Lantern Coast', 180000, 'TRACKID-SENTINEL-77',
                 url='https://music.apple.com/us/song/URL-SENTINEL', playing=True)
    details = dict(DETAILS, key=('Night Ferry', 'Odile Brandt', 'Lantern Coast'),
                   thumbnail=b'THUMB-SENTINEL', album_artist='ALBUMARTIST-SENTINEL')
    rows = [view('Copper Rain', viewer='viewer_one', track_id='TRACKID-SENTINEL-88',
                 url='https://music.apple.com/URL-SENTINEL-2', art_key='ARTKEY-SENTINEL',
                 artwork_id='ARTWORK-SENTINEL', detail=f'{private}\\requests.db token=TOKEN-SENTINEL',
                 viewer_id='VIEWERID-SENTINEL', label='LABEL-SENTINEL', status='pending', phase='',
                 expect=('pending', ''), created='20:14')]
    attribution = SimpleNamespace(kind='viewer', who='@viewer_one', detail='DETAIL-SENTINEL')
    ex.configure(on(chosen, album=True, progress=True, requesters=True))
    publish(ex, track=song, details=details, requests=rows, attribution=attribution)
    ex.run_pending()
    blob = every_byte(chosen)
    assert b'Night Ferry' in blob and b'viewer_one' in blob          # what was chosen is there
    for sentinel in ('SENTINEL', 'http', 'music.apple.com', private, 'Users', 'requests.db', 'PNG',
                     '9001', 'apple.com'):
        assert sentinel.encode('utf-8') not in blob, sentinel
    assert not temps(chosen)


def test_queue_is_bounded_and_text_is_capped_and_cleaned(ex, chosen):
    long_title = 'Spiral ' * 100                                        # 700 characters
    nasty = 'Line one\nLine two\t‮evil‬\x00\x07 end'
    rows = [view(long_title if n == 0 else (nasty if n == 1 else f'Song {n}'), artist='A' * 500,
                 viewer='v' * 300) for n in range(40)]
    ex.configure(on(chosen, requesters=True, queue_lines=3))
    publish(ex, requests=rows)
    ex.run_pending()
    state = state_of(chosen)
    assert len(state['queue']) == 25 and state['queue_total'] == 40
    assert [item['position'] for item in state['queue']] == list(range(1, 26))
    first, second = state['queue'][0], state['queue'][1]
    assert len(first['title']) == le.MAX_TITLE and first['title'].endswith('…')
    assert len(first['artist']) == le.MAX_ARTIST and len(first['requester']) == le.MAX_REQUESTER
    assert second['title'] == 'Line one Line two evil end'
    text = read(chosen, QUEUE)
    assert len(text.split('\n')) == 3
    for character in '\t‮‬\x00\x07':
        assert character not in text and character not in read(chosen, STATE)


def test_state_json_shape_follows_the_documented_contract(ex, chosen):
    ex.configure(on(chosen, album=True, progress=True))
    publish(ex, requests=[view('Copper Rain'), view('Set Aside', key='look'), view('Sent', key='next'),
                          view('Held elsewhere', key='held')])
    ex.run_pending()
    state = state_of(chosen)
    assert list(state) == ['schema_version', 'revision', 'generation', 'started_at', 'generated_at',
                           'heartbeat_seconds', 'status', 'suspended_reason', 'provider', 'playing', 'now_playing',
                           'queue_total', 'queue']
    assert state['schema_version'] == 1 and state['revision'] == 1 and state['status'] == 'playing'
    assert state['provider'] == 'apple_music' and state['playing'] is True
    assert state['generated_at'] == '2026-12-16T20:00:00.000Z' and state['started_at'].endswith('Z')
    assert list(state['now_playing']) == ['title', 'artist', 'album', 'duration_ms', 'position_ms', 'is_request',
                                          'requester']
    assert state['now_playing']['duration_ms'] == 201000 and state['now_playing']['position_ms'] == 30000
    assert [(q['title'], q['status']) for q in state['queue']] == [
        ('Copper Rain', 'waiting'), ('Set Aside', 'needs_attention'), ('Sent', 'confirmed')]
    assert list(state['queue'][0]) == ['position', 'title', 'artist', 'status', 'requester']
    assert read(chosen, NOW_PLAYING) == 'Harbour Lights — Wren Calloway'
    assert read(chosen, QUEUE) == '1. Copper Rain — Some Artist\n2. Sent — Some Artist'   # needs_attention left out
    manifest = json.loads(read(chosen, MANIFEST))
    assert manifest['app'] == 'Spindle' and sorted(manifest['files']) == [NOW_PLAYING, QUEUE, STATE]
    raw = (out(chosen) / STATE).read_bytes()
    assert not raw.startswith(b'\xef\xbb\xbf') and 'Harbour Lights'.encode('utf-8') in raw


def test_unchosen_fields_are_explicit_nulls(ex, chosen):
    ex.configure(on(chosen, queue=False))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    state = state_of(chosen)
    assert state['now_playing']['album'] is None and state['now_playing']['position_ms'] is None
    assert state['queue'] is None and state['queue_total'] is None
    assert not (out(chosen) / QUEUE).exists()


# --------------------------------------------------------------------------- the rights confirmation and samples

def test_without_the_rights_confirmation_no_real_data_is_written(ex, chosen):
    ex.configure(replace(on(chosen), rights_confirmed=False))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    state = state_of(chosen)
    assert state['status'] == 'suspended' and state['suspended_reason'] == 'permission_not_confirmed'
    assert state['now_playing'] is None and state['provider'] is None
    assert b'Harbour' not in every_byte(chosen) and b'Copper' not in every_byte(chosen)
    assert read(chosen, NOW_PLAYING) == '' and read(chosen, QUEUE) == ''


def test_withdrawing_the_confirmation_blanks_the_files_at_once(ex, chosen):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    assert 'Harbour' in read(chosen, NOW_PLAYING)
    ex.configure(replace(ex.config, rights_confirmed=False))      # no publish from the window needed
    ex.run_pending()
    assert read(chosen, NOW_PLAYING) == '' and b'Harbour' not in every_byte(chosen)


def test_sample_is_written_only_on_click_and_is_invented(ex, chosen):
    ex.configure(ExportConfig(folder=str(chosen)))               # export off, rights not confirmed
    ex.run_pending()
    assert not out(chosen).exists()
    assert ex.write_sample() == ''
    ex.run_pending()
    state = state_of(chosen)
    assert state['status'] == 'sample' and state['provider'] is None
    assert state['now_playing']['title'] == le.SAMPLE_NOW['title']
    assert read(chosen, NOW_PLAYING) == f'{le.SAMPLE_NOW["title"]} — {le.SAMPLE_NOW["artist"]}'
    assert ex.status().note.startswith('Sample written')
    ex.remove_files()
    ex.run_pending()
    assert not out(chosen).exists() and os.path.isdir(chosen)


def test_sample_needs_a_usable_folder(ex):
    assert 'Choose a folder' in ex.write_sample()


# --------------------------------------------------------------------------- writes

def test_reader_never_sees_a_partial_file_and_no_temporary_file_is_left(chosen):
    export = LocalExport(private_dirs=(os.environ['LOCALAPPDATA'],))
    export.configure(on(chosen, progress=True, queue_lines=25))
    titles = [f'Tide {n:03d} ' + 'x' * (n % 50) for n in range(150)]
    seen, bad, stop = [], [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                raw = (out(chosen) / STATE).read_bytes()
                text = (out(chosen) / NOW_PLAYING).read_text(encoding='utf-8')
            except OSError:
                continue                      # being swapped this instant: a reader tries again
            try:
                state = json.loads(raw)
                assert state['schema_version'] == 1
                seen.append(state['revision'])
            except Exception as exc:          # half a file would land here
                bad.append(repr(exc))
            if text and not any(text == f'{t.strip()} — Wren Calloway' for t in titles):
                bad.append(text)
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        for title in titles:
            song = Track(title, 'Wren Calloway', 'Quiet Pier', 201000, '1', playing=True)
            publish(export, track=song, details=None, requests=[view(title)])
            time.sleep(0.002)
        def last_title():
            try:                              # this thread reads too: it may meet a swap in progress
                return json.loads((out(chosen) / STATE).read_text(encoding='utf-8'))['now_playing']['title']
            except OSError:
                return None

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (export.idle() and last_title() == titles[-1].strip()):
            time.sleep(0.01)
    finally:
        stop.set()
        thread.join(5)
        export.shutdown()
    assert not bad
    assert len(seen) > 10 and seen == sorted(seen)          # the revision only ever moves forward
    assert state_of(chosen)['status'] == 'stopped'
    assert not temps(chosen)


def test_identical_pictures_are_written_once(ex, chosen):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    writes = dict(ex.writes)
    publish(ex)
    publish(ex)
    ex.run_pending()
    assert ex.writes == writes and state_of(chosen)['revision'] == 1


def test_position_updates_are_capped_to_one_a_second(ex, chosen):
    ex.configure(on(chosen, progress=True))

    def at(position, playing=True):
        state = build_state(provider='apple_music', track=SONG, details=dict(DETAILS, position_ms=position,
                                                                             playing=playing),
                            requests=[], attribution=NOBODY, config=ex.config)
        ex.publish(state, ex.generation)
        ex.run_pending()
    at(1000)
    assert ex.writes[STATE] == 1
    for step in range(1, 10):                     # ten updates within one second
        ex.clock.advance(0.1)
        at(1000 + step * 100)
    assert ex.writes[STATE] == 1                  # held back, and replaced by each newer position
    ex.clock.advance(0.1)
    ex.run_pending()
    assert ex.writes[STATE] == 2 and state_of(chosen)['now_playing']['position_ms'] == 1900
    assert ex.writes[NOW_PLAYING] == 1            # the text file does not carry the position
    ex.clock.advance(0.2)
    at(2100, playing=False)                       # a real change goes out at once
    assert ex.writes[STATE] == 3 and state_of(chosen)['status'] == 'paused'


def test_no_position_updates_without_the_progress_choice(ex, chosen):
    ex.configure(on(chosen))
    for position in (1000, 2000, 3000):
        ex.clock.advance(1.5)
        state = build_state(provider='apple_music', track=SONG, details=dict(DETAILS, position_ms=position),
                            requests=[], attribution=NOBODY, config=ex.config)
        ex.publish(state, ex.generation)
        ex.run_pending()
    assert ex.writes[STATE] == 1


def test_heartbeat_marks_the_files_as_current(ex, chosen):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    first = state_of(chosen)
    ex.clock.advance(le.HEARTBEAT_SECONDS - 1)
    ex.run_pending()
    assert ex.writes[STATE] == 1
    ex.clock.advance(2)
    ex.wall.advance(31)
    ex.run_pending()
    second = state_of(chosen)
    assert ex.writes[STATE] == 2 and ex.writes[NOW_PLAYING] == 1
    assert second['revision'] == first['revision'] + 1 and second['generated_at'] > first['generated_at']
    assert second['now_playing'] == first['now_playing']


# --------------------------------------------------------------------------- generations and races

def test_a_picture_built_before_a_switch_is_dropped(ex, chosen):
    ex.configure(on(chosen))
    generation = ex.generation
    state = build_state(provider='apple_music', track=SONG, details=DETAILS, requests=[], attribution=NOBODY,
                        config=ex.config)
    ex.invalidate()                                # a switch committed after the picture was built
    assert not ex.publish(state, generation)
    ex.run_pending()
    assert b'Harbour' not in every_byte(chosen)
    assert state_of(chosen)['status'] == 'suspended' and ex.dropped_stale >= 1


def test_a_switch_at_the_commit_boundary_drops_the_write(ex, chosen):
    ex.configure(on(chosen))
    publish(ex, track=Track('Old Song', 'Old Artist', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    switched = []

    def switch_now(name, generation):
        if name == STATE and not switched:
            switched.append(generation)
            ex.set_provider('spotify')             # the switch lands between the temp write and the swap
    ex.before_commit = switch_now
    publish(ex)
    ex.run_pending()
    assert switched
    blob = every_byte(chosen)
    assert b'Harbour' not in blob and b'Old Song' not in blob
    assert state_of(chosen)['suspended_reason'] == 'provider_not_supported'
    assert not temps(chosen) and ex.dropped_stale >= 1


def test_choosing_another_folder_while_a_write_is_in_flight(ex, tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'
    first.mkdir()
    second.mkdir()
    ex.configure(on(first))
    publish(ex, track=Track('Earlier', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    moved = []

    def move(name, generation):
        if not moved:
            moved.append(name)
            ex.configure(replace(ex.config, folder=str(second)))
    ex.before_commit = move
    publish(ex)
    ex.run_pending()
    ex.before_commit = None
    publish(ex)
    ex.run_pending()
    assert not out(first).exists()                 # the old folder's files are removed, the folder kept
    assert first.is_dir()
    assert read(second, NOW_PLAYING) == 'Harbour Lights — Wren Calloway'


# --------------------------------------------------------------------------- other providers

SPOTIFY_SENTINELS = (b'SPOTIFY-TITLE-SENTINEL', b'SPOTIFY-ARTIST-SENTINEL', b'SPOTIFY-QUEUE-SENTINEL',
                     b'SPOTIFY-VIEWER-SENTINEL', b'open.spotify.com')


def spotify_song():
    return Track('SPOTIFY-TITLE-SENTINEL', 'SPOTIFY-ARTIST-SENTINEL', 'SPOTIFY-ALBUM-SENTINEL', 1000,
                 'spotifyid', url='https://open.spotify.com/track/x', playing=True, provider='spotify')


def test_no_spotify_bytes_reach_the_disk(ex, chosen):
    ex.configure(on(chosen, album=True, progress=True, requesters=True))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    assert 'Harbour' in read(chosen, NOW_PLAYING)
    ex.set_provider('spotify')                    # the switch blanks the files at once
    ex.run_pending()
    assert b'Harbour' not in every_byte(chosen) and b'Copper' not in every_byte(chosen)
    spotify_rows = [view('SPOTIFY-QUEUE-SENTINEL', viewer='SPOTIFY-VIEWER-SENTINEL', provider='spotify')]
    spotify_details = {'key': ('SPOTIFY-TITLE-SENTINEL',), 'provider': 'spotify', 'position_ms': 1, 'playing': True}
    # The window asks with the provider it sees; a confused caller could even claim Apple Music.
    for provider in ('spotify', 'apple_music'):
        publish(ex, track=spotify_song(), details=spotify_details, requests=spotify_rows,
                attribution=SimpleNamespace(kind='viewer', who='@SPOTIFY-VIEWER-SENTINEL'), provider=provider)
        ex.run_pending()
    raw_state = {'status': 'playing', 'provider': 'apple_music', 'playing': True,
                 'now_playing': {'title': 'SPOTIFY-TITLE-SENTINEL', 'artist': 'SPOTIFY-ARTIST-SENTINEL'},
                 'queue': [{'title': 'SPOTIFY-QUEUE-SENTINEL', 'status': 'waiting'}]}
    ex.publish(raw_state, ex.generation)          # handed straight to the exporter while Spotify is active
    ex.run_pending()
    blob = every_byte(chosen)
    for sentinel in SPOTIFY_SENTINELS:
        assert sentinel not in blob, sentinel
    state = state_of(chosen)
    assert state['status'] == 'suspended' and state['provider'] is None and state['now_playing'] is None
    assert read(chosen, NOW_PLAYING) == '' and read(chosen, QUEUE) == '' and read(chosen, REQUESTER) == ''


def test_apple_export_leaves_out_other_providers_items(ex, chosen):
    ex.configure(on(chosen, requesters=True))
    rows = [view('Copper Rain'), view('SPOTIFY-QUEUE-SENTINEL', viewer='SPOTIFY-VIEWER-SENTINEL',
                                      provider='spotify', key='held')]
    publish(ex, requests=rows)
    publish(ex, track=spotify_song(), requests=rows)   # a late Spotify song while Apple Music is active
    ex.run_pending()
    blob = every_byte(chosen)
    for sentinel in SPOTIFY_SENTINELS:
        assert sentinel not in blob
    assert state_of(chosen)['queue_total'] == 1 and state_of(chosen)['status'] == 'idle'


# --------------------------------------------------------------------------- errors

def test_permission_denied_is_reported_and_retried(ex, chosen, monkeypatch):
    ex.configure(on(chosen))
    real = le.tempfile.mkstemp

    def refuse(*args, **kwargs):
        raise PermissionError(errno.EACCES, 'Access is denied')
    monkeypatch.setattr(le.tempfile, 'mkstemp', refuse)
    publish(ex)
    ex.run_pending()
    assert 'refused access' in ex.status().last_error
    assert not ex.idle()                           # a retry is waiting
    monkeypatch.setattr(le.tempfile, 'mkstemp', real)
    ex.clock.advance(le.RETRY_DELAYS[0])
    ex.run_pending()
    assert ex.status().last_error == '' and 'Harbour' in read(chosen, NOW_PLAYING)


def test_disk_full_leaves_the_old_file_and_no_temporary_file(ex, chosen, monkeypatch):
    ex.configure(on(chosen))
    publish(ex, track=Track('First Song', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()

    def full(fd):
        raise OSError(errno.ENOSPC, 'No space left on device')
    monkeypatch.setattr(le.os, 'fsync', full)
    publish(ex)
    ex.run_pending()
    monkeypatch.undo()
    assert 'disk is full' in ex.status().last_error
    assert state_of(chosen)['now_playing']['title'] == 'First Song'
    assert not temps(chosen)


def test_a_removed_folder_is_reported_and_never_recreated(ex, chosen):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    shutil.rmtree(chosen)
    publish(ex, track=Track('Another', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    assert 'no longer there' in ex.status().last_error
    assert not chosen.exists()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows file sharing rules')
def test_a_file_held_open_by_another_program(ex, chosen):
    ex.configure(on(chosen))
    publish(ex, track=Track('First Song', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    with open(out(chosen) / NOW_PLAYING, 'rb'):    # held without delete sharing, as some readers do
        publish(ex)
        ex.run_pending()
        assert 'open in another program' in ex.status().last_error
        assert state_of(chosen)['now_playing']['title'] == 'Harbour Lights'   # state.json went first
    assert not temps(chosen)
    ex.clock.advance(le.RETRY_DELAYS[0])
    ex.run_pending()
    assert ex.status().last_error == '' and read(chosen, NOW_PLAYING) == 'Harbour Lights — Wren Calloway'


# --------------------------------------------------------------------------- ownership and links

def test_turning_export_off_removes_only_spindles_files(ex, chosen):
    (chosen / NOW_PLAYING).write_text('the streamer\'s own file', encoding='utf-8')
    (chosen / 'overlay.html').write_text('<p>mine</p>', encoding='utf-8')
    ex.configure(on(chosen, requesters=True))
    publish(ex)
    ex.run_pending()
    (out(chosen) / 'notes.txt').write_text('dropped in later', encoding='utf-8')
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert sorted(os.listdir(out(chosen))) == ['notes.txt']       # kept: it holds a file of the streamer's
    assert (chosen / NOW_PLAYING).read_text(encoding='utf-8') == 'the streamer\'s own file'
    assert (chosen / 'overlay.html').exists()
    assert 'kept' in ex.status().note and ex.status().cleanup_error == ''
    (out(chosen) / 'notes.txt').unlink()
    ex.configure(replace(ex.config, enabled=True))
    publish(ex)
    ex.run_pending()
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert not out(chosen).exists()                # empty and Spindle's: removed


def test_a_folder_spindle_did_not_make_is_not_used(ex, chosen):
    out(chosen).mkdir()
    (out(chosen) / NOW_PLAYING).write_text('someone else', encoding='utf-8')
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    assert 'did not make it' in ex.status().last_error
    assert sorted(os.listdir(out(chosen))) == [NOW_PLAYING]
    assert read(chosen, NOW_PLAYING) == 'someone else'
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert read(chosen, NOW_PLAYING) == 'someone else'       # never removed either


def test_an_unlisted_file_with_a_spindle_name_is_never_overwritten(ex, chosen):
    ex.configure(on(chosen, queue=False))
    publish(ex)
    ex.run_pending()
    (out(chosen) / QUEUE).write_text('my own queue', encoding='utf-8')
    ex.configure(replace(ex.config, queue=True))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    assert 'not written by Spindle' in ex.status().last_error
    assert read(chosen, QUEUE) == 'my own queue'
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert read(chosen, QUEUE) == 'my own queue'


def _junction(link: Path, target: Path):
    if sys.platform != 'win32':
        os.symlink(target, link, target_is_directory=True)
        return
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def test_a_junction_as_the_chosen_folder_is_refused(ex, tmp_path):
    target = tmp_path / 'real'
    target.mkdir()
    link = tmp_path / 'linked'
    _junction(link, target)
    assert 'link or junction' in folder_problem(str(link))
    assert 'link or junction' in folder_problem(str(link / 'inner'))  # anything through it too
    ex.configure(on(link))
    publish(ex)
    ex.run_pending()
    assert os.listdir(target) == [] and 'link or junction' in ex.status().last_error


def test_a_junction_as_the_export_folder_is_refused(ex, chosen, tmp_path):
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    _junction(out(chosen), elsewhere)
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    assert os.listdir(elsewhere) == [] and 'link or not a folder' in ex.status().last_error


def test_a_linked_file_is_never_replaced(ex, chosen, tmp_path):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    precious = tmp_path / 'precious.txt'
    precious.write_text('keep me', encoding='utf-8')
    os.remove(out(chosen) / NOW_PLAYING)
    try:
        os.symlink(precious, out(chosen) / NOW_PLAYING)
    except (OSError, NotImplementedError):
        pytest.skip('creating a file link needs Developer Mode or administrator rights here')
    publish(ex, track=Track('Another', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    assert 'link or a folder' in ex.status().last_error
    assert precious.read_text(encoding='utf-8') == 'keep me' and os.path.islink(out(chosen) / NOW_PLAYING)


def test_a_junction_in_place_of_an_export_file_is_left_alone(ex, chosen, tmp_path):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / 'keep.txt').write_text('keep me', encoding='utf-8')
    os.remove(out(chosen) / NOW_PLAYING)
    _junction(out(chosen) / NOW_PLAYING, elsewhere)
    publish(ex, track=Track('Another', 'Someone', '', 1, '1', playing=True), details=None)
    ex.run_pending()
    assert 'link or a folder' in ex.status().last_error
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert 'left alone' in ex.status().cleanup_error
    assert (elsewhere / 'keep.txt').read_text(encoding='utf-8') == 'keep me'
    assert sorted(os.listdir(elsewhere)) == ['keep.txt']


def test_reparse_points_are_recognised_from_their_attributes(monkeypatch):
    fake = SimpleNamespace(st_mode=0o040777, st_file_attributes=0x400)
    assert le._is_link(fake)
    assert not le._is_link(SimpleNamespace(st_mode=0o040777, st_file_attributes=0x10))


def test_folder_rules(tmp_path):
    assert 'Choose a folder' in folder_problem('')
    assert 'complete folder' in folder_problem('relative\\folder')
    assert 'Network' in folder_problem('\\\\server\\share\\obs')
    assert 'no longer there' in folder_problem(str(tmp_path / 'missing'))
    private = tmp_path / 'Spindle'
    (private / 'inner').mkdir(parents=True)
    assert "Spindle's own data" in folder_problem(str(private / 'inner'), private_dirs=(str(private),))
    a_file = tmp_path / 'file.txt'
    a_file.write_text('x', encoding='utf-8')
    assert 'not a folder' in folder_problem(str(a_file))
    assert folder_problem(str(tmp_path)) == ''


def test_leftover_temporary_files_of_spindle_are_cleared_others_kept(ex, chosen):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    (out(chosen) / '.spindle-crashed123.tmp').write_bytes(b'half')
    (out(chosen) / 'other.tmp').write_bytes(b'not ours')
    fresh = LocalExport(threaded=False, sleep=lambda s: None)       # Spindle started again
    fresh.configure(ex.config)
    publish(fresh)
    fresh.run_pending()
    names = os.listdir(out(chosen))
    assert '.spindle-crashed123.tmp' not in names and 'other.tmp' in names


# --------------------------------------------------------------------------- lifecycle

def test_closing_blanks_the_files_with_status_stopped(ex, chosen):
    ex.configure(on(chosen, requesters=True))
    publish(ex)
    ex.run_pending()
    ex.shutdown()
    state = state_of(chosen)
    assert state['status'] == 'stopped' and state['now_playing'] is None
    assert read(chosen, NOW_PLAYING) == '' and read(chosen, REQUESTER) == ''
    assert b'Harbour' not in every_byte(chosen) and not temps(chosen)


def test_blanking_failure_is_reported(ex, chosen, monkeypatch):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()

    def refuse(*args, **kwargs):
        raise PermissionError(errno.EACCES, 'Access is denied')
    monkeypatch.setattr(le.tempfile, 'mkstemp', refuse)
    ex.set_provider('spotify')
    ex.run_pending()
    assert 'Could not blank' in ex.status().cleanup_error


def test_cleanup_failure_is_reported(ex, chosen, monkeypatch):
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    real_remove = os.remove

    def refuse(path, *a, **k):
        if str(path).endswith(STATE):
            raise PermissionError(errno.EACCES, 'Access is denied')
        return real_remove(path, *a, **k)
    monkeypatch.setattr(le.os, 'remove', refuse)
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    monkeypatch.undo()
    assert 'Could not remove the export files' in ex.status().cleanup_error
    assert (out(chosen) / STATE).exists() and (out(chosen) / MANIFEST).exists()   # the list stays with it


# --------------------------------------------------------------------------- the window

def wait_for(app, condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def _close(window):
    for child in (window.mini_window, window.micro_window, window.listen_window):
        if child is not None:
            child.close()
    window.session.shutdown()
    window.thumbs.stop()
    if window.tray is not None:
        window.tray.hide()
    window.hide()


class _NoLookups:
    def request(self, *a):
        pass

    def forget(self):
        pass

    def stop(self, timeout=0):
        pass


@pytest.fixture
def world(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    tools = Path(__file__).resolve().parents[1] / 'tools'
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import preview_sim
    w = preview_sim.build_preview(tmp_path)
    w.window.session._ensure_resolver = lambda: _NoLookups()
    w.window.resize(1280, 800)
    w.window.show()
    qapp.processEvents()
    yield w
    w.window.export_feed.shutdown()
    _close(w.window)
    w.store.close()


def test_settings_offer_local_integrations_off_by_default(world, qapp):
    win = world.window
    page = win.settings_page
    assert 'export' in page.groups and page.nav_buttons['export'].text().strip() == 'Local integrations'
    section = page.export_section
    assert not section.enabled.isChecked() and not section.rights.isChecked()
    assert not section.fields['export_requesters'].isChecked()
    for widget in (section.enabled, section.rights, section.lines, section.choose_button, section.copy_button,
                   section.open_button, section.sample_button, section.remove_button, section.reset_button,
                   *section.fields.values()):
        assert widget.accessibleName()
    assert section.state.text() == 'Off. Nothing is written.'
    words = ' '.join(row.search_text for row in page.groups['export'].rows)
    assert 'broadcast' in words and 'obs' in words and 'apple music only' in words


def test_the_window_exports_apple_music_and_blanks_on_a_switch(world, qapp, tmp_path, monkeypatch):
    import preview_sim
    preview_sim.apply_scenario(world, 'apple')
    win = world.window
    chosen = tmp_path / 'obs'
    chosen.mkdir()
    section = win.settings_page.export_section
    from spindle.gui import export_settings
    monkeypatch.setattr(export_settings.QFileDialog, 'getExistingDirectory',
                        staticmethod(lambda *a, **k: str(chosen)))
    section.choose_folder()
    section.rights.setChecked(True)
    section.fields['export_requesters'].setChecked(False)
    section.enabled.setChecked(True)
    assert win.prefs.export_enabled and win.prefs.export_folder == str(chosen)
    win.update_track(Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '101', playing=True))
    assert wait_for(qapp, lambda: (out(chosen) / NOW_PLAYING).exists()
                    and read(chosen, NOW_PLAYING) == 'Saltwater Hymn — Mira Okafor')
    # The switch: the files go blank, and a song of the other provider never reaches them.
    win.switch_provider(world.synthetic_session)
    other = world.synthetic_session.name
    win.on_media(Track('SPOTIFY-TITLE-SENTINEL', 'SPOTIFY-ARTIST-SENTINEL', '', 1000, 'x', playing=True,
                       provider=other), session=world.synthetic_session)
    assert wait_for(qapp, lambda: state_of(chosen)['status'] == 'suspended' and win.export_feed.export.idle())
    qapp.processEvents()
    blob = every_byte(chosen)
    assert b'Saltwater' not in blob
    for sentinel in SPOTIFY_SENTINELS:
        assert sentinel not in blob
    assert 'Apple Music only' in section.state.text() or not section.state.isVisible()
    # Back to Apple Music: the files fill again. Closing blanks them with status "stopped".
    win.switch_provider(world.apple_session)
    win.update_track(Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '101', playing=True))
    assert wait_for(qapp, lambda: read(chosen, NOW_PLAYING) == 'Saltwater Hymn — Mira Okafor')
    win.export_feed.shutdown()
    assert state_of(chosen)['status'] == 'stopped' and read(chosen, NOW_PLAYING) == ''


def test_reset_turns_export_off_and_removes_the_files(world, qapp, tmp_path, monkeypatch):
    win = world.window
    chosen = tmp_path / 'obs2'
    chosen.mkdir()
    section = win.settings_page.export_section
    win.prefs.export_folder = str(chosen)
    win.export_feed.apply_prefs()
    assert section.feed.export.folder() == out(chosen)
    section.write_sample()
    assert wait_for(qapp, lambda: (out(chosen) / STATE).exists() and state_of(chosen)['status'] == 'sample')
    monkeypatch.setattr(win, 'confirm', lambda *a, **k: True)
    section.reset()
    assert wait_for(qapp, lambda: not out(chosen).exists())
    assert win.prefs.export_folder == '' and not win.prefs.export_enabled and chosen.is_dir()
