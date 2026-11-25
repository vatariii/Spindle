"""Regressions for the independent review of the RC2 fixes (B1, B2, B5, B9 follow-ups)."""
import pytest

from spindle.catalog import Catalog, CatalogError
from spindle.commands import CommandEngine
from spindle.models import Track
from spindle.native_queue import queue_track_match
from spindle.queue_store import QueueStore
from spindle.settings import Settings
from spindle.uia2 import backend as b
from tests.test_uia2_backend import SONG, FakeBackend, gate_ok, q

WANTED = b.m.wanted_variant(SONG.explicitness, SONG.clean_requested)


# ------------------------------------------------- B2: only a loaded page without the song is permanent

class RealNavigate(FakeBackend):
    navigate = b.Uia2Backend.navigate

    def check(self, a):
        pass


class NeverLoads(RealNavigate):
    def inventory(self, a):
        raise b.UnsupportedState('Expected full requested results page')


class RowNotActionable(RealNavigate):
    def inventory(self, a):
        return [dict(variant=WANTED, visible=True, more_eligible=False, top=0, left=0)], [], True


class LoadedWithoutTheSong(RealNavigate):
    def inventory(self, a):
        return [], [], True


class OtherVariantOnly(RealNavigate):
    def inventory(self, a):
        other = 'clean' if WANTED != 'clean' else 'explicit'
        return [dict(variant=other, visible=True, more_eligible=True, top=0, left=0)], [], True


@pytest.fixture
def quick_navigation(monkeypatch):
    monkeypatch.setattr(b, 'NAVIGATION_TIMEOUT', 0.05)


@pytest.mark.parametrize('backend', [NeverLoads, RowNotActionable])
def test_a_search_that_never_settles_is_not_a_permanent_failure(backend, quick_navigation):
    result = backend([q()]).deliver(SONG, gate_ok)
    assert not result.verified and not result.permanent and not result.uncertain


@pytest.mark.parametrize('backend', [LoadedWithoutTheSong, OtherVariantOnly])
def test_a_loaded_results_page_without_the_recording_is_permanent(backend, quick_navigation):
    result = backend([q()]).deliver(SONG, gate_ok)
    assert result.permanent and not result.uncertain and not result.add_attempted


# ------------------------------------------------------- B1: evidence must come from the title itself

def catalog_of(*songs):
    items = [{'kind': 'song', 'trackName': t, 'artistName': a, 'collectionName': 'X', 'trackTimeMillis': 1,
              'trackId': 700 + i, 'trackViewUrl': ''} for i, (t, a) in enumerate(songs)]
    return Catalog(fetch=lambda url: {'results': items})


@pytest.mark.parametrize('query, songs', [
    ('the killers', [('The Man', 'The Killers'), ('Mr. Brightside', 'The Killers')]),
    ('the doors', [('The End', 'The Doors'), ('Light My Fire', 'The Doors')]),
])
def test_words_shared_with_the_artist_are_not_evidence_for_a_title(query, songs):
    with pytest.raises(CatalogError):
        catalog_of(*songs).best(query)


@pytest.mark.parametrize('query, songs, expected', [
    ('the man the killers', [('The Man', 'The Killers'), ('Mr. Brightside', 'The Killers')], 'The Man'),
    ('the end doors', [('The End', 'The Doors'), ('Light My Fire', 'The Doors')], 'The End'),
    ('a capella kelis', [('Acapella', 'Kelis')], 'Acapella'),
    ('weezer weezer', [('Weezer', 'Weezer')], 'Weezer'),
])
def test_titles_named_in_the_request_are_accepted(query, songs, expected):
    assert catalog_of(*songs).best(query).title == expected


def test_a_title_written_as_separate_words_still_counts_as_evidence():
    from spindle.catalog import title_evidence
    # (The relevance score still decides; "mmm bop hanson" scores below the bar, as it did in RC1.)
    assert title_evidence('mmm bop hanson', Track('MMMBop', 'Hanson'))
    assert not title_evidence('hanson', Track('MMMBop', 'Hanson'))


def test_legacy_queue_matching_never_accepts_an_empty_artist():
    assert not queue_track_match('Song', '!!!', Track('Song', '???'))
    assert not queue_track_match('Song', '— Album', Track('Song', '...'))


# ------------------------------------- B5: a number refers to the list that moderator last saw

A = Track('One', 'Artist', '', 1, 'id-1')
B = Track('Two', 'Artist', '', 1, 'id-2')
C = Track('Three', 'Artist', '', 1, 'id-3')
D = Track('Four', 'Artist', '', 1, 'id-4')


@pytest.fixture
def listed(tmp_path):
    store = QueueStore(tmp_path / 'q.db')
    ids = [store.add(t, f'v{i}', f'v{i}', cooldown_seconds=0)[0] for i, t in enumerate((A, B, C, D))]
    engine = CommandEngine(store, object(), Settings())
    yield store, engine, ids
    store.close()


def status(store, rid):
    return store.delivery_state(rid)['status']


def test_remove_resolves_the_number_from_that_moderators_last_queue_even_much_later(listed, monkeypatch):
    from spindle import commands as cmd
    store, engine, ids = listed
    now = [100.0]
    monkeypatch.setattr(cmd.time, 'monotonic', lambda: now[0])
    engine.handle('m', 'mod', '!queue', is_moderator=True)       # sees One, Two, Three, Four
    store.change(ids[0], 'played')                                # the list shifts
    now[0] += 240                                                 # four minutes later
    reply = engine.handle('m', 'mod', '!remove 2', is_moderator=True)
    assert 'Two' in reply and status(store, ids[1]) == 'removed'  # the song the moderator saw as 2
    assert status(store, ids[2]) == 'pending'


def test_another_users_queue_does_not_change_a_moderators_numbers(listed):
    store, engine, ids = listed
    engine.handle('m', 'mod', '!queue', is_moderator=True)
    store.change(ids[0], 'played')
    engine.handle('v', 'viewer', '!queue')                        # a viewer's fresh list
    engine.handle('m', 'mod', '!remove 2', is_moderator=True)
    assert status(store, ids[1]) == 'removed' and status(store, ids[2]) == 'pending'


def test_a_request_gone_since_the_moderators_queue_is_never_swapped_for_another(listed):
    store, engine, ids = listed
    engine.handle('m', 'mod', '!queue', is_moderator=True)
    store.change(ids[1], 'played')
    reply = engine.handle('m', 'mod', '!remove 2', is_moderator=True)
    assert 'no longer' in reply.lower()
    assert all(status(store, rid) in ('pending', 'played') for rid in ids)


def test_without_a_queue_listing_remove_uses_the_current_numbers(listed):
    store, engine, ids = listed
    engine.handle('me', 'me', '!remove 3', is_moderator=True, is_broadcaster=True)   # as Studio shows them
    assert status(store, ids[2]) == 'removed'


# -------------------------------------------- B9: pending edits survive a reload and a failed save

def test_a_reload_keeps_an_edit_that_is_waiting_to_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    try:
        page = w.settings_page
        page.form.max_queue.setValue(19)
        w.background_paused('Apple Music took focus.')            # reloads the page while the edit waits
        assert page.form.max_queue.value() == 19 and page.pending
        page.flush()
        saved = Settings.load(tmp_path / 'Spindle')
        assert saved.max_queue == 19 and saved.background_delivery_alpha is False
    finally:
        w.session.shutdown()
        w.thumbs.stop()
        w.store.close()
        w.deleteLater()


def test_an_edit_whose_save_failed_is_written_on_the_next_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    try:
        page = w.settings_page
        real = Settings.save
        failing = [True, True]

        def save(self, directory=None):
            if failing:
                failing.pop()
                raise PermissionError('locked')
            return real(self, directory)

        monkeypatch.setattr(Settings, 'save', save)
        page.form.max_queue.setValue(23)
        page.flush()                                               # both tries fail
        assert Settings.load(tmp_path / 'Spindle').max_queue != 23
        page._retry_save()                                         # the retry Spindle schedules
        assert Settings.load(tmp_path / 'Spindle').max_queue == 23
    finally:
        w.session.shutdown()
        w.thumbs.stop()
        w.store.close()
        w.deleteLater()
