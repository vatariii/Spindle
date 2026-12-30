"""1.0.0 Stage 3: the window stays usable while a disconnect or a new Client ID waits for a request that is
being sent. A soak measured 3.25 s of frozen window there.

Nothing is deleted, signed out or switched while a request is being sent; Settings says what it waits for and
goes on by itself. The window and its delivery worker on the local Spotify simulator, with invented songs: a
send is held with a threading.Event and let go on purpose. Nothing reaches the network, Spotify, Apple Music or
Windows Credential Manager.
"""
from __future__ import annotations

import sqlite3
import sys
import threading
import time

import pytest

from test_v091_privacy import spotify_window  # noqa: F401  (a fixture)
from test_v100_identity import drain

from spindle import music_service
from spindle.providers.session import ProviderSession, ProviderSwitchBlocked

CLIENT_A = '0123456789abcdef0123456789abcdef'
CLIENT_B = 'fedcba9876543210fedcba9876543210'
AT_REST, BUSY = 'Disconnect and delete Spotify data', 'Disconnecting…'
WAITS = 'A Spotify request is being sent. Spindle disconnects as soon as it is finished.'
REFUSED = 'A request is being sent to Spotify right now. Nothing was changed. Try again in a moment.'


class Held:
    """The simulated Spotify, whose Add to Queue calls each wait for ``go``."""

    def __init__(self, account):
        self.reach = account.transport.handler
        account.transport.handler = self
        self.sent, self.under_way, self.go = 0, threading.Event(), threading.Event()

    def __call__(self, method, url, *rest):
        if method == 'POST' and url.endswith('/me/player/queue'):
            self.sent += 1
            self.under_way.set()
            assert self.go.wait(20)
        return self.reach(method, url, *rest)


class Desk:
    def __init__(self, w, made):
        self.w, self.music, self.section, self.made = w, w.music, w.settings_page.music_section, made
        self.asked = []
        w.confirm = lambda *a, **k: self.asked.append(a) or True
        w.settings.native_queue_enabled, w.settings.cooldown_seconds = True, 0
        assert self.music.set_client_id(CLIENT_A).startswith('Saved.')
        self.account, self.api = made['account'], made['api']
        self.account._sign_in(threading.Event())
        assert self.music.switch_to('spotify')[0]
        self.held = Held(self.account)

    def ask(self, viewer, song='slow orbit'):
        assert 'received' in self.w.engine.handle(viewer, viewer, f'!sr {song}')

    def sending(self):
        """A request is being sent, and Spotify does not answer yet."""
        self.ask('ada')
        self.w.auto_queue.start()
        assert self.held.under_way.wait(10)

    @property
    def note(self):
        return self.section.note.text()


@pytest.fixture
def desk(spotify_window):  # noqa: F811
    w, made, _pump = spotify_window
    d = Desk(w, made)
    w.show_page('settings')
    yield d
    d.held.go.set()
    w.auto_queue.stop()


class Stalls:
    """The longest time the interface thread did nothing else."""

    def __init__(self):
        from PySide6.QtCore import QTimer
        self.last, self.longest = time.perf_counter(), 0.0
        self.timer = QTimer(interval=5)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self):
        now = time.perf_counter()
        self.longest, self.last = max(self.longest, now - self.last), now


def nothing_changed(d):
    assert d.account.connection() == 'connected' and d.music.account is d.account
    assert d.music.active == 'spotify' and d.w.settings.music_service == 'spotify'
    return len(d.w.store.active('spotify'))


def gone(d):
    assert d.account.connection() == 'signed_out' and d.music.active == 'apple_music'
    assert d.w.store.active('spotify') == [] and d.w.settings.music_service == 'apple_music'
    return True


# The freeze ---------------------------------------------------------------------------------------

def test_the_window_does_not_freeze_while_a_request_is_being_sent(desk, record_property):
    from PySide6.QtCore import QTimer
    d = desk
    d.sending()
    threading.Timer(3.0, d.held.go.set).start()
    stalls = Stalls()
    QTimer.singleShot(0, d.section._disconnect)
    assert drain(lambda: d.asked and 'To remove Spindle' in d.note, 20)
    record_property('longest_stall_ms', round(stalls.longest * 1000, 1))
    print(f'longest stall: {stalls.longest * 1000:.0f} ms')
    assert stalls.longest < 1.0             # 3 s when it waited; the rest is room for a busy machine
    assert gone(d) and d.api.adds == 1


def test_a_switch_is_refused_at_once_while_a_request_is_being_sent(desk, monkeypatch):
    d = desk
    d.sending()
    waits, lock = [], d.w.auto_queue._attempt_lock

    class Watched:
        def acquire(self, blocking=True, timeout=-1):
            waits.append(timeout)
            return lock.acquire(blocking, timeout)

        def __getattr__(self, name):
            return getattr(lock, name)
    monkeypatch.setattr(d.w.auto_queue, '_attempt_lock', Watched())
    assert d.music.switch_to('apple_music') == (
        False, 'A request is being sent to Spotify right now. Wait a moment, then switch.')
    assert len(waits) == 1 and 0 <= waits[0] <= 0.1
    assert nothing_changed(d) == 1


def test_a_switch_refused_for_a_send_says_so_also_when_that_send_has_just_ended(desk, monkeypatch):
    d, worker = desk, desk.w.auto_queue

    class JustEnded:
        acquire = staticmethod(lambda *a, **k: False)
        locked = staticmethod(lambda: False)
    monkeypatch.setattr(worker, '_attempt_lock', JustEnded())
    assert d.music.switch_to('apple_music')[1] == ('A request is being sent to Spotify right now. Wait a moment, '
                                                   'then switch.')
    assert not d.w.engine.intake_lock.locked()


# Disconnect and delete ----------------------------------------------------------------------------

def test_a_disconnect_waits_for_the_send_says_so_and_then_happens(desk):
    d = desk
    d.sending()
    d.section._disconnect()                             # returns while Spotify has not answered
    assert not d.held.go.is_set() and d.note == WAITS and d.music.waiting == WAITS
    assert nothing_changed(d) == 1
    looks = []
    assert drain(lambda: looks.append(1) or len(looks) > 100)
    assert nothing_changed(d) == 1 and d.note == WAITS

    d.held.go.set()
    assert drain(lambda: 'To remove Spindle' in d.note)
    assert gone(d) and 'Deleted 1 Spotify request' in d.note and d.music.waiting == ''
    assert d.api.adds == 1 and len(d.asked) == 1
    assert not d.music._again.isActive()


def test_requests_taken_while_it_waits_are_deleted_and_never_sent(desk):
    d = desk
    d.sending()
    d.section._disconnect()
    d.ask('bo', 'tin moon')                             # intake goes on meanwhile
    d.ask('cy', 'glass harbour')
    assert nothing_changed(d) == 3
    d.held.go.set()
    assert drain(lambda: 'To remove Spindle' in d.note)
    assert gone(d) and 'Deleted 3 Spotify requests' in d.note
    assert d.held.sent == 1                             # delivery let it through before the next send


def test_no_send_follows_another_while_it_waits(desk):
    d, worker = desk, desk.w.auto_queue
    d.ask('ada')
    worker.stand_aside(60)
    worker.run_once()
    assert d.held.sent == 0 and d.w.store.active('spotify')[0].status == 'pending'
    worker.stand_aside(0)
    d.held.go.set()
    worker.run_once()
    assert d.held.sent == 1 and d.api.adds == 1


def test_delivery_goes_on_by_itself_if_nobody_waits_any_more(desk, monkeypatch):
    d, worker, now = desk, desk.w.auto_queue, [1000.0]
    d.ask('ada')
    d.held.go.set()
    monkeypatch.setattr(worker, 'clock', lambda: now[0])
    worker.stand_aside(music_service.STAND_ASIDE)
    worker.run_once()
    assert d.held.sent == 0
    now[0] += music_service.STAND_ASIDE
    worker.run_once()
    assert d.held.sent == 1


def test_delivery_stands_aside_for_as_long_as_something_waits_and_no_longer(desk, monkeypatch):
    d, worker = desk, desk.w.auto_queue
    monkeypatch.setattr(music_service, 'STAND_ASIDE', 60.0)
    d.sending()
    d.section._disconnect()
    worker._aside_until = float('-inf')                 # as if the first time had run out
    assert drain(lambda: worker.clock() < worker._aside_until)      # said again while it waits
    d.held.go.set()
    assert drain(lambda: 'To remove Spindle' in d.note)
    assert worker.clock() >= worker._aside_until        # and over with the wait, not 60 s later


def test_a_send_that_does_not_end_is_given_up_on_and_nothing_was_changed(desk, monkeypatch):
    d = desk
    monkeypatch.setattr(music_service, 'WAIT_LIMIT', 0.3)
    d.sending()
    d.section._disconnect()
    assert d.note == WAITS
    assert drain(lambda: d.note == REFUSED)
    assert nothing_changed(d) == 1 and d.music.waiting == '' and not d.music._again.isActive()
    assert d.section.disconnect_button.text() == AT_REST
    d.held.go.set()                                     # the send ends as usual, and delivery goes on
    assert drain(lambda: d.api.adds == 1)
    d.ask('bo', 'tin moon')
    d.w.auto_queue.wake()
    assert drain(lambda: d.held.sent == 2)
    monkeypatch.setattr(music_service, 'WAIT_LIMIT', 30.0)      # this send ends: give a slow PC time for it
    d.section._disconnect()                             # and the streamer can ask again
    assert drain(lambda: 'To remove Spindle' in d.note) and gone(d)


def test_the_button_says_it_waits_keeps_the_focus_and_a_second_click_does_nothing(desk):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    d, b = desk, desk.section.disconnect_button
    d.sending()
    assert drain(lambda: b.isVisible())
    d.w.activateWindow()
    b.setFocus()
    assert drain(b.hasFocus)
    renamed = []
    rename = b.setAccessibleName
    b.setAccessibleName = lambda name: renamed.append(name) or rename(name)
    QTest.keyClick(b, Qt.Key.Key_Space)
    assert b.text() == b.accessibleName() == BUSY and b.accessibleDescription() == WAITS
    assert b.isEnabled() and b.hasFocus()
    QTest.keyClick(b, Qt.Key.Key_Space)
    QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    for _ in range(5):
        d.section.refresh()
    assert len(d.asked) == 1 and renamed == [BUSY]      # confirmed once, and a screen reader is told once
    d.held.go.set()
    assert drain(lambda: 'To remove Spindle' in d.note)
    assert b.text() == b.accessibleName() == AT_REST and b.accessibleDescription() == ''
    assert b.hasFocus() and renamed == [BUSY, AT_REST]


def test_closing_spindle_while_it_waits_changes_nothing(desk):
    d = desk
    told = []
    d.sending()
    assert d.music.disconnect_and_delete(on_done=told.append) == WAITS
    d.music.close()
    d.held.go.set()
    assert drain(lambda: d.api.adds == 1)
    d.music._try_again()                                # a tick already on its way
    assert told == [] and not d.music._again.isActive() and d.music.waiting == ''
    assert d.w.store.active('spotify') and d.account.connection() == 'connected'


def test_a_deletion_that_fails_after_the_wait_changes_nothing_and_says_so(desk, monkeypatch):
    d = desk

    def broken(provider, before=None):
        raise sqlite3.OperationalError('invented')
    d.sending()
    d.section._disconnect()
    with monkeypatch.context() as m:
        m.setattr(d.w.store, 'delete_provider', broken)
        d.held.go.set()
        assert drain(lambda: d.note.startswith('Spindle could not delete the Spotify requests (OperationalError).'))
    assert nothing_changed(d) == 1 and d.music.waiting == '' and not d.music._again.isActive()
    assert d.section.disconnect_button.text() == AT_REST
    d.section._disconnect()                             # and the streamer can ask again
    assert drain(lambda: 'To remove Spindle' in d.note) and gone(d)


def test_an_account_replaced_while_it_waits_is_not_touched(desk):
    d = desk
    told = []
    d.sending()
    assert d.music.disconnect_and_delete(on_done=told.append) == WAITS
    d.music.account = d.music._factory(CLIENT_B, lambda: None)
    d.music.session = ProviderSession.spotify(d.music.account)
    d.music.account._sign_in(threading.Event())
    d.held.go.set()
    assert drain(lambda: told)
    assert told == ['The Spotify Client ID was changed meanwhile, so nothing was deleted. Try again.']
    assert d.music.account.connection() == 'connected' and d.w.store.active('spotify')


def test_nothing_else_about_the_connection_starts_while_it_waits(desk):
    d = desk
    d.sending()
    d.section._disconnect()
    assert d.music.set_client_id(CLIENT_B, on_done=lambda s: None) == WAITS
    assert d.music.sign_in() == WAITS and d.account.signing_in is False
    assert nothing_changed(d) == 1 and d.account.client_id == CLIENT_A


def test_without_on_done_the_caller_is_blocked_and_then_refused(desk, monkeypatch):
    d = desk
    d.sending()
    monkeypatch.setattr(music_service, 'SCRIPT_WAIT', 0.05)
    assert d.music.disconnect_and_delete() == REFUSED
    assert d.music.waiting == '' and nothing_changed(d) == 1
    monkeypatch.setattr(music_service, 'SCRIPT_WAIT', 15.0)
    threading.Timer(0.3, d.held.go.set).start()
    assert 'Deleted 1 Spotify request' in d.music.disconnect_and_delete()       # it waited, on this thread
    assert gone(d) and d.api.adds == 1


# A new Client ID ----------------------------------------------------------------------------------

def test_a_new_client_id_waits_for_the_send_and_is_then_saved(desk):
    d, s = desk, desk.section
    assert d.music.switch_to('apple_music')[0]
    d.w.show_page('settings')
    with d.w.auto_queue._attempt_lock:                  # an Apple Music request is being sent
        s.client_id.setText(CLIENT_B)
        s._save_client_id()
        assert d.note == 'An Apple Music request is being sent. Spindle saves the Client ID as soon as it is finished.'
        assert s.save_button.text() == s.save_button.accessibleName() == 'Saving…'
        assert s.disconnect_button.text() == AT_REST and s.client_id.isReadOnly()
        s._save_client_id()                             # again: nothing more
        s._disconnect()
        looks = []
        assert drain(lambda: looks.append(1) or len(looks) > 100)
        assert s.client_id.text() == CLIENT_B and d.asked == []
        assert d.music.account is d.account and d.account.connection() == 'connected'
    assert drain(lambda: d.note.startswith('Saved. Now sign in to Spotify.'))
    assert d.music.account.client_id == d.w.settings.spotify_client_id == CLIENT_B
    assert d.account.connection() == 'signed_out'
    assert s.save_button.text() == 'Save Client ID' and not s.client_id.isReadOnly()


def test_a_client_id_given_up_on_keeps_the_old_one(desk, monkeypatch):
    d = desk
    monkeypatch.setattr(music_service, 'WAIT_LIMIT', 0.3)
    assert d.music.switch_to('apple_music')[0]
    d.w.show_page('settings')
    with d.w.auto_queue._attempt_lock:
        d.section.client_id.setText(CLIENT_B)
        d.section._save_client_id()
        assert drain(lambda: d.note.startswith('A request is being sent to Apple Music right now. Nothing was changed'))
        assert drain(lambda: d.section.save_button.text() == 'Save Client ID')
    assert d.music.account is d.account and d.account.connection() == 'connected'
    assert d.section.client_id.text() == d.w.settings.spotify_client_id == CLIENT_A


def test_an_unexpected_error_after_the_wait_is_said_and_reported(desk, monkeypatch):
    """The click is long over by then: without a word, the button would just look at rest again."""
    d, s, reported = desk, desk.section, []
    monkeypatch.setattr(sys, 'excepthook', lambda kind, *rest: reported.append(kind))
    assert d.music.switch_to('apple_music')[0]
    d.w.show_page('settings')

    def broken(*args):
        raise sqlite3.OperationalError('invented')
    with d.w.auto_queue._attempt_lock:
        s.client_id.setText(CLIENT_B)
        s._save_client_id()
        assert s.save_button.text() == 'Saving…'
        monkeypatch.setattr(d.w.store, 'set_aside_other_sign_ins', broken)
    said = 'Spindle could not finish this (OperationalError). Look at what is shown here now, then try again.'
    assert drain(lambda: d.note == said)
    s.refresh()
    assert d.note == said and reported == [sqlite3.OperationalError]
    assert d.music.waiting == '' and not d.music._again.isActive() and s.save_button.text() == 'Save Client ID'
    assert not d.w.engine.intake_lock.locked() and not d.w.auto_queue._attempt_lock.locked()


def test_the_right_button_says_it_waits_also_after_an_error_while_saving(desk, monkeypatch):
    d, s = desk, desk.section

    def broken(*args, **kw):
        raise OSError('invented')
    with monkeypatch.context() as m:
        m.setattr(d.music, 'set_client_id', broken)
        with pytest.raises(OSError):
            s._save_client_id()
    d.sending()
    s._disconnect()
    assert (s.disconnect_button.text(), s.save_button.text()) == (BUSY, 'Save Client ID')


# The other locks on the way -------------------------------------------------------------------------

def test_a_sign_in_being_renewed_does_not_freeze_the_window_either(desk):
    """Renewing the sign-in (the playback reader does it, about once an hour) asks Spotify under the sign-in's
    own lock, which signing out needs."""
    d = desk
    reach, asked, go = d.account.transport.handler, threading.Event(), threading.Event()

    def handler(method, url, *rest):
        if 'accounts.spotify.com' in url:
            asked.set()
            assert go.wait(20)
        return reach(method, url, *rest)
    d.account.transport.handler = handler
    d.ask('ada')
    renewing = threading.Thread(target=d.account.auth.refresh_now)
    renewing.start()
    try:
        assert asked.wait(10)
        d.section._disconnect()
        assert d.note == 'Spindle is renewing its Spotify sign-in. It disconnects as soon as that is finished.'
        assert nothing_changed(d) == 1
    finally:
        go.set()
        renewing.join()
    assert drain(lambda: 'To remove Spindle' in d.note)
    assert gone(d)


def test_looking_again_never_keeps_the_interface_thread_waiting(desk, monkeypatch):
    """A tick that waited its 50 ms each time took a third to half of the interface thread, for as long as
    Spotify needed to renew the sign-in, and kept chat requests from being saved meanwhile. Only the click and the
    last look wait at all."""
    d, auth, waits = desk, desk.account.auth, []
    hold = auth.hold
    monkeypatch.setattr(auth, 'hold', lambda wait: waits.append(wait) or hold(wait))
    monkeypatch.setattr(music_service, 'WAIT_LIMIT', 1.0)
    renewing, over = threading.Event(), threading.Event()

    def renew():
        with auth._lock:
            renewing.set()
            assert over.wait(20)
    other = threading.Thread(target=renew)
    other.start()
    try:
        assert renewing.wait(10)
        d.section._disconnect()
        assert drain(lambda: d.note.startswith('Spindle is renewing its Spotify sign-in right now. Nothing was'))
    finally:
        over.set()
        other.join()
    assert len(waits) > 3 and waits[0] == waits[-1] == music_service.INTERFACE_WAIT
    assert set(waits[1:-1]) == {0}
    assert nothing_changed(d) == 0


def test_a_search_does_not_hold_up_a_switch_or_a_disconnect(desk):
    """The catalog is asked outside the intake lock, so a slow search never keeps the interface waiting; the
    request it was for is not saved."""
    d, catalog = desk, desk.w.engine.catalog
    best, searching, go, said = catalog.best, threading.Event(), threading.Event(), []

    def slow(query, **kw):
        found = best(query, **kw)
        searching.set()
        assert go.wait(20)
        return found
    catalog.best = slow
    chat = threading.Thread(target=lambda: said.append(d.w.engine.handle('ada', 'ada', '!sr slow orbit')))
    chat.start()
    try:
        assert searching.wait(10)
        assert not d.w.engine.intake_lock.locked()
        assert d.music.disconnect_and_delete(on_done=lambda s: None).startswith('Signed out of Spotify')
    finally:
        go.set()
        chat.join()
    assert said == ['Spindle just switched music service. Please send your request again.']
    assert gone(d)


def test_a_request_being_saved_for_long_is_waited_for_like_a_send(desk):
    """The database can keep a request that is being saved waiting (it is being compacted, for example)."""
    d, ran = desk, []
    with d.w.engine.intake_lock:
        with pytest.raises(ProviderSwitchBlocked):
            d.w.runtime.exclusive(lambda: ran.append(1), wait=0.05)
        assert not d.w.auto_queue._attempt_lock.locked()
        d.section._disconnect()
        assert d.note == WAITS and ran == []
    assert drain(lambda: 'To remove Spindle' in d.note) and gone(d)


def test_an_error_inside_the_one_step_lets_both_locks_go(desk):
    d = desk

    def broken():
        raise RuntimeError('invented')
    with pytest.raises(RuntimeError):
        d.w.runtime.exclusive(broken)
    assert not d.w.engine.intake_lock.locked() and not d.w.auto_queue._attempt_lock.locked()
