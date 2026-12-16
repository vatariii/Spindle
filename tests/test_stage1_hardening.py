"""Stage 1, A7 (F-16 / F-17): atomic preferences, bounded Inspect reports, a checked close, bounded
catalog answers, versioned user agents and Twitch Client ID hygiene.

Fake keyring and fake network only: Credential Manager and Apple's catalog are never touched.
"""
from __future__ import annotations

import io
import json
import sqlite3
import threading

import pytest

from spindle import __version__


# --- F-16: preferences are written whole or not at all --------------------------------------------

def test_concurrent_ui_preference_saves_leave_one_whole_file_and_no_temporaries(tmp_path):
    from spindle.gui.prefs import UiPrefs
    errors = []

    def save(n):
        try:
            prefs = UiPrefs()
            for _ in range(20):
                prefs.save(tmp_path)
        except Exception as exc:                 # pragma: no cover - reported below
            errors.append(exc)
    threads = [threading.Thread(target=save, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    json.loads((tmp_path / 'ui.json').read_text(encoding='utf-8'))
    assert [p.name for p in tmp_path.iterdir()] == ['ui.json']


# --- F-16: Inspect keeps its newest 20 reports and never touches anything else ----------------------

def test_inspect_keeps_its_newest_twenty_and_leaves_other_files(tmp_path):
    from spindle.ui import INSPECT_KEEP, keep_newest_inspections
    ours = [tmp_path / f'apple-music-controls-202701{d:02d}-120000-000000.json' for d in range(1, 26)]
    for p in ours:
        p.write_text('{}', encoding='utf-8')
    kept_by_owner = [tmp_path / 'apple-music-controls-my-copy.json', tmp_path / 'notes.txt',
                     tmp_path / 'spindle-queue-failure-20270101.json']
    for p in kept_by_owner:
        p.write_text('mine', encoding='utf-8')
    assert keep_newest_inspections(tmp_path) == 5
    left = sorted(p.name for p in tmp_path.iterdir())
    assert all(p.exists() for p in kept_by_owner)
    assert [p.name for p in ours[-INSPECT_KEEP:]] == [n for n in left if n.startswith('apple-music-controls-2027')]


# --- F-16: closing the store writes the log back and says whether it could -----------------------

def test_closing_the_store_checks_the_checkpoint(tmp_path):
    from spindle.models import Track
    from spindle.queue_store import QueueStore
    store = QueueStore(tmp_path / 'requests.db')
    store.add(Track('A', 'B', track_id='1'), 'v', 'v', cooldown_seconds=0)
    assert store.close() is True
    wal = tmp_path / 'requests.db-wal'
    assert not wal.exists() or wal.stat().st_size == 0

    store = QueueStore(tmp_path / 'requests.db')
    store.add(Track('C', 'D', track_id='2'), 'w', 'w', cooldown_seconds=0)
    reader = sqlite3.connect(str(tmp_path / 'requests.db'))
    reader.execute('BEGIN')
    reader.execute('SELECT COUNT(*) FROM song_requests').fetchone()
    try:
        assert store.close() is False and store.last_close_checkpoint is False     # said, not hidden
    finally:
        reader.close()
    again = QueueStore(tmp_path / 'requests.db')                             # nothing was lost
    assert [r.title for r in again.active()] == ['A', 'C']
    again.close()


# --- F-17: catalog answers are bounded; requests say which Spindle sent them -----------------------

class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_a_catalog_answer_over_one_megabyte_is_refused_unparsed(monkeypatch):
    from spindle import catalog
    seen = {}

    def fake(req, timeout):
        seen['ua'] = req.get_header('User-agent')
        return _Answer(b'{"results": [' + b' ' * (catalog.MAX_CATALOG_BYTES + 10) + b']}')
    monkeypatch.setattr(catalog, 'urlopen', fake)
    with pytest.raises(catalog.CatalogUnavailable, match='unexpectedly large'):
        catalog.Catalog._fetch('https://itunes.apple.com/search?term=x')
    assert seen['ua'] == f'Spindle/{__version__} (Apple Music request manager)'


def test_a_normal_catalog_answer_still_reads(monkeypatch):
    from spindle import catalog
    monkeypatch.setattr(catalog, 'urlopen', lambda req, timeout: _Answer(b'{"resultCount": 0, "results": []}'))
    assert catalog.Catalog._fetch('https://itunes.apple.com/search?term=x') == {'resultCount': 0, 'results': []}
    monkeypatch.setattr(catalog, 'urlopen', lambda req, timeout: _Answer(b'<html>not json'))
    with pytest.raises(catalog.CatalogUnavailable, match='could not read'):
        catalog.Catalog._fetch('https://itunes.apple.com/search?term=x')


def test_twitch_and_spotify_connections_name_this_version():
    from spindle.providers.spotify.transport import RequestsTransport
    from spindle.twitch import TwitchClient
    transport = RequestsTransport()
    try:
        assert transport.session.headers['User-Agent'] == f'Spindle/{__version__} (Spotify song requests)'
    finally:
        transport.close()
    client = TwitchClient('abcdefghij0123456789abcdefghij', engine=None, on_status=print, on_message=print)
    try:
        assert client._http().headers['User-Agent'] == f'Spindle/{__version__} (Twitch chat song requests)'
    finally:
        client._close_http()


# --- F-17: Twitch Client ID shape, and the old login cleaned up when it changes ----------------------

@pytest.mark.parametrize('value, ok', [
    ('', True), ('abcdefghij0123456789abcdefghij', True), ('  abcdefghij0123456789abcdefghij  ', True),
    ('abc', False), ('abcdefghij0123456789abcdefghij!', False), ('https://dev.twitch.tv/console', False),
    ('abcdefghij 0123456789abcdefghij', False),
])
def test_client_id_shape(value, ok):
    from spindle.twitch import client_id_problem
    assert (client_id_problem(value) == '') is ok


def test_a_client_id_that_is_not_one_is_never_saved(qapp, window):
    window.settings.twitch_client_id = 'abcdefghij0123456789abcdefghij'
    window.show_page('settings')
    page = window.settings_page
    page.form.client.setText('abcdefghij012345')          # cut short when pasting
    page._save()
    assert window.settings.twitch_client_id == 'abcdefghij0123456789abcdefghij'
    assert 'not a Twitch Client ID' in page.twitch_state.text()


def test_changing_the_client_id_deletes_the_previous_login_and_retries_if_refused(qapp, window, monkeypatch):
    from spindle import twitch
    old, new = 'abcdefghij0123456789abcdefghij', 'zyxwvutsrq9876543210zyxwvutsrq'
    window.settings.twitch_client_id = old
    window._twitch_id_seen = old
    refused = {old}
    deleted = []

    def forget(client_id):
        deleted.append(client_id)
        return client_id not in refused
    monkeypatch.setattr(twitch, 'forget_saved_login', forget)
    window.settings.twitch_client_id = new
    window.apply_core_settings()
    assert deleted == [old] and window.settings.twitch_undeleted_logins == [old]
    refused.clear()
    window._retry_undeleted_twitch_logins()                 # what the next start does
    assert deleted == [old, old] and window.settings.twitch_undeleted_logins == []
    window.settings.twitch_client_id = ''                   # removing it also deletes the login it had
    window.apply_core_settings()
    assert deleted[-1] == new


from test_gui_shell import window  # noqa: E402,F401  (fixture)
