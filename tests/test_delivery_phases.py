"""Durable delivery phases: the add_in_flight gate and guarded releases."""
import sqlite3

from spindle.models import Track
from spindle.queue_store import QueueStore

SONG = Track('Happier Than Ever', 'Billie Eilish', 'Happier Than Ever', 298000, '1566',
             explicitness='explicit')


def _store(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    request_id, _ = store.add(SONG, 'fan', 'viewer', cooldown_seconds=0)
    return store, request_id


def test_claim_returns_unique_token_and_marks_verifying(tmp_path):
    store, request_id = _store(tmp_path)
    try:
        token = store.claim(request_id, 'uia2')
        assert token
        assert store.claim(request_id, 'uia2') is None  # already claimed
        state = store.delivery_state(request_id)
        assert state['status'] == 'verifying'
        assert state['delivery_phase'] == 'claimed'
        assert state['delivery_backend'] == 'uia2'
    finally:
        store.close()


def test_add_in_flight_requires_the_owning_token(tmp_path):
    store, request_id = _store(tmp_path)
    try:
        token = store.claim(request_id, 'uia2')
        assert not store.mark_add_in_flight(request_id, 'stale-token', {'rows': []})
        assert store.mark_add_in_flight(request_id, token, {'rows': [], 'state': 'empty'})
        assert not store.mark_add_in_flight(request_id, token, {'rows': []})  # only once
        state = store.delivery_state(request_id)
        assert state['delivery_phase'] == 'add_in_flight'
        assert state['before_snapshot'] == {'rows': [], 'state': 'empty'}
    finally:
        store.close()


def test_release_refused_after_add_in_flight(tmp_path):
    store, request_id = _store(tmp_path)
    try:
        token = store.claim(request_id, 'uia2')
        assert store.mark_add_in_flight(request_id, token, {})
        assert not store.release_unsubmitted(request_id)
        assert not store.release_unsubmitted(request_id, token)
        assert len(store.verifying()) == 1
        assert store.pending() == []
    finally:
        store.close()


def test_timed_out_attempt_cannot_commit_after_release_and_reclaim(tmp_path):
    store, request_id = _store(tmp_path)
    try:
        old = store.claim(request_id, 'uia2')
        assert store.release_unsubmitted(request_id, old)  # timeout before Add
        new = store.claim(request_id, 'uia2')
        # The hung worker wakes up and tries to commit with its old token.
        assert not store.mark_add_in_flight(request_id, old, {})
        assert store.mark_add_in_flight(request_id, new, {})
    finally:
        store.close()


def test_release_with_wrong_token_is_refused(tmp_path):
    store, request_id = _store(tmp_path)
    try:
        store.claim(request_id, 'uia2')
        assert not store.release_unsubmitted(request_id, 'other')
        assert len(store.verifying()) == 1
    finally:
        store.close()


def test_quarantine_blocks_release_and_survives_restart(tmp_path):
    path = tmp_path / 'requests.db'
    store = QueueStore(path)
    request_id, _ = store.add(SONG, 'fan', 'viewer', cooldown_seconds=0)
    token = store.claim(request_id, 'uia2')
    store.mark_add_in_flight(request_id, token, {})
    assert store.quarantine(request_id, 'Could not confirm')
    assert not store.release_unsubmitted(request_id)
    store.close()
    reopened = QueueStore(path)
    try:
        request = reopened.verifying()[0]
        assert request.delivery_phase == 'quarantined'
        assert request.last_reason == 'Could not confirm'
        assert reopened.mark_queued(request_id)  # streamer can still resolve it
    finally:
        reopened.close()


def test_explicitness_and_clean_request_persist(tmp_path):
    store = QueueStore(tmp_path / 'requests.db')
    try:
        clean = Track('Kill Bill', 'SZA', 'SOS', 153000, '99', explicitness='cleaned',
                      clean_requested=True)
        store.add(clean, 'fan', 'viewer', cooldown_seconds=0)
        request = store.pending()[0]
        assert request.explicitness == 'cleaned'
        assert request.clean_requested is True
    finally:
        store.close()


def test_existing_v054_database_migrates_in_place(tmp_path):
    path = tmp_path / 'requests.db'
    conn = sqlite3.connect(path)
    conn.execute('''CREATE TABLE song_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
        duration_ms INTEGER NOT NULL, track_id TEXT NOT NULL, url TEXT NOT NULL,
        viewer_id TEXT NOT NULL, viewer_name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL)''')
    conn.execute("INSERT INTO song_requests (title,artist,album,duration_ms,track_id,url,"
                 "viewer_id,viewer_name,status,created_at) VALUES "
                 "('needy','Ariana Grande','thank u, next',171000,'1','','v','viewer',"
                 "'verifying','2026-11-20T00:00:00+00:00')")
    conn.commit()
    conn.close()
    store = QueueStore(path)
    try:
        legacy = store.verifying()[0]
        assert legacy.title == 'needy'
        assert legacy.delivery_phase == ''
        assert legacy.explicitness == ''
        # A legacy in-flight row has no add_in_flight marker, matching v0.5.4
        # semantics: it stays in verification until checked.
        assert store.pending() == []
    finally:
        store.close()
