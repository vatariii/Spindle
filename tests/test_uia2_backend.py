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
    CurrentName = 'Add to Queue'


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

    def summary(self, baseline, pid):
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

    def search(self, a):
        if self.fail_at == 'search':
            raise RuntimeError('COM failure in search')
        self.log.append('search')

    def navigate(self, a):
        self.log.append('navigate')
        return {'row': None, 'more': None}

    def open_more_and_resolve_add(self, a, candidate):
        self.log.append('more')
        return Item(), Invoke(self.log, 'add', self.add_effect)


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


def test_queue_above_validated_scope_defers_without_write():
    third = dict(A, title='Other')
    backend = FakeBackend([q(A, dict(A, title='B'), third)])
    result = backend.deliver(SONG, gate_ok)
    assert not result.verified and not result.uncertain
    assert 'search' not in backend.log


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
    backend.window_valid = lambda w: False
    result = backend.deliver(SONG, gate_ok)
    assert 'search' not in backend.log and not result.uncertain


def test_stop_flag_blocks_writes():
    backend = FakeBackend([q()])
    stop = threading.Event()
    stop.set()
    result = backend.deliver(SONG, gate_ok, stop)
    assert 'add' not in backend.log and not result.uncertain


def test_sampled_interference_before_add_aborts_and_flags():
    backend = FakeBackend([q()])
    apple_fg = dict(SAMPLE, foreground=7, foreground_pid=99)
    calls = {'n': 0}

    def sampler():
        calls['n'] += 1
        return dict(SAMPLE) if calls['n'] == 1 else apple_fg
    backend.sampler = sampler
    result = backend.deliver(SONG, gate_ok)
    assert result.interference and not result.add_attempted and 'search' not in backend.log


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
    assert 'paused' in result.reason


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
    assert steps == ['add_invoke_begin', 'add_invoke_returned']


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
    return El(klass='WinUIDesktopWin32WindowClass', children=[toggle, *children])


def plain_backend():
    return b.Uia2Backend(Client(), sleep=lambda s: None)


def test_read_queue_parses_visible_rows_in_order():
    rows = [queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 60),
            queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    state = plain_backend().read_queue(FakeScope(window(lst)))
    assert [r['title'] for r in state['rows']] == ['Needed Me', 'good 4 u']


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


def test_read_queue_refuses_scrolled_rows():
    rows = [queue_row('Needed Me', 'Rihanna — ANTI', '3:12', 10),
            queue_row('good 4 u', 'Olivia Rodrigo — SOUR', '2:58', 60, rect=False)]
    lst = El(aid='PlayQueueListViewManual', kind=50008, children=rows)
    with pytest.raises(UnsupportedState, match='too long'):
        plain_backend().read_queue(FakeScope(window(lst)))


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
    item, _ = plain_backend()._resolve_add_item(scope)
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


def test_titlebar_system_menu_is_not_an_open_menu():
    system = El('System', kind=50011)
    bar = El(aid='SystemMenuBar', children=[system])
    title = El(aid='TitleBar', children=[bar])
    root = El(klass='WinUIDesktopWin32WindowClass', children=[title])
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
                  El(aid='TitleBar', children=[El(aid='SystemMenuBar', children=[system])]))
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


# ------------------------------------------------------------------ bridge

class SlowBackend:
    def __init__(self, delay):
        self.delay = delay
        self.calls = 0
        self.stops = []

    def deliver(self, track, gate, stop):
        self.calls += 1
        self.stops.append(stop)
        time.sleep(self.delay)
        return Delivery(True, 'ok')

    def verify_present(self, track):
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
