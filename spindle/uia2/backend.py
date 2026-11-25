"""Background delivery alpha: one guarded request attempt.

Sequence, with every Apple Music write preceded by a guard check:

1. Identify the single visible Apple Music window and start the passive
   focus observer. Open Playing Next if it is closed (TogglePattern). Read
   it twice; both reads must agree and every row must be visible and
   parseable.
2. If the song is already queued, report it without any write.
3. Reveal a collapsed search box if needed (Search_Button Invoke). Set the
   Search text (ValuePattern) and submit (AutoSuggestBox Invoke), or
   reuse a results page that already shows exactly this query.
4. Find the requested recording in the verified Songs section, scrolling the
   section into view at most once (ScrollItemPattern).
5. Open that row's More menu (Invoke) and resolve one visible, enabled
   "Add to Queue" item inside an Apple Music MenuFlyout, twice.
6. Re-read the queue, re-check the guard, then commit the durable
   ``add_in_flight`` gate. Only if the commit succeeds is Add to Queue invoked,
   exactly once. Play Next is never used.
7. Read the queue twice; success requires the old queue unchanged plus exactly
   one new matching row at the end. Anything else is uncertain and is only
   ever re-checked read-only.

Pre-Add failures are proven no-write failures. A More menu opened before an
abort can remain open; the next attempt then waits until it is closed.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..models import Track
from ..native_queue import Delivery
from . import matching as m
from .focus import FocusGuard, FocusWitness, ForegroundChangedError, InterferenceError, snapshot
from .session import (APPLE_WINDOW_CLASS, AUTOMATION_ID_PROP, BUTTON_CONTROL, CLASS_NAME_PROP,
                      CONTROL_TYPE_PROP, INVOKE_PATTERN, LISTITEM_CONTROL, MENUITEM_CONTROL,
                      NAME_PROP, SCROLL_ITEM_PATTERN, TEXT_CONTROL, TOGGLE_PATTERN, VALUE_PATTERN,
                      Uia2Scope, UnsupportedState, apple_popup_hosts, current_window_state,
                      find_apple_window)

LIST_CONTROL = 50008
MENUBAR_CONTROL = 50010
WINDOW_CONTROL = 50032
TITLEBAR_CONTROL = 50037
SEARCH_ANCHORS = ('Top Results', 'Songs', 'Albums', 'Artists')
# Toggle buttons inside the Playing Next panel (observed live, English UI).
PANEL_TOGGLES = ('Playing Next', 'History', 'AutoPlay')
# Waits validated in the pilots; bounded so no attempt can loop indefinitely.
QUEUE_REREAD_DELAY = 0.45
# Right after Playing Next opens or scrolls, rows can overlap or lack text for
# a moment (seen live on Nov 23, 2026). Such reads are repeated briefly; only
# reads, never a write.
QUEUE_SETTLE_TRIES = 6
QUEUE_SETTLE_DELAY = 0.3
SUBMIT_SETTLE = 1.1
NAVIGATION_TIMEOUT = 12.0
MENU_SETTLE = (0.45, 0.65)
VERIFY_DELAYS = (0.85, 0.95)
SCROLL_PATTERN = 10004
NO_SCROLL = -1.0  # UIA_ScrollPatternNoScroll: leave the horizontal position alone
PANEL_WAIT_STEPS = 15  # x 0.2 s for Playing Next or the search box to appear


def compact_queue(state: dict, keep: int = 6) -> dict:
    """Queue snapshot for attempt records: row count plus first and last rows."""
    rows = state.get('rows', [])
    return {'state': state.get('state'), 'row_count': len(rows), 'head': rows[:keep], 'tail': rows[-keep:]}


def menu_label(position: str) -> str:
    """The only menu item each position may invoke. Never generic Play."""
    return 'play next' if position == 'next' else 'add to queue'


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class QueueSettling(UnsupportedState):
    """Playing Next was readable but its rows were not laid out yet."""


class PreAddAbort(RuntimeError):
    """Stopped before Add to Queue; nothing was added."""

    def __init__(self, reason: str, interference: bool = False):
        super().__init__(reason)
        self.interference = interference


class NoExactMatch(PreAddAbort):
    """Apple Music's search never showed the exact recording; nothing was added."""


@dataclass
class Attempt:
    track: Track
    query: str
    wanted: str
    window: dict
    scope: Uia2Scope
    guard: FocusGuard
    stop: threading.Event
    record: dict = field(default_factory=dict)
    add_attempted: bool = False
    # Panels Spindle opened during this attempt and closes again afterwards.
    opened_playing_next: bool = False
    opened_search: bool = False
    # 'end' = Add to Queue (append); 'next' = Play Next (top of the queue).
    position: str = 'end'
    queue_scroll_original: float | None = None

    def mark(self, step: str):
        """Recorded immediately before each Apple Music write."""
        self.record.setdefault('milestones', []).append(
            {'step': step, 'utc': utc(), 'perf_ns': time.perf_counter_ns()})

    @property
    def first_write_ns(self) -> int | None:
        milestones = self.record.get('milestones') or []
        return milestones[0]['perf_ns'] if milestones else None


# ------------------------------------------------------------ chain shapes

def _section_chain(chain, name):
    return len(chain) >= 3 and chain[:3] == [('', name, 'ListViewItem'), ('', '', 'ListView'),
                                            ('', 'Content', 'LandmarkTarget')]


def _list_chain(chain):
    return len(chain) >= 2 and chain[:2] == [('', '', 'ListView'), ('', 'Content', 'LandmarkTarget')]


def _song_chain(chain):
    return (len(chain) >= 6 and chain[0][2] == 'GridViewItem'
            and chain[1:3] == [('ContentGridView', '', 'GridView'),
                               ('ShelfSectionContent', 'Songs', 'NamedContainerAutomationPeer')]
            and _section_chain(chain[3:], 'Songs'))


def _inside(inner, outer):
    return bool(inner and outer and inner[0] >= outer[0] and inner[1] >= outer[1]
                and inner[2] <= outer[2] and inner[3] <= outer[3])


class Uia2Backend:
    """Runs on the alpha COM worker thread. Not thread-safe by design."""

    def __init__(self, client, *, find_window=find_apple_window, window_valid=None, window_state=None,
                 popup_hosts=apple_popup_hosts, scope_for_hwnd=None,
                 witness_factory=FocusWitness, sampler=snapshot, sleep=time.sleep,
                 record_sink=None):
        self.client = client
        self.find_window = find_window
        if window_state is None:
            window_state = ((lambda w: dict(w) if window_valid(w) else None) if window_valid
                            else current_window_state)
        self.window_state = window_state
        self.popup_hosts = popup_hosts
        self.scope_for_hwnd = scope_for_hwnd or (
            lambda hwnd: Uia2Scope(self.client, self.client.element_from_handle(hwnd)))
        self.witness_factory = witness_factory
        self.sampler = sampler
        self.sleep = sleep
        self.record_sink = record_sink or (lambda record: None)

    # ------------------------------------------------------------- public

    def deliver(self, track: Track, gate, stop: threading.Event | None = None, position: str = 'end') -> Delivery:
        """One attempt. ``gate(before_snapshot) -> bool`` must commit add_in_flight.

        position 'end' uses Add to Queue; 'next' uses Play Next. Spindle only
        uses 'next' for one request at a time (the worker waits until the
        previous request has started playing), which keeps requests in order.
        """
        stop = stop or threading.Event()
        record = {'schema': 1, 'backend': 'uia2', 'started_utc': utc(),
                  'title': track.title, 'artist': track.artist,
                  'zero_focus_claimed': False}
        attempt = None
        witness = None
        baseline = None
        music_pid = None
        try:
            window = self.find_window()
            music_pid = window['pid']
            scope = self.make_scope(window)
            baseline = self.sampler()
            witness = self.witness_factory()
            try:
                witness.start()
            except Exception as exc:
                raise PreAddAbort('The focus observer could not start, so nothing was changed.') from exc
            guard = FocusGuard(baseline, music_pid, witness=witness, sampler=self.sampler)
            wanted = m.wanted_variant(track.explicitness, track.clean_requested)
            record['wanted_variant'] = wanted
            attempt = Attempt(track, m.search_query(track.title, track.artist), wanted,
                              window, scope, guard, stop, record, position=position)
            record['position'] = position
            result = self._run(attempt, gate)
        except PreAddAbort as exc:
            result = Delivery(False, str(exc), interference=exc.interference,
                              permanent=isinstance(exc, NoExactMatch) and not exc.interference)
            self._record_state(attempt, record)
        except m.QueryTooLong as exc:
            result = self._failure(attempt, str(exc))
            if not result.uncertain:
                result = Delivery(False, result.reason, permanent=True)
            self._record_state(attempt, record)
        except (UnsupportedState, ValueError, m.QueueLayoutError, m.AmbiguousSelection) as exc:
            result = self._failure(attempt, str(exc))
            self._record_state(attempt, record)
        except Exception as exc:
            result = self._failure(attempt, f'{type(exc).__name__}: {str(exc)[:160]}')
            self._record_state(attempt, record)
        finally:
            if attempt is not None:
                self._restore(attempt)
            focus_summary = None
            if witness is not None:
                try:
                    witness.stop()
                    focus_summary = witness.summary(
                        baseline, music_pid, attempt.first_write_ns if attempt is not None else None)
                except Exception as exc:
                    focus_summary = {'observer_errors': [type(exc).__name__]}
            record['focus'] = focus_summary
        if attempt is not None and attempt.window.get('minimized') and attempt.first_write_ns is not None:
            current = self.window_state(attempt.window)
            if current and not current.get('minimized'):
                record['unminimized_after_write'] = True
                streamer = bool(focus_summary and focus_summary.get('streamer_switch'))
                record['unminimized_by_streamer'] = streamer
                if not result.interference and not streamer:
                    result = Delivery(result.verified, result.reason + ' Apple Music was un-minimized during '
                                      'the attempt; background delivery was paused.', result.uncertain, True,
                                      result.add_attempted, result.warnings, permanent=False)
        if focus_summary:
            warnings = tuple(focus_summary.get('warnings', ()))
            interference = bool(focus_summary.get('interference')) or result.interference
            reason = result.reason
            if focus_summary.get('interference') and not result.interference:
                reason += ' Apple Music took focus during the attempt; background delivery was paused.'
            result = Delivery(result.verified, reason, result.uncertain, interference,
                              result.add_attempted, warnings,
                              permanent=result.permanent and not interference and not result.uncertain)
        record.update(finished_utc=utc(), verified=result.verified, uncertain=result.uncertain,
                      add_attempted=result.add_attempted, interference=result.interference,
                      reason=result.reason)
        try:
            self.record_sink(record)
        except Exception:
            pass
        return result

    def inspect_queue(self, track: Track, stop: threading.Event | None = None) -> Delivery:
        """Look at Playing Next for the song, opening the panel if needed.

        Guarded like a delivery (observer, guard before each write), but the
        only writes are opening/closing Playing Next and scrolling it, all put
        back afterwards. Result: verified=True if the song is in the queue;
        verified=False, uncertain=False if the queue was read and it is not
        there; uncertain=True if the queue could not be read.
        """
        stop = stop or threading.Event()
        record = {'schema': 1, 'backend': 'uia2-check', 'started_utc': utc(),
                  'title': track.title, 'artist': track.artist, 'zero_focus_claimed': False}
        attempt = witness = baseline = None
        music_pid = None
        try:
            window = self.find_window()
            music_pid = window['pid']
            scope = self.make_scope(window)
            baseline = self.sampler()
            witness = self.witness_factory()
            witness.start()
            guard = FocusGuard(baseline, music_pid, witness=witness, sampler=self.sampler)
            attempt = Attempt(track, '', '', window, scope, guard, stop, record, position='next')
            self.check(attempt)
            self.ensure_playing_next_open(attempt)
            self.ensure_queue_edge_visible(attempt)
            first = self.read_queue_settled(scope)
            self.sleep(QUEUE_REREAD_DELAY)
            second = self.read_queue_settled(scope)
            record['queue'] = compact_queue(first)
            if not m.same_queue(first, second):
                result = Delivery(False, 'Playing Next changed while it was being checked.', uncertain=True)
            elif m.already_queued(first, track.title, track.artist):
                result = Delivery(True, 'The song is in Apple Music Playing Next.')
            else:
                result = Delivery(False, 'The song is not in Apple Music Playing Next.')
        except PreAddAbort as exc:
            result = Delivery(False, str(exc), uncertain=True, interference=exc.interference)
        except Exception as exc:
            result = Delivery(False, f'Playing Next could not be checked: {str(exc)[:160]}', uncertain=True)
        finally:
            if attempt is not None:
                self._restore(attempt)
            focus_summary = None
            if witness is not None:
                try:
                    witness.stop()
                    focus_summary = witness.summary(
                        baseline, music_pid, attempt.first_write_ns if attempt is not None else None)
                except Exception as exc:
                    focus_summary = {'observer_errors': [type(exc).__name__]}
        if focus_summary and focus_summary.get('interference') and not result.interference:
            result = Delivery(result.verified, result.reason + ' Apple Music took focus during the check.',
                              result.uncertain, True, False, tuple(focus_summary.get('warnings', ())))
        record.update(focus=focus_summary, finished_utc=utc(), verified=result.verified,
                      uncertain=result.uncertain, interference=result.interference, reason=result.reason)
        try:
            self.record_sink(record)
        except Exception:
            pass
        return result

    def verify_present(self, track: Track) -> Delivery:
        """Read Playing Next only. No search, menu or queue action."""
        try:
            window = self.find_window()
            scope = self.make_scope(window)
            first = self.read_queue_settled(scope)
            self.sleep(QUEUE_REREAD_DELAY)
            second = self.read_queue_settled(scope)
            if not m.same_queue(first, second):
                return Delivery(False, 'Playing Next changed while it was being checked.')
            if m.already_queued(first, track.title, track.artist):
                return Delivery(True, 'The song is in Apple Music Playing Next.')
            return Delivery(False, 'The song is not visible in Apple Music Playing Next.')
        except (UnsupportedState, m.QueueLayoutError) as exc:
            return Delivery(False, str(exc))
        except Exception as exc:
            return Delivery(False, f'Playing Next could not be read ({type(exc).__name__}).')

    def make_scope(self, window: dict) -> Uia2Scope:
        return Uia2Scope(self.client, self.client.element_from_handle(window['hwnd']))

    # ----------------------------------------------------------- sequence

    def _record_state(self, attempt, record):
        """After an early stop (never after Add), note what Apple Music exposed."""
        if attempt is None or attempt.add_attempted:
            return
        try:
            record['state_at_failure'] = self.describe_state(attempt.scope)
        except Exception as exc:
            record['state_at_failure'] = {'error': type(exc).__name__}

    def _failure(self, attempt, reason) -> Delivery:
        if attempt is not None and attempt.add_attempted:
            return Delivery(False, 'The song was sent to Apple Music, but the result could not be '
                            'confirmed: ' + reason, uncertain=True, add_attempted=True)
        return Delivery(False, reason)

    def _run(self, a: Attempt, gate) -> Delivery:
        self.check(a)
        self.ensure_playing_next_open(a)
        self.ensure_queue_edge_visible(a)
        before = self.read_queue_settled(a.scope)
        self.sleep(QUEUE_REREAD_DELAY)
        again = self.read_queue_settled(a.scope)
        a.record['queue_before'] = compact_queue(before)
        if not m.same_queue(before, again):
            raise PreAddAbort('Playing Next changed while it was being read; nothing was added.')
        if a.position == 'next' and m.is_next(before, a.track.title, a.track.artist):
            return Delivery(True, 'This song is already next in Apple Music Playing Next, so nothing was added.')
        if a.position != 'next' and m.already_queued(before, a.track.title, a.track.artist, tail=m.TAIL_ROWS):
            # Only the last few songs count: a requested song far back in a
            # long playlist is still added, so the requester hears it soon.
            return Delivery(True, 'This song is already at the end of Apple Music Playing Next, so nothing '
                            'was added.')
        self.ensure_no_open_menu(a)
        self.search(a)
        candidate = self.navigate(a)
        if not m.same_queue(before, self.read_queue_settled(a.scope)):
            raise PreAddAbort('Playing Next changed during search; nothing was added.')
        item, invoke = self.open_more_and_resolve_add(a, candidate)
        if not m.same_queue(before, self.read_queue_settled(a.scope)):
            raise PreAddAbort('Playing Next changed before Add to Queue; nothing was added.')
        self.check(a)
        if m.norm(item.CurrentName) != menu_label(a.position):
            raise PreAddAbort('The Apple Music menu changed; nothing was added.')
        if not gate(before):
            raise PreAddAbort('This request is no longer assigned to this attempt; nothing was added.')
        # From here on, an Add may reach Apple Music: never retried automatically.
        a.add_attempted = True
        a.mark('add_invoke_begin')
        invoke.Invoke()
        a.mark('add_invoke_returned')
        self.sleep(VERIFY_DELAYS[0])
        self.ensure_queue_edge_visible(a)
        first = self.read_queue_settled(a.scope)
        self.sleep(VERIFY_DELAYS[1])
        second = self.read_queue_settled(a.scope)
        a.record['queue_after'] = [compact_queue(first), compact_queue(second)]
        confirm = m.verified_play_next if a.position == 'next' else m.verified_append
        if confirm(before, first, second, a.track.title, a.track.artist):
            where = 'next in' if a.position == 'next' else 'to'
            return Delivery(True, f'Added {where} Apple Music Playing Next and confirmed.', add_attempted=True)
        return Delivery(False, 'The song was sent to Apple Music, but Playing Next did not show exactly one '
                        'new copy where expected. Spindle will only check, never add it again.',
                        uncertain=True, add_attempted=True)

    def check(self, a: Attempt):
        if a.stop.is_set():
            raise PreAddAbort('The attempt was stopped after a timeout.')
        current = self.window_state(a.window)
        if not current:
            raise PreAddAbort('The Apple Music window changed or closed.')
        if a.window.get('minimized') and not current.get('minimized'):
            if a.first_write_ns is not None and a.guard.streamer_switched():
                raise PreAddAbort('You opened Apple Music during the request, so it stopped safely and '
                                  'will try again later.')
            if a.first_write_ns is not None:
                raise PreAddAbort('Apple Music was un-minimized after Spindle started changing things, '
                                  'with no sign of a click elsewhere first. Background delivery was paused.',
                                  interference=True)
            raise PreAddAbort('Apple Music was restored before Spindle changed anything, so the attempt '
                              'stopped and will try again later.')
        if self.client.autosetfocus_enabled():
            raise PreAddAbort('UI Automation focus protection changed unexpectedly.')
        try:
            a.guard.check(after_write=a.first_write_ns is not None)
        except InterferenceError as exc:
            raise PreAddAbort(str(exc) + ' Background delivery was paused.', interference=True) from exc
        except ForegroundChangedError as exc:
            raise PreAddAbort('You switched windows during the attempt, so it stopped safely and will '
                              'try again later.') from exc

    # -------------------------------------------------------------- queue

    def panel_toggles(self, scope) -> dict:
        """Read-only states of the Playing Next panel's own toggle buttons."""
        states = {}
        for label in PANEL_TOGGLES:
            for element in scope.all_by(NAME_PROP, label):
                if str(element.CurrentClassName or '') != 'ToggleButton':
                    continue
                try:
                    toggle = scope.pattern(element, TOGGLE_PATTERN, 'IUIAutomationTogglePattern')
                    states[label] = int(toggle.CurrentToggleState)
                except Exception:
                    states[label] = None
                break
        return states

    def _queue_toggle(self, scope):
        toggles = scope.all_by(AUTOMATION_ID_PROP, 'PlayQueueToggleButton')
        if len(toggles) != 1:
            raise UnsupportedState('The Apple Music Playing Next button was not found.')
        return scope.pattern(toggles[0], TOGGLE_PATTERN, 'IUIAutomationTogglePattern')

    def _queue_content_shown(self, scope) -> bool:
        lists = [e for e in scope.all_by(CONTROL_TYPE_PROP, LIST_CONTROL)
                 if str(e.CurrentAutomationId or '').startswith('PlayQueueListView')]
        empty = sum(len(scope.all_by(NAME_PROP, n)) for n in ('No upcoming songs.', 'No upcoming songs'))
        return bool(lists) or empty > 0

    def ensure_playing_next_open(self, a: Attempt):
        """Open a closed Playing Next panel; it is closed again in _restore().

        Validated with a controlled run on Nov 23, 2026: TogglePattern opened
        and closed the panel with no sampled focus change and no WinEvents.
        """
        toggle = self._queue_toggle(a.scope)
        if int(toggle.CurrentToggleState) == 1:
            return
        self.check(a)
        a.mark('open_playing_next')
        toggle.Toggle()
        a.opened_playing_next = True
        for _ in range(PANEL_WAIT_STEPS):
            self.sleep(0.2)
            if int(toggle.CurrentToggleState) == 1 and self._queue_content_shown(a.scope):
                return
        raise PreAddAbort('Apple Music did not open Playing Next, so nothing was added.')

    def read_queue(self, scope: Uia2Scope) -> dict:
        toggle = self._queue_toggle(scope)
        if int(toggle.CurrentToggleState) != 1:
            # Delivery opens it first (ensure_playing_next_open); read-only
            # checks never do, so they report it instead.
            raise UnsupportedState('Open Playing Next in Apple Music so requests can be added in the background.')
        tabs = self.panel_toggles(scope)
        if tabs.get('History') == 1 or tabs.get('Playing Next') == 0:
            # Observed live: History replaces the queue with past songs. Never
            # switched automatically; that would be an untested write.
            raise UnsupportedState('Apple Music is showing History. Switch the panel back to the '
                                   '"Playing Next" tab so requests can be added in the background.')
        lists = [e for e in scope.all_by(CONTROL_TYPE_PROP, LIST_CONTROL)
                 if str(e.CurrentAutomationId or '').startswith('PlayQueueListView')]
        manual = [e for e in lists if str(e.CurrentAutomationId) == 'PlayQueueListViewManual']
        empty_labels = sum(len(scope.all_by(NAME_PROP, n)) for n in ('No upcoming songs.', 'No upcoming songs'))
        playing_next_confirmed = tabs.get('Playing Next') == 1 and tabs.get('History') == 0
        if not manual:
            if not lists and empty_labels == 1:
                return {'state': 'empty', 'rows': []}
            if lists and playing_next_confirmed:
                # Observed live: while an album or playlist plays with nothing
                # added manually, Playing Next shows only the rest of it
                # ("PlayQueueListView"). The streamer's own queue is empty.
                # History uses the same ID, so this requires the Playing Next
                # tab to be positively selected.
                return {'state': 'empty', 'rows': []}
            raise UnsupportedState('Playing Next could not be read reliably.')
        if len(manual) != 1:
            raise UnsupportedState('Playing Next could not be read reliably.')
        if scope.rect(manual[0]) is None:
            raise QueueSettling('Playing Next could not be read reliably.')
        # Only the "Manually Added" list is the request queue. Album or
        # playlist continuation lists, however long, are ignored.
        # Rows are read in list order, including rows scrolled out of view:
        # their text is exposed even without a position (read live while
        # minimized, Nov 23, 2026). Rows that are on screen must appear in the
        # same order on screen, or the order is treated as uncertain.
        rows = []
        visible_bounds = []
        for row in scope.all_within(manual[0], CONTROL_TYPE_PROP, LISTITEM_CONTROL):
            labels = [str(t.CurrentName or '').strip()
                      for t in scope.all_within(row, CONTROL_TYPE_PROP, TEXT_CONTROL)]
            rows.append(m.parse_queue_row(scope.name(row), labels))
            bounds = scope.rect(row)
            if bounds is not None:
                visible_bounds.append(bounds)
        if not rows:
            raise QueueSettling('Playing Next has a list but no readable songs.')
        for upper, lower in zip(visible_bounds, visible_bounds[1:]):
            if upper[1] >= lower[1] or upper[3] > lower[1]:
                raise QueueSettling('Playing Next rows are out of order or overlap, so their order is uncertain.')
        return {'state': 'visible', 'rows': rows}

    def read_queue_settled(self, scope: Uia2Scope) -> dict:
        """read_queue, repeated briefly while the rows are still being laid out."""
        for attempt_no in range(QUEUE_SETTLE_TRIES):
            try:
                return self.read_queue(scope)
            except (QueueSettling, m.QueueLayoutError):
                if attempt_no == QUEUE_SETTLE_TRIES - 1:
                    raise
                self.sleep(QUEUE_SETTLE_DELAY)

    def _queue_scroller(self, scope):
        """The ScrollPattern that scrolls "Manually Added", or None.

        Observed live: the list itself is not scrollable; its parent
        ScrollViewer is.
        """
        manual = [e for e in scope.all_by(CONTROL_TYPE_PROP, LIST_CONTROL)
                  if str(e.CurrentAutomationId or '') == 'PlayQueueListViewManual']
        if len(manual) != 1:
            return None
        for element in (manual[0], scope.parent(manual[0])):
            if element is None or not bool(element):
                continue
            pattern = scope.optional_pattern(element, SCROLL_PATTERN, 'IUIAutomationScrollPattern')
            if pattern is not None and bool(pattern.CurrentVerticallyScrollable):
                return pattern
        return None

    def ensure_queue_edge_visible(self, a: Attempt):
        """Scroll Playing Next to the edge that matters for this attempt.

        Bottom for Add to Queue (the end of a long queue is loaded), top for
        Play Next and queue checks (the start of the queue).

        Validated while minimized on Nov 23, 2026 (SetScrollPercent on the
        panel ScrollViewer; no focus events). The original position is put
        back in _restore().
        """
        scroller = self._queue_scroller(a.scope)
        if scroller is None:
            return
        percent = float(scroller.CurrentVerticalScrollPercent)
        target = 0.0 if a.position == 'next' else 100.0
        if abs(percent - target) <= 0.5:
            return
        if a.queue_scroll_original is None:
            a.queue_scroll_original = percent
        self.check(a)
        a.mark('scroll_queue_top' if target == 0.0 else 'scroll_queue_bottom')
        scroller.SetScrollPercent(NO_SCROLL, target)
        self.sleep(0.5)

    # ------------------------------------------------------------- search

    def _persistent_system_menu(self, scope, element) -> bool:
        """The always-present "System" entry in Apple Music's window title bar.

        Identified by structure: MenuItem "System" inside MenuBar "System"
        inside the TitleBar of the Apple Music window. Automation IDs are not
        used because Windows exposed this same element as SystemMenuBar /
        TitleBar to one reader and MenuBar / (blank) to Spindle.exe on this PC.
        Real Apple Music menus open as MenuFlyout popups, never in the title bar.
        """
        chain = scope.parents(element, limit=5)
        types = scope.ancestor_types(element, limit=4)
        return (len(chain) >= 4 and len(types) >= 4
                and types[:4] == [MENUITEM_CONTROL, MENUBAR_CONTROL, TITLEBAR_CONTROL, WINDOW_CONTROL]
                and chain[0][1] == 'System' and chain[1][1] == 'System'
                and chain[3][2] == APPLE_WINDOW_CLASS)

    def ensure_no_open_menu(self, a: Attempt):
        for element in a.scope.all_by(CONTROL_TYPE_PROP, MENUITEM_CONTROL):
            if a.scope.rect(element) is None:
                continue
            if not self._persistent_system_menu(a.scope, element):
                label = (a.scope.name(element) or str(element.CurrentAutomationId or '') or 'unnamed')[:40]
                raise PreAddAbort(f'A menu is open in Apple Music ("{label}"). Close it and the request '
                                  'will continue.')

    def describe_state(self, scope) -> dict:
        """Read-only snapshot of what the queue reader and menu check see.

        Stored in the attempt record when an attempt stops early, so the cause
        can be diagnosed later. Only control names, IDs, classes and bounds.
        """
        state = {}
        toggles = scope.all_by(AUTOMATION_ID_PROP, 'PlayQueueToggleButton')
        state['queue_toggle_count'] = len(toggles)
        if len(toggles) == 1:
            try:
                toggle = scope.pattern(toggles[0], TOGGLE_PATTERN, 'IUIAutomationTogglePattern')
                state['queue_toggle_state'] = int(toggle.CurrentToggleState)
            except Exception as exc:
                state['queue_toggle_state'] = type(exc).__name__
        state['queue_lists'] = [
            {'aid': str(e.CurrentAutomationId or ''), 'rect': scope.rect(e),
             'rows': len(scope.all_within(e, CONTROL_TYPE_PROP, LISTITEM_CONTROL))}
            for e in scope.all_by(CONTROL_TYPE_PROP, LIST_CONTROL)
            if str(e.CurrentAutomationId or '').startswith('PlayQueue')
        ]
        state['empty_labels'] = sum(len(scope.all_by(NAME_PROP, n))
                                    for n in ('No upcoming songs.', 'No upcoming songs'))
        state['tabs'] = self.panel_toggles(scope)
        menus = []
        for e in scope.all_by(CONTROL_TYPE_PROP, MENUITEM_CONTROL):
            if scope.rect(e) is None:
                continue
            menus.append({'name': scope.name(e)[:40], 'aid': str(e.CurrentAutomationId or '')[:40],
                          'class': str(e.CurrentClassName or '')[:40], 'rect': scope.rect(e),
                          'ignored_as_titlebar': self._persistent_system_menu(scope, e),
                          'control_types': scope.ancestor_types(e, 4),
                          'ancestry': [(aid[:30], name[:30], klass[:40])
                                       for aid, name, klass in scope.parents(e, 6)]})
        state['visible_menu_items'] = menus
        return state

    def _visible_search_fields(self, scope):
        return [f for f in scope.all_by(AUTOMATION_ID_PROP, 'TextBox') if scope.rect(f) is not None]

    def _search_field(self, scope):
        fields = self._visible_search_fields(scope)
        if len(fields) != 1:
            raise UnsupportedState(f'Expected one visible Apple Music search box; found {len(fields)}.')
        field = fields[0]
        if m.norm(scope.name(field)) not in ('search', ''):
            raise UnsupportedState('The Apple Music search field was not recognized.')
        return field, scope.pattern(field, VALUE_PATTERN, 'IUIAutomationValuePattern')

    def ensure_search_box(self, a: Attempt):
        """Reveal a collapsed search box; the sidebar is closed in _restore().

        In a narrow window Apple Music replaces the search box with
        "Search_Button" ("Click to search"). Invoking it opens the sidebar with
        the search box and leaves it open; "Hamburger_Button" then reads
        "Close Navigation" (controlled run, Nov 23, 2026).
        """
        if self._visible_search_fields(a.scope):
            return
        buttons = [e for e in a.scope.all_by(AUTOMATION_ID_PROP, 'Search_Button')
                   if a.scope.rect(e) is not None]
        if len(buttons) != 1:
            raise UnsupportedState('The Apple Music search box is hidden and its search button was not found. '
                                   'Widen the Apple Music window so the search box shows.')
        invoke = a.scope.pattern(buttons[0], INVOKE_PATTERN, 'IUIAutomationInvokePattern')
        self.check(a)
        a.mark('open_search')
        invoke.Invoke()
        a.opened_search = True
        for _ in range(PANEL_WAIT_STEPS):
            self.sleep(0.2)
            if len(self._visible_search_fields(a.scope)) == 1:
                return
        raise PreAddAbort('Apple Music did not show its search box, so nothing was added.')

    def _restore(self, a: Attempt):
        """Put back panels this attempt opened. Best effort; never changes the result.

        Each step is guarded like any other write, so nothing is touched after
        a timeout stop, a window change or observed interference.
        """
        if not (a.opened_search or a.opened_playing_next or a.queue_scroll_original is not None):
            return
        try:
            if a.opened_search:
                hamburger = [e for e in a.scope.all_by(AUTOMATION_ID_PROP, 'Hamburger_Button')
                             if a.scope.rect(e) is not None]
                if len(hamburger) == 1 and m.norm(a.scope.name(hamburger[0])) == 'close navigation':
                    close = a.scope.pattern(hamburger[0], INVOKE_PATTERN, 'IUIAutomationInvokePattern')
                    self.check(a)
                    a.mark('restore_search')
                    close.Invoke()
                    a.opened_search = False
                else:
                    a.record['restore_note'] = 'The Apple Music sidebar was left open.'
            if a.queue_scroll_original is not None and not a.opened_playing_next:
                scroller = self._queue_scroller(a.scope)
                if scroller is not None:
                    self.check(a)
                    a.mark('restore_queue_scroll')
                    scroller.SetScrollPercent(NO_SCROLL, max(0.0, a.queue_scroll_original))
                a.queue_scroll_original = None
            if a.opened_playing_next:
                toggle = self._queue_toggle(a.scope)
                if int(toggle.CurrentToggleState) == 1:
                    self.check(a)
                    a.mark('restore_playing_next')
                    toggle.Toggle()
                a.opened_playing_next = False
        except Exception as exc:
            a.record['restore_error'] = f'{type(exc).__name__}: {str(exc)[:200]}'

    def _search_state(self, scope):
        status = scope.all_by(AUTOMATION_ID_PROP, 'SearchPageStatus')
        return (len(status), str(status[0].CurrentName or '')[:100] if len(status) == 1 else '',
                len(scope.all_by(CLASS_NAME_PROP, 'ListView')))

    def search(self, a: Attempt):
        self.ensure_search_box(a)
        _, value = self._search_field(a.scope)
        if m.norm(value.CurrentValue) == m.norm(a.query) and \
                len(a.scope.all_by(AUTOMATION_ID_PROP, 'SearchPageStatus')) == 1:
            # The visible results already belong to this exact query. They are
            # revalidated in navigate() before anything is selected.
            a.record['search'] = 'reused_results_page'
            return
        if m.norm(value.CurrentValue) != m.norm(a.query):
            self.check(a)
            a.mark('search_set')
            value.SetValue(a.query)
            if str(value.CurrentValue) != a.query:
                raise PreAddAbort('Apple Music did not keep the search text; nothing was added.')
        boxes = a.scope.all_by(CLASS_NAME_PROP, 'AutoSuggestBox')
        if len(boxes) != 1:
            raise UnsupportedState('The Apple Music search box was not recognized.')
        submit = a.scope.pattern(boxes[0], INVOKE_PATTERN, 'IUIAutomationInvokePattern')
        before = self._search_state(a.scope)
        self.check(a)
        a.mark('search_submit')
        submit.Invoke()
        self.sleep(SUBMIT_SETTLE)
        if self._search_state(a.scope) == before:
            raise PreAddAbort('Apple Music did not show new search results; nothing was added.')
        a.record['search'] = 'submitted'

    # --------------------------------------------------------- navigation

    def inventory(self, a: Attempt):
        scope = a.scope
        _, value = self._search_field(scope)
        if m.norm(value.CurrentValue) != m.norm(a.query) or \
                len(scope.all_by(AUTOMATION_ID_PROP, 'SearchPageStatus')) != 1:
            raise UnsupportedState('Expected full requested results page')
        sections = [e for e in scope.all_by(NAME_PROP, 'Songs') if _section_chain(scope.parents(e, 6), 'Songs')]
        lists = [e for e in scope.all_by(CLASS_NAME_PROP, 'ListView') if _list_chain(scope.parents(e, 5))]
        if len(lists) != 1 or scope.rect(lists[0]) is None:
            raise UnsupportedState('Main search ListView not uniquely visible')
        if len(sections) > 1:
            raise UnsupportedState('Apple Music showed more than one Songs section.')
        anchors = {name for name in SEARCH_ANCHORS
                   for e in scope.all_within(lists[0], NAME_PROP, name)
                   if _section_chain(scope.parents(e, 4), name)}
        if not anchors:
            raise UnsupportedState('Search-result section identity unverified')
        # Rows crediting every requested artist come first. Only if there are
        # none, a row with the exact title and the same lead artist is used
        # (Apple Music's song rows can leave off guest artists).
        exact, lead_only, songs_seen = [], [], []
        for row in scope.all_within(lists[0], CLASS_NAME_PROP, 'GridViewItem'):
            if not _song_chain(scope.parents(row, 9)):
                continue
            name = scope.name(row)
            labels = [m.norm(t.CurrentName) for t in scope.all_within(row, CONTROL_TYPE_PROP, TEXT_CONTROL)]
            credit = bucket = None
            if (m.classify_search_row(name, a.track.title, a.track.artist)
                    and m.labels_match(labels, a.track.title, a.track.artist)):
                credit, bucket = a.track.artist, exact
            else:
                lead = m.lead_credit_label(labels, a.track.title, a.track.artist)
                if (lead and m.classify_search_row(name, a.track.title, lead)
                        and m.labels_match(labels, a.track.title, lead)):
                    credit, bucket = lead, lead_only
            if credit is None:
                if len(songs_seen) < 12:
                    songs_seen.append(name)
                continue
            variant = m.classify_search_row(name, a.track.title, credit)
            bounds = scope.rect(row)
            buttons = [b for b in scope.all_within(row, CONTROL_TYPE_PROP, BUTTON_CONTROL)
                       if m.norm(b.CurrentName) == 'more' or m.norm(b.CurrentAutomationId) == 'morebutton']
            more = buttons[0] if len(buttons) == 1 else None
            eligible = bool(more is not None and bounds and bool(more.CurrentIsEnabled)
                            and _inside(scope.rect(more), bounds))
            bucket.append(dict(variant=variant, visible=bounds is not None, more_eligible=eligible,
                               top=bounds[1] if bounds else 0, left=bounds[0] if bounds else 0,
                               row=row, more=more, name=name, credit=credit))
        candidates = exact or lead_only
        if candidates and not exact:
            a.record['artist_credit'] = 'lead artist only'
        if not candidates:
            # Shows how Apple Music labelled the songs when nothing matched.
            a.record['songs_seen'] = songs_seen
        section_visible = bool(sections and scope.rect(sections[0]))
        return candidates, sections, section_visible

    def navigate(self, a: Attempt) -> dict:
        deadline = time.monotonic() + NAVIGATION_TIMEOUT
        scrolled = False
        transient = ('Expected full requested results page', 'Main search ListView not uniquely visible',
                     'Search-result section identity unverified')
        # "No exact match" is permanent only if the results page loaded and never
        # showed the requested recording in the wanted variant. A page that never
        # loaded, or a matching row that never became clickable, is transient.
        page_loaded = wanted_seen = False
        while True:
            self.check(a)
            try:
                candidates, sections, section_visible = self.inventory(a)
            except UnsupportedState as exc:
                if scrolled or str(exc) not in transient:
                    raise
                a.record['last_wait_reason'] = str(exc)
            else:
                page_loaded = True
                wanted_seen = wanted_seen or any(c.get('variant') == a.wanted for c in candidates)
                a.record['candidates'] = [{k: c[k] for k in ('variant', 'visible', 'more_eligible', 'top', 'left')}
                                          for c in candidates]
                chosen = m.choose_candidate(candidates, a.wanted)
                if chosen is not None:
                    a.record['selected'] = {'variant': chosen['variant'], 'top': chosen['top'],
                                            'edition_resolved': False}
                    return chosen
                if not scrolled and sections and not section_visible:
                    item = a.scope.optional_pattern(sections[0], SCROLL_ITEM_PATTERN,
                                                    'IUIAutomationScrollItemPattern')
                    if item is None:
                        raise UnsupportedState('The Songs results could not be scrolled into view.')
                    self.check(a)
                    scrolled = True
                    a.mark('scroll_into_view')
                    item.ScrollIntoView()
                    self.sleep(0.8)
                    continue
            if time.monotonic() >= deadline:
                if not page_loaded or wanted_seen:
                    raise PreAddAbort(
                        'Apple Music search results did not finish loading, or the song could not be selected '
                        'yet, so nothing was added. Spindle will try again.')
                raise NoExactMatch(
                    f'Apple Music search did not show an exact {m.variant_label(a.wanted)} match for this song, '
                    'so nothing was added. Remixes, live recordings and other versions are never substituted.')
            self.sleep(0.5)

    # ---------------------------------------------------------------- menu

    def _add_items_in(self, scope, label_wanted: str = 'add to queue') -> list:
        observed = []
        for item in scope.all_by(CONTROL_TYPE_PROP, MENUITEM_CONTROL):
            try:
                label = m.norm(item.CurrentName)
            except Exception as exc:
                raise UnsupportedState('An Apple Music menu item could not be read.') from exc
            if label != label_wanted:
                continue
            if scope.rect(item) is None or not bool(item.CurrentIsEnabled):
                raise UnsupportedState(f'The "{label_wanted}" menu item is hidden or disabled.')
            classes = [klass for _aid, _name, klass in scope.parents(item, 9)]
            if classes[:3] != ['MenuFlyoutItem', 'MenuFlyout', 'Popup'] or APPLE_WINDOW_CLASS not in classes:
                raise UnsupportedState(f'"{label_wanted}" was not inside an Apple Music menu.')
            observed.append(item)
        return observed

    def popup_menu_hosts(self, a: Attempt) -> dict:
        """Read-only: which Apple Music popup hosts already contain a menu."""
        state = {}
        for hwnd in self.popup_hosts(a.window['pid']):
            try:
                state[hwnd] = bool(self.scope_for_hwnd(hwnd).all_by(CONTROL_TYPE_PROP, MENUITEM_CONTROL))
            except Exception:
                state[hwnd] = True  # unreadable: never treated as a fresh menu
        return state

    @staticmethod
    def _play_label_matches(label: str, title: str) -> bool:
        inner = m.norm(label)[len('play '):].strip().strip('"')
        wanted = m.norm(title)
        for ellipsis in ('…', '...'):
            if inner.endswith(ellipsis):
                prefix = inner[:-len(ellipsis)].strip()
                return bool(prefix) and wanted.startswith(prefix)
        return inner == wanted

    def _menu_belongs_to(self, scope, item, title: str) -> bool | None:
        """True or False from the menu item that plays the song, None if absent."""
        try:
            flyout = scope.parent(item)
            labels = [scope.name(e) for e in scope.all_within(flyout, CONTROL_TYPE_PROP, MENUITEM_CONTROL)]
        except Exception:
            return None
        plays = [x for x in labels if m.norm(x).startswith('play "')]
        if not plays:
            return None
        return any(self._play_label_matches(x, title) for x in plays)

    def _resolve_add_item(self, scope, a: Attempt | None = None, hosts_before: dict | None = None):
        """Find the single Add to Queue item of the menu this attempt opened.

        The main window is searched first (restored windows, as validated in
        the pilots). Only if it has none are Apple Music popup hosts searched
        (minimized windows), and then only hosts that held no menu before the
        More click, so a menu left open earlier can never be used. The menu
        item that plays the song must name the requested title when present.
        """
        wanted = menu_label(a.position) if a is not None else 'add to queue'
        observed = [(scope, item) for item in self._add_items_in(scope, wanted)]
        if not observed and a is not None and hosts_before is not None:
            for hwnd in self.popup_hosts(a.window['pid']):
                if hosts_before.get(hwnd):
                    continue
                try:
                    host = self.scope_for_hwnd(hwnd)
                except Exception:
                    continue
                observed.extend((host, item) for item in self._add_items_in(host, wanted))
        if len(observed) != 1:
            raise UnsupportedState(f'Expected one "{wanted}" menu item; found {len(observed)}.')
        found_in, item = observed[0]
        if a is not None and self._menu_belongs_to(found_in, item, a.track.title) is False:
            raise UnsupportedState('The Apple Music menu belongs to a different song, so nothing was added.')
        return item, found_in.pattern(item, INVOKE_PATTERN, 'IUIAutomationInvokePattern'), found_in

    def open_more_and_resolve_add(self, a: Attempt, candidate: dict):
        scope = a.scope
        _, value = self._search_field(scope)
        row, more = candidate['row'], candidate['more']
        if m.norm(value.CurrentValue) != m.norm(a.query):
            raise PreAddAbort('The search text changed; nothing was added.')
        if m.classify_search_row(scope.name(row), a.track.title,
                                 candidate.get('credit') or a.track.artist) != a.wanted:
            raise PreAddAbort('The selected song changed before it could be added.')
        if scope.rect(row) is None or scope.rect(more) is None:
            raise PreAddAbort('The selected song scrolled out of view; nothing was added.')
        if APPLE_WINDOW_CLASS not in [klass for _a, _n, klass in scope.parents(row, 16)]:
            raise UnsupportedState('The selected song is not inside the Apple Music window.')
        invoke_more = scope.pattern(more, INVOKE_PATTERN, 'IUIAutomationInvokePattern')
        self.ensure_no_open_menu(a)
        hosts_before = self.popup_menu_hosts(a)
        self.check(a)
        a.mark('more_invoke')
        invoke_more.Invoke()
        self.sleep(MENU_SETTLE[0])
        first, _, first_scope = self._resolve_add_item(scope, a, hosts_before)
        self.sleep(MENU_SETTLE[1])
        item, invoke, item_scope = self._resolve_add_item(scope, a, hosts_before)
        if first_scope.rect(first) != item_scope.rect(item):
            raise PreAddAbort('The Apple Music menu moved while it was being checked; nothing was added.')
        a.record['menu_host'] = 'main_window' if item_scope is scope else 'popup_window'
        return item, invoke
