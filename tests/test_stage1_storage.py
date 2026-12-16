"""Stage 1, A6 (F-09): deleting Spotify requests compacts the file off the interface thread, checks
the write-ahead log really was emptied, and says plainly what could not be done.

Synthetic store and simulated Spotify only; nothing touches the owner's profile.
"""
from __future__ import annotations

import sqlite3
import threading
import time

from spindle.models import Track
from spindle.queue_store import QueueStore
from test_v090_spotify import _spotify_track, spotify_window  # noqa: F401  (fixture)


def _store_with_spotify(tmp_path, n=3):
    store = QueueStore(tmp_path / 'requests.db')
    for i in range(1, n + 1):
        store.add(_spotify_track(i), f'v{i}', f'v{i}', cooldown_seconds=0)
    store.add(Track('Apple', 'X', track_id='101'), 'c', 'c', cooldown_seconds=0)
    return store


def test_compaction_reports_a_reader_holding_the_log_and_succeeds_once_it_is_gone(tmp_path):
    store = _store_with_spotify(tmp_path)
    assert store.delete_provider('spotify') == 3
    reader = sqlite3.connect(str(tmp_path / 'requests.db'), timeout=1)
    reader.execute('BEGIN')
    reader.execute('SELECT COUNT(*) FROM song_requests').fetchone()       # an open read transaction
    try:
        outcome = store.compact('spotify', checkpoint_attempts=2, checkpoint_pause=0.01)
        assert outcome['wal_cleared'] is False and 'busy' in outcome['error']     # never claimed
    finally:
        reader.rollback()
        reader.close()
    outcome = store.compact('spotify')
    assert outcome['compacted'] and outcome['wal_cleared'] and outcome['error'] == ''
    wal = tmp_path / 'requests.db-wal'
    assert not wal.exists() or wal.stat().st_size == 0
    store.close()
    assert b'Song 2' not in (tmp_path / 'requests.db').read_bytes()


def test_a_broken_backup_is_counted_not_hidden(tmp_path):
    store = _store_with_spotify(tmp_path, n=1)
    (tmp_path / 'requests.db.pre-v3-20270101.bak').write_bytes(b'not a database at all' * 100)
    assert store.delete_provider('spotify') == 1
    outcome = store.compact('spotify')
    assert outcome['backup_failures'] == 1 and outcome['backups'] == 0
    store.close()


def test_purge_provider_keeps_its_old_contract(tmp_path):
    store = _store_with_spotify(tmp_path)
    assert store.purge_provider('spotify') == {'deleted': 3, 'backups': 0, 'backup_failures': 0}
    store.close()


def _connected(w, made):
    music = w.music
    assert music.set_client_id('0123456789ABCDEF0123456789ABCDEF') == 'Saved. Now sign in to Spotify.'
    made['account']._sign_in(threading.Event())
    assert music.switch_to('spotify')[0]
    assert 'received' in w.engine.handle('ada', 'ada', '!sr slow orbit')
    return music


def _wait(pump, predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump()
        if predicate():
            return True
    return False


def test_the_window_compacts_off_the_interface_thread_and_reports_when_done(spotify_window, monkeypatch):
    w, made, pump = spotify_window
    music = _connected(w, made)
    threads = []
    real = w.store.compact

    def watched(provider=None, **kw):
        threads.append(threading.current_thread() is threading.main_thread())
        return real(provider, **kw)
    monkeypatch.setattr(w.store, 'compact', watched)
    reports = []
    first = music.disconnect_and_delete(on_done=reports.append)
    assert 'Cleaning them out of the database file now' in first and 'Deleted 1 Spotify request' in first
    assert w.store.active('spotify') == []                       # deleted at once, in the exclusive step
    assert _wait(pump, lambda: reports)
    assert threads == [False]                                    # VACUUM and checkpoint were not on this thread
    assert 'Deleted 1 Spotify request' in reports[0] and 'traces may remain' not in reports[0]
    assert w.settings.compaction_pending is False


def test_an_unfinished_compaction_is_said_and_retried_at_the_next_start(spotify_window, monkeypatch):
    w, made, pump = spotify_window
    music = _connected(w, made)
    monkeypatch.setattr(w.store, 'compact', lambda provider=None, **kw: {
        'compacted': True, 'wal_cleared': False, 'error': 'checkpoint: busy (another reader had the file open)',
        'backups': 0, 'backup_failures': 0})
    reports = []
    music.disconnect_and_delete(on_done=reports.append)
    assert _wait(pump, lambda: reports)
    assert 'traces may remain' in reports[0] and 'next time it starts' in reports[0]
    assert w.settings.compaction_pending is True
    assert w.store.active('spotify') == []                       # the deletion itself stands
    monkeypatch.undo()
    music.compact_if_pending()                                    # what the next start does
    assert _wait(pump, lambda: w.settings.compaction_pending is False)


def test_the_settings_button_shows_the_full_report_when_the_clean_up_finishes(spotify_window, monkeypatch):
    w, made, pump = spotify_window
    _connected(w, made)
    section = w.settings_page.music_section
    monkeypatch.setattr(w, 'confirm', lambda *a, **k: True)
    section._disconnect()
    assert _wait(pump, lambda: 'To remove Spindle' in section.note.text())
    assert 'Cleaning them out' not in section.note.text()
