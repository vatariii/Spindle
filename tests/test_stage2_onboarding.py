"""Stage 2, B1/B2 (F-13, F-02): the setup guide, Now's notes and empty states, the Requests pill,
the request box, Up next at the smallest window and the About dialog.

Offscreen, in throwaway data folders, with invented songs and viewers. Nothing reaches the
network, Apple, Spotify, Twitch or Windows Credential Manager; the Twitch developer site is never
opened (QDesktopServices is replaced). Waits are driven by events, not long sleeps.
"""
from __future__ import annotations

import json
import threading
import time

import pytest
from PySide6.QtCore import Qt

from spindle.commands import Reply
from spindle.gui import onboarding as ob
from spindle.gui.onboarding import Signals, build_notes, build_steps, complete, prior_use
from spindle.models import Track

SONG = Track('Saltwater Hymn', 'Mira Okafor', 'Low Tide Choir', 222000, '1', url='https://music.apple.com/us/song/x/1')


def pump(app, seconds=0.05):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.005)


def _wait_for(qapp, predicate, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class NoLookups:
    requests = []

    def request(self, *a):
        self.requests.append(a)

    def forget(self):
        pass

    def stop(self, timeout=0):
        pass


@pytest.fixture
def opened(monkeypatch):
    """Every URL the app asks Windows to open (none is really opened)."""
    calls = []
    from PySide6.QtGui import QDesktopServices
    monkeypatch.setattr(QDesktopServices, 'openUrl', staticmethod(lambda url: calls.append(url.toString()) or True))
    return calls


@pytest.fixture
def make_window(qapp, tmp_path, monkeypatch):
    """Windows on one profile folder, as a streamer would start Spindle again on the same PC."""
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    made = []

    def make(size=(1280, 800), services=None):
        from spindle import ui
        w = ui.SpindleWindow(start_services=False, services=services)
        w.session._ensure_resolver = lambda: NoLookups()
        w.resize(*size)
        w.show()
        pump(qapp)
        made.append(w)
        return w

    def close(w):
        for child in (w.mini_window, w.micro_window, w.listen_window):
            if child is not None:
                child.close()
        w.session.shutdown()
        w.thumbs.stop()
        if w.tray is not None:
            w.tray.hide()
        w.history.close()
        w.store.close()
        w.hide()
        w.deleteLater()
        pump(qapp)
        made.remove(w)

    make.close = close
    make.folder = tmp_path / 'Spindle'
    yield make
    for w in list(made):
        close(w)


def _ui_json(make):
    return json.loads((make.folder / 'ui.json').read_text(encoding='utf-8'))


def _settle(qapp, w):
    w.guide.refresh()
    pump(qapp)


# ------------------------------------------------------------------------------- who sees it

def test_a_new_streamer_sees_the_guide_and_it_is_saved_open(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    assert w.prefs.setup_guide == 'open'
    assert w.now_page.guide.isVisible()
    assert _ui_json(make_window)['setup_guide'] == 'open'
    assert [h.step.key for h in w.now_page.guide.headers.values()] == ['twitch', 'music', 'test']


@pytest.mark.parametrize('history', ['settings', 'client_id', 'request', 'ui'])
def test_a_returning_streamer_is_not_shown_the_guide_unasked(make_window, qapp, history):
    from spindle.settings import Settings
    from spindle.queue_store import QueueStore
    make_window.folder.mkdir(parents=True, exist_ok=True)
    if history == 'settings':
        Settings(native_queue_enabled=True).save()
    elif history == 'client_id':
        from spindle.gui.prefs import UiPrefs
        assert prior_use(settings_saved=False, prefs_saved=False, client_id='abc', has_requests=False)
        UiPrefs().save()      # 0.9: a ui.json with no answer about the guide yet
    elif history == 'request':
        store = QueueStore(make_window.folder / 'requests.db')
        store.add(SONG, 'fan', 'fan', cooldown_seconds=0)
        store.close()
    else:
        (make_window.folder / 'ui.json').write_text('{"atmosphere": "subtle"}', encoding='utf-8')
    w = make_window()
    _settle(qapp, w)
    assert w.prefs.setup_guide == ''            # their setup is kept; nothing is decided for them
    assert not w.now_page.guide.isVisible()
    w.show_setup_guide()                        # and they can open it
    _settle(qapp, w)
    assert w.prefs.setup_guide == 'open' and w.now_page.guide.isVisible()


def test_prior_use_is_any_sign_the_profile_was_used():
    assert not prior_use(settings_saved=False, prefs_saved=False, client_id='  ', has_requests=False)
    for kwargs in (dict(settings_saved=True), dict(prefs_saved=True), dict(client_id='x'), dict(has_requests=True)):
        base = dict(settings_saved=False, prefs_saved=False, client_id='', has_requests=False)
        base.update(kwargs)
        assert prior_use(**base)


def test_dismiss_then_reopen_from_ctrl_k_and_about(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    w.now_page.guide.close_button.click()
    pump(qapp)
    assert w.prefs.setup_guide == 'dismissed' and not w.now_page.guide.isVisible()
    assert _ui_json(make_window)['setup_guide'] == 'dismissed'
    assert 'setup guide is hidden' in w.local_feedback.text().lower()
    w.actions['Setup guide']()                   # Ctrl K, "Setup guide"
    _settle(qapp, w)
    assert w.prefs.setup_guide == 'open' and w.now_page.guide.isVisible()
    w.guide.dismiss()
    from spindle.gui.dialogs import AboutDialog
    dialog = AboutDialog(w, on_guide=w.show_setup_guide)
    dialog.guide_button.click()
    _settle(qapp, w)
    assert w.prefs.setup_guide == 'open' and w.now_page.guide.isVisible()
    dialog.deleteLater()


def test_the_guide_resumes_after_a_restart(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    w.guide.act('skip')                          # the owner goes without Twitch for now
    _settle(qapp, w)
    assert w.now_page.guide.headers['twitch'].step.state == 'skipped'
    make_window.close(w)
    again = make_window()
    _settle(qapp, again)
    assert again.prefs.setup_guide == 'open' and again.now_page.guide.isVisible()
    assert again.now_page.guide.headers['twitch'].step.state == 'skipped'
    assert again.now_page.guide.opened == 'music'      # it opens where the owner left off


def test_a_dismissed_guide_stays_hidden_after_a_restart(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    w.guide.dismiss()
    make_window.close(w)
    again = make_window()
    _settle(qapp, again)
    assert again.prefs.setup_guide == 'dismissed' and not again.now_page.guide.isVisible()


# ------------------------------------------------------------------------------- step states

def _state(steps, key):
    return next(s for s in steps if s.key == key).state


def test_twitch_step_follows_the_connection_never_the_saved_client_id():
    saved = Signals(twitch='offline', client_id_saved=True)
    steps = build_steps(saved, {})
    assert _state(steps, 'twitch') == 'todo' and not complete(steps)      # a saved Client ID is not a connection
    assert 'not connected' in steps[0].detail.lower()
    assert _state(build_steps(Signals(twitch='connecting', client_id_saved=True), {}), 'twitch') == 'working'
    assert _state(build_steps(Signals(twitch='reconnecting', client_id_saved=True), {}), 'twitch') == 'working'
    assert _state(build_steps(Signals(twitch='connected', client_id_saved=True), {}), 'twitch') == 'done'
    failed = build_steps(Signals(twitch='offline', client_id_saved=True,
                                 twitch_problem='Twitch connection failed: the login was revoked.'), {})
    assert _state(failed, 'twitch') == 'blocked' and 'revoked' in failed[0].detail
    assert _state(build_steps(Signals(twitch_available=False), {}), 'twitch') == 'off'
    skipped = build_steps(Signals(), {'twitch_skipped': True})
    assert _state(skipped, 'twitch') == 'skipped'
    assert [a.key for a in skipped[0].actions] == ['connect']                 # still one click away


def test_without_a_client_id_the_guide_explains_and_links_only_to_settings_and_twitch():
    step = build_steps(Signals(), {})[0]
    assert step.state == 'todo'
    keys = [a.key for a in step.actions]
    assert keys == ['settings_twitch', 'console', 'skip']
    assert 'never a secret' in step.why and 'never creates an account' in step.why
    assert step.copy == 'dev.twitch.tv/console/apps'


def test_music_step_reads_playing_paused_idle_and_unknown():
    assert _state(build_steps(Signals(music='playing'), {}), 'music') == 'done'
    assert _state(build_steps(Signals(music='paused'), {}), 'music') == 'done'
    assert _state(build_steps(Signals(music='idle'), {}), 'music') == 'todo'
    unknown = build_steps(Signals(music='unknown', music_problem='Windows media session unavailable: x'), {})
    assert _state(unknown, 'music') == 'unknown' and 'unavailable' in unknown[1].detail


def test_test_step_is_done_only_by_a_real_request():
    assert _state(build_steps(Signals(), {}), 'test') == 'todo'
    assert _state(build_steps(Signals(request_seen=True), {}), 'test') == 'done'
    assert _state(build_steps(Signals(), {'test_request_seen': True}), 'test') == 'done'
    done = build_steps(Signals(twitch='connected', music='playing', request_seen=True), {})
    assert complete(done)
    no_twitch = build_steps(Signals(music='playing', request_seen=True), {'twitch_skipped': True})
    assert complete(no_twitch)                  # Apple Music on its own is a finished setup


def test_window_signals_drive_the_steps(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    card = w.now_page.guide
    w.settings.twitch_client_id = 'abc123'
    _settle(qapp, w)
    assert card.headers['twitch'].step.state == 'todo'                     # saved, not connected
    w.on_status('Twitch connection failed: the Twitch login was revoked or has expired.')
    _settle(qapp, w)
    assert card.headers['twitch'].step.state == 'blocked'
    assert 'Needs you' in card.headers['twitch'].accessibleName()           # in words, not colour alone
    w.on_status('Connecting to Twitch EventSub…')
    _settle(qapp, w)
    assert card.headers['twitch'].step.state == 'working'
    w.on_status('Connected to Twitch chat as @sample_streamer')
    _settle(qapp, w)
    assert card.headers['twitch'].step.state == 'done'
    w.on_status('Twitch disconnected: socket closed Reconnecting in 2 s.')
    _settle(qapp, w)
    assert card.headers['twitch'].step.state in ('working', 'blocked')       # never still "done"
    w.on_status('Windows media session unavailable: RPC server busy')
    _settle(qapp, w)
    assert card.headers['music'].step.state == 'unknown'
    assert 'RPC server busy' in w.now_page.hero.artist.text()               # the empty song says why
    w.update_track(SONG)
    _settle(qapp, w)
    assert card.headers['music'].step.state == 'done'


def test_a_real_request_completes_the_test_step_and_is_remembered(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    assert w.now_page.guide.headers['test'].step.state == 'todo'
    w.store.add(SONG, 'local', 'local', cooldown_seconds=0)
    w.refresh_queue()
    _settle(qapp, w)
    assert w.now_page.guide.headers['test'].step.state == 'done'
    assert _ui_json(make_window)['setup_progress'] == {'test_request_seen': True}


def test_the_simulated_request_is_labelled_and_sends_nothing(make_window, qapp, monkeypatch):
    w = make_window()
    _settle(qapp, w)
    sent = []
    monkeypatch.setattr(w.engine, 'handle', lambda *a, **k: sent.append(a))
    monkeypatch.setattr(w.store, 'add', lambda *a, **k: sent.append(('store', a)))
    monkeypatch.setattr(w.auto_queue, 'wake', lambda *a, **k: sent.append(('wake', a)))
    monkeypatch.setattr(w.native_queue, 'shutdown', lambda *a, **k: None)
    card = w.now_page.guide
    card.open_step('test')
    pump(qapp)
    simulate = next(b for b in card.bodies['test'].findChildren(type(card.finish_button))
                    if b.text() == 'Show a simulated request')
    simulate.click()
    pump(qapp)
    from spindle.gui.widgets import Badge
    badges = card.bodies['test'].findChildren(Badge)
    assert badges and badges[0].label == 'Simulated — nothing is sent' and badges[0].isVisible()
    assert w.guide.simulations == 1
    _settle(qapp, w)
    assert sent == [] and w.store.active() == [] and w.history.recent(limit=5) == []
    assert card.headers['test'].step.state == 'todo'           # a picture is not a test request


def test_the_twitch_developer_site_opens_only_on_click(make_window, qapp, opened):
    w = make_window()
    _settle(qapp, w)
    assert opened == []
    card = w.now_page.guide
    console = next(b for b in card.bodies['twitch'].findChildren(type(card.finish_button))
                   if b.text().strip() == 'Twitch developer console')
    console.click()
    pump(qapp)
    assert opened == [ob.TWITCH_CONSOLE_URL]


def test_the_guide_takes_the_owner_to_the_client_id_field(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    w.guide.act('settings_twitch')
    pump(qapp, 0.2)
    assert w.stack.currentWidget() is w.settings_page
    assert w.settings_page.nav_buttons['twitch'].isChecked()
    assert w.focusWidget() is w.settings_page.form.client


# ------------------------------------------------------------------------------- legacy Settings

def test_legacy_settings_entry_points_open_the_settings_page(make_window, qapp, monkeypatch):
    from spindle import ui
    from spindle.ui import SettingsDialog          # still public
    assert ui.SettingsDialog is SettingsDialog
    monkeypatch.setattr(SettingsDialog, 'exec', lambda self: pytest.fail('the modal Settings must not open'))
    w = make_window()
    w.open_settings()
    pump(qapp, 0.2)
    assert w.stack.currentWidget() is w.settings_page
    w.show_page('now')
    pump(qapp, 0.2)
    w.settings.twitch_client_id = ''
    w.connect_twitch()
    pump(qapp, 0.2)
    assert w.stack.currentWidget() is w.settings_page and w.twitch is None
    assert 'Client ID' in w.settings_page.twitch_state.text()


# ------------------------------------------------------------------------------- Requests pill

def test_the_requests_pill_toggles_intake_from_the_keyboard(make_window, qapp):
    from PySide6.QtTest import QTest
    w = make_window()
    pill = w.now_page.requests_pill
    assert pill.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert pill.text() == 'Requests open' and pill.isChecked()
    pill.setFocus(Qt.FocusReason.TabFocusReason)
    pump(qapp)
    QTest.keyClick(pill, Qt.Key.Key_Space)
    pump(qapp)
    assert w.settings.requests_enabled is False
    assert pill.text() == 'Requests paused' and pill.accessibleName() == 'Requests paused' and not pill.isChecked()
    assert pill.mark == 'pause'                     # a mark of its own, not colour alone
    assert 'turned away' in w.now_page.empty_body.text()
    QTest.keyClick(pill, Qt.Key.Key_Space)
    pump(qapp)
    assert w.settings.requests_enabled is True and pill.text() == 'Requests open'


def test_sending_paused_is_shown_apart_from_requests(make_window, qapp):
    w = make_window()
    assert not w.now_page.sending_pill.isVisible()
    w.set_sending(False)
    pump(qapp)
    assert w.settings.requests_enabled is True and w.now_page.requests_pill.text() == 'Requests open'
    assert w.now_page.sending_pill.isVisible() and w.now_page.sending_pill.text() == 'Sending paused'
    w.now_page.sending_pill.click()
    pump(qapp, 0.2)
    assert w.stack.currentWidget() is w.studio_page and w.settings.native_queue_enabled is False   # shows, never resumes
    w.set_sending(True)
    pump(qapp)
    assert not w.now_page.sending_pill.isVisible()


def test_a_moderator_closing_requests_moves_the_pill(make_window, qapp):
    w = make_window()
    w.settings.requests_enabled = False             # as chat's !sr off does
    w.refresh_queue()
    pump(qapp)
    assert w.now_page.requests_pill.text() == 'Requests paused'


# ------------------------------------------------------------------------------- request box (F-02)

def _held_engine(w, reply, seen=None):
    started, release = threading.Event(), threading.Event()

    def handle(_source, _who, command, **_kwargs):
        if seen is not None:
            seen.append(command)
        started.set()
        assert release.wait(5)
        return reply
    w.engine.handle = handle
    return started, release


def test_newly_typed_text_survives_an_older_request_finishing(make_window, qapp):
    w = make_window()
    started, release = _held_engine(w, Reply('♫ Request #1 accepted: Slow Orbit — Invented Band.', 1))
    w.query.setText('slow orbit')
    w.add_local()
    assert started.wait(5)
    assert 'Searching' in w.local_feedback.text()
    w.query.setText('paper comets')
    release.set()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'paper comets'


def test_retyping_the_same_words_is_still_new_text(make_window, qapp):
    w = make_window()
    started, release = _held_engine(w, Reply('♫ Request #1 accepted: Slow Orbit — Invented Band.', 1))
    w.query.setText('slow orbit')
    w.add_local()
    assert started.wait(5)
    w.query.setText('')
    w.query.setText('slow orbit')                   # typed again while the first one searched
    release.set()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'slow orbit'


def test_a_saved_request_clears_the_box_and_a_refusal_keeps_it(make_window, qapp):
    w = make_window()
    _started, release = _held_engine(w, Reply('♫ Request #1 accepted: Slow Orbit — Invented Band.', 1))
    release.set()
    w.query.setText('slow orbit')
    w.add_local()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == ''
    _started, release = _held_engine(w, 'No exact match in Apple Music.')
    release.set()
    w.query.setText('nothing like it')
    w.add_local()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert w.query.text() == 'nothing like it'


def test_a_pasted_sr_command_requests_the_song_once(make_window, qapp):
    w = make_window()
    seen = []
    _started, release = _held_engine(w, Reply('♫ Request #1 accepted: Paper Comets — Juniper Vale.', 1), seen)
    release.set()
    w.query.setText('!SR Paper Comets Juniper Vale')
    w.add_local()
    assert _wait_for(qapp, lambda: not w._local_busy)
    assert seen == ['!sr Paper Comets Juniper Vale'] and w.query.text() == ''


@pytest.mark.parametrize('typed', ['!queue', '!sr', '!sr   ', '!block @someone'])
def test_other_chat_commands_are_not_sent_from_the_box(make_window, qapp, typed):
    w = make_window()
    seen = []
    _held_engine(w, 'unused', seen)
    w.query.setText(typed)
    w.add_local()
    pump(qapp)
    assert seen == [] and not getattr(w, '_local_busy', False)
    assert w.query.text() == typed and w.local_feedback.isVisible() and w.local_feedback.text()


def test_the_box_says_what_it_takes():
    from spindle.gui.now import PLACEHOLDER, local_request_text
    assert 'title and artist' in PLACEHOLDER and 'command' not in PLACEHOLDER
    assert local_request_text('paper comets') == ('paper comets', '')
    assert local_request_text('!request  paper comets ') == ('paper comets', '')
    assert local_request_text('!sr')[0] == '' and local_request_text('!sr')[1]


# ------------------------------------------------------------------------------- Up next and notes

def _requests(window):
    ids = []
    for n, (title, who) in enumerate((('Paper Comets', 'lofi_luna'), ('Velvet Interstate', 'tank_mom'),
                                      ('Glasshouse (feat. Ren Aoki) — An Unusually Long Live Title', 'pixelfox'),
                                      ('Undertow (Live)', 'driftwood'))):
        track = Track(title, 'Sample Artist', 'Sample Album', 200000, str(100 + n),
                      url=f'https://music.apple.com/us/song/x/{100 + n}')
        ids.append(window.store.add(track, who, who, cooldown_seconds=0)[0])
    window.store.mark_queued(ids[0])
    token = window.store.claim(ids[3], 'uia2')
    window.store.mark_add_in_flight(ids[3], token, {})
    window.store.quarantine(ids[3], 'Playing Next could not be read after Play Next was sent.')
    window.refresh_queue()
    return ids


def test_up_next_is_about_320_px_at_the_smallest_window_and_nothing_is_cut(make_window, qapp):
    """Labels and buttons on Now (the guide card and a note included, on a fresh profile) are checked
    for cutting in Windows' own fonts by test_rc2_small_window's subprocess check; the in-process
    fallback font is wider. Here: the column's width and every status line on the thread."""
    from spindle.gui import fonts
    from spindle.gui.thread import now_status, status_lines
    w = make_window(size=(1100, 700))
    _requests(w)
    w.show_page('now')
    pump(qapp, 0.3)
    page = w.now_page
    assert 318 <= page.right_wrap.width() <= 330
    assert page.right_wrap.geometry().right() <= page.width()
    delegate = page.thread.delegate
    view = page.thread
    small = fonts.font('small')
    from PySide6.QtGui import QFontMetrics
    fm = QFontMetrics(small)
    for row in range(view.model().rowCount()):
        v = view.model().views[row]
        width = view.viewport().width() - delegate._text_left() - 14
        lines = status_lines(now_status(v)[1], small, width)
        assert 1 <= len(lines) <= 2
        assert all(fm.horizontalAdvance(line) <= width + 1 for line in lines)
        hint = delegate.sizeHint(None, view.model().index(row)).height()
        assert hint >= 10 + QFontMetrics(fonts.font('song')).height() + fm.height() + len(lines) * fm.lineSpacing()
    w.resize(1440, 900)
    pump(qapp, 0.2)
    assert 360 <= page.right_wrap.width() <= 440


def test_now_tags_keep_confirmed_accepted_couldnt_and_uncertain_apart():
    from spindle.gui.data import RequestView
    from spindle.gui.thread import now_status, status_tone

    def v(key, provider='apple_music', status='pending', short='', label='x'):
        return RequestView(1, 'T', 'A', '', '@v', key, label, short, status=status, provider=provider)

    assert now_status(v('next', status='queued', label='Next in Apple Music, confirmed'))[0] == 'confirmed'
    accepted = v('next', 'spotify', 'queued', 'Accepted')
    kind, words = now_status(accepted)
    assert kind == 'accepted' and words == 'Accepted by Spotify, not confirmed' and status_tone(accepted) != 'ok'
    assert now_status(v('next', 'spotify', 'queued', 'Matching track seen'))[0] == 'seen'
    couldnt = now_status(v('look', status='pending'))
    uncertain = now_status(v('look', status='verifying'))
    assert couldnt[0] == 'couldnt' and 'Nothing was sent' in couldnt[1]
    assert uncertain[0] == 'uncertain' and 'Playing Next' in uncertain[1]
    assert now_status(v('off'))[1] == 'Waiting: sending is paused'


def test_up_next_counts_by_what_is_known():
    from spindle.gui.data import RequestView
    from spindle.gui.now import up_next_summary

    def v(key, provider='apple_music'):
        return RequestView(1, 'T', 'A', '', '', key, '', '', provider=provider)
    views = [v('next'), v('next', 'spotify'), v('placing'), v('checking'), v('line'), v('off'), v('off'), v('look')]
    assert up_next_summary(views, 3, 'Spotify') == ("1 next in Apple Music, 1 accepted by Spotify, 2 being sent, "
                                                    "1 in Spindle's line, 2 waiting while sending is paused, "
                                                    "1 needs a look, 3 held for another provider")


def test_notes_follow_their_states():
    base = dict(twitch='connected', twitch_problem='', guide_shows_twitch=False, live_only=False, stream_live=None,
                player='Apple Music', provider_wait=0.0, apple=True, couldnt_add=0, uncertain=0,
                wanted_provider='apple_music', active_provider='apple_music', switch_problem='')
    assert build_notes(**base) == []
    keys = lambda **kw: [n.key for n in build_notes(**dict(base, **kw))]   # noqa: E731
    assert keys(live_only=True) == ['live']
    assert 'turned away' in build_notes(**dict(base, live_only=True, stream_live=False))[0].text
    assert keys(live_only=True, stream_live=True) == []
    assert keys(twitch='offline', twitch_problem='Twitch connection failed: x') == ['twitch']
    assert keys(twitch='offline', twitch_problem='x', guide_shows_twitch=True) == []        # the guide says it
    assert keys(twitch='reconnecting') == ['twitch']
    assert keys(provider_wait=30.0, apple=False, player='Spotify') == ['wait']
    look = build_notes(**dict(base, couldnt_add=1, uncertain=2))
    assert look[0].key == 'look' and '2 may have reached' in look[0].text and "1 couldn't be added" in look[0].text
    switch = build_notes(**dict(base, wanted_provider='spotify', switch_problem='A request is being sent.'))
    assert switch[0].key == 'switch' and 'A request is being sent.' in switch[0].text


def test_an_uncertain_request_keeps_a_note_on_now_until_it_is_settled(make_window, qapp):
    w = make_window(size=(1100, 700))
    ids = _requests(w)
    _settle(qapp, w)
    lines = [line for line in w.now_page.note_lines if line.isVisible()]
    assert len(lines) == 1 and 'may have reached Apple Music' in lines[0].note.text
    lines[0].button.click()
    pump(qapp, 0.2)
    assert w.stack.currentWidget() is w.studio_page
    w.store.change(ids[3], 'removed')
    w.refresh_queue()
    _settle(qapp, w)
    assert not any(line.isVisible() for line in w.now_page.note_lines)


def test_now_empty_states_say_how_requests_can_arrive(make_window, qapp):
    w = make_window()
    _settle(qapp, w)
    page = w.now_page
    assert page.empty_title.text() == 'No requests waiting'
    assert "isn't connected" in page.empty_body.text()
    w.on_status('Connected to Twitch chat as @sample_streamer')
    _settle(qapp, w)
    assert '!sr' in page.empty_body.text()
    assert page.hero.title.text() == 'Nothing playing'


# ------------------------------------------------------------------------------- About

def test_about_names_both_services_the_version_and_the_limits(qapp):
    from PySide6.QtWidgets import QLabel
    from spindle import __version__
    from spindle.gui.dialogs import AboutDialog
    dialog = AboutDialog()
    words = ' '.join(label.text() for label in dialog.findChildren(QLabel))
    assert f'version {__version__}' in words and 'Apple Music' in words and 'Spotify' in words
    assert 'not made, approved or endorsed by Apple, Spotify or Twitch' in words
    assert 'never plays, pauses, skips or seeks' in words and 'Tonearm' in words and 'Crimson Text' in words
    assert 'github.com/vatariii/Spindle' in words
    assert dialog.guide_button is None              # only a window can open the guide
    dialog.deleteLater()
