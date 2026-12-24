"""1.0.0 four-hour run, memory: work that Spindle repeats all day must not go through pathlib.

pathlib enters every part of every path in Python's table of shared strings (sys.intern). A name nothing else
keeps is forgotten with its path, but its place in the table stays used up, until the table is made anew at
twice the size: 0.94 MB more, for good. Offscreen, in a throwaway folder; nothing reaches the network.
"""
import pathlib
import sys

import pytest

from spindle import local_export as le
from spindle.motion.stills import StillCovers
from tests.test_stage2_export import chosen, ex, on, publish, read, view  # noqa: F401


@pytest.fixture
def entered(monkeypatch):
    """The names pathlib has entered in the table, in order."""
    names = []

    class Sys:
        def __getattr__(self, name):
            return getattr(sys, name)

        def intern(self, text):
            names.append(text)
            return sys.intern(text)
    monkeypatch.setattr(pathlib, 'sys', Sys())
    str(pathlib.PurePath('seen', 'at', 'all'))
    assert names == ['seen', 'at', 'all']       # it does look where pathlib does it
    names.clear()
    return names


def test_a_row_without_a_cover_enters_no_name_each_time_it_is_painted(tmp_path, entered):
    stills = StillCovers(tmp_path)
    assert stills.cached('920001') is None      # the folder's own name is entered once, and kept
    entered.clear()
    for _ in range(3):
        assert stills.cached('920001') is None
        assert stills.wanted(['920001', '920002']) == ['920001', '920002']
    assert not entered


def test_a_cover_on_disk_is_still_found(tmp_path):
    stills = StillCovers(tmp_path)
    stills.folder.mkdir()
    stills.path_for('920001').write_bytes(b'x')
    (stills.folder / '920002.img').mkdir()
    assert stills.cached('920001') == stills.path_for('920001') == tmp_path / 'stills' / '920001.img'
    assert stills.cached('920002') is None and stills.cached('../920001') is None


def test_writing_the_export_files_again_enters_none_of_their_names(ex, chosen, entered):  # noqa: F811
    ex.configure(on(chosen, requesters=True))
    publish(ex, requests=[view('Copper Rain')])
    ex.run_pending()
    entered.clear()
    publish(ex, requests=[view('Harbour Bells')])
    ex.run_pending()
    ex.clock.advance(le.HEARTBEAT_SECONDS)
    ex.run_pending()
    names = {*le.OUTPUT_FILES, le.MANIFEST}
    assert not [name for name in entered if name in names]
    assert ex.writes[le.STATE] == 3 and ex.writes[le.QUEUE] == 2 and 'Harbour Bells' in read(chosen, le.QUEUE)
