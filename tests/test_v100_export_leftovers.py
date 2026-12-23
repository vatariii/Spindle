"""1.0.0: what local export leaves behind when a file is held (spindle.local_export, its Settings group).

Invented songs and viewers only; the exporter runs without its thread and on a fake clock.
"""
import errno
import json
import os
import shutil
from contextlib import contextmanager
from dataclasses import replace

import pytest

from spindle import local_export as le
from spindle.local_export import MANIFEST, NOW_PLAYING, QUEUE, REQUESTER, STATE, ExportConfig
from spindle.models import Track
from tests.test_stage2_export import (chosen, every_byte, ex, on, out, publish, read,  # noqa: F401
                                      state_of, view, wait_for, world)

OTHER = Track('Another Song', 'Someone', '', 1, '2', playing=True)


@contextmanager
def held(*paths):
    """These files are open in another program, which does not share them: no replacing, no removing."""
    keys = {os.path.normcase(str(path)) for path in paths}
    real = {name: getattr(os, name) for name in ('replace', 'remove')}

    def refusing(name):
        def call(*args, **kwargs):
            if os.path.normcase(str(args[-1])) in keys:
                raise PermissionError(errno.EACCES, 'held')
            return real[name](*args, **kwargs)
        return call
    with pytest.MonkeyPatch.context() as patch:
        for name in real:
            patch.setattr(le.os, name, refusing(name))
        yield


@pytest.fixture
def other(tmp_path):
    folder = tmp_path / 'other folder'
    folder.mkdir()
    return folder


def left_in(ex, chosen, *names):  # noqa: F811
    """Export on in ``chosen`` with viewer names, and ``names`` there held from now on."""
    ex.configure(on(chosen, requesters=True))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    return held(*(out(chosen) / name for name in names))


# --------------------------------------------------------------------------- a folder left behind

def test_remove_files_reaches_the_folder_left_behind_and_keeps_the_live_files(ex, chosen, other):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(on(other, requesters=True))
        ex.run_pending()
        said = ex.status().cleanup_error
        assert 'Remove files' in said and str(chosen) in said       # which folder: it is not the one shown
        assert os.listdir(out(chosen)) and read(other, NOW_PLAYING)
        ex.remove_files()                                           # still open there
        ex.run_pending()
        assert ex.status().cleanup_error == said
    revision, generation = state_of(other)['revision'], ex.generation
    ex.remove_files()
    ex.run_pending()
    assert not out(chosen).exists() and ex.status().cleanup_error == '' and not ex.status().left
    # The files in use were not touched, and go on.
    assert read(other, NOW_PLAYING) == 'Harbour Lights — Wren Calloway' and read(other, REQUESTER) == 'tidewatcher'
    assert state_of(other)['revision'] == revision and ex.generation == generation
    ex.clock.advance(le.HEARTBEAT_SECONDS)
    ex.run_pending()
    assert state_of(other)['revision'] == revision + 1
    # Asked again, with nothing left behind, it is about the folder in use, as ever.
    ex.remove_files()
    ex.run_pending()
    assert not out(other).exists()


def test_a_blank_picture_in_the_new_folder_does_not_hide_what_is_left_in_the_old_one(ex, chosen, other):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(on(other, requesters=True))
        ex.run_pending()
        ex.set_provider('spotify')
        ex.run_pending()
        assert state_of(other)['status'] == 'suspended' and str(chosen) in ex.status().cleanup_error
        assert b'tidewatcher' in every_byte(chosen)


def test_a_reset_leaves_a_way_to_remove_the_rest(ex, chosen):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.remove_files()
        ex.configure(ExportConfig())
        ex.run_pending()
        assert ex.status().left == (str(chosen),) and 'Remove files' in ex.status().cleanup_error
    ex.remove_files()
    ex.run_pending()
    assert not out(chosen).exists() and ex.status().cleanup_error == ''


def test_every_folder_left_behind_is_remembered(ex, tmp_path):  # noqa: F811
    folders = [tmp_path / f'folder {n}' for n in range(12)]
    for folder in folders:
        folder.mkdir()
    for folder, following in zip(folders, [on(f) for f in folders[1:]] + [ExportConfig()]):
        ex.configure(on(folder))
        publish(ex)
        ex.run_pending()
        with held(out(folder) / QUEUE):
            ex.configure(following)
            ex.run_pending()
    assert len(ex.status().left) == len(folders)
    ex.remove_files()
    ex.run_pending()
    assert not any(out(folder).exists() for folder in folders) and ex.status().cleanup_error == ''


def test_with_export_off_remove_files_takes_the_sample_and_what_was_left(ex, chosen, other):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(replace(on(other), enabled=False))
        ex.write_sample()
        ex.run_pending()
    assert out(other).exists() and str(chosen) in ex.status().cleanup_error
    ex.remove_files()
    ex.run_pending()
    assert not out(other).exists() and not out(chosen).exists() and ex.status().cleanup_error == ''


# --------------------------------------------------------------------------- the warning ends with its cause

def test_turning_export_on_again_in_the_same_folder_ends_the_warning(ex, chosen):  # noqa: F811
    with left_in(ex, chosen, STATE):
        ex.configure(replace(ex.config, enabled=False))
        ex.run_pending()
        assert 'Remove files' in ex.status().cleanup_error
    ex.configure(replace(ex.config, enabled=True))
    assert ex.status().cleanup_error == ''              # its advice would delete the live files
    ex.run_pending()
    assert ex.status().cleanup_error == '' and state_of(chosen)['status'] == 'playing'


def test_a_sample_written_over_what_was_left_ends_the_warning(ex, chosen):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(replace(ex.config, enabled=False))
        ex.run_pending()
        assert ex.status().cleanup_error
    ex.write_sample()
    ex.run_pending()
    assert ex.status().cleanup_error == '' and b'tidewatcher' not in every_byte(chosen)


@pytest.mark.parametrize('gone', ['the export folder', 'the chosen folder', 'the list of files'])
def test_files_the_streamer_deleted_by_hand_end_the_warning(ex, chosen, gone):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(replace(ex.config, enabled=False))
        ex.run_pending()
    if gone == 'the list of files':
        for name in os.listdir(out(chosen)):
            os.remove(out(chosen) / name)
    else:
        shutil.rmtree(out(chosen) if gone == 'the export folder' else chosen)
    ex.remove_files()
    ex.run_pending()
    assert ex.status().cleanup_error == '' and not ex.status().left


def test_a_blanking_that_failed_is_over_once_the_files_are_live_again(ex, chosen):  # noqa: F811
    with left_in(ex, chosen, NOW_PLAYING):
        ex.set_provider('spotify')
        ex.run_pending()
        assert 'Could not blank' in ex.status().cleanup_error
    ex.set_provider('apple_music')
    publish(ex)
    ex.run_pending()
    assert read(chosen, NOW_PLAYING) and ex.status().cleanup_error == ''


@pytest.mark.parametrize('why', ['its drive is unplugged', 'Windows does not show it'])
def test_a_folder_out_of_sight_is_not_taken_for_a_folder_that_is_gone(ex, chosen, other, why):  # noqa: F811
    with left_in(ex, chosen, REQUESTER):
        ex.configure(on(other, requesters=True))
        ex.run_pending()
    looks, exists, root = os.lstat, os.path.exists, os.path.splitdrive(chosen)[0] + os.sep

    def lstat(path, *a, **k):
        if os.path.normcase(str(path)).startswith(os.path.normcase(str(chosen))):
            raise FileNotFoundError(errno.ENOENT, 'gone') if 'drive' in why else PermissionError(errno.EACCES, 'no')
        return looks(path, *a, **k)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(le.os, 'lstat', lstat)
        if 'drive' in why:
            patch.setattr(le.os.path, 'exists', lambda path: path != root and exists(path))
        ex.remove_files()
        ex.run_pending()
    assert ex.status().left == (str(chosen),) and str(chosen) in ex.status().cleanup_error
    assert 'othing was removed' in ex.status().cleanup_error and state_of(other)['status'] == 'playing'
    ex.remove_files()                                   # in sight again
    ex.run_pending()
    assert not out(chosen).exists() and ex.status().cleanup_error == ''


# --------------------------------------------------------------------------- one held file, and the others

@pytest.mark.parametrize('name', [STATE, NOW_PLAYING, REQUESTER])
def test_viewer_names_turned_off_leave_every_file_that_can_be_written(ex, chosen, name):  # noqa: F811
    with left_in(ex, chosen, name):
        assert 'tidewatcher' in read(chosen, QUEUE)
        ex.configure(replace(ex.config, requesters=False))
        publish(ex, track=OTHER, requests=[view('Copper Rain')])
        ex.run_pending()
        for other_name in set(le.OUTPUT_FILES) - {name}:
            path = out(chosen) / other_name
            assert not path.exists() or b'tidewatcher' not in path.read_bytes(), other_name
        assert 'Copper Rain' in read(chosen, QUEUE)
        assert name in ex.status().last_error and 'tries again' in ex.status().last_error and not ex.idle()
    ex.clock.advance(le.RETRY_DELAYS[-1])
    ex.run_pending()
    assert b'tidewatcher' not in every_byte(chosen) and ex.status().last_error == ''


def test_state_json_still_goes_first(ex, chosen):  # noqa: F811
    order = []
    ex.before_commit = lambda name, _generation: order.append(name)
    ex.configure(on(chosen))
    publish(ex)
    ex.run_pending()
    assert [n for n in order if n in le.OUTPUT_FILES][0] == STATE


def test_a_held_text_file_does_not_stop_the_heartbeat(ex, chosen):  # noqa: F811
    with left_in(ex, chosen, NOW_PLAYING):
        publish(ex, track=OTHER)
        ex.run_pending()
        last = state_of(chosen)['generated_at']
        at = ex.clock.now
        for _ in range(240):                            # two minutes, looked at every half second
            ex.clock.advance(0.5)
            ex.wall.advance(0.5)
            ex.run_pending()
            if state_of(chosen)['generated_at'] != last:
                last, before, at = state_of(chosen)['generated_at'], at, ex.clock.now
                assert at - before <= le.HEARTBEAT_SECONDS + 0.5
        assert ex.clock.now - at <= le.HEARTBEAT_SECONDS
        assert state_of(chosen)['now_playing']['title'] == 'Another Song' and NOW_PLAYING in ex.status().last_error


def test_a_file_that_could_not_be_listed_is_not_listed_with_the_next_one(ex, chosen):  # noqa: F811
    """The list was held for the first new file and free for the second: only what Spindle wrote is on it."""
    ex.configure(on(chosen, now_playing=False, queue=False))
    publish(ex)
    ex.run_pending()
    real, tries = os.replace, []

    def held_at_first(source, target):
        if os.path.basename(target) == MANIFEST:
            tries.append(target)
            if len(tries) <= le.REPLACE_TRIES:
                raise PermissionError(errno.EACCES, 'held')
        return real(source, target)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(le.os, 'replace', held_at_first)
        ex.configure(on(chosen))
        publish(ex, requests=[view('Copper Rain')])
        ex.run_pending()
    assert not (out(chosen) / NOW_PLAYING).exists() and 'Copper Rain' in read(chosen, QUEUE)
    assert sorted(json.loads(read(chosen, MANIFEST))['files']) == [QUEUE, STATE]
    (out(chosen) / NOW_PLAYING).write_text('mine', encoding='utf-8')        # the streamer's own, made meanwhile
    ex.clock.advance(le.RETRY_DELAYS[-1])
    ex.run_pending()
    ex.configure(replace(ex.config, enabled=False))
    ex.run_pending()
    assert read(chosen, NOW_PLAYING) == 'mine'


def test_a_folder_swapped_for_another_is_left_after_the_first_look(ex, chosen, tmp_path):  # noqa: F811
    """Going on after one file fails does not go on in a folder that is no longer Spindle's."""
    ex.configure(on(chosen, requesters=True))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    tried = []

    def swap(name, _generation):
        if not tried:
            os.rename(out(chosen), tmp_path / 'moved')
            shutil.copytree(tmp_path / 'moved', out(chosen))
        tried.append(name)
    ex.before_commit = swap
    publish(ex, track=OTHER, requests=[view('Silver Tide')])
    ex.run_pending()
    assert tried == [STATE] and 'left it alone' in ex.status().last_error


# --------------------------------------------------------------------------- Settings

def test_the_button_reaches_what_a_reset_left_behind(world, qapp, tmp_path, monkeypatch):  # noqa: F811
    win = world.window
    section, folder = win.settings_page.export_section, tmp_path / 'obs3'
    folder.mkdir()
    monkeypatch.setattr(section.state, 'isVisible', lambda: True)       # as if the page were open
    monkeypatch.setattr(win, 'confirm', lambda *a, **k: True)
    export = win.export_feed.export
    export._sleep = lambda seconds: None
    win.prefs.export_folder = str(folder)
    win.export_feed.apply_prefs()
    section.write_sample()
    assert wait_for(qapp, lambda: (out(folder) / QUEUE).exists() and export.idle())
    with held(out(folder) / QUEUE):
        section.reset()
        assert wait_for(qapp, lambda: str(folder) in section.problem.text())
        assert win.prefs.export_folder == ''
        assert section.remove_button.isEnabled()
    section.remove_button.click()
    assert wait_for(qapp, lambda: not out(folder).exists() and not section.remove_button.isEnabled())
    assert section.problem.text() == '' and folder.is_dir()
