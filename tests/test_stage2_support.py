"""Stage 2 supportability (S2-12): the redacted support bundle and the crash dialog.

Sentinel secrets, songs, viewers, IDs and paths are planted everywhere Spindle keeps them, and no
byte of any archive entry may carry one. Offscreen, in a throwaway profile; nothing is sent.
"""
import errno
import io
import json
import os
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from spindle import support_bundle as sb
from spindle.models import Track

from test_gui_shell import pump

SENTINELS = {
    'twitch_client_id': 'SNTLtwitchclientid0001abcdefghij',
    'spotify_client_id': 'SNTLspotifyclient0002',
    'reward_id': 'SNTLrewardid0003',
    'reward_title': 'SNTL Reward Title 0004',
    'undeleted': 'SNTLundeleted0005',
    'token': 'SNTLaccesstoken0006',
    'refresh': 'SNTLrefreshtoken0007',
    'title': 'SNTL Song Title 0008',
    'artist': 'SNTL Artist 0009',
    'album': 'SNTL Album 0010',
    'track_id': 'SNTLtrack0011',
    'url': 'https://music.apple.com/us/song/SNTLurl0012',
    'viewer_id': 'SNTLviewerid0013',
    'viewer': 'SNTLviewername0014',
    'path': 'SNTLprofilepath0015',
    'env': 'SNTLenvvalue0016',
    'exc_path': 'SNTLexcpath0017',
    'exc_token': 'SNTLexctoken0018',
    'screen': 'SNTLscreen0019',
    'inspect': 'SNTLinspect0020',
    'chat': 'SNTLchat0021',
    'redeemer': 'SNTLredeemer0022',
    'redeemer_input': 'SNTLredeeminput0023',
    'reason': 'SNTLreason0024',
}


@pytest.fixture(autouse=True)
def _fresh_records():
    sb.reset_recorded_state()
    yield
    sb.reset_recorded_state()


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """LOCALAPPDATA inside a folder whose name is itself a sentinel."""
    root = tmp_path / SENTINELS['path']
    root.mkdir()
    monkeypatch.setenv('LOCALAPPDATA', str(root))
    monkeypatch.setenv('SPINDLE_SUPPORT_TEST_SECRET', SENTINELS['env'])
    return root


@pytest.fixture
def seeded(qapp, profile, monkeypatch):
    import keyring
    from spindle import ui
    from spindle.channel_points import RedemptionLedger
    from spindle.settings import Settings
    settings = Settings(twitch_client_id=SENTINELS['twitch_client_id'],
                        spotify_client_id=SENTINELS['spotify_client_id'],
                        channel_points_enabled=True, channel_points_reward_id=SENTINELS['reward_id'],
                        channel_points_reward_title=SENTINELS['reward_title'],
                        spotify_undeleted_sign_ins=[SENTINELS['undeleted']],
                        twitch_undeleted_logins=[SENTINELS['undeleted']])
    settings.save()
    keyring.set_password('Spindle Twitch', SENTINELS['twitch_client_id'],
                         json.dumps({'access_token': SENTINELS['token'], 'refresh_token': SENTINELS['refresh']}))
    prefs = json.dumps({'geometry': {'mini': [1, 2, 3, 4, SENTINELS['screen']]}})
    (profile / 'Spindle' / 'ui.json').write_text(prefs, encoding='utf-8')
    diagnostics = profile / 'Spindle' / 'diagnostics'
    diagnostics.mkdir(parents=True)
    (diagnostics / 'apple-music-controls-20261216-120000-000001.json').write_text(
        json.dumps({'controls': [{'name': SENTINELS['inspect']}]}), encoding='utf-8')
    (diagnostics / 'spindle-search-failure-1.json').write_text(SENTINELS['title'], encoding='utf-8')
    w = ui.SpindleWindow(start_services=False)
    w.session._ensure_resolver = lambda: type('NoLookups', (), {'request': lambda *a: None,
                                                                'forget': lambda *a: None,
                                                                'stop': lambda *a, **k: None})()
    track = Track(SENTINELS['title'], SENTINELS['artist'], SENTINELS['album'], 200000, SENTINELS['track_id'],
                  url=SENTINELS['url'])
    rid = w.store.add(track, SENTINELS['viewer_id'], SENTINELS['viewer'], cooldown_seconds=0)[0]
    w.store.set_aside(rid, SENTINELS['reason'])
    RedemptionLedger(w.store)
    with w.store.lock:
        w.store.conn.execute(
            "INSERT INTO reward_redemptions (broadcaster_id, reward_id, redemption_id, user_id, user_name, "
            "user_input, reward_title, points, intake, writes, reason, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'refund_pending', 'admitted', 1, ?, '2026-12-16', '2026-12-16')",
            ('b1', SENTINELS['reward_id'], 'r1', SENTINELS['viewer_id'], SENTINELS['redeemer'],
             SENTINELS['redeemer_input'], SENTINELS['reward_title'], SENTINELS['reason']))
        w.store.conn.commit()
    w.log(f"Received from @{SENTINELS['viewer']}: {SENTINELS['chat']}")
    sb.record_inspection({'counts': {'seconds': 2.5, 'elements_visited': 140, 'controls_recorded': 30,
                                     'timed_out': False, 'max_elements_reached': False},
                          'controls': [{'name': SENTINELS['inspect']}]})
    w.resize(1280, 800)
    w.show()
    pump(qapp)
    yield w
    w.session.shutdown()
    w.thumbs.stop()
    if w.tray is not None:
        w.tray.hide()
    w.store.close()
    w.hide()
    w.deleteLater()
    pump(qapp)


def _raise_with_secrets():
    raise ValueError(f"could not open C:\\Users\\{SENTINELS['exc_path']}\\Spindle\\requests.db with "
                     f"token={SENTINELS['exc_token']}")


def _exc_info():
    try:
        _raise_with_secrets()
    except ValueError:
        return sys.exc_info()


def _forbidden(profile: Path):
    values = list(SENTINELS.values()) + [str(profile), str(profile).replace('\\', '\\\\'), str(Path.home())]
    for name in ('COMPUTERNAME', 'USERNAME', 'USERDOMAIN'):
        value = os.environ.get(name, '')
        if len(value) >= 5:            # a very short name could match ordinary words by chance
            values.append(value)
    import platform
    if len(platform.node()) >= 5:
        values.append(platform.node())
    return [v for v in values if v]


def _assert_clean(data: bytes, profile: Path):
    """No sentinel in the raw archive, nor in any entry, decoded every way that could hide it."""
    forbidden = _forbidden(profile)
    blobs = [('<archive>', data)]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.comment == b''
        for info in archive.infolist():
            assert '/' not in info.filename and '\\' not in info.filename and info.extra == b''
            blobs.append((info.filename, archive.read(info)))
    for name, blob in blobs:
        _assert_bytes_clean(name, blob, forbidden)


def _assert_bytes_clean(name: str, blob: bytes, forbidden):
    texts = [blob.decode('latin-1'), blob.decode('utf-8', 'ignore')]
    if name.endswith('.json'):
        texts.append(json.dumps(json.loads(blob), ensure_ascii=False))
    for value in forbidden:
        for t in texts:
            assert value.lower() not in t.lower(), f'{value!r} found in {name}'


# ================================================================== the bundle

def test_seeded_secrets_metadata_and_paths_never_reach_any_archive_entry(seeded, profile, qapp):
    from spindle.gui.support import CrashHandler
    previous = []
    handler = CrashHandler(window=lambda: seeded, dialog_factory=lambda code, **k: 'keep')
    handler._previous = lambda *a: previous.append(a)
    handler.excepthook(*_exc_info())                      # an exception whose message has a path and a token
    payload = sb.collect(seeded)
    for key in ('providers', 'settings', 'appearance', 'requests', 'channel_points', 'errors', 'diagnostics'):
        assert payload[key]['available'] is True, key
    # The facts are there (as words and counts), the seeded values are not.
    assert payload['settings']['twitch_client_id_set'] is True
    assert payload['settings']['twitch_undeleted_logins_count'] == 1     # a count, never the IDs
    assert payload['providers']['twitch']['login_saved'] is True
    assert payload['requests']['total'] == 1 and payload['requests']['by_state'][0]['phase'] == 'set_aside'
    assert payload['channel_points']['outbox'] == {'refund_pending': 1}
    assert payload['diagnostics']['inspection_reports_kept'] == 1 and payload['diagnostics']['other_reports'] == 1
    assert payload['diagnostics']['last_inspection']['elements_visited'] == 140
    assert payload['errors']['recent'][0]['code'].startswith('ValueError@')
    data = sb.build_archive(payload, comment='The queue stopped after a song change.')
    _assert_clean(data, profile)
    # The streamer's comment is the only free text, kept as written, in its own file.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read(sb.COMMENT_FILE).decode() == 'The queue stopped after a song change.\n'
    # Copy safe diagnostics carries the same allowlisted facts.
    _assert_bytes_clean('copied.json', handler.safe_text().encode(), _forbidden(profile))


def test_manifest_checksums_verify_and_support_json_fits_its_schema(seeded, tmp_path):
    payload = sb.collect(seeded)
    path = sb.write_bundle(tmp_path / 'out', payload, 'hi')        # '.zip' is added
    assert path.name == 'out.zip'
    data = path.read_bytes()
    manifest = sb.verify_archive(data)
    assert manifest['schema_version'] == sb.SCHEMA_VERSION and manifest['includes_comment'] is True
    assert [f['name'] for f in manifest['files']] == ['support.json', 'schema.json', 'README.txt', 'comment.txt']
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        support = json.loads(archive.read('support.json'))
        schema = json.loads(archive.read('schema.json'))
        names = archive.namelist()
    assert names == ['support.json', 'schema.json', 'README.txt', 'comment.txt', 'manifest.json']
    assert sb.conform(support, sb.PAYLOAD_SPEC) == support
    assert schema['x-schema-version'] == sb.SCHEMA_VERSION and schema['additionalProperties'] is False
    assert set(schema['required']) == set(support)
    # A tampered entry fails verification.
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buffer, 'w') as dst:
        for name in src.namelist():
            blob = src.read(name)
            dst.writestr(name, blob.replace(b'"version"', b'"versiom"') if name == 'support.json' else blob)
    with pytest.raises(ValueError):
        sb.verify_archive(buffer.getvalue())


def test_the_allowlist_refuses_anything_it_does_not_name():
    good = sb.collect(None)
    assert sb.conform(good, sb.PAYLOAD_SPEC) is good
    for section, key, value in (('settings', 'available', True), ('app', 'version', 'C:\\Users\\x'),
                                ('app', 'version', '1.0 with spaces'), ('platform', 'os', 'Windows 11 Home'),
                                ('app', 'build', SENTINELS['token'])):
        bad = json.loads(json.dumps(good))
        bad[section] = dict(bad[section], **{key: value})
        if section == 'settings':
            bad['settings']['twitch_client_id'] = SENTINELS['twitch_client_id']
        with pytest.raises(sb.SchemaError):
            sb.conform(bad, sb.PAYLOAD_SPEC)
    with pytest.raises(sb.SchemaError):
        sb.conform({'available': True, 'recent': [{'code': 'ValueError: C:\\x', 'first_at': '2026-12-16T00:00:00Z',
                                                   'last_at': '2026-12-16T00:00:00Z', 'count': 1}], 'dropped': 0},
                   sb.ERRORS_SPEC)


def test_a_section_that_cannot_be_collected_is_withheld_and_recorded(seeded):
    class Broken:
        lock = threading.Lock()

        @property
        def conn(self):
            raise RuntimeError(SENTINELS['exc_token'])
    seeded_store = seeded.store
    seeded.store = Broken()
    try:
        payload = sb.collect(seeded)
    finally:
        seeded.store = seeded_store
    assert payload['requests'] == {'available': False} and payload['channel_points'] == {'available': False}
    codes = [e['code'] for e in payload['errors']['recent']]
    assert 'RuntimeError@support.collect.requests' in codes
    assert not any(SENTINELS['exc_token'] in c for c in codes)


def test_without_a_window_only_what_needs_none_is_collected():
    payload = sb.collect(None)
    assert payload['app']['available'] and payload['platform']['available'] and payload['errors']['available']
    for key in ('providers', 'settings', 'appearance', 'requests', 'channel_points'):
        assert payload[key] == {'available': False}


def test_the_bundle_is_bounded(monkeypatch, tmp_path):
    for n in range(sb.MAX_RECENT_ERRORS * 3):
        sb.record_error(f'ValueError@spindle.ui:f{n}:1')
    payload = sb.collect(None)
    assert len(payload['errors']['recent']) == sb.MAX_RECENT_ERRORS
    assert payload['errors']['dropped'] == sb.MAX_RECENT_ERRORS * 2
    data = sb.build_archive(payload, 'x' * (sb.MAX_COMMENT_CHARS * 10))
    assert len(data) <= sb.MAX_ARCHIVE_BYTES
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert len(archive.read(sb.COMMENT_FILE).decode()) == sb.MAX_COMMENT_CHARS + 1      # and its newline
    monkeypatch.setattr(sb, 'MAX_ARCHIVE_BYTES', 1000)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'big.zip', payload)
    assert raised.value.kind == 'too_large'
    assert list(tmp_path.iterdir()) == []


def test_unwritable_destinations_report_clearly_and_leave_no_partial_file(tmp_path, monkeypatch, profile):
    payload = sb.collect(None)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'gone' / 'bundle.zip', payload)
    assert raised.value.kind == 'folder_missing' and 'Nothing was saved' in str(raised.value)
    # A folder in the way of the file name: Windows refuses the replace.
    (tmp_path / 'taken.zip').mkdir()
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'taken.zip', payload)
    assert raised.value.kind == 'not_allowed'
    # The replace itself fails (a held file): the earlier bundle is untouched, no temporary file stays.
    existing = tmp_path / 'kept.zip'
    existing.write_bytes(b'earlier bundle')

    def held(src, dst):
        raise PermissionError(13, 'held')
    monkeypatch.setattr(sb.os, 'replace', held)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(existing, payload)
    monkeypatch.undo()
    assert raised.value.kind == 'not_allowed'
    assert existing.read_bytes() == b'earlier bundle'
    assert {p.name for p in tmp_path.iterdir()} == {'kept.zip', profile.name, 'taken.zip'}
    assert not [p for p in tmp_path.rglob('*.partial')]
    codes = [e['code'] for e in sb.RECENT_ERRORS.snapshot()]
    assert 'not_allowed@support.write' in codes


def test_the_live_profile_is_never_a_destination(profile):
    payload = sb.collect(None)
    inside = profile / 'Spindle' / 'diagnostics'
    inside.mkdir(parents=True)
    for target in (profile / 'Spindle' / 'bundle.zip', inside / 'bundle.zip'):
        with pytest.raises(sb.BundleError) as raised:
            sb.write_bundle(target, payload)
        assert raised.value.kind == 'inside_profile'
    assert not list((profile / 'Spindle').rglob('*.zip')) and not list((profile / 'Spindle').rglob('*.partial'))
    assert not sb.inside_profile(sb.default_folder())


def _refusing_replace(monkeypatch, refusals, error=None, on_try=None):
    """os.replace that fails ``refusals`` times (None: always) and then works. Returns the tries made."""
    real, tries = os.replace, []

    def replace(src, dst):
        tries.append((str(src), threading.get_ident()))
        if on_try is not None:
            on_try(len(tries))
        if refusals is None or len(tries) <= refusals:
            raise error or PermissionError(errno.EACCES, 'held')
        return real(src, dst)
    monkeypatch.setattr(sb.os, 'replace', replace)
    return tries


def test_a_file_held_for_a_moment_is_retried_and_saved(tmp_path, monkeypatch):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')
    waits = []
    # Held for four tries: each time the earlier bundle is still whole.
    tries = _refusing_replace(monkeypatch, 4, on_try=lambda n: target.read_bytes() == b'earlier bundle' or 1 / 0)
    assert sb.write_bundle(target, sb.collect(None), sleep=waits.append) == target
    assert len(tries) == 5 and len({src for src, _t in tries}) == 1          # one temporary file, five tries
    assert waits == sorted(waits) and len(waits) == 4 and 0 < sum(waits) <= 2
    sb.verify_archive(target.read_bytes())
    assert [p.name for p in tmp_path.iterdir()] == ['kept.zip']


def test_a_file_that_stays_held_is_given_up_after_five_tries_and_kept(tmp_path, monkeypatch):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')
    (tmp_path / '.spindle-support-someone-elses.partial').write_bytes(b'not ours')
    tries = _refusing_replace(monkeypatch, None)
    waits = []
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(target, sb.collect(None), sleep=waits.append)
    assert len(tries) == 5 and len(waits) == 4                               # no wait after the last try
    assert raised.value.kind == 'not_allowed'
    said = str(raised.value)
    assert 'another program' in said and 'Nothing was saved' in said and 'another name' in said
    assert 'kept.zip' not in said and str(tmp_path) not in said
    assert target.read_bytes() == b'earlier bundle'
    # Only the temporary file this save made is removed.
    assert {p.name for p in tmp_path.iterdir()} == {'kept.zip', '.spindle-support-someone-elses.partial'}


@pytest.mark.parametrize('error', [OSError(errno.ENOSPC, 'full'), FileNotFoundError(errno.ENOENT, 'gone'),
                                   OSError(errno.EIO, 'broken')])
def test_only_a_refused_replace_is_tried_again(tmp_path, monkeypatch, error):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')
    tries = _refusing_replace(monkeypatch, None, error)
    with pytest.raises(sb.BundleError):
        sb.write_bundle(target, sb.collect(None), sleep=lambda s: pytest.fail('waited'))
    assert len(tries) == 1 and target.read_bytes() == b'earlier bundle'
    assert [p.name for p in tmp_path.iterdir()] == ['kept.zip']


def test_a_folder_of_that_name_is_not_waited_for(tmp_path):
    (tmp_path / 'taken.zip').mkdir()
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'taken.zip', sb.collect(None), sleep=lambda s: pytest.fail('waited'))
    assert raised.value.kind == 'not_allowed' and (tmp_path / 'taken.zip').is_dir()


def test_a_full_drive_keeps_the_earlier_bundle_and_no_temporary_file(tmp_path, monkeypatch):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')

    def full(fd):
        raise OSError(errno.ENOSPC, 'No space left on device')
    monkeypatch.setattr(sb.os, 'fsync', full)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(target, sb.collect(None))
    assert raised.value.kind == 'disk_full' and 'drive is full' in str(raised.value)
    assert target.read_bytes() == b'earlier bundle' and [p.name for p in tmp_path.iterdir()] == ['kept.zip']


def _count_creations(monkeypatch, refuse):
    """os.open that counts the temporary files Spindle tries to create, and refuses them if asked.
    tempfile.mkstemp tries a refused folder two billion times on Windows, so a loop fails here."""
    real, made = os.open, []

    def opened(path, flags, *a, **k):
        if flags & os.O_CREAT:
            made.append(str(path))
            assert len(made) < 50, 'Spindle keeps trying a folder it may not write in'
            if refuse:
                raise PermissionError(errno.EACCES, 'Access is denied')
        return real(path, flags, *a, **k)
    monkeypatch.setattr(os, 'open', opened)
    return made


def test_a_folder_that_refuses_new_files_is_an_answer_not_a_loop(tmp_path, monkeypatch):
    made = _count_creations(monkeypatch, refuse=True)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'x.zip', sb.collect(None), sleep=lambda s: pytest.fail('waited'))
    assert len(made) == 1 and raised.value.kind == 'not_allowed' and 'another folder' in str(raised.value)


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows permissions')
def test_a_folder_without_write_permission_on_this_pc(tmp_path, monkeypatch):
    import subprocess
    denied = tmp_path / 'denied'
    denied.mkdir()
    made = _count_creations(monkeypatch, refuse=False)
    quiet = {'check': True, 'stdout': subprocess.DEVNULL}
    subprocess.run(['icacls', str(denied), '/deny', '*S-1-1-0:(WD)'], **quiet)       # Everyone: no new files
    try:
        with pytest.raises(sb.BundleError) as raised:
            sb.write_bundle(denied / 'x.zip', sb.collect(None))
    finally:
        subprocess.run(['icacls', str(denied), '/remove:d', '*S-1-1-0'], **quiet)
    assert raised.value.kind == 'not_allowed' and len([m for m in made if m.endswith('.partial')]) == 1
    assert list(denied.iterdir()) == []


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows file sharing rules')
def test_a_reader_that_holds_the_earlier_bundle_open(tmp_path):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')
    reader = open(target, 'rb')                    # held without delete sharing, as an archive viewer may
    try:
        with pytest.raises(sb.BundleError):
            sb.write_bundle(target, sb.collect(None), sleep=lambda s: None)
        assert reader.read() == b'earlier bundle' and [p.name for p in tmp_path.iterdir()] == ['kept.zip']
        # Let go during the first wait: the next try saves it.
        sb.write_bundle(target, sb.collect(None), sleep=lambda s: reader.close())
    finally:
        reader.close()
    sb.verify_archive(target.read_bytes())


def test_the_destination_is_looked_at_again_before_the_replace(tmp_path, monkeypatch):
    """The folder becomes part of Spindle's own data between the first look and the replace."""
    looks = []

    def inside(path):
        looks.append(path)
        return len(looks) > 1
    monkeypatch.setattr(sb, 'inside_profile', inside)
    tries = _refusing_replace(monkeypatch, 0)
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'x.zip', sb.collect(None))
    assert raised.value.kind == 'inside_profile' and tries == [] and list(tmp_path.iterdir()) == []


def test_a_name_spindle_completed_never_replaces_a_file_unasked(tmp_path):
    """The Save dialog asked about "notes"; "notes.zip" is another file nobody was asked about."""
    (tmp_path / 'notes.zip').write_bytes(b'someone else')
    with pytest.raises(sb.BundleError) as raised:
        sb.write_bundle(tmp_path / 'notes', sb.collect(None))
    assert raised.value.kind == 'name_taken' and 'Nothing was saved' in str(raised.value)
    assert (tmp_path / 'notes.zip').read_bytes() == b'someone else' and len(list(tmp_path.iterdir())) == 1


# ================================================================== the local export switches

EXPORT_FLAGS = ('export_enabled', 'export_rights_confirmed', 'export_progress', 'export_requesters')


def test_export_switches_are_the_real_preferences_and_booleans_only(seeded, tmp_path, monkeypatch):
    from dataclasses import fields
    from spindle.gui.prefs import UiPrefs
    assert tuple(sb.EXPORT_BOOLS) == EXPORT_FLAGS
    assert {f.name for f in fields(UiPrefs) if f.type in (bool, 'bool')} >= set(EXPORT_FLAGS)
    seeded.prefs.export_folder = str(tmp_path / SENTINELS['path'])
    assert sb.collect(seeded)['local_export'] == {'available': True, **dict.fromkeys(EXPORT_FLAGS, False)}
    for name in EXPORT_FLAGS:                       # each follows its own preference, and only its own
        setattr(seeded.prefs, name, True)
        got = sb.collect(seeded)['local_export']
        assert [k for k in EXPORT_FLAGS if got[k]] == [name]
        setattr(seeded.prefs, name, False)
    schema = sb.schema_document()['properties']['local_export']['oneOf'][0]
    assert schema['additionalProperties'] is False and set(schema['required']) == {'available', *EXPORT_FLAGS}
    assert all(schema['properties'][name] == {'type': 'boolean'} for name in EXPORT_FLAGS)
    seeded.prefs.export_requesters = True
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: '')
    shown = dialog.preview.toPlainText()
    assert '"export_requesters": true' in shown and '"export_enabled": false' in shown
    assert 'export_folder' not in shown and SENTINELS['path'] not in shown
    dialog.deleteLater()


@pytest.mark.parametrize('value', [SENTINELS['viewer'], 'C:\\Users\\SNTLexcpath0017', 'true', 1, 0, 1.0, None, [True],
                                   {'on': True}])
@pytest.mark.parametrize('name', EXPORT_FLAGS)
def test_an_export_switch_that_is_not_a_boolean_never_gets_in(name, value):
    prefs = SimpleNamespace(**dict(dict.fromkeys(EXPORT_FLAGS, True), **{name: value}))
    ctx = SimpleNamespace(prefs=prefs)
    payload = sb.collect(ctx, diagnostics_folder=Path('nowhere'))
    assert payload['local_export'] == {'available': False}         # withheld whole, never turned into a yes or no
    assert 'SchemaError@support.collect.local_export' in [e['code'] for e in payload['errors']['recent']]
    assert SENTINELS['viewer'] not in sb.dumps(payload) and SENTINELS['exc_path'] not in sb.dumps(payload)
    with pytest.raises(sb.SchemaError):
        sb.conform(dict({'available': True}, **vars(prefs)), sb.LOCAL_EXPORT_SPEC)


def test_the_export_section_holds_the_four_switches_and_nothing_else():
    good = {'available': True, **dict.fromkeys(EXPORT_FLAGS, True)}
    assert sb.conform(good, sb.LOCAL_EXPORT_SPEC) == good
    for bad in (dict(good, export_folder='C:\\x'), {k: v for k, v in good.items() if k != 'export_progress'}):
        with pytest.raises(sb.SchemaError):
            sb.conform(bad, sb.LOCAL_EXPORT_SPEC)


# ================================================================== the preview dialog

def wait_saved(dialog, seconds=10):
    """Run the event loop until the save under way has reported back (bounded)."""
    from PySide6.QtCore import QEventLoop, QTimer
    if not dialog.saving:
        return
    loop = QEventLoop()
    dialog.save_finished.connect(loop.quit)
    limit = QTimer(singleShot=True, interval=int(seconds * 1000))
    limit.timeout.connect(loop.quit)
    limit.start()
    loop.exec()
    dialog.save_finished.disconnect(loop.quit)
    assert not dialog.saving, 'the save never reported back'


def test_saving_and_its_waits_run_off_the_interface_thread(seeded, tmp_path, qapp, monkeypatch):
    from PySide6.QtCore import QTimer
    ui_thread = threading.get_ident()
    assert qapp.thread().isCurrentThread()
    reached, go = threading.Event(), threading.Event()
    seen = {}

    def on_try(n):
        if n == 1:
            reached.set()
            seen['released'] = go.wait(10)          # the disk is busy for as long as the test says
    tries = _refusing_replace(monkeypatch, 2, on_try=on_try)
    real_fsync = os.fsync
    monkeypatch.setattr(sb.os, 'fsync', lambda fd: (seen.setdefault('fsync', threading.get_ident()), real_fsync(fd)))
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(tmp_path / 'mine.zip'))
    dialog.save_button.click()                      # returns while the replace is still being held
    assert reached.wait(10) and dialog.saving and dialog.saved_path is None
    assert 'Saving' in dialog.status.text() and not dialog.save_button.isEnabled()
    assert dialog.choose_and_save() is False        # one save at a time
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(threading.get_ident()))
    qapp.processEvents()
    assert ticks == [ui_thread] and dialog.saving   # the interface goes on while the file is held
    go.set()
    wait_saved(dialog)
    assert seen['released'] and len(tries) == 3
    assert ui_thread not in {t for _s, t in tries} and seen['fsync'] != ui_thread
    assert len({t for _s, t in tries}) == 1
    assert dialog.saved_path == tmp_path / 'mine.zip' and dialog.save_button.isEnabled()
    dialog.deleteLater()


def test_cancel_while_saving_saves_nothing_and_then_closes(seeded, tmp_path, monkeypatch):
    target = tmp_path / 'kept.zip'
    target.write_bytes(b'earlier bundle')
    reached, go = threading.Event(), threading.Event()
    tries = _refusing_replace(monkeypatch, None, on_try=lambda n: (reached.set(), go.wait(10)))
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(target))
    dialog.show()
    dialog.save_button.click()
    assert reached.wait(10)
    dialog.reject()
    assert dialog.saving and dialog.isVisible()     # it closes once nothing is being written any more
    go.set()
    wait_saved(dialog)
    assert not dialog.isVisible() and dialog.saved_path is None and len(tries) == 1
    assert target.read_bytes() == b'earlier bundle' and not list(tmp_path.glob('*.partial'))
    dialog.deleteLater()


def test_a_bundle_saved_before_cancel_reached_it_is_said_to_be_saved(seeded, tmp_path, monkeypatch):
    done, saved = threading.Event(), []
    real = sb.write_bundle

    def write(*a, **k):
        try:
            return real(*a, **k)
        finally:
            done.set()
    monkeypatch.setattr(sb, 'write_bundle', write)
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(tmp_path / 'mine.zip'))
    dialog.on_saved = saved.append
    dialog.show()
    dialog.save_button.click()
    assert done.wait(10)                            # on the disk already; its answer is still on the way
    dialog.reject()
    wait_saved(dialog)
    assert dialog.isVisible() and 'Saved mine.zip' in dialog.status.text() and saved == [tmp_path / 'mine.zip']
    dialog.reject()
    assert not dialog.isVisible()
    dialog.deleteLater()


def test_an_unexpected_error_while_saving_is_said_and_still_reported(seeded, tmp_path, monkeypatch, hooks):
    monkeypatch.setattr(sb, 'write_bundle', lambda *a, **k: _raise_with_secrets())
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(tmp_path / 'mine.zip'))
    dialog.save_button.click()
    wait_saved(dialog)
    assert 'could not save' in dialog.status.text() and SENTINELS['exc_token'] not in dialog.status.text()
    assert dialog.save_button.isEnabled()
    dialog._worker.join(10)
    assert len(hooks['thread']) == 1                # the crash handler still gets it
    dialog.deleteLater()


def test_cancel_writes_nothing_and_saving_writes_what_was_previewed(seeded, tmp_path, qapp):
    out = tmp_path / 'chosen'
    out.mkdir()
    asked = []
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: asked.append(suggested) or '')
    assert asked == []
    dialog.save_button.click()                            # the Save dialog is cancelled
    assert asked and asked[0].name.startswith(sb.FILE_PREFIX) and not sb.inside_profile(asked[0])
    dialog.reject()                                       # and then the preview
    assert list(out.iterdir()) == [] and dialog.saved_path is None
    dialog.deleteLater()

    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(out / 'mine.zip'))
    shown = dialog.preview.toPlainText()
    assert '"requests"' in shown and SENTINELS['title'] not in shown and SENTINELS['twitch_client_id'] not in shown
    dialog.comment.setPlainText('Started after the update.')
    assert 'Started after the update.' in dialog.preview.toPlainText()
    from spindle.gui.support import CATEGORIES
    for _key, title, _d in CATEGORIES:
        assert payload_key_shown(dialog, title)
    dialog.save_button.click()
    wait_saved(dialog)
    saved = out / 'mine.zip'
    assert dialog.saved_path == saved and saved.is_file()
    assert 'Saved mine.zip' in dialog.status.text() and 'Nothing was sent' in dialog.status.text()
    with zipfile.ZipFile(saved) as archive:
        assert json.loads(archive.read('support.json')) == dialog.payload
        assert archive.read('comment.txt').decode() == 'Started after the update.\n'
    assert not dialog.folder_button.isHidden() and dialog.cancel_button.text() == 'Close'
    dialog.deleteLater()


def payload_key_shown(dialog, title):
    from PySide6.QtWidgets import QLabel
    return any(label.text().startswith(title + ':') for label in dialog.findChildren(QLabel))


def test_a_failed_save_says_so_in_the_dialog(seeded, tmp_path):
    dialog = seeded.make_support_dialog(choose_path=lambda parent, suggested: str(tmp_path / 'no' / 'x.zip'))
    assert dialog.choose_and_save() is True             # started; the result arrives from the worker
    wait_saved(dialog)
    assert 'no longer exists' in dialog.status.text() and dialog.status.property('tone') == 'bad'
    assert dialog.saved_path is None and not (tmp_path / 'no').exists()
    dialog.deleteLater()


def test_settings_support_group_keeps_diagnostics_and_adds_the_bundle(seeded, qapp, monkeypatch):
    from spindle.gui.settings_page import GROUPS
    page = seeded.settings_page
    assert dict((k, t) for k, t, _i, _d in GROUPS)['diagnostics'] == 'Support'
    group = page.groups['diagnostics']
    assert page.support_row in group.rows and page.inspect_row in group.rows
    assert page.support_button.accessibleName() == 'Save a support bundle'
    for b in (page.inspect_button, page.folder_button, page.about_button):
        assert b.window() is seeded
    opened = []
    monkeypatch.setattr(seeded, 'save_support_bundle', lambda parent=None: opened.append(parent))
    page.support_button.click()
    assert opened == [None]
    page.search.setText('support bundle')
    assert not page.support_row.isHidden()
    page.search.setText('')
    assert 'Save a support bundle' in seeded.actions


def test_inspect_retention_cap_is_kept_and_reports_are_only_counted(tmp_path):
    from spindle.ui import INSPECT_KEEP, keep_newest_inspections
    folder = tmp_path / 'diagnostics'
    folder.mkdir()
    for n in range(INSPECT_KEEP + 5):
        (folder / f'apple-music-controls-20261216-1200{n:02d}-000000.json').write_text(SENTINELS['inspect'])
    (folder / 'my-copy.json').write_text(SENTINELS['inspect'])
    assert keep_newest_inspections(folder) == 5
    diagnostics = sb.collect_diagnostics(None, folder)
    assert diagnostics['inspection_reports_kept'] == INSPECT_KEEP and diagnostics['inspection_keep_cap'] == 20
    assert diagnostics['other_reports'] == 1
    assert SENTINELS['inspect'] not in json.dumps(diagnostics)


# ================================================================== the crash handler

class Recorder:
    def __init__(self, choice='keep'):
        self.calls = []
        self.choice = choice

    def __call__(self, code, *, fatal, handler):
        self.calls.append((code, fatal))
        return self.choice


@pytest.fixture
def hooks(monkeypatch):
    """Stand-ins for the hooks that were there before (so pytest's own stay untouched)."""
    seen = {'sys': [], 'thread': []}
    monkeypatch.setattr(sys, 'excepthook', lambda *a: seen['sys'].append(a))
    monkeypatch.setattr(threading, 'excepthook', lambda args: seen['thread'].append(args))
    return seen


def test_an_unhandled_error_is_reported_as_before_then_offered_once_with_a_safe_code(qapp, hooks):
    from spindle.gui.support import install_crash_handler
    factory = Recorder()
    window = object()
    handler = install_crash_handler(qapp, window=lambda: window, dialog_factory=factory)
    try:
        assert sys.excepthook == handler.excepthook
        info = _exc_info()
        sys.excepthook(*info)
        # Not swallowed: the earlier hook got exactly the same error, first.
        assert hooks['sys'] == [info]
        code = factory.calls[0][0]
        assert factory.calls == [(code, False)]
        assert SENTINELS['exc_path'] not in code and SENTINELS['exc_token'] not in code and '\\' not in code
        assert ':_raise_with_secrets:' not in code     # the test module is not Spindle's code: 'external'
        assert code == 'ValueError@external'
        sys.excepthook(*_exc_info())                     # the same error again: counted, not shown again
        assert len(factory.calls) == 1 and len(hooks['sys']) == 2
        latest = sb.RECENT_ERRORS.snapshot()[0]
        assert latest['code'] == code and latest['count'] == 2
    finally:
        handler.uninstall()
    assert sys.excepthook != handler.excepthook


def test_codes_name_the_place_in_spindle_code_never_the_message():
    from spindle import ui
    try:
        ui.keep_newest_inspections(Path(SENTINELS['exc_path']) / 'missing')
    except OSError as exc:
        code = sb.error_code(type(exc), exc, exc.__traceback__)
    assert code.startswith('FileNotFoundError@spindle.ui:')         # the innermost Spindle frame
    assert SENTINELS['exc_path'] not in code and sb.CODE_RE.fullmatch(code)
    assert sb.record_error('not a code: C:\\Users\\x') == 'invalid_code'


def test_quit_closes_spindle_and_an_error_while_starting_offers_close_only(qapp, hooks):
    from spindle.gui.support import CrashHandler
    closed = []
    handler = CrashHandler(window=lambda: object(), dialog_factory=Recorder('quit'), quit=lambda: closed.append(1))
    handler.install()
    try:
        sys.excepthook(*_exc_info())
    finally:
        handler.uninstall()
    assert closed == [1]
    starting = Recorder('close')
    handler = CrashHandler(window=lambda: None, dialog_factory=starting, quit=lambda: closed.append(2))
    handler.install()
    try:
        sys.excepthook(*_exc_info())
    finally:
        handler.uninstall()
    assert starting.calls[0][1] is True and closed == [1]       # nothing to quit: the process ends itself


def test_keyboard_interrupt_is_left_alone(qapp, hooks):
    from spindle.gui.support import CrashHandler
    factory = Recorder()
    handler = CrashHandler(dialog_factory=factory).install()
    try:
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt:
            sys.excepthook(*sys.exc_info())
    finally:
        handler.uninstall()
    assert factory.calls == [] and len(hooks['sys']) == 1 and sb.RECENT_ERRORS.snapshot() == []


def test_a_worker_thread_error_is_offered_on_the_interface_thread(qapp, hooks):
    from PySide6.QtCore import QThread
    from spindle.gui.support import CrashHandler
    threads = []

    def factory(code, *, fatal, handler):
        threads.append(QThread.currentThread() is qapp.thread())
        return 'keep'
    handler = CrashHandler(window=lambda: object(), dialog_factory=factory).install()
    try:
        worker = threading.Thread(target=_raise_with_secrets, name='SupportTestWorker')
        worker.start()
        worker.join()
        assert len(hooks['thread']) == 1 and threads == []       # reported as before, nothing shown off-thread
        pump(qapp, 0.05)
    finally:
        handler.uninstall()
    assert threads == [True] and handler.codes == ['ValueError@external']


def test_an_error_in_a_qt_slot_reaches_the_handler(qapp, hooks):
    from PySide6.QtCore import QTimer
    from spindle.gui.support import CrashHandler
    factory = Recorder()
    handler = CrashHandler(window=lambda: object(), dialog_factory=factory).install()
    try:
        QTimer.singleShot(0, _raise_with_secrets)
        pump(qapp, 0.05)
    finally:
        handler.uninstall()
    assert [c for c, _f in factory.calls] == ['ValueError@external'] and len(hooks['sys']) == 1


def test_the_crash_dialog_offers_copy_save_and_honest_choices(qapp, seeded):
    from PySide6.QtGui import QGuiApplication
    from spindle.gui.support import CrashDialog, CrashHandler
    handler = CrashHandler(window=lambda: seeded)
    saves = []
    dialog = CrashDialog('ValueError@spindle.ui:refresh:1', fatal=False, copy_text=handler.safe_text,
                         save_bundle=lambda parent: saves.append(parent))
    copied = dialog.copy()
    assert QGuiApplication.clipboard().text() == copied and json.loads(copied)['kind'] == sb.BUNDLE_KIND
    dialog.save_button.click()
    assert saves == [dialog]
    assert dialog.keep_button.isDefault() and dialog.quit_button is not None and dialog.close_button is None
    dialog.quit_button.click()
    assert dialog.choice == 'quit'
    dialog.deleteLater()
    fatal = CrashDialog('ValueError@external', fatal=True, copy_text=lambda: '{}')
    assert fatal.quit_button is None and fatal.keep_button is None and fatal.close_button.isDefault()
    fatal.reject()
    assert fatal.choice == 'close'
    fatal.deleteLater()


def test_the_leak_check_itself_finds_a_planted_value(profile):
    leaked = json.dumps({'note': f"C:\\Users\\{SENTINELS['exc_path']}"}).encode()
    with pytest.raises(AssertionError):
        _assert_bytes_clean('leak.json', leaked, _forbidden(profile))
    with pytest.raises(AssertionError):
        _assert_bytes_clean('leak.json', json.dumps({'p': str(profile)}).encode(), _forbidden(profile))
