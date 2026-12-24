"""1.0.0 long run, stalls: a colour change does not lay out every blocklist rule again, counting the rules
reads each one once, and Settings looks at the export folder once for each thing it is told.

Offscreen, in a throwaway profile, with invented rules. Nothing reaches the network, Spotify or
Windows Credential Manager.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import contrast_check as check  # noqa: E402
from test_gui_shell import pump, window  # noqa: E402,F401  (window is a fixture)
from test_stage2_settings import bulk  # noqa: E402

RULES = 1500


@pytest.fixture
def asked(monkeypatch):
    """How often Qt asks the list how many rules it has: about twice for each rule it lays out. Before
    ``window``, because PySide looks a model's method up once and keeps it."""
    from spindle.gui.blocklist_settings import RuleModel
    times, real = [0], RuleModel.rowCount

    def row_count(self, *parent):
        times[0] += 1
        return real(self, *parent)
    monkeypatch.setattr(RuleModel, 'rowCount', row_count)
    return times


@pytest.fixture
def rules(asked, window, qapp, monkeypatch):  # noqa: F811
    """The blocklist in Settings, on screen, with many rules."""
    from spindle.gui import theme
    from spindle.gui.anim import MOTION
    monkeypatch.setattr(MOTION, '_reduced', True)       # pages and colours change at once
    theme.CONTRAST.set(False)
    bulk(window.blocklist, RULES)
    window.resize(1280, 800)
    window.show_page('settings')
    pump(qapp, 0.3)
    window.settings_page.scroll_to('blocklist')
    pump(qapp, 0.2)
    section = window.settings_page.blocklist_section
    assert section.view.isVisible() and section.model.rowCount() == RULES
    yield section
    theme.CONTRAST.set(False)


def styled_part(view):
    """What carries the album colours for the list."""
    part = view.parentWidget()
    while not part.styleSheet():
        part = part.parentWidget()
    return part


def drawn(view):
    first, last = (view.visualRect(view.model().index(row, 0)) for row in (0, view.model().rowCount() - 1))
    bars = view.verticalScrollBar(), view.horizontalScrollBar()
    return (view.contentsSize().toTuple(), first.getRect(), last.getRect(), view.viewport().size().toTuple(),
            [(bar.value(), bar.maximum(), bar.pageStep()) for bar in bars], view.grab().toImage())


def test_an_album_colour_change_does_not_lay_out_every_rule_again(rules, asked, window, qapp):  # noqa: F811
    from spindle.gui import theme
    old = styled_part(rules.view).styleSheet()
    rules.view.verticalScrollBar().setValue(700)
    pump(qapp)
    asked[0] = 0
    window.atmosphere.set_album(None, theme.extract([(255, 0, 200)] * 500 + [(0, 200, 60)] * 500))
    pump(qapp, 0.5)
    assert styled_part(rules.view).styleSheet() != old          # it did get the new colours
    assert asked[0] < RULES / 5                                 # only for the few rows on screen
    assert rules.view.verticalScrollBar().value() == 700
    rules.view.doItemsLayout()
    assert asked[0] > RULES                                     # (what a full layout asks)


CHANGES = {'colours': 'QListView { color: #ff8800; }',
           'taller rows': 'QListView::item { padding: 6px; }',
           'wider rows': 'QListView::item { padding-left: 40px; }',
           'a frame': 'QAbstractScrollArea { border: 2px solid red; }',
           'larger words': 'QListView { font-size: 22px; }',
           'a wider scroll bar': 'QScrollBar:vertical { width: 30px; }'}


@pytest.mark.parametrize('place', (0, 700, 10 ** 6))
@pytest.mark.parametrize('change', CHANGES)
def test_after_any_restyle_the_rules_are_as_a_full_layout_leaves_them(rules, qapp, change, place):
    view, part = rules.view, styled_part(rules.view)
    view.verticalScrollBar().setValue(place)
    pump(qapp)
    before = drawn(view)
    part.setStyleSheet(part.styleSheet() + '\n' + CHANGES[change])
    pump(qapp)
    after = drawn(view)
    assert after != before
    view.doItemsLayout()
    pump(qapp)
    assert drawn(view) == after


def test_rules_that_come_or_go_unseen_are_laid_out(rules, window, qapp):  # noqa: F811
    """A restyle while the list is empty or hidden, or before its new rows are laid out."""
    view, part = rules.view, styled_part(rules.view)
    base, rows = part.styleSheet(), list(rules.model._rows)
    rules.model.update([])
    part.setStyleSheet(base + CHANGES['taller rows'])
    rules.model.update(rows)
    part.setStyleSheet(base + CHANGES['taller rows'] + CHANGES['colours'])
    rules.model.update(rows[:900])
    part.setStyleSheet(base + CHANGES['taller rows'])
    pump(qapp)
    after = drawn(view)
    view.doItemsLayout()
    pump(qapp)
    assert drawn(view) == after
    window.show_page('now')
    pump(qapp)
    part.setStyleSheet(base)
    window.show_page('settings')
    pump(qapp, 0.2)
    after = drawn(view)
    view.doItemsLayout()
    pump(qapp)
    assert drawn(view) == after


@pytest.mark.parametrize('name', check.PALETTES)
def test_the_rules_follow_a_contrast_theme(rules, window, qapp, name):  # noqa: F811
    from spindle.gui import theme
    view = rules.view
    view.setFocus()
    pump(qapp, 0.2)
    normal = drawn(view)
    for on in (True, False):
        theme.CONTRAST.set(on, check.PALETTES[name] if on else None)
        window.atmosphere.refresh_contrast()
        window._follow_contrast()
        pump(qapp, 0.2)
        after = drawn(view)
        assert view.hasFocus() and (after != normal) == on
        view.doItemsLayout()
        pump(qapp)
        assert drawn(view) == after


# ----------------------------------------------------------------------------------- how many are blocked

def test_counting_the_rules_reads_each_one_once(tmp_path):
    """Studio says how many are blocked each time it is redrawn, and so twice in Disconnect and delete."""
    from spindle.policy import Blocklist
    read = []

    class Kind:
        def __init__(self, kind):
            self._kind = kind

        @property
        def kind(self):
            read.append(self._kind)
            return self._kind
    blocklist = Blocklist(tmp_path / 'blocklist.json')
    assert blocklist.counts() == {'artist': 0, 'song': 0, 'viewer': 0}
    blocklist._rules = [Kind(kind) for kind in ('viewer', 'artist', 'artist')]
    assert list(blocklist.counts().items()) == [('artist', 2), ('song', 0), ('viewer', 1)]
    assert len(read) == 3


def test_settings_looks_at_the_export_folder_once_each_time(window, qapp, tmp_path, monkeypatch):  # noqa: F811
    """Each look asks Windows about every folder on the way there, on the interface thread. Each question
    lets another thread go first, so a busy one makes the interface wait each time."""
    from spindle import local_export
    chosen = tmp_path / 'obs'
    chosen.mkdir()
    window.prefs.export_folder = str(chosen)
    window.export_feed.apply_prefs()
    window.show_page('settings')
    pump(qapp, 0.3)
    section, looks, real = window.settings_page.export_section, [], local_export.folder_problem
    assert section.state.isVisible()
    monkeypatch.setattr(local_export, 'folder_problem', lambda *a: looks.append(a) or real(*a))
    section.refresh()
    assert len(looks) == 1
    assert section.folder_label.text() == str(chosen / local_export.CHILD_FOLDER) and section.open_button.isEnabled()
    # Gone, or never chosen: the reason is still found and said.
    window.prefs.export_enabled = True
    chosen.rmdir()
    section.refresh()
    assert 'no longer there' in section.folder_label.text() and 'no longer there' in section.state.text()
    assert not section.open_button.isEnabled()
    window.prefs.export_folder = ''
    window.export_feed.apply_prefs()
    section.refresh()
    assert section.folder_label.text() == 'No folder chosen yet.'


def test_each_folder_on_the_way_to_the_export_folder_is_asked_about_once(tmp_path, monkeypatch):
    import os
    from spindle import local_export
    asked, lstat, islink = [], os.lstat, os.path.islink
    monkeypatch.setattr(local_export.os, 'lstat', lambda p, **k: asked.append(str(p)) or lstat(p, **k))
    monkeypatch.setattr(local_export.os.path, 'islink', lambda p: asked.append(str(p)) or islink(p))
    assert local_export.folder_problem(str(tmp_path)) == ''
    assert asked == [str(p) for p in [*reversed(tmp_path.parents), tmp_path][1:]]
