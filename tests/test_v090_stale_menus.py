"""A request menu acts on the request as the menu showed it.

In 0.8.0 the compare-and-set token was read when the action fired, from the window's latest
redraw. A redraw while a menu was open (the worker placing the request) made a stale "Remove" or
"Mark played" succeed on a request already in Playing Next, and the next request then went in
ahead of it. The menus now carry the state they showed.
"""
from PySide6.QtWidgets import QMenu

from spindle.gui import modes
from spindle.gui.thread import request_menu

from test_stage3_ui import apple_row, apple_window, view  # noqa: F401  (fixture)


def by_data(menu: QMenu) -> dict:
    return {a.data(): a for a in menu.actions() if a.data()}


def by_text(menu: QMenu, words: str):
    return next(a for a in menu.actions() if words in a.text())


def state(store, rid):
    s = store.delivery_state(rid)
    return s['status'], s['delivery_phase']


def test_remove_from_a_menu_opened_while_waiting_leaves_a_placed_request(apple_window):
    w = apple_window
    rid = apple_row(w, 'pending')
    shown = view(w, rid)
    menu = request_menu(w, shown, w.now_page.thread.action.emit)
    remove = by_text(menu, 'Remove')
    # The worker places it in Playing Next while the menu is open, and the window redraws.
    token = w.store.claim(rid, 'legacy', owner='test')
    w.store.mark_add_in_flight(rid, token, {})
    assert w.store.mark_queued(rid)
    w.refresh_queue()
    remove.trigger()
    assert state(w.store, rid) == ('queued', 'verified')
    assert 'changed before your action' in w.entries[0][1]
    menu.deleteLater()


def test_mark_played_from_a_compact_menu_opened_while_checking_leaves_a_confirmed_request(apple_window):
    w = apple_window
    rid = apple_row(w, 'in_flight')
    view(w, rid)
    menu = QMenu()
    listed = modes.fill_recovery_menu(menu, w)
    assert [v.id for v in listed] == [rid]
    sub = next(a.menu() for a in menu.actions() if a.menu() is not None)
    played = by_data(sub)['played']
    assert w.store.mark_queued(rid)            # confirmed in Playing Next while the menu is open
    w.refresh_queue()
    played.trigger()
    assert state(w.store, rid) == ('queued', 'verified')
    assert 'changed before your action' in w.entries[0][1]
    menu.deleteLater()


def test_a_menu_still_acts_when_nothing_changed(apple_window):
    w = apple_window
    rid = apple_row(w, 'pending')
    menu = request_menu(w, view(w, rid), w.now_page.thread.action.emit)
    w.refresh_queue()                          # a redraw with no change in state
    by_text(menu, 'Remove').trigger()
    assert w.store.delivery_state(rid)['status'] == 'removed'
    menu.deleteLater()


def test_the_studio_inspector_acts_on_the_request_it_shows(apple_window):
    w = apple_window
    rid = apple_row(w, 'pending')
    inspector = w.studio_page.inspector
    inspector.show_view(view(w, rid))
    token = w.store.claim(rid, 'legacy', owner='test')
    w.store.mark_add_in_flight(rid, token, {})
    assert w.store.mark_queued(rid)
    w.refresh_queue()
    inspector.view = inspector.view           # the inspector has not been redrawn yet
    inspector._act('played')
    assert state(w.store, rid) == ('queued', 'verified')
