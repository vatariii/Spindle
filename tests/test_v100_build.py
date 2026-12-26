"""Build provenance, clean packaging, the installer script and the optional signing step.

No test here runs PyInstaller, Inno Setup or a signing tool: they use small git repositories,
invented trees and the installer script as text. The real build is run by hand and by CI.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = '0123456789abcdef0123456789abcdef01234567'


def bake(monkeypatch, sha=SHA, version=None):
    """What a release build's spindle/_build.py does, without a file."""
    import spindle
    module = types.ModuleType('spindle._build')
    module.BUILD_SHA, module.VERSION = sha, spindle.__version__ if version is None else version
    monkeypatch.setitem(sys.modules, 'spindle._build', module)
    monkeypatch.setattr(spindle, '_build', module, raising=False)


# ------------------------------------------------------------------- which build is running

def test_the_source_tree_is_a_development_build_and_carries_no_build_file():
    from spindle import build_info
    tracked = subprocess.run(['git', 'ls-files', 'spindle/_build.py'], cwd=ROOT, capture_output=True, text=True)
    assert tracked.stdout == ''
    assert 'spindle/_build.py' in (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines()
    assert build_info.build_id() == 'development'
    assert build_info.build_line() == 'Development build, run from source'


def test_a_release_build_reports_its_full_commit(monkeypatch):
    from spindle import build_info
    bake(monkeypatch)
    assert build_info.build_id() == SHA
    assert build_info.build_line() == f'Build {SHA}'


@pytest.mark.parametrize('sha, version', [('0123456', None), (SHA.upper(), None), ('', None), (None, None),
                                          (SHA, '0.9.0'), ('C:/Users/someone/build', None)])
def test_a_build_file_that_does_not_fit_is_never_repeated(monkeypatch, sha, version):
    from spindle import build_info
    bake(monkeypatch, sha, version)
    assert build_info.build_id() == 'unknown' and build_info.build_line() == 'Unidentified build'


def test_a_packaged_app_without_a_build_file_does_not_claim_to_be_a_source_run(monkeypatch):
    from spindle import build_info
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert build_info.build_id() == 'unknown'


def test_the_support_bundle_names_the_same_build(monkeypatch):
    from spindle import support_bundle
    app = support_bundle.collect_app()
    assert app['build'] == 'development'
    support_bundle.conform(app, support_bundle.APP_SPEC)
    bake(monkeypatch)
    app = support_bundle.collect_app()
    assert app['build'] == SHA
    support_bundle.conform(app, support_bundle.APP_SPEC)


def test_about_shows_the_version_and_the_build(qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    from spindle import __version__
    from spindle.gui.dialogs import AboutDialog
    for expected in ('Development build, run from source', f'Build {SHA}'):
        dialog = AboutDialog()
        labels = {label.text(): label for label in dialog.findChildren(QLabel)}
        assert any(f'version {__version__}' in text for text in labels)
        assert labels[expected].textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
        dialog.deleteLater()
        bake(monkeypatch)


# ------------------------------------------------------------ one identity for Windows

@pytest.mark.skipif(sys.platform != 'win32', reason='Windows mutexes')
def test_the_running_mutex_is_held_until_the_process_ends():
    """Setup looks for this mutex to know Spindle is open. A name of its own is used here, so a
    Spindle really running on this machine neither helps nor disturbs the test."""
    import ctypes
    from ctypes import wintypes
    name = f'Vatari.Spindle.test.{os.getpid()}'
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def held():
        handle = kernel.OpenMutexW(0x00100000, False, name)      # SYNCHRONIZE
        if handle:
            kernel.CloseHandle(handle)
        return bool(handle)
    assert not held()
    child = subprocess.Popen([sys.executable, '-c', 'import sys; from spindle.running_mutex import hold; '
                              f'print(hold({name!r}), hold({name!r}), flush=True); sys.stdin.read()'],
                             cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().split() == ['True', 'True']
        assert held()
    finally:
        child.stdin.close()
        child.wait(timeout=60)
        child.stdout.close()
    assert not held()


def test_no_mutex_never_stops_spindle_from_starting(monkeypatch):
    from spindle import running_mutex
    monkeypatch.setattr(running_mutex, '_create', lambda name: (_ for _ in ()).throw(OSError('no')))
    assert running_mutex.hold('Vatari.Spindle.test.none') is False


def test_the_packaged_app_holds_the_mutex_before_anything_else():
    source = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert source.index('hold()') < source.index('RESTORE_FLAG in sys.argv') < source.index('launch()')


# ----------------------------------------------------------------------- the build entry point

def git(repo, *args):
    return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                           '-c', 'core.autocrlf=false', '-c', 'commit.gpgsign=false', *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    (root / 'spindle').mkdir(parents=True)
    (root / 'spindle' / '__init__.py').write_bytes(b'"""Spindle."""\n__version__ = \'1.0.0\'\n')
    (root / 'app.py').write_bytes(b'print("app")\n')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-q', '-m', 'first')
    return root


@pytest.fixture
def build():
    from tools import build_candidate
    return build_candidate


def test_a_revision_becomes_a_full_commit_and_an_unknown_one_is_refused(repo, build):
    head = git(repo, 'rev-parse', 'HEAD')
    assert re.fullmatch(r'[0-9a-f]{40}', head)
    assert build.resolve_commit(repo, 'HEAD') == build.resolve_commit(repo, head[:10]) == head
    for unknown in ('nothing-like-this', SHA, '', '--all'):
        with pytest.raises(build.BuildRefused):
            build.resolve_commit(repo, unknown)


def test_uncommitted_changes_to_shipped_files_are_refused(repo, build):
    build.refuse_uncommitted(repo)
    (repo / 'notes.txt').write_text('not shipped', encoding='utf-8')
    build.refuse_uncommitted(repo)
    (repo / 'spindle' / 'new.py').write_text('x = 1\n', encoding='utf-8')
    with pytest.raises(build.BuildRefused, match='spindle/new.py'):
        build.refuse_uncommitted(repo)
    (repo / 'spindle' / 'new.py').unlink()
    (repo / 'app.py').write_text('print("changed")\n', encoding='utf-8')
    with pytest.raises(build.BuildRefused, match='app.py'):
        build.refuse_uncommitted(repo)


def test_staging_holds_exactly_the_commit(repo, build, tmp_path):
    """Later commits, ignored files and this machine's line-ending setting never get in."""
    head = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'config', 'core.autocrlf', 'true')
    (repo / '.env').write_text('SECRET=1', encoding='utf-8')
    (repo / 'app.py').write_bytes(b'print("later")\n')
    git(repo, 'commit', '-qam', 'second')
    stage = tmp_path / 'stage'
    files = build.stage_commit(repo, head, stage)
    assert sorted(files) == ['app.py', 'spindle/__init__.py']
    assert (stage / 'app.py').read_bytes() == b'print("app")\n'
    assert files['app.py'] == hashlib.sha256(b'print("app")\n').hexdigest()
    assert not (stage / '.env').exists() and not (stage / '.git').exists()


def test_version_input_is_exact(build):
    for good in ('1.0.0', '0.9.1', '1.0.0.dev3', '1.0.0rc2'):
        build.check_version_text(good)
    for bad in ('1.0', 'v1.0.0', '01.0.0', '1.0.0-rc1', '1.0.0.dev', ' 1.0.0', '1.0.0\n', '1.0.0+x', ''):
        with pytest.raises(build.BuildRefused):
            build.check_version_text(bad)


def test_the_version_must_match_the_commit(repo, build, tmp_path):
    stage = tmp_path / 'stage'
    build.stage_commit(repo, 'HEAD', stage)
    build.check_version(stage, '1.0.0')
    with pytest.raises(build.BuildRefused, match='1.0.0'):
        build.check_version(stage, '1.0.1')


def test_the_build_file_is_written_in_staging_only_and_agrees_with_the_app(repo, build, tmp_path):
    stage = tmp_path / 'stage'
    build.stage_commit(repo, 'HEAD', stage)
    build.write_build_file(stage, '1.0.0', SHA)
    values = {}
    exec((stage / 'spindle' / '_build.py').read_text(encoding='utf-8'), values)
    assert values['BUILD_SHA'] == SHA and values['VERSION'] == '1.0.0'
    assert not (repo / 'spindle' / '_build.py').exists()
    with pytest.raises(build.BuildRefused):          # a commit that carries one of its own
        build.write_build_file(stage, '1.0.0', SHA)


def test_a_builder_that_differs_from_the_commit_is_refused(build, tmp_path):
    ours, staged = tmp_path / 'ours', tmp_path / 'staged'
    for root in (ours, staged):
        for name in build.BUILD_TOOLS:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b'one\ntwo\n')
    (ours / build.BUILD_TOOLS[0]).write_bytes(b'one\r\ntwo\r\n')            # a Windows checkout
    build.check_builder(ours, staged)
    (ours / build.BUILD_TOOLS[0]).write_bytes(b'one\nthree\n')
    with pytest.raises(build.BuildRefused, match=Path(build.BUILD_TOOLS[0]).name):
        build.check_builder(ours, staged)


def test_an_existing_output_folder_is_never_touched(repo, build, tmp_path, monkeypatch):
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'keep.txt').write_text('mine', encoding='utf-8')
    monkeypatch.setattr(build, 'resolve_commit', lambda *a: pytest.fail('work started'))
    with pytest.raises(SystemExit) as refused:
        build.main([str(out), '--version', '1.0.0'])
    assert 'already exists' in str(refused.value)
    assert [p.name for p in out.iterdir()] == ['keep.txt'] and (out / 'keep.txt').read_text() == 'mine'


def test_the_lock_pins_every_dependency_and_a_different_one_is_refused(build, tmp_path):
    pins = build.read_lock(ROOT / 'packaging' / 'build-lock.txt')
    wanted = {re.split(r'[<>=;]', line)[0].strip().lower()
              for line in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
              if line and not line.startswith('#')}
    assert wanted <= {name.lower() for name in pins} and 'pyinstaller' in pins
    assert build.lock_problems({'demo': '1.0'}, {'demo': '1.0'}.get) == []
    assert build.lock_problems({'demo': '1.0', 'gone': '2'}, {'demo': '1.1'}.get) == [
        'demo is 1.1, the lock says 1.0', 'gone is not installed, the lock says 2']
    loose = tmp_path / 'lock.txt'
    loose.write_text('demo>=1.0\n', encoding='utf-8')
    with pytest.raises(build.BuildRefused):
        build.read_lock(loose)


def test_bundled_libraries_leave_their_own_tests_out(build):
    """0.9.0 carried 80 modules of comtypes' own test suite."""
    command = build.pyinstaller_command(Path('stage'), Path('work'))
    excluded = {command[i + 1] for i, word in enumerate(command) if word == '--exclude-module'}
    assert {'spindle.providers.fake', 'comtypes.test'} <= excluded


def test_the_build_sees_no_other_programs_libraries(build, tmp_path, monkeypatch):
    """PyInstaller also looks for DLLs on PATH: 0.9.0 carried the OpenSSL of an installed Git."""
    seen = {}
    monkeypatch.setenv('PATH', r'C:\Program Files\Git\ucrt64\bin')
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    monkeypatch.setattr(build.subprocess, 'run', lambda cmd, **k: seen.update(k) or types.SimpleNamespace(returncode=0))
    build.run_pyinstaller(tmp_path / 'stage', tmp_path, 1_700_000_000)
    assert 'git' not in seen['env']['PATH'].lower() and 'system32' in seen['env']['PATH'].lower()
    assert 'PYTHONPATH' not in seen['env'] and seen['env']['SOURCE_DATE_EPOCH'] == '1700000000'


def test_a_file_from_anywhere_else_on_the_machine_is_refused(build, tmp_path):
    env, stage = tmp_path / 'env', tmp_path / 'stage'
    toc = tmp_path / 'COLLECT-00.toc'
    rows = [('a.pyd', str(env / 'Lib' / 'a.pyd'), 'EXTENSION'), ('app.ico', str(stage / 'app.ico').upper(), 'DATA')]
    toc.write_text(repr(('name', rows, [])), encoding='utf-8')
    assert build.foreign_files(toc, [env, stage]) == []
    rows.append(('libcrypto-3-x64.dll', r'C:\Program Files\Git\ucrt64\bin\libcrypto-3-x64.dll', 'BINARY'))
    rows.append(('near.dll', str(tmp_path / 'env-other' / 'near.dll'), 'BINARY'))
    toc.write_text(repr(('name', rows, [])), encoding='utf-8')
    assert build.foreign_files(toc, [env, stage]) == ['libcrypto-3-x64.dll', 'near.dll']


def test_the_exe_carries_the_version_and_the_commit(build, tmp_path):
    path = tmp_path / 'version.txt'
    build.version_file('1.0.0', SHA, path)
    text = path.read_text(encoding='utf-8')
    assert 'filevers=(1, 0, 0, 0)' in text and "StringStruct('ProductVersion', '1.0.0')" in text
    assert f"StringStruct('Comments', 'Build {SHA}')" in text
    build.version_file('1.0.0.dev3', SHA, path)
    assert '1.0.0.dev3 (development build, not published)' in path.read_text(encoding='utf-8')
    build.version_file('1.0.0rc2', SHA, path)
    assert 'filevers=(1, 0, 0, 2)' in path.read_text(encoding='utf-8')


def test_the_recorded_command_names_no_folder_of_this_machine(build, tmp_path):
    words = build.public_command(['C:\\Py\\python.exe', '-m', 'PyInstaller', str(tmp_path / 'stage' / 'app.py'),
                                  f'{tmp_path / "stage" / "x"};x'],
                                 {'C:\\Py\\python.exe': '<python>', str(tmp_path / 'stage'): '<staging>'})
    assert words == ['<python>', '-m', 'PyInstaller', '<staging>/app.py', '<staging>/x;x']


# ------------------------------------------------------------------------ what a package may hold

@pytest.fixture
def check():
    from tools import package_check
    return package_check


def test_forbidden_modules_are_named(check):
    modules = ['spindle.ui', 'spindle.providers.fake', 'tests.test_x', 'experiments.spotify_personal.app',
               'tools.soak_run', 'comtypes.test.runtests', 'pytest', '_pytest.main', 'comtypes.client', 'unittest.mock']
    assert check.forbidden_modules(modules) == ['_pytest.main', 'comtypes.test.runtests',
                                                'experiments.spotify_personal.app', 'pytest', 'spindle.providers.fake',
                                                'tests.test_x', 'tools.soak_run']


def test_forbidden_files_are_named(check):
    good = ['Spindle.exe', 'NOTICE.md', '_internal/certifi/cacert.pem', '_internal/sqlite3.dll',
            '_internal/spindle/assets/brand/spindle.ico', '_internal/base_library.zip']
    bad = ['requests.db', '_internal/x.db-wal', 'build.log', '.env', 'settings.json', 'requests.db.pre-v2',
           '_internal/key.pem', 'sign.pfx', '_internal/spindle/providers/fake.py', 'tests/test_ui.py',
           '_internal/experiments/a.txt', 'tools/soak_run.py', 'x.bak', 'support-bundle.zip']
    assert check.forbidden_files(good) == []
    assert check.forbidden_files(good + bad) == sorted(bad)


def test_personal_paths_are_found_in_text_and_in_binaries(check):
    needles = check.personal_needles(['C:\\Users\\someone', 'C:\\work\\staging'])
    assert check.personal_paths(b'\0\1C:\\Users\\Someone\\x\0', needles)
    assert check.personal_paths('x C:\\Users\\someone\\y'.encode('utf-16-le'), needles)
    assert check.personal_paths(b'{"p": "C:\\\\Users\\\\someone\\\\y"}', needles)
    assert check.personal_paths(b'file:///C:/Users/someone/y', needles)
    assert check.personal_paths(b'C:/Work/Staging/app.py', needles)
    assert check.personal_paths(b'D:\\Users\\stranger\\project\\a.c', needles)       # nobody else's either
    assert not check.personal_paths(b'C:\\Users\\qt\\work\\qt\\qtbase\\x.pdb', needles)    # Qt's build machine
    assert not check.personal_paths(b'%LOCALAPPDATA%\\Spindle and C:\\Program Files\\x', needles)


def test_credentials_in_text_are_found(check):
    assert check.credential_hits('token = "ghp_' + 'a' * 36 + '"')
    assert check.credential_hits('-----BEGIN ' + 'PRIVATE KEY-----')
    assert not check.credential_hits('client_id is typed by the streamer; the token stays in Credential Manager')


def tree(root):
    for name, data in {'Spindle.exe': b'MZ', 'NOTICE.md': b'n', '_internal/a/b.dll': b'bbb'}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def test_the_packaged_file_list_covers_every_file_but_itself(check, tmp_path):
    app = tree(tmp_path / 'app')
    check.write_file_list(app)
    lines = (app / 'packaged-files.txt').read_bytes().decode('ascii').splitlines()
    assert lines == [f'{hashlib.sha256(data).hexdigest()}  {name}' for name, data in
                     (('NOTICE.md', b'n'), ('Spindle.exe', b'MZ'), ('_internal/a/b.dll', b'bbb'))]
    (app / 'ünicode.txt').write_bytes(b'x')
    with pytest.raises(check.PackageProblem):        # Setup reads this list as plain ASCII
        check.write_file_list(app)


def test_a_package_is_compared_file_by_file_with_its_manifest(check, tmp_path):
    app = tree(tmp_path / 'app')
    manifest = {'files': check.hash_tree(app)}
    archive = tmp_path / 'a.zip'
    check.write_zip(app, archive, 1_700_000_000)
    assert check.compare(check.hash_zip(archive), manifest) == []
    assert [info.date_time[0] for info in zipfile.ZipFile(archive).infolist()] == [2023] * 3
    first = archive.read_bytes()
    (tmp_path / 'b.zip').write_bytes(b'')
    (tmp_path / 'b.zip').unlink()
    check.write_zip(app, tmp_path / 'b.zip', 1_700_000_000)
    assert (tmp_path / 'b.zip').read_bytes() == first                    # the same tree, the same bytes
    (app / 'NOTICE.md').write_bytes(b'edited')
    (app / 'Spindle.exe').unlink()
    (app / 'extra.txt').write_bytes(b'x')
    assert check.compare(check.hash_tree(app), manifest) == [
        'changed: NOTICE.md', 'missing: Spindle.exe', 'not in the manifest: extra.txt']
    assert check.compare(check.hash_tree(app), manifest, allow={'extra.txt'}) == [
        'changed: NOTICE.md', 'missing: Spindle.exe']


def test_checking_a_folder_from_the_command_line(check, tmp_path, capsys):
    app = tree(tmp_path / 'app')
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'files': check.hash_tree(app)}), encoding='utf-8')
    (app / 'unins000.exe').write_bytes(b'x')         # Setup's own uninstaller
    assert check.main([str(app), '--manifest', str(manifest)]) == 0
    (app / 'NOTICE.md').write_bytes(b'edited')
    assert check.main([str(app), '--manifest', str(manifest)]) == 1
    assert 'changed: NOTICE.md' in capsys.readouterr().out


def test_missing_runtime_files_are_named(check):
    missing = check.missing_files(['Spindle.exe'], ['ui.py'])
    assert any('UIAutomationClient_VC140_X64.dll' in m for m in missing)
    assert any('qwindows.dll' in m for m in missing) and any('ffmpegmediaplugin.dll' in m for m in missing)
    assert any('NOTICE.md' in m for m in missing) and any('spindle.ico' in m for m in missing)


# ------------------------------------------------------------------------------------ signing

def test_signing_is_off_unless_asked_for(build):
    args = build.parse_args(['out', '--version', '1.0.0'])
    assert args.sign_with == ''


def test_only_a_known_kind_of_signing_script_is_run(build, tmp_path):
    for name in ('sign.bat', 'sign.txt'):
        (tmp_path / name).write_text('', encoding='utf-8')
        with pytest.raises(build.BuildRefused):
            build.signing_command(tmp_path / name)
    with pytest.raises(build.BuildRefused):
        build.signing_command(tmp_path / 'not-there.exe')
    (tmp_path / 'sign.py').write_text('', encoding='utf-8')
    assert build.signing_command(tmp_path / 'sign.py') == [sys.executable, str(tmp_path / 'sign.py')]


def test_a_failed_or_missing_signature_stops_the_build(build, tmp_path, monkeypatch):
    target = tmp_path / 'Spindle.exe'
    target.write_bytes(b'MZ')
    script = tmp_path / 'sign.py'
    states = {'now': 'NotSigned'}
    monkeypatch.setattr(build, 'signatures', lambda paths: {str(p): {'status': states['now'], 'signer': '',
                                                                      'timestamped': False} for p in paths})
    script.write_text('import sys; sys.exit(3)', encoding='utf-8')
    with pytest.raises(build.BuildRefused, match='3'):
        build.sign([target], build.signing_command(script))
    script.write_text('', encoding='utf-8')          # says it worked, signed nothing
    with pytest.raises(build.BuildRefused, match='NotSigned'):
        build.sign([target], build.signing_command(script))
    states['now'] = 'Valid'                          # signed without a time stamp
    with pytest.raises(build.BuildRefused, match='time stamp'):
        build.sign([target], build.signing_command(script))


@pytest.mark.skipif(sys.platform != 'win32', reason='Authenticode')
def test_windows_itself_says_whether_a_file_is_signed(build, tmp_path):
    plain = tmp_path / "it's plain.exe"
    plain.write_bytes(b'MZ' + b'\0' * 200)
    states = build.signatures([plain])
    assert set(states) == {str(plain)} and states[str(plain)]['status'] != 'Valid'


# ------------------------------------------------------------------------------- the installer

@pytest.fixture(scope='module')
def installer():
    text = (ROOT / 'packaging' / 'spindle.iss').read_text(encoding='ascii')
    code = [line for line in text.splitlines() if not line.lstrip().startswith((';', '//'))]
    sections, name = {}, ''
    for line in code:
        header = re.fullmatch(r'\[(\w+)\]', line.strip())
        if header:
            name = header.group(1)
        sections.setdefault(name, [])
        if not header and line.strip():
            sections[name].append(line.strip())
    setup = dict(line.split('=', 1) for line in sections['Setup'] if '=' in line and not line.startswith('#'))
    return types.SimpleNamespace(text=text, code='\n'.join(code), sections=sections, setup=setup)


def test_the_installer_is_per_user_and_has_a_fixed_identity(installer):
    s = installer.setup
    assert s['AppId'] == '{{AE6C33BE-1557-4ECC-929B-7BC2C5D86D1A}'       # never change: upgrades depend on it
    assert s['PrivilegesRequired'] == 'lowest' and 'PrivilegesRequiredOverridesAllowed' not in s
    assert s['DefaultDirName'] == r'{localappdata}\Programs\Spindle' and s['DisableDirPage'] == 'yes'
    assert s['ArchitecturesAllowed'] == s['ArchitecturesInstallIn64BitMode'] == 'x64compatible'
    assert s['MinVersion'] == '10.0.17763'
    assert s['AppVersion'] == '{#AppVersion}'


def test_the_installer_uses_the_names_the_app_uses(installer):
    from spindle import running_mutex
    from spindle.gui import system
    assert installer.setup['AppMutex'] == running_mutex.NAME
    assert f"= '{running_mutex.NAME}';" in installer.code
    icons = installer.sections['Icons']
    assert len(icons) == 1 and f'AppUserModelID: "{system.APP_USER_MODEL_ID}"' in icons[0]
    assert '{userprograms}' in icons[0]


def test_the_installer_never_closes_spindle_itself(installer):
    assert installer.setup['CloseApplications'] == installer.setup['RestartApplications'] == 'no'
    messages = dict(line.split('=', 1) for line in installer.sections['Messages'])
    for name in ('SetupAppRunningError', 'UninstallAppRunningError'):
        assert 'Quit Spindle' in messages[name] and 'try again' in messages[name]
    for word in ('taskkill', 'TerminateProcess', 'PostMessage', 'SendMessage', 'FindWindow', 'external'):
        assert word.lower() not in installer.code.lower()


def test_the_installer_removes_only_what_it_recorded(installer):
    assert 'InstallDelete' not in installer.sections and 'UninstallDelete' not in installer.sections
    assert 'Registry' not in installer.sections and 'INI' not in installer.sections
    assert 'DelTree' not in installer.code and 'filesandordirs' not in installer.code
    assert installer.code.count('DeleteFile(') == 1
    # The packaged tree, into the app folder, and last of all the list of its files: a Setup that is
    # stopped part way must leave the older version's list for the next one.
    assert installer.sections['Files'] == [
        r'Source: "{#AppTree}\*"; Excludes: "\packaged-files.txt"; DestDir: "{app}"; '
        r'Flags: ignoreversion recursesubdirs',
        r'Source: "{#AppTree}\packaged-files.txt"; DestDir: "{app}"; Flags: ignoreversion']
    # The profile is named only to refuse it as an install folder.
    assert installer.code.count(r'{localappdata}\Spindle') == 1
    assert r"Profile := ExpandConstant('{localappdata}\Spindle')" in installer.code


def test_older_file_cleanup_stays_inside_the_app_folder(installer):
    for guard in ("Pos('..', Name)", "Pos(':', Name)", "Name[1] = '\\'", 'IsLink(', 'GetSHA256OfFile('):
        assert guard in installer.code, guard
    from tools import package_check
    assert f"'{package_check.FILE_LIST}'" in installer.code


def test_the_installer_says_when_it_is_not_signed(installer):
    unsigned = installer.code.split('#ifndef Signed', 1)[1].split('#endif', 1)[0]
    assert 'not code-signed' in unsigned and 'SHA256SUMS.txt' in unsigned
    assert installer.setup['SignTool'] == 'spindlesign'
    signed = installer.code.split('#ifdef Signed', 1)[1].split('#endif', 1)[0]
    assert 'SignTool=' in signed


def test_the_installer_script_is_balanced(installer):
    code = re.sub(r"'(?:[^']|'')*'", "''", '\n'.join(installer.sections['Code']))
    words = re.findall(r'\b(begin|case|try|end)\b', code)
    assert words.count('end') == len(words) - words.count('end')
    assert code.count('(') == code.count(')')


def test_no_inno_setup_means_no_installer_or_a_refusal(build, tmp_path, monkeypatch):
    monkeypatch.setattr(build, 'INNO_FOLDERS', [tmp_path])
    monkeypatch.setenv('PATH', str(tmp_path))
    assert build.find_iscc('') is None
    with pytest.raises(build.BuildRefused):
        build.find_iscc(str(tmp_path / 'ISCC.exe'))
    (tmp_path / 'ISCC.exe').write_bytes(b'MZ')
    assert build.find_iscc('') == tmp_path / 'ISCC.exe'


def test_the_installer_is_compiled_from_the_inspected_files(build, tmp_path, monkeypatch):
    calls = []

    def compiler(cmd, stdout, **kwargs):
        calls.append(cmd)
        stdout.write('Compiler engine version: Inno Setup 6.7.1')
        (tmp_path / 'Spindle-v1.0.0-Setup-x64.exe').write_bytes(b'MZ')
        return types.SimpleNamespace(returncode=0)
    monkeypatch.setattr(build.subprocess, 'run', compiler)
    monkeypatch.setattr(build.package_check, 'program_facts', lambda exe: {'strings': {'ProductVersion': '1.0.0  '}})
    where = dict(stage=tmp_path / 'stage', app=tmp_path / 'the app', folder=tmp_path, version='1.0.0', sha=SHA,
                 name='Spindle-v1.0.0-Setup-x64.exe', work=tmp_path)
    setup, _, inno = build.build_installer(Path('ISCC.exe'), signing=[], **where)
    assert setup.name == 'Spindle-v1.0.0-Setup-x64.exe' and inno == '6.7.1'
    assert f'/DAppTree={tmp_path / "the app"}' in calls[0] and '/FSpindle-v1.0.0-Setup-x64' in calls[0]
    assert '/DAppVersionNumeric=1.0.0.0' in calls[0] and calls[0][-1].endswith('spindle.iss')
    assert not any('Signed' in word or 'spindlesign' in word for word in calls[0])
    build.build_installer(Path('ISCC.exe'), signing=[r'C:\my tools\sign.exe'], **where)
    assert '/DSigned' in calls[1] and r'/Sspindlesign=$qC:\my tools\sign.exe$q $f' in calls[1]
    monkeypatch.setattr(build.package_check, 'program_facts', lambda exe: {'strings': {'ProductVersion': '0.9.0'}})
    with pytest.raises(build.BuildRefused):
        build.build_installer(Path('ISCC.exe'), signing=[], **where)


def test_the_installer_check_refuses_an_ordinary_machine(tmp_path, monkeypatch):
    from tools import check_installer
    monkeypatch.setattr(check_installer.subprocess, 'run', lambda *a, **k: pytest.fail('something was started'))
    with pytest.raises(SystemExit, match='disposable'):
        check_installer.main([str(tmp_path / 'Setup.exe'), '--manifest', str(tmp_path / 'm.json')])
    monkeypatch.setattr(check_installer, 'existing_spindle', lambda: ['a profile'])
    with pytest.raises(SystemExit, match='a profile'):
        check_installer.main([str(tmp_path / 'Setup.exe'), '--manifest', str(tmp_path / 'm.json'),
                              '--disposable-machine'])


# ------------------------------------------------------------------------------------------ CI

def test_ci_reads_the_code_and_packages_through_one_entry_point():
    ci = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    lines = [line for line in ci.splitlines() if not line.lstrip().startswith('#')]
    assert re.findall(r'(?m)^\s*(?:contents|packages|id-token|actions|pages|attestations): .*$', '\n'.join(lines)) == [
        '  contents: read']
    assert ci.count('permissions:') == 1
    assert 'feature/v1.0.0-stage3' in ci and 'main' in ci
    code = '\n'.join(lines)
    assert 'm PyInstaller' not in code and code.count('tools/build_candidate.py') == 2
    assert 'gh release' not in code and 'action-gh-release' not in code and 'choco' not in code.lower()
    assert "github.ref == 'refs/heads/main'" in code


def test_the_licence_and_the_credit_name_vatari():
    from spindle.gui.dialogs import ABOUT_CONTACT
    licence = (ROOT / 'LICENSE').read_text(encoding='utf-8')
    assert licence.startswith('Spindle\nCopyright (c) 2026 Vatari. All rights reserved.') and 'DRAFT' not in licence
    # LGPL-3.0 section 4: the terms may not forbid changing Qt or debugging those changes.
    assert 'you may change the LGPL libraries' in licence and 'reverse engineer Spindle to debug those changes' in licence
    assert ABOUT_CONTACT.startswith('Made by Vatari.')
    assert 'made by\nVatari.' in (ROOT / 'NOTICE.md').read_text(encoding='utf-8')
    assert "'LICENSE'" in (ROOT / 'tools' / 'build_candidate.py').read_text(encoding='utf-8')


def test_the_notice_names_what_the_package_bundles():
    notice = (ROOT / 'NOTICE.md').read_text(encoding='utf-8')
    for name in ('Qt', 'PySide6', 'FFmpeg', 'LGPL', 'Python', 'comtypes', 'winsdk', 'uiautomation', 'requests',
                 'websockets', 'keyring', 'certifi', 'PyInstaller'):
        assert name in notice, name
    for text in ('LGPL-3.0.txt', 'GPL-3.0.txt', 'LGPL-2.1.txt'):
        assert (ROOT / 'packaging' / 'licenses' / text).stat().st_size > 5000 and text in notice
