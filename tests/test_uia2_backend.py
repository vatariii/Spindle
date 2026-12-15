"""Mock end-to-end tests for the background delivery alpha.

These exercise sequencing and fail-closed decisions with fakes. They are not
evidence of real Windows UI Automation behaviour.
"""
import threading
import time

import pytest

from spindle.models import Track
from spindle.native_queue import Delivery
from spindle.uia2 import backend as b
from spindle.uia2 import matching as m
from spindle.uia2.bridge import Uia2Bridge
from spindle.uia2.session import UnsupportedState

SONG = Track('Happier Than Ever', 'Billie Eilish', 'Happier Than Ever', 298000, '1',
             explicitness='explicit')
A = {'title': 'Needed Me', 'artist': 'Rihanna', 'album': 'ANTI', 'duration': '3:12'}
T = {'title': 'Happier Than Ever', 'artist': 'Billie Eilish', 'album': 'Happier Than Ever',
     'duration': '4:59'}


def q(*rows):
    return {'state': 'visible' if rows else 'empty', 'rows': list(rows)}


class Invoke:
    def __init__(self, log, label, effect=None):
        self.log, self.label, self.effect = log, label, effect

    def Invoke(self):
        self.log.append(self.label)
        if self.effect:
            self.effect()


class Item:
    def __init__(self, name='Add to Queue'):
        self.CurrentName = name


class Witness:
    def __init__(self, interference=None, warnings=()):
        self.interference = interference or []
        self.warnings = list(warnings)
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def samples_since(self, index):
        return []

    def summary(self, baseline, pid, first_write_ns=0):
        self.first_write_ns = first_write_ns
        return {'interference': self.interference, 'warnings': self.warnings,
                'app_switches': [], 'zero_focus_claimed': False}


class Client:
    def __init__(self):
        self.autosetfocus = False

    def autosetfocus_enabled(self):
        return self.autosetfocus

    def element_from_handle(self, hwnd):
        return object()


SAMPLE = dict(gui_info_ok=True, foreground=1, active=1, focus=2, capture=0,
              foreground_pid=10, active_pid=10, focus_pid=10, capture_pid=0)


class FakeBackend(b.Uia2Backend):
    """Stubbed steps; records every write-like call."""

    def __init__(self, queues, witness=None, **kw):
        self.log = []
        self.queues = list(queues)
        self.witness = witness or Witness()
        self.add_effect = kw.pop('add_effect', None)
        self.fail_at = kw.pop('fail_at', None)
        super().__init__(Client(), find_window=lambda: {'hwnd': 5, 'pid': 99},
                         window_valid=lambda w: True, witness_factory=lambda: self.witness,
                         sampler=lambda: dict(SAMPLE), sleep=lambda s: None, **kw)

    def make_scope(self, window):
        return object()

    def read_queue(self, scope):
        self.log.append('read')
        if self.fail_at == 'read_after_add' and 'add' in self.log:
            raise RuntimeError('COM failure after add')
        return self.queues.pop(0) if len(self.queues) > 1 else self.queues[0]

    def ensure_no_open_menu(self, a):
        pass

    def ensure_playing_next_open(self, a):
        pass

    def ensure_queue_edge_visible(self, a):
        pass

    def search(self, a):
        if self.fail_at == 'search':
            raise RuntimeError('COM failure in search')
        a.mark('search_set')  # the real search records a write milestone
        self.log.append('search')

    def navigate(self, a):
        self.log.append('navigate')
        return {'row': None, 'more': None}

    def open_more_and_resolve_add(self, a, candidate):
        self.log.append('more')
        self.last_menu_label = b.menu_label(a.position)
        return Item('Play Next' if a.position == 'next' else 'Add to Queue'), Invoke(self.log, 'add', self.add_effect)


def gate_ok(snapshot):
    return True


def test_verified_append_from_empty_queue():
    backend = FakeBackend([q(), q(), q(), q(), q(T), q(T)])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and result.add_attempted
    assert backend.log.count('add') == 1
    assert backend.witness.started and backend.witness.stopped


def test_already_queued_is_reported_without_any_write():
    backend = FakeBackend([q(A, T)])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and not result.add_attempted
    assert 'search' not in backend.log and 'add' not in backend.log


def test_long_queue_is_delivered_and_confirmed_from_the_tail():
    playlist = [dict(A, title=f'Song {i}') for i in range(30)]
    backend = FakeBackend([q(*playlist), q(*playlist), q(*playlist), q(*playlist),
                           q(*playlist, T), q(*playlist, T)])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and backend.log.count('add') == 1


def test_song_far_back_in_a_long_queue_is_still_added():
    playlist = [T] + [dict(A, title=f'Song {i}') for i in range(30)]
    backend = FakeBackend([q(*playlist), q(*playlist), q(*playlist), q(*playlist),
                           q(*playlist, T), q(*playlist, T)])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and backend.log.count('add') == 1


def test_song_at_the_end_of_the_queue_is_not_added_again():
    backend = FakeBackend([q(A, T)])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and not result.add_attempted and 'add' not in backend.log


def test_queue_changing_during_baseline_aborts():
    backend = FakeBackend([q(), q(A)])
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and not result.uncertain and 'search' not in backend.log


def test_queue_changing_during_search_aborts_before_menu():
    backend = FakeBackend([q(), q(), q(A)])
    result = backend.deliver(SONG, gate_ok)
    assert not result.uncertain and 'more' not in backend.log and 'add' not in backend.log


def test_gate_refusal_prevents_add():
    backend = FakeBackend([q()])
    seen = []
    result = backend.deliver(SONG, lambda snap: seen.append(snap) or False)
    assert seen == [q()]
    assert 'add' not in backend.log and not result.uncertain and not result.add_attempted


def test_gate_receives_before_snapshot_before_add():
    backend = FakeBackend([q(A), q(A), q(A), q(A), q(A, T), q(A, T)])
    order = []
    backend.add_effect = lambda: order.append('add')
    result = backend.deliver(SONG, lambda snap: order.append(('gate', snap)) or True)
    assert order == [('gate', q(A)), 'add']
    assert result.verified


def test_unverified_after_add_is_uncertain_and_not_retried():
    backend = FakeBackend([q(A), q(A), q(A), q(A), q(A), q(A)])
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and result.uncertain and result.add_attempted
    assert backend.log.count('add') == 1


def test_exception_after_add_is_uncertain():
    backend = FakeBackend([q()], fail_at='read_after_add')
    result = backend.deliver(SONG, gate_ok)
    assert result.uncertain and result.add_attempted


def test_exception_before_add_is_a_proven_no_write_failure():
    backend = FakeBackend([q()], fail_at='search')
    result = backend.deliver(SONG, gate_ok)
    assert not result.uncertain and not result.add_attempted and 'add' not in backend.log


def test_autosetfocus_change_blocks_writes():
    backend = FakeBackend([q()])
    backend.client.autosetfocus = True
    result = backend.deliver(SONG, gate_ok)
    assert 'search' not in backend.log and not result.uncertain


def test_window_change_blocks_writes():
    backend = FakeBackend([q()])
    backend.window_state = lambda w: None
    result = backend.deliver(SONG, gate_ok)
    assert 'search' not in backend.log and not result.uncertain


def test_stop_flag_blocks_writes():
    backend = FakeBackend([q()])
    stop = threading.Event()
    stop.set()
    result = backend.deliver(SONG, gate_ok, stop)
    assert 'add' not in backend.log and not result.uncertain


def test_apple_to_front_before_any_write_stops_without_tripping():
    backend = FakeBackend([q()])
    apple_fg = dict(SAMPLE, foreground=7, foreground_pid=99)
    calls = {'n': 0}

    def sampler():
        calls['n'] += 1
        return dict(SAMPLE) if calls['n'] == 1 else apple_fg
    backend.sampler = sampler
    result = backend.deliver(SONG, gate_ok)
    assert not result.interference and not result.add_attempted and 'search' not in backend.log
    assert backend.witness.first_write_ns is None  # no write happened


def test_sampled_interference_after_a_write_aborts_and_flags():
    backend = FakeBackend([q()])
    apple_fg = dict(SAMPLE, foreground=7, foreground_pid=99)

    def sampler():
        return apple_fg if 'search' in backend.log else dict(SAMPLE)
    backend.sampler = sampler
    result = backend.deliver(SONG, gate_ok)
    assert result.interference and not result.add_attempted
    # The stubs above skip the guard; the check before the gate still stops it.
    assert 'search' in backend.log and 'add' not in backend.log
    assert backend.witness.first_write_ns is not None


def test_user_switching_apps_aborts_without_interference():
    backend = FakeBackend([q()])
    calls = {'n': 0}

    def sampler():
        calls['n'] += 1
        return dict(SAMPLE) if calls['n'] == 1 else dict(SAMPLE, foreground=8, foreground_pid=55)
    backend.sampler = sampler
    result = backend.deliver(SONG, gate_ok)
    assert not result.interference and not result.add_attempted
    assert 'switched windows' in result.reason


def test_post_hoc_interference_is_flagged_even_when_verified():
    witness = Witness(interference=['Apple Music became the foreground window.'])
    backend = FakeBackend([q(), q(), q(), q(), q(T), q(T)], witness=witness)
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and result.interference
    assert 'took focus' in result.reason and 'paused' not in result.reason


def test_winevent_warnings_are_carried_not_treated_as_interference():
    witness = Witness(warnings=['Apple Music emitted a focus WinEvent.'])
    backend = FakeBackend([q(), q(), q(), q(), q(T), q(T)], witness=witness)
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and not result.interference
    assert result.warnings == ('Apple Music emitted a focus WinEvent.',)


def test_observer_start_failure_blocks_writes():
    class Broken(Witness):
        def start(self):
            raise RuntimeError('no hooks')
    backend = FakeBackend([q()], witness=Broken())
    result = backend.deliver(SONG, gate_ok)
    assert 'search' not in backend.log and not result.uncertain


def test_missing_window_is_reported_without_writes():
    backend = FakeBackend([q()])

    def missing():
        raise UnsupportedState('Apple Music is minimized.')
    backend.find_window = missing
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and not result.uncertain and 'minimized' in result.reason


def test_attempt_record_is_written_without_viewer_details():
    records = []
    backend = FakeBackend([q(), q(), q(), q(), q(T), q(T)], record_sink=records.append)
    backend.deliver(SONG, gate_ok)
    record = records[0]
    assert record['verified'] and record['zero_focus_claimed'] is False
    assert 'viewer' not in str(record).lower()
    steps = [x['step'] for x in record['milestones']]
    assert steps == ['search_set', 'add_invoke_begin', 'add_invoke_returned']
    assert all('perf_ns' in x for x in record['milestones'])


def test_verify_present_is_read_only():
    backend = FakeBackend([q(A, T)])
    assert backend.verify_present(SONG).verified
    assert set(backend.log) == {'read'}


# ------------------------------------------------- fake UIA tree: queue/menu

class Rect:
    def __init__(self, l, t, r, bt):
        self.left, self.top, self.right, self.bottom = l, t, r, bt


class El:
    def __init__(self, name='', aid='', klass='', kind=0, rect=(0, 0, 10, 10), children=(),
                 enabled=True, patterns=None):
        self.CurrentName, self.CurrentAutomationId, self.CurrentClassName = name, aid, klass
        self.CurrentControlType = kind
        self.CurrentIsOffscreen = rect is None
        self.CurrentBoundingRectangle = Rect(*(rect or (0, 0, 0, 0)))
        self.CurrentIsEnabled = enabled
        self.children = list(children)
        self.patterns = patterns or {}
        self.parent = None
        for c in self.children:
            c.parent = self

    def descendants(self):
        for c in self.children:
            yield c
            yield from c.descendants()


class Toggle:
    def __init__(self, state):
        self.CurrentToggleState = state


class FakeScope:
    def __init__(self, root):
        self.root = root

    def _match(self, el, prop, value):
        return {30005: el.CurrentName, 30011: el.CurrentAutomationId, 30012: el.CurrentClassName,
                30003: el.CurrentControlType}[prop] == value

    def all_within(self, element, prop, value):
        return [e for e in element.descendants() if self._match(e, prop, value)]

    def all_by(self, prop, value):
        return self.all_within(self.root, prop, value)

    def pattern(self, element, pid, iface):
        if pid not in element.patterns:
            raise UnsupportedState('missing pattern')
        return element.patterns[pid]

    def parents(self, element, limit=12):
        chain, cur = [], element
        while cur is not None and len(chain) < limit:
            chain.append((cur.CurrentAutomationId, cur.CurrentName, cur.CurrentClassName))
            cur = cur.parent
        return chain

    def parent(self, element):
        return element.parent

    def optional_pattern(self, element, pid, iface):
        return element.patterns.get(pid)

    def ancestor_types(self, element, limit=6):
        types, cur = [], element
        while cur is not None and len(types) < limit:
            types.append(cur.CurrentControlType)
            cur = cur.parent
        return types

    rect = staticmethod(lambda e: None if e.CurrentIsOffscreen else (
        e.CurrentBoundingRectangle.left, e.CurrentBoundingRectangle.top,
        e.CurrentBoundingRectangle.right, e.CurrentBoundingRectangle.bottom))
    name = staticmethod(lambda e: e.CurrentName)


def queue_row(title, combined, duration, top, rect=True):
    return El(f'{title} {combined} {duration} ', kind=50007,
              rect=(0, top, 100, top + 40) if rect else None,
              children=[El(title, kind=50020), El(combined, kind=50020), El(duration, kind=50020)])


def window(*children, toggle_state=1):
    toggle = El(aid='PlayQueueToggleButton', patterns={10015: Toggle(toggle_state)})
    return El('Apple Music', klass='WinUIDesktopWin32WindowClass', kind=50032, children=[toggle, *children])


def plain_backend():
    return b.Uia2Backend(Client(), sleep=lambda s: None)


def test_read_queue_reads_rows_in_list_order():
    rows = [queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10),
            queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 60)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    state = plain_backend().read_queue(FakeScope(window(lst)))
    assert [r['title'] for r in state['rows']] == ['Needed Me', 'good 4 u']


def test_read_queue_refuses_list_order_that_disagrees_with_the_screen():
    rows = [queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 60),
            queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    with pytest.raises(UnsupportedState, match='out of order'):
        plain_backend().read_queue(FakeScope(window(lst)))


def test_read_queue_certifies_empty_only_with_one_empty_label():
    state = plain_backend().read_queue(FakeScope(window(El('No upcoming songs.', kind=50020))))
    assert state == {'state': 'empty', 'rows': []}
    with pytest.raises(UnsupportedState):
        plain_backend().read_queue(FakeScope(window()))


def test_read_queue_never_opens_a_closed_panel():
    with pytest.raises(UnsupportedState, match='Open Playing Next'):
        plain_backend().read_queue(FakeScope(window(toggle_state=0)))


def tab(name, state):
    return El(name, kind=50000, klass='ToggleButton', patterns={10015: Toggle(state)})


def test_read_queue_explains_history_tab():
    # Shape observed live: History swaps the queue for "PlayQueueListView"
    # with past songs, and the Playing Next tab toggle reads 0.
    history = El(aid='PlayQueueListView', kind=50008,
                 children=[queue_row('needy', 'Ariana Grande — thank u, next', '2:52', 10)])
    tree = window(tab('Playing Next', 0), tab('History', 1), history)
    with pytest.raises(UnsupportedState, match='History'):
        plain_backend().read_queue(FakeScope(tree))


def test_read_queue_with_playing_next_tab_selected_still_reads():
    rows = [queue_row('needy', 'Ariana Grande — thank u, next', '2:52', 10)]
    manual = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    tree = window(tab('Playing Next', 1), tab('History', 0), manual)
    assert plain_backend().read_queue(FakeScope(tree))['rows'][0]['title'] == 'needy'


def test_describe_state_reports_tabs_and_autoplay():
    tree = window(tab('Playing Next', 0), tab('History', 1), tab('AutoPlay', 1))
    state = plain_backend().describe_state(FakeScope(tree))
    assert state['tabs'] == {'Playing Next': 0, 'History': 1, 'AutoPlay': 1}


def album_list(count=20):
    rows = [queue_row(f'Album Song {i}', 'Laufey — Bewitched', '3:00', 400 + i * 60) for i in range(count)]
    return El(aid='PlayQueueListView', kind=50008, children=rows)


def test_album_continuation_alone_means_your_queue_is_empty():
    # Observed live: album playing, nothing added manually.
    tree = window(tab('Playing Next', 1), tab('History', 0), album_list())
    assert plain_backend().read_queue(FakeScope(tree)) == {'state': 'empty', 'rows': []}


def test_album_continuation_is_ignored_next_to_manually_added_songs():
    manual = El(aid='PlayQueueListViewManual', kind=50008,
                children=[queue_row('Goddess', 'Laufey — Bewitched: The Goddess Edition', '4:27', 10)])
    tree = window(tab('Playing Next', 1), tab('History', 0), manual, album_list())
    state = plain_backend().read_queue(FakeScope(tree))
    assert [r['title'] for r in state['rows']] == ['Goddess']


def test_long_playlist_never_blocks_a_request():
    # A 200-song playlist, most rows scrolled out of view, plus one manual song.
    playlist = album_list(200)
    for row in playlist.children[10:]:
        row.CurrentIsOffscreen = True
    manual = El(aid='PlayQueueListViewManual', kind=50008,
                children=[queue_row('Goddess', 'Laufey — Bewitched: The Goddess Edition', '4:27', 10)])
    with_manual = window(tab('Playing Next', 1), tab('History', 0), manual, playlist)
    assert len(plain_backend().read_queue(FakeScope(with_manual))['rows']) == 1
    alone = window(tab('Playing Next', 1), tab('History', 0), album_list(200))
    assert plain_backend().read_queue(FakeScope(alone)) == {'state': 'empty', 'rows': []}


def test_append_while_a_playlist_plays_is_verified():
    added = {'title': 'Happier Than Ever', 'artist': 'Billie Eilish', 'album': 'X', 'duration': '4:59'}
    before = {'state': 'empty', 'rows': []}
    after = {'state': 'visible', 'rows': [added]}
    assert m.verified_append(before, after, after, 'Happier Than Ever', 'Billie Eilish')


def test_unlabelled_list_without_readable_tabs_is_refused():
    # Without tab state, an album list could be History: never guess.
    with pytest.raises(UnsupportedState, match='could not be read reliably'):
        plain_backend().read_queue(FakeScope(window(album_list())))


def test_two_manual_lists_are_refused():
    manual = lambda: El(aid='PlayQueueListViewManual', kind=50008,
                        children=[queue_row('Goddess', 'Laufey — Bewitched', '4:27', 10)])
    tree = window(tab('Playing Next', 1), tab('History', 0), manual(), manual())
    with pytest.raises(UnsupportedState):
        plain_backend().read_queue(FakeScope(tree))


def test_read_queue_includes_rows_scrolled_out_of_view():
    # Observed live while minimized: off-screen rows still expose their text.
    rows = [queue_row('Must Be Love', 'Laufey — Bewitched', '3:04', 10, rect=False),
            queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10),
            queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 60)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    state = plain_backend().read_queue(FakeScope(window(lst)))
    assert [r['title'] for r in state['rows']] == ['Must Be Love', 'Needed Me', 'good 4 u']


class FakeScroll:
    def __init__(self, percent, scrollable=True):
        self.CurrentVerticalScrollPercent = percent
        self.CurrentVerticallyScrollable = scrollable
        self.calls = []

    def SetScrollPercent(self, horizontal, vertical):
        self.calls.append((horizontal, vertical))
        self.CurrentVerticalScrollPercent = vertical


def scroll_tree(percent):
    scroll = FakeScroll(percent)
    manual = El(aid='PlayQueueListViewManual', kind=50008,
                children=[queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10)])
    viewer = El(klass='ScrollViewer', kind=50033, children=[manual], patterns={10004: scroll})
    return window(tab('Playing Next', 1), tab('History', 0), viewer), scroll


def test_queue_is_scrolled_to_the_bottom_and_put_back():
    root, scroll = scroll_tree(35.0)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_queue_edge_visible(attempt)
    assert scroll.calls == [(-1.0, 100.0)] and attempt.queue_scroll_original == 35.0
    assert [x['step'] for x in attempt.record['milestones']] == ['scroll_queue_bottom']
    backend._restore(attempt)
    assert scroll.calls[-1] == (-1.0, 35.0)


def test_queue_already_at_the_bottom_is_not_scrolled():
    root, scroll = scroll_tree(100.0)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_queue_edge_visible(attempt)
    backend._restore(attempt)
    assert scroll.calls == []


def test_scroll_position_is_not_restored_when_spindle_opened_the_panel():
    root, scroll = scroll_tree(35.0)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_queue_edge_visible(attempt)
    attempt.opened_playing_next = True  # the panel gets closed instead
    backend._restore(attempt)
    assert scroll.calls == [(-1.0, 100.0)]


def test_read_queue_refuses_overlapping_rows():
    rows = [queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10),
            queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 30)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    with pytest.raises(UnsupportedState, match='overlap'):
        plain_backend().read_queue(FakeScope(window(lst)))


def menu_tree(*items):
    popup = El(klass='Popup', children=[El(klass='MenuFlyout', children=list(items))])
    return window(popup)


def add_item(enabled=True, rect=(0, 0, 50, 20)):
    return El('Add to Queue', klass='MenuFlyoutItem', kind=50011, enabled=enabled, rect=rect,
              patterns={10000: object()})


def test_add_item_requires_unique_visible_flyout_item():
    scope = FakeScope(menu_tree(add_item(), El('Play Next', klass='MenuFlyoutItem', kind=50011)))
    item, _, _ = plain_backend()._resolve_add_item(scope)
    assert item.CurrentName == 'Add to Queue'


@pytest.mark.parametrize('tree', [
    menu_tree(add_item(), add_item()),
    menu_tree(add_item(enabled=False)),
    menu_tree(add_item(rect=None)),
    window(El(klass='Popup', children=[add_item()])),  # wrong ancestry
    menu_tree(),
])
def test_add_item_fails_closed(tree):
    with pytest.raises(UnsupportedState):
        plain_backend()._resolve_add_item(FakeScope(tree))


def titlebar_tree(menubar_aid, titlebar_aid, extra=()):
    system = El('System', kind=50011)
    bar = El('System', aid=menubar_aid, kind=50010, children=[system])
    title = El(aid=titlebar_aid, kind=50037, rect=(0, 0, 0, 0), children=[bar])
    root = El('Apple Music', klass='WinUIDesktopWin32WindowClass', kind=50032, children=[title, *extra])
    return root, system


@pytest.mark.parametrize('menubar_aid,titlebar_aid', [
    ('SystemMenuBar', 'TitleBar'),  # seen from a Python process and in the pilot
    ('MenuBar', ''),                # recorded by Spindle.exe on Nov 23, same window
])
def test_titlebar_system_entry_recognized_in_both_observed_namings(menubar_aid, titlebar_aid):
    root, system = titlebar_tree(menubar_aid, titlebar_aid)
    assert plain_backend()._persistent_system_menu(FakeScope(root), system)
    attempt = type('A', (), {'scope': FakeScope(root)})()
    plain_backend().ensure_no_open_menu(attempt)  # no exception


def test_system_named_item_outside_the_title_bar_still_blocks():
    flyout_item = El('System', klass='MenuFlyoutItem', kind=50011)
    popup = El(klass='Popup', kind=50033, children=[El(klass='MenuFlyout', kind=50009, children=[flyout_item])])
    root, _ = titlebar_tree('MenuBar', '', extra=[popup])
    attempt = type('A', (), {'scope': FakeScope(root)})()
    with pytest.raises(b.PreAddAbort, match='System'):
        plain_backend().ensure_no_open_menu(attempt)


def test_title_bar_entry_in_another_window_is_not_ignored():
    system = El('System', kind=50011)
    bar = El('System', aid='MenuBar', kind=50010, children=[system])
    title = El(aid='', kind=50037, children=[bar])
    El('Other app', klass='Chrome_WidgetWin_1', kind=50032, children=[title])
    assert not plain_backend()._persistent_system_menu(FakeScope(title), system)


def test_titlebar_system_menu_is_not_an_open_menu():
    root, _ = titlebar_tree('SystemMenuBar', 'TitleBar')
    attempt = type('A', (), {'scope': FakeScope(root)})()
    plain_backend().ensure_no_open_menu(attempt)  # no exception
    root.children.append(El('Share', kind=50011))
    root.children[-1].parent = root
    with pytest.raises(b.PreAddAbort):
        plain_backend().ensure_no_open_menu(attempt)


def test_open_menu_message_names_the_item():
    root = El(klass='WinUIDesktopWin32WindowClass', children=[El('Share', aid='ShareItem', kind=50011)])
    attempt = type('A', (), {'scope': FakeScope(root)})()
    with pytest.raises(b.PreAddAbort, match='Share'):
        plain_backend().ensure_no_open_menu(attempt)


def test_describe_state_reports_menus_lists_and_labels_read_only():
    rows = [queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10)]
    manual = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    auto = El(aid='PlayQueueListViewAutoplay', kind=50008, children=[])
    system = El('System', kind=50011)
    tree = window(manual, auto, El('Share', kind=50011), El('No upcoming songs.', kind=50020),
                  El(aid='TitleBar', kind=50037, children=[
                      El('System', aid='SystemMenuBar', kind=50010, children=[system])]))
    state = plain_backend().describe_state(FakeScope(tree))
    assert state['queue_toggle_state'] == 1
    assert [x['aid'] for x in state['queue_lists']] == ['PlayQueueListViewManual', 'PlayQueueListViewAutoplay']
    assert state['queue_lists'][0]['rows'] == 1
    assert state['empty_labels'] == 1
    names = {x['name']: x['ignored_as_titlebar'] for x in state['visible_menu_items']}
    assert names == {'Share': False, 'System': True}


class FailingRead(FakeBackend):
    def read_queue(self, scope):
        raise UnsupportedState('Playing Next could not be read reliably.')

    def describe_state(self, scope):
        return {'queue_lists': [{'aid': 'PlayQueueListViewAutoplay'}]}


def test_failure_record_includes_state_at_failure():
    records = []
    backend = FailingRead([q()], record_sink=records.append)
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and not result.uncertain
    assert records[0]['state_at_failure'] == {'queue_lists': [{'aid': 'PlayQueueListViewAutoplay'}]}


# ------------------------------------------------- Play Next (one at a time)

def test_play_next_delivery_is_confirmed_at_the_top():
    backend = FakeBackend([q(A), q(A), q(A), q(A), q(T, A), q(T, A)])
    result = backend.deliver(SONG, gate_ok, position='next')
    assert result.verified and backend.log.count('add') == 1
    assert backend.last_menu_label == 'play next'


def test_play_next_into_a_long_playlist():
    playlist = [dict(A, title=f'Song {i}') for i in range(30)]
    backend = FakeBackend([q(*playlist), q(*playlist), q(*playlist), q(*playlist),
                           q(T, *playlist), q(T, *playlist)])
    assert backend.deliver(SONG, gate_ok, position='next').verified


def test_song_that_is_already_next_is_not_added_again():
    backend = FakeBackend([q(T, A)])
    result = backend.deliver(SONG, gate_ok, position='next')
    assert result.verified and not result.add_attempted and 'add' not in backend.log


def test_play_next_landing_at_the_end_is_uncertain():
    backend = FakeBackend([q(A), q(A), q(A), q(A), q(A, T), q(A, T)])
    result = backend.deliver(SONG, gate_ok, position='next')
    assert result.uncertain and backend.log.count('add') == 1


def test_queue_is_scrolled_to_the_top_for_play_next():
    root, scroll = scroll_tree(60.0)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    attempt.position = 'next'
    backend.ensure_queue_edge_visible(attempt)
    assert scroll.calls == [(-1.0, 0.0)]
    backend._restore(attempt)
    assert scroll.calls[-1] == (-1.0, 60.0)


def test_menu_resolver_picks_play_next_only_when_asked():
    play_next = El('Play Next', klass='MenuFlyoutItem', kind=50011, rect=(0, 0, 50, 20), patterns={10000: object()})
    tree = menu_tree(add_item(), play_next)
    attempt = menu_attempt()
    attempt.position = 'next'
    item, _, _ = MenuBackend({})._resolve_add_item(FakeScope(tree), attempt, {})
    assert item.CurrentName == 'Play Next'
    item, _, _ = MenuBackend({})._resolve_add_item(FakeScope(tree), menu_attempt(), {})
    assert item.CurrentName == 'Add to Queue'


def test_queue_check_opens_a_closed_panel_reads_and_closes_it():
    root, toggle, _, _ = collapsed_tree(queue_open=0)
    backend = InspectBackend(FakeScope(root))
    result = backend.inspect_queue(SONG)
    assert not result.verified and not result.uncertain  # read fine: song not there
    assert toggle.calls == 2 and toggle.CurrentToggleState == 0
    assert backend.records[0]['backend'] == 'uia2-check'


def test_queue_check_finds_the_song():
    manual = El(aid='PlayQueueListViewManual', kind=50008,
                children=[queue_row('Happier Than Ever', 'Billie Eilish — Happier Than Ever', '4:59', 10)])
    root = window(tab('Playing Next', 1), tab('History', 0), manual)
    result = InspectBackend(FakeScope(root)).inspect_queue(SONG)
    assert result.verified


def test_queue_check_that_cannot_read_says_so():
    root = window(tab('Playing Next', 1), tab('History', 0))  # no list, no empty label
    result = InspectBackend(FakeScope(root)).inspect_queue(SONG)
    assert not result.verified and result.uncertain


# ---------------------------------------------------- minimized Apple Music
# Approved experiment on Nov 23, 2026: while minimized, Playing Next and the
# collapsed search box opened and closed normally and the window stayed
# minimized, with no focus events.

from spindle.uia2.session import choose_window


def test_choose_window_allows_minimized_only_when_asked():
    found = [dict(hwnd=5, pid=99, minimized=True)]
    assert choose_window(found, allow_minimized=True)['minimized'] is True
    with pytest.raises(UnsupportedState, match='minimized'):
        choose_window(found, allow_minimized=False)
    with pytest.raises(UnsupportedState, match='More than one'):
        choose_window(found * 2, allow_minimized=True)
    with pytest.raises(UnsupportedState, match='Open the Apple Music app'):
        choose_window([], allow_minimized=True)


def minimized_backend(queues, states, **kw):
    backend = FakeBackend(queues, **kw)
    backend.find_window = lambda: {'hwnd': 5, 'pid': 99, 'minimized': True}
    seq = list(states)
    backend.window_state = lambda w: dict(w, minimized=seq.pop(0) if len(seq) > 1 else seq[0])
    return backend


def test_minimized_window_delivers_when_it_stays_minimized():
    backend = minimized_backend([q(), q(), q(), q(), q(T), q(T)], [True])
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and not result.interference


def test_restored_by_streamer_before_any_write_stops_without_tripping():
    backend = minimized_backend([q()], [False])
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and not result.interference and not result.add_attempted
    assert 'search' not in backend.log and 'restored' in result.reason


def test_unminimized_after_a_write_is_interference():
    backend = minimized_backend([q()], [True])

    def state(w):
        return dict(w, minimized='search' not in backend.log)
    backend.window_state = state
    result = backend.deliver(SONG, gate_ok)
    assert result.interference and not result.add_attempted and 'add' not in backend.log


def test_unminimized_after_add_is_flagged_even_when_verified():
    backend = minimized_backend([q(), q(), q(), q(), q(T), q(T)], [True])

    def state(w):
        return dict(w, minimized='add' not in backend.log)
    backend.window_state = state
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and result.interference
    assert 'un-minimized' in result.reason


# ------------------------------- More menu in a hidden popup (minimized)
# Read live on Nov 23, 2026: with Apple Music minimized, the More menu is
# built in a hidden "PopupHost" window (Microsoft.UI.Content.PopupWindowSiteBridge)
# of the Apple Music process, not in the main window.

def popup_menu(*labels, owner_class='WinUIDesktopWin32WindowClass'):
    items = [El(label, klass='MenuFlyoutItem', kind=50011, rect=(0, i * 30, 250, i * 30 + 27),
                patterns={10000: object()}) for i, label in enumerate(labels)]
    flyout = El(klass='MenuFlyout', kind=50009, children=items)
    host = El('PopupHost', klass='Microsoft.UI.Content.PopupWindowSiteBridge', kind=50033, children=[
        El(klass='InputSiteWindowClass', kind=50033, children=[El(klass='Popup', kind=50033, children=[flyout])])])
    owner = El('WinUI Desktop', klass=owner_class, kind=50032, children=[host])
    return host


class MenuBackend(b.Uia2Backend):
    def __init__(self, hosts):
        self.hosts = hosts  # hwnd -> El root
        super().__init__(Client(), sleep=lambda s: None, window_valid=lambda w: True,
                         popup_hosts=lambda pid: list(self.hosts),
                         scope_for_hwnd=lambda hwnd: FakeScope(self.hosts[hwnd]))


def menu_attempt(title='Happier Than Ever'):
    track = Track(title, 'Billie Eilish', '', 1, '1', explicitness='explicit')
    return b.Attempt(track, title + ' Billie Eilish', 'explicit', {'hwnd': 5, 'pid': 99}, None, None,
                     threading.Event())


def test_menu_in_new_hidden_popup_is_found_when_main_window_has_none():
    backend = MenuBackend({})
    before = backend.popup_menu_hosts(menu_attempt())
    backend.hosts[77] = popup_menu('Pin Song', 'Play “Happier Than Ever”', 'Play Next', 'Add to Queue')
    main = FakeScope(window())
    item, _, scope = backend._resolve_add_item(main, menu_attempt(), before)
    assert item.CurrentName == 'Add to Queue' and scope.root is backend.hosts[77]


def test_menu_already_open_before_the_click_is_never_used():
    stale = popup_menu('Play “Other Song”', 'Add to Queue')
    backend = MenuBackend({11: stale})
    before = backend.popup_menu_hosts(menu_attempt())
    assert before == {11: True}
    with pytest.raises(UnsupportedState, match='found 0'):
        backend._resolve_add_item(FakeScope(window()), menu_attempt(), before)


def test_menu_for_a_different_song_is_refused():
    backend = MenuBackend({})
    before = backend.popup_menu_hosts(menu_attempt())
    backend.hosts[77] = popup_menu('Play “Bewitched”', 'Add to Queue')
    with pytest.raises(UnsupportedState, match='different song'):
        backend._resolve_add_item(FakeScope(window()), menu_attempt(), before)


def test_truncated_play_label_still_matches_its_song():
    backend = MenuBackend({})
    before = backend.popup_menu_hosts(menu_attempt('A Very Long Song Title Indeed'))
    backend.hosts[77] = popup_menu('Play “A Very Long Song…”', 'Add to Queue')
    item, _, _ = backend._resolve_add_item(FakeScope(window()), menu_attempt('A Very Long Song Title Indeed'),
                                           before)
    assert item.CurrentName == 'Add to Queue'


def test_two_new_menus_are_ambiguous():
    backend = MenuBackend({})
    before = backend.popup_menu_hosts(menu_attempt())
    backend.hosts[77] = popup_menu('Play “Happier Than Ever”', 'Add to Queue')
    backend.hosts[78] = popup_menu('Play “Happier Than Ever”', 'Add to Queue')
    with pytest.raises(UnsupportedState, match='found 2'):
        backend._resolve_add_item(FakeScope(window()), menu_attempt(), before)


def test_main_window_menu_is_used_without_looking_at_popups():
    calls = []
    backend = MenuBackend({})
    backend.popup_hosts = lambda pid: calls.append(pid) or []
    tree = menu_tree(add_item())
    item, _, scope = backend._resolve_add_item(FakeScope(tree), menu_attempt(), {})
    assert item.CurrentName == 'Add to Queue' and calls == []


def test_popup_without_apple_ancestry_is_refused():
    backend = MenuBackend({})
    before = backend.popup_menu_hosts(menu_attempt())
    backend.hosts[77] = popup_menu('Add to Queue', owner_class='Chrome_WidgetWin_1')
    with pytest.raises(UnsupportedState, match='not inside an Apple Music menu'):
        backend._resolve_add_item(FakeScope(window()), menu_attempt(), before)


# ------------------------------------- closed panel / collapsed search box
# Fakes follow what the approved Nov 23 experiment showed on the real app.

class FlipToggle:
    """Playing Next toggle: opening shows "No upcoming songs."."""

    def __init__(self, root, state):
        self.root, self.CurrentToggleState, self.calls = root, state, 0
        self.label = El('No upcoming songs.', kind=50020)

    def Toggle(self):
        self.calls += 1
        self.CurrentToggleState = 1 - self.CurrentToggleState
        if self.CurrentToggleState == 1:
            self.label.parent = self.root
            self.root.children.append(self.label)
        elif self.label in self.root.children:
            self.root.children.remove(self.label)


class Clicker:
    def __init__(self, effect):
        self.effect, self.calls = effect, 0

    def Invoke(self):
        self.calls += 1
        self.effect()


def collapsed_tree(queue_open=0):
    root = El('Apple Music', klass='WinUIDesktopWin32WindowClass', kind=50032)
    toggle = FlipToggle(root, queue_open)
    qbutton = El(aid='PlayQueueToggleButton', patterns={10015: toggle})
    hamburger = El('Open Navigation', aid='Hamburger_Button', kind=50000)
    search_button = El('Click to search', aid='Search_Button', kind=50000)
    box = El('Search', aid='TextBox', kind=50004, patterns={10002: object()})
    suggest = El(klass='AutoSuggestBox', kind=50026, children=[box], patterns={10000: object()})

    def open_pane():
        root.children.remove(search_button)
        suggest.parent = root
        root.children.append(suggest)
        hamburger.CurrentName = 'Close Navigation'

    def close_pane():
        root.children.remove(suggest)
        search_button.parent = root
        root.children.append(search_button)
        hamburger.CurrentName = 'Open Navigation'

    search_click, close_click = Clicker(open_pane), Clicker(close_pane)
    search_button.patterns = {10000: search_click}
    hamburger.patterns = {10000: close_click}
    for child in (qbutton, hamburger, search_button):
        child.parent = root
        root.children.append(child)
    return root, toggle, search_click, close_click


class PanelBackend(b.Uia2Backend):
    def __init__(self, scope):
        super().__init__(Client(), sleep=lambda s: None, window_valid=lambda w: True)
        self.scope = scope
        self.checks = 0

    def check(self, a):
        self.checks += 1


def panel_attempt(scope):
    attempt = b.Attempt(SONG, 'Happier Than Ever Billie Eilish', 'explicit', {}, scope, None,
                        threading.Event())
    return attempt


def test_closed_playing_next_is_opened_once_and_restored():
    root, toggle, _, _ = collapsed_tree(queue_open=0)
    scope = FakeScope(root)
    backend = PanelBackend(scope)
    attempt = panel_attempt(scope)
    backend.ensure_playing_next_open(attempt)
    assert toggle.calls == 1 and attempt.opened_playing_next
    assert backend.read_queue(scope) == {'state': 'empty', 'rows': []}
    assert [m['step'] for m in attempt.record['milestones']] == ['open_playing_next']
    backend._restore(attempt)
    assert toggle.calls == 2 and toggle.CurrentToggleState == 0


def test_open_playing_next_is_left_alone():
    root, toggle, _, _ = collapsed_tree(queue_open=1)
    toggle.label.parent = root
    root.children.append(toggle.label)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_playing_next_open(attempt)
    backend._restore(attempt)
    assert toggle.calls == 0 and not attempt.opened_playing_next


def test_collapsed_search_is_opened_and_closed_again():
    root, _, search_click, close_click = collapsed_tree(queue_open=1)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_search_box(attempt)
    assert search_click.calls == 1 and attempt.opened_search
    field, _ = backend._search_field(backend.scope)
    assert field.CurrentAutomationId == 'TextBox'
    backend._restore(attempt)
    assert close_click.calls == 1
    assert backend.scope.all_by(30011, 'Search_Button')  # collapsed again


def test_visible_search_box_needs_no_click():
    root, _, search_click, _ = collapsed_tree(queue_open=1)
    search_click.effect()  # already expanded by the streamer
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_search_box(attempt)
    backend._restore(attempt)
    assert search_click.calls == 0 and not attempt.opened_search


def test_sidebar_left_open_when_close_button_is_not_recognized():
    root, _, _, close_click = collapsed_tree(queue_open=1)
    backend = PanelBackend(FakeScope(root))
    attempt = panel_attempt(backend.scope)
    backend.ensure_search_box(attempt)
    hamburger = backend.scope.all_by(30011, 'Hamburger_Button')[0]
    hamburger.CurrentName = 'Something else'
    backend._restore(attempt)
    assert close_click.calls == 0  # never clicks an unrecognized button


def test_search_box_that_never_appears_stops_before_any_song_action():
    root, _, search_click, _ = collapsed_tree(queue_open=1)
    search_click.effect = lambda: None  # click does nothing
    backend = PanelBackend(FakeScope(root))
    with pytest.raises(b.PreAddAbort, match='search box'):
        backend.ensure_search_box(panel_attempt(backend.scope))


def test_restore_problems_never_change_the_result():
    class RestoreFails(FakeBackend):
        def ensure_playing_next_open(self, a):
            a.opened_playing_next = True

        def _queue_toggle(self, scope):
            raise UnsupportedState('toggle vanished')
    records = []
    backend = RestoreFails([q(), q(), q(), q(), q(T), q(T)], record_sink=records.append)
    result = backend.deliver(SONG, gate_ok)
    assert result.verified
    assert 'toggle vanished' in records[0]['restore_error']


def test_no_restore_writes_after_a_timeout_stop():
    class Opened(FakeBackend):
        restored = False

        def ensure_playing_next_open(self, a):
            a.opened_playing_next = True

        def _queue_toggle(self, scope):
            Opened.restored = True
            raise AssertionError('must not be reached')
    stop = threading.Event()
    stop.set()
    backend = Opened([q()])
    backend.deliver(SONG, gate_ok, stop)
    assert not Opened.restored


# ------------------------------------------------------------------ bridge

class SlowBackend:
    def __init__(self, delay):
        self.delay = delay
        self.calls = 0
        self.stops = []

    def deliver(self, track, gate, stop, position='end'):
        self.calls += 1
        self.stops.append(stop)
        time.sleep(self.delay)
        return Delivery(True, 'ok')

    def inspect_queue(self, track, stop=None):
        return Delivery(True, 'present')


def test_bridge_serializes_and_returns_results():
    backend = SlowBackend(0)
    bridge = Uia2Bridge(backend_factory=lambda: backend)
    assert bridge.deliver(SONG, gate_ok).verified
    assert bridge.check_present(SONG).verified


def test_bridge_timeout_sets_stop_and_refuses_new_work_until_call_returns():
    backend = SlowBackend(0.6)
    bridge = Uia2Bridge(backend_factory=lambda: backend, deliver_timeout=0.1)
    result = bridge.deliver(SONG, gate_ok)
    assert result.uncertain
    assert backend.stops[0].is_set()
    refused = bridge.deliver(SONG, gate_ok)
    assert not refused.verified and 'not finished' in refused.reason
    assert backend.calls == 1  # no replacement call was started
    deadline = time.monotonic() + 3
    while bridge.stuck and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not bridge.stuck


def test_bridge_startup_failure_is_a_safe_failure():
    def broken():
        raise OSError('no COM')
    bridge = Uia2Bridge(backend_factory=broken)
    result = bridge.deliver(SONG, gate_ok)
    assert not result.verified and not result.uncertain


class InspectBackend(PanelBackend):
    def __init__(self, scope):
        super().__init__(scope)
        self.find_window = lambda: {'hwnd': 5, 'pid': 99, 'minimized': True}
        self.window_state = lambda w: dict(w)
        self.witness_factory = lambda: Witness()
        self.sampler = lambda: dict(SAMPLE)
        self.records = []
        self.record_sink = self.records.append

    def make_scope(self, window):
        return self.scope


# ------------------------------------------- rows still settling after opening
# Seen live on Nov 23, 2026: right after Playing Next opened, one read found
# overlapping rows and another an unrecognized row; a retry seconds later read
# fine. Only reads are repeated, never a write.

class SettlingBackend(b.Uia2Backend):
    def __init__(self, outcomes):
        super().__init__(Client(), sleep=lambda s: None)
        self.outcomes = list(outcomes)
        self.reads = 0

    def read_queue(self, scope):
        self.reads += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_queue_read_is_repeated_while_rows_settle():
    good = {'state': 'visible', 'rows': []}
    backend = SettlingBackend([b.QueueSettling('Playing Next rows are out of order or overlap.'),
                               m.QueueLayoutError('Unrecognized Playing Next row layout.'), good])
    assert backend.read_queue_settled(None) is good and backend.reads == 3


def test_queue_read_is_not_repeated_for_history_or_a_closed_panel():
    backend = SettlingBackend([UnsupportedState('Apple Music is showing History.'),
                               {'state': 'visible', 'rows': []}])
    with pytest.raises(UnsupportedState, match='History'):
        backend.read_queue_settled(None)
    assert backend.reads == 1


def test_queue_read_gives_up_after_a_short_wait():
    backend = SettlingBackend([b.QueueSettling('rows overlap')] * 50)
    with pytest.raises(UnsupportedState, match='overlap'):
        backend.read_queue_settled(None)
    assert backend.reads == b.QUEUE_SETTLE_TRIES


def test_overlapping_rows_are_reported_as_settling():
    rows = [queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10),
            queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 30)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    with pytest.raises(b.QueueSettling):
        plain_backend().read_queue(FakeScope(window(lst)))


def test_queue_check_waits_for_rows_to_settle():
    manual = El(aid='PlayQueueListViewManual', kind=50008,
                children=[queue_row('Happier Than Ever', 'Billie Eilish — Happier Than Ever', '4:59', 10)])
    root = window(tab('Playing Next', 1), tab('History', 0), manual)
    backend = InspectBackend(FakeScope(root))
    real_read = backend.read_queue
    failures = [b.QueueSettling('rows overlap')]

    def flaky(scope):
        if failures:
            raise failures.pop()
        return real_read(scope)

    backend.read_queue = flaky
    assert backend.inspect_queue(SONG).verified


# ------------------------------------- the streamer opening Apple Music
# Live, Nov 24, 2026: clicking into Apple Music during a request un-minimized
# it and switched background delivery off.

from spindle.uia2 import focus as _focus  # noqa: E402


class StreamerWitness(Witness):
    """The taskbar came to the front once `opened()` is true."""

    def __init__(self, opened):
        super().__init__()
        self.opened = opened

    def samples_since(self, index):
        samples = [dict(SAMPLE, foreground=5, foreground_pid=555)] if self.opened() else []
        return samples[index:]

    def summary(self, baseline, pid, first_write_ns=0):
        result = super().summary(baseline, pid, first_write_ns)
        if self.opened():
            result.update(app_switches=[_focus.USER_SWITCH_TO_APPLE], streamer_switch=True)
        return result


def test_unminimized_by_the_streamer_after_a_write_stops_without_pausing():
    holder = {}
    witness = StreamerWitness(lambda: 'search' in holder['backend'].log)
    backend = minimized_backend([q()], [True], witness=witness)
    holder['backend'] = backend
    backend.window_state = lambda w: dict(w, minimized='search' not in backend.log)
    result = backend.deliver(SONG, gate_ok)
    assert not result.interference and not result.add_attempted and 'add' not in backend.log
    assert 'opened Apple Music' in result.reason


def test_unminimized_by_the_streamer_after_add_is_not_interference():
    holder = {}
    witness = StreamerWitness(lambda: 'add' in holder['backend'].log)
    backend = minimized_backend([q(), q(), q(), q(), q(T), q(T)], [True], witness=witness)
    holder['backend'] = backend
    backend.window_state = lambda w: dict(w, minimized='add' not in backend.log)
    result = backend.deliver(SONG, gate_ok)
    assert result.verified and not result.interference


# ------------------------------------- search rows that credit only the lead artist
# Read live on Nov 24, 2026 (attempt record "songs_seen"): Apple Music listed
# "yes, and? (Remix) Ariana Grande Explicit" for the remix with Mariah Carey.

REMIX_TRACK = Track('yes, and? (Remix)', 'Ariana Grande & Mariah Carey', 'eternal sunshine', 0, '1',
                    explicitness='cleaned')


def song_card(name, title, artist, top):
    more = El('More', aid='MoreButton', kind=50000, rect=(80, top + 5, 95, top + 20))
    return El(name, klass='GridViewItem', rect=(0, top, 100, top + 40),
              children=[El(title, kind=50020), El(artist, kind=50020), more])


def search_page(*cards):
    grid = El(aid='ContentGridView', klass='GridView', children=list(cards))
    shelf = El('Songs', aid='ShelfSectionContent', klass='NamedContainerAutomationPeer', children=[grid])
    section = El('Songs', klass='ListViewItem', children=[shelf])
    results = El(klass='ListView', rect=(0, 0, 1000, 1000), children=[section])
    content = El('Content', klass='LandmarkTarget', children=[results])
    return El('Apple Music', klass='WinUIDesktopWin32WindowClass', kind=50032,
              children=[El(aid='SearchPageStatus'), content])


def inventory_of(*cards, track=REMIX_TRACK):
    backend = plain_backend()
    query = m.search_query(track.title, track.artist)

    class Value:
        CurrentValue = query

    backend._search_field = lambda scope: (None, Value())
    attempt = b.Attempt(track, query, 'explicit', {}, FakeScope(search_page(*cards)), None, threading.Event())
    candidates, _, _ = backend.inventory(attempt)
    return candidates, attempt.record


def test_remix_row_crediting_only_the_lead_artist_is_found():
    candidates, record = inventory_of(
        song_card('yes, and? Ariana Grande Explicit', 'yes, and?', 'Ariana Grande', 10),
        song_card('yes, and? (Remix) Ariana Grande Explicit', 'yes, and? (Remix)', 'Ariana Grande', 60),
        song_card('yes, and? (Remix) Ariana Grande', 'yes, and? (Remix)', 'Ariana Grande', 110))
    assert [c['variant'] for c in candidates] == ['explicit', 'unlabeled']
    assert all(c['name'].startswith('yes, and? (Remix)') for c in candidates)
    assert record['artist_credit'] == 'lead artist only'


def test_rows_crediting_every_artist_are_preferred():
    candidates, record = inventory_of(
        song_card('yes, and? (Remix) Ariana Grande Explicit', 'yes, and? (Remix)', 'Ariana Grande', 10),
        song_card('yes, and? (Remix) Ariana Grande Mariah Carey Explicit', 'yes, and? (Remix)',
                  'Ariana Grande, Mariah Carey', 60))
    assert len(candidates) == 1 and candidates[0]['top'] == 60
    assert 'artist_credit' not in record


def test_other_versions_by_the_lead_artist_are_never_used():
    candidates, record = inventory_of(
        song_card('yes, and? Ariana Grande Explicit', 'yes, and?', 'Ariana Grande', 10),
        song_card('yes, and? (extended mix) Ariana Grande', 'yes, and? (extended mix)', 'Ariana Grande', 60))
    assert candidates == []
    assert record['songs_seen'] == ['yes, and? Ariana Grande Explicit', 'yes, and? (extended mix) Ariana Grande']


def test_remix_row_named_with_the_lead_but_crediting_both_is_an_exact_match():
    # Exactly what Apple Music showed for the remix (read live, Nov 24, 2026).
    candidates, record = inventory_of(
        song_card('yes, and? (Remix) Ariana Grande Explicit', 'yes, and? (Remix)', 'Ariana Grande, Mariah Carey', 10),
        song_card('yes, and? (Remix) Ariana Grande', 'yes, and? (Remix)', 'Ariana Grande, Mariah Carey', 60),
        song_card('yes, and? Ariana Grande Explicit', 'yes, and?', 'Ariana Grande, Mariah Carey', 110),
        song_card('yes, and? Ariana Grande', 'yes, and?', 'Ariana Grande', 160))
    assert [(c['variant'], c['top']) for c in candidates] == [('explicit', 10), ('unlabeled', 60)]
    assert 'artist_credit' not in record
