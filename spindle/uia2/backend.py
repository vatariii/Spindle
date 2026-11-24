"""Background delivery alpha: one guarded request attempt.

Sequence, with every Apple Music write preceded by a guard check:

1. Identify the single visible Apple Music window and start the passive
   focus observer. Read Playing Next twice; both reads must agree, the panel
   must already be open, and every row must be visible and parseable.
2. If the song is already queued, report it without any write.
3. Set the Search text (ValuePattern) and submit (AutoSuggestBox Invoke), or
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
                      Uia2Scope, UnsupportedState, find_apple_window, window_still_valid)

LIST_CONTROL = 50008
SEARCH_ANCHORS = ('Top Results', 'Songs', 'Albums', 'Artists')
# Toggle buttons inside the Playing Next panel (observed live, English UI).
PANEL_TOGGLES = ('Playing Next', 'History', 'AutoPlay')
# Waits validated in the pilots; bounded so no attempt can loop indefinitely.
QUEUE_REREAD_DELAY = 0.45
SUBMIT_SETTLE = 1.1
NAVIGATION_TIMEOUT = 12.0
MENU_SETTLE = (0.45, 0.65)
VERIFY_DELAYS = (0.85, 0.95)


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class PreAddAbort(RuntimeError):
    """Stopped before Add to Queue; nothing was added."""

    def __init__(self, reason: str, interference: bool = False):
        super().__init__(reason)
        self.interference = interference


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

    def mark(self, step: str):
        self.record.setdefault('milestones', []).append({'step': step, 'utc': utc()})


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

    def __init__(self, client, *, find_window=find_apple_window, window_valid=window_still_valid,
                 witness_factory=FocusWitness, sampler=snapshot, sleep=time.sleep,
                 record_sink=None):
        self.client = client
        self.find_window = find_window
        self.window_valid = window_valid
        self.witness_factory = witness_factory
        self.sampler = sampler
        self.sleep = sleep
        self.record_sink = record_sink or (lambda record: None)

    # ------------------------------------------------------------- public

    def deliver(self, track: Track, gate, stop: threading.Event | None = None) -> Delivery:
        """One attempt. ``gate(before_snapshot) -> bool`` must commit add_in_flight."""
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
                              window, scope, guard, stop, record)
            result = self._run(attempt, gate)
        except PreAddAbort as exc:
            result = Delivery(False, str(exc), interference=exc.interference)
            self._record_state(attempt, record)
        except (UnsupportedState, ValueError, m.QueueLayoutError, m.AmbiguousSelection) as exc:
            result = self._failure(attempt, str(exc))
            self._record_state(attempt, record)
        except Exception as exc:
            result = self._failure(attempt, f'{type(exc).__name__}: {str(exc)[:160]}')
            self._record_state(attempt, record)
        finally:
            focus_summary = None
            if witness is not None:
                try:
                    witness.stop()
                    focus_summary = witness.summary(baseline, music_pid)
                except Exception as exc:
                    focus_summary = {'observer_errors': [type(exc).__name__]}
            record['focus'] = focus_summary
        if focus_summary:
            warnings = tuple(focus_summary.get('warnings', ()))
            interference = bool(focus_summary.get('interference')) or result.interference
            reason = result.reason
            if focus_summary.get('interference') and not result.interference:
                reason += ' Apple Music took focus during the attempt; background delivery was paused.'
            result = Delivery(result.verified, reason, result.uncertain, interference,
                              result.add_attempted, warnings)
        record.update(finished_utc=utc(), verified=result.verified, uncertain=result.uncertain,
                      add_attempted=result.add_attempted, interference=result.interference,
                      reason=result.reason)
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
            first = self.read_queue(scope)
            self.sleep(QUEUE_REREAD_DELAY)
            second = self.read_queue(scope)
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
            return Delivery(False, 'Add to Queue was sent, but the result could not be confirmed: '
                            + reason, uncertain=True, add_attempted=True)
        return Delivery(False, reason)

    def _run(self, a: Attempt, gate) -> Delivery:
        self.check(a)
        before = self.read_queue(a.scope)
        self.sleep(QUEUE_REREAD_DELAY)
        again = self.read_queue(a.scope)
        a.record['queue_before'] = before
        if not m.same_queue(before, again):
            raise PreAddAbort('Playing Next changed while it was being read; nothing was added.')
        if m.already_queued(before, a.track.title, a.track.artist):
            return Delivery(True, 'This song is already in Apple Music Playing Next, so nothing was added.')
        if len(before['rows']) > m.MAX_QUEUE_ROWS_BEFORE_ADD:
            raise PreAddAbort(
                f'Playing Next has more than {m.MAX_QUEUE_ROWS_BEFORE_ADD} upcoming songs. The background '
                'alpha only adds to short queues for now, so this request will wait.')
        self.ensure_no_open_menu(a)
        self.search(a)
        candidate = self.navigate(a)
        if not m.same_queue(before, self.read_queue(a.scope)):
            raise PreAddAbort('Playing Next changed during search; nothing was added.')
        item, invoke = self.open_more_and_resolve_add(a, candidate)
        if not m.same_queue(before, self.read_queue(a.scope)):
            raise PreAddAbort('Playing Next changed before Add to Queue; nothing was added.')
        self.check(a)
        if m.norm(item.CurrentName) != 'add to queue':
            raise PreAddAbort('The Apple Music menu changed; nothing was added.')
        if not gate(before):
            raise PreAddAbort('This request is no longer assigned to this attempt; nothing was added.')
        # From here on, an Add may reach Apple Music: never retried automatically.
        a.add_attempted = True
        a.mark('add_invoke_begin')
        invoke.Invoke()
        a.mark('add_invoke_returned')
        self.sleep(VERIFY_DELAYS[0])
        first = self.read_queue(a.scope)
        self.sleep(VERIFY_DELAYS[1])
        second = self.read_queue(a.scope)
        a.record['queue_after'] = [first, second]
        if m.verified_append(before, first, second, a.track.title, a.track.artist):
            return Delivery(True, 'Added to Apple Music Playing Next and confirmed.', add_attempted=True)
        return Delivery(False, 'Add to Queue was sent, but Playing Next did not show exactly one new copy '
                        'of the song. Spindle will only check, never add it again.',
                        uncertain=True, add_attempted=True)

    def check(self, a: Attempt):
        if a.stop.is_set():
            raise PreAddAbort('The attempt was stopped after a timeout.')
        if not self.window_valid(a.window):
            raise PreAddAbort('The Apple Music window changed or was minimized.')
        if self.client.autosetfocus_enabled():
            raise PreAddAbort('UI Automation focus protection changed unexpectedly.')
        try:
            a.guard.check()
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

    def read_queue(self, scope: Uia2Scope) -> dict:
        toggles = scope.all_by(AUTOMATION_ID_PROP, 'PlayQueueToggleButton')
        if len(toggles) != 1:
            raise UnsupportedState('The Apple Music Playing Next button was not found.')
        toggle = scope.pattern(toggles[0], TOGGLE_PATTERN, 'IUIAutomationTogglePattern')
        if int(toggle.CurrentToggleState) != 1:
            # Never opened automatically: the toggle emitted focus events in testing.
            raise UnsupportedState('Open Playing Next in Apple Music so requests can be added in the background.')
        tabs = self.panel_toggles(scope)
        if tabs.get('History') == 1 or tabs.get('Playing Next') == 0:
            # Observed live: History replaces the queue with past songs. Never
            # switched automatically; that would be an untested write.
            raise UnsupportedState('Apple Music is showing History. Switch the panel back to the '
                                   '"Playing Next" tab so requests can be added in the background.')
        lists = [e for e in scope.all_by(CONTROL_TYPE_PROP, LIST_CONTROL)
                 if str(e.CurrentAutomationId or '').startswith('PlayQueueListView')]
        empty_labels = sum(len(scope.all_by(NAME_PROP, n)) for n in ('No upcoming songs.', 'No upcoming songs'))
        if not lists:
            if empty_labels == 1:
                return {'state': 'empty', 'rows': []}
            raise UnsupportedState('Playing Next could not be read reliably.')
        if len(lists) != 1 or str(lists[0].CurrentAutomationId) != 'PlayQueueListViewManual' \
                or scope.rect(lists[0]) is None:
            raise UnsupportedState('Playing Next could not be read reliably.')
        parsed = []
        for row in scope.all_within(lists[0], CONTROL_TYPE_PROP, LISTITEM_CONTROL):
            bounds = scope.rect(row)
            if bounds is None:
                raise UnsupportedState('Some Playing Next songs are scrolled out of view; the queue is too long '
                                       'for the background alpha.')
            labels = [str(t.CurrentName or '').strip()
                      for t in scope.all_within(row, CONTROL_TYPE_PROP, TEXT_CONTROL)]
            parsed.append((bounds, m.parse_queue_row(scope.name(row), labels)))
        if not parsed:
            raise UnsupportedState('Playing Next has a list but no readable songs.')
        parsed.sort(key=lambda x: (x[0][1], x[0][0]))
        for left, right in zip(parsed, parsed[1:]):
            if left[0][3] > right[0][1]:
                raise UnsupportedState('Playing Next rows overlap, so their order is uncertain.')
        return {'state': 'visible', 'rows': [item for _, item in parsed]}

    # ------------------------------------------------------------- search

    def _persistent_system_menu(self, scope, element) -> bool:
        chain = scope.parents(element, limit=5)
        return (len(chain) >= 4 and chain[0][1] == 'System' and chain[1][0] == 'SystemMenuBar'
                and chain[2][0] == 'TitleBar' and chain[3][2] == APPLE_WINDOW_CLASS)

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
                          'ancestry': [(aid[:30], name[:30], klass[:40])
                                       for aid, name, klass in scope.parents(e, 6)]})
        state['visible_menu_items'] = menus
        return state

    def _search_field(self, scope):
        field = scope.one_by_id('TextBox')
        if m.norm(scope.name(field)) not in ('search', ''):
            raise UnsupportedState('The Apple Music search field was not recognized.')
        return field, scope.pattern(field, VALUE_PATTERN, 'IUIAutomationValuePattern')

    def _search_state(self, scope):
        status = scope.all_by(AUTOMATION_ID_PROP, 'SearchPageStatus')
        return (len(status), str(status[0].CurrentName or '')[:100] if len(status) == 1 else '',
                len(scope.all_by(CLASS_NAME_PROP, 'ListView')))

    def search(self, a: Attempt):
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
        candidates = []
        for row in scope.all_within(lists[0], CLASS_NAME_PROP, 'GridViewItem'):
            variant = m.classify_search_row(scope.name(row), a.track.title, a.track.artist)
            if variant is None or not _song_chain(scope.parents(row, 9)):
                continue
            labels = [m.norm(t.CurrentName) for t in scope.all_within(row, CONTROL_TYPE_PROP, TEXT_CONTROL)]
            if m.norm(a.track.title) not in labels or m.norm(a.track.artist) not in labels:
                continue
            bounds = scope.rect(row)
            buttons = [b for b in scope.all_within(row, CONTROL_TYPE_PROP, BUTTON_CONTROL)
                       if m.norm(b.CurrentName) == 'more' or m.norm(b.CurrentAutomationId) == 'morebutton']
            more = buttons[0] if len(buttons) == 1 else None
            eligible = bool(more is not None and bounds and bool(more.CurrentIsEnabled)
                            and _inside(scope.rect(more), bounds))
            candidates.append(dict(variant=variant, visible=bounds is not None, more_eligible=eligible,
                                   top=bounds[1] if bounds else 0, left=bounds[0] if bounds else 0,
                                   row=row, more=more, name=scope.name(row)))
        section_visible = bool(sections and scope.rect(sections[0]))
        return candidates, sections, section_visible

    def navigate(self, a: Attempt) -> dict:
        deadline = time.monotonic() + NAVIGATION_TIMEOUT
        scrolled = False
        transient = ('Expected full requested results page', 'Main search ListView not uniquely visible',
                     'Search-result section identity unverified')
        while True:
            self.check(a)
            try:
                candidates, sections, section_visible = self.inventory(a)
            except UnsupportedState as exc:
                if scrolled or str(exc) not in transient:
                    raise
                a.record['last_wait_reason'] = str(exc)
            else:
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
                raise PreAddAbort(
                    f'Apple Music search did not show an exact {m.variant_label(a.wanted)} match for this song, '
                    'so nothing was added. Remixes, live recordings and other versions are never substituted.')
            self.sleep(0.5)

    # ---------------------------------------------------------------- menu

    def _resolve_add_item(self, scope):
        observed = []
        for item in scope.all_by(CONTROL_TYPE_PROP, MENUITEM_CONTROL):
            try:
                label = m.norm(item.CurrentName)
            except Exception as exc:
                raise UnsupportedState('An Apple Music menu item could not be read.') from exc
            if label != 'add to queue':
                continue
            if scope.rect(item) is None or not bool(item.CurrentIsEnabled):
                raise UnsupportedState('Add to Queue is hidden or disabled.')
            classes = [klass for _aid, _name, klass in scope.parents(item, 9)]
            if classes[:3] != ['MenuFlyoutItem', 'MenuFlyout', 'Popup'] or APPLE_WINDOW_CLASS not in classes:
                raise UnsupportedState('Add to Queue was not inside an Apple Music menu.')
            observed.append(item)
        if len(observed) != 1:
            raise UnsupportedState(f'Expected one Add to Queue item; found {len(observed)}.')
        item = observed[0]
        return item, scope.pattern(item, INVOKE_PATTERN, 'IUIAutomationInvokePattern')

    def open_more_and_resolve_add(self, a: Attempt, candidate: dict):
        scope = a.scope
        _, value = self._search_field(scope)
        row, more = candidate['row'], candidate['more']
        if m.norm(value.CurrentValue) != m.norm(a.query):
            raise PreAddAbort('The search text changed; nothing was added.')
        if m.classify_search_row(scope.name(row), a.track.title, a.track.artist) != a.wanted:
            raise PreAddAbort('The selected song changed before it could be added.')
        if scope.rect(row) is None or scope.rect(more) is None:
            raise PreAddAbort('The selected song scrolled out of view; nothing was added.')
        if APPLE_WINDOW_CLASS not in [klass for _a, _n, klass in scope.parents(row, 16)]:
            raise UnsupportedState('The selected song is not inside the Apple Music window.')
        invoke_more = scope.pattern(more, INVOKE_PATTERN, 'IUIAutomationInvokePattern')
        self.ensure_no_open_menu(a)
        self.check(a)
        a.mark('more_invoke')
        invoke_more.Invoke()
        self.sleep(MENU_SETTLE[0])
        first, _ = self._resolve_add_item(scope)
        self.sleep(MENU_SETTLE[1])
        item, invoke = self._resolve_add_item(scope)
        if scope.rect(first) != scope.rect(item):
            raise PreAddAbort('The Apple Music menu moved while it was being checked; nothing was added.')
        return item, invoke
