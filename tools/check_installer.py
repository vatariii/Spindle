"""Try a built installer for real, on a machine that is thrown away afterwards (a CI runner or a
disposable VM, never a PC with Spindle on it):

    python tools/check_installer.py OUT\\Spindle-v1.0.0-Setup-x64.exe
        --manifest OUT\\Spindle-v1.0.0-build-manifest.json --disposable-machine

Installs silently, compares every file with the build's manifest, checks the Start Menu shortcut,
that an open Spindle stops Setup, repair, older-file cleanup, also after an upgrade that stopped part
way, links, and that uninstalling keeps the profile and files Setup did not install. Spindle itself is
never started: the running copy is this script holding the same mutex, and the profile is a folder of
invented files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import package_check  # noqa: E402

UNINSTALL_KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\{AE6C33BE-1557-4ECC-929B-7BC2C5D86D1A}_is1'
SILENT = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART']


def folders():
    local = Path(os.environ['LOCALAPPDATA'])
    shortcut = Path(os.environ['APPDATA'], 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Spindle.lnk')
    return local / 'Programs' / 'Spindle', local / 'Spindle', shortcut


def registered() -> bool:
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY))
        return True
    except OSError:
        return False


def existing_spindle() -> list[str]:
    found = [str(p) for p in folders() if p.exists()]
    return found + (['an installed Spindle'] if registered() else [])


def expect(ok, what: str):
    print(('ok    ' if ok else 'WRONG ') + what, flush=True)
    if not ok:
        sys.exit(f'The installer check failed: {what}')


def snapshot(folder: Path) -> dict:
    return {f['path']: f['sha256'] for f in package_check.hash_tree(folder)}


def interrupted_upgrade(app: Path, setup, differences):
    """An older version's folder, a Setup that stops while it copies, and the next one, which must
    still know which files were the older version's. A file held open stops it: Setup tries again for
    a few seconds, then gives up, because /SUPPRESSMSGBOXES answers Abort."""
    listing = app / package_check.FILE_LIST
    blocked = app / '_internal' / 'python312.dll'
    # One small file from every folder Setup may start with, so that any order leaves a trace.
    texts = [p for p in sorted(app.rglob('*')) if p.is_file() and p not in (blocked, listing)]
    marked = {p.relative_to(app).parts[0] if p.parent != app else '': p for p in reversed(texts)
              if not p.name.startswith('unins') and p.name != 'my note.txt' and 'old' not in p.relative_to(app).parts}
    for path in marked.values():
        path.write_bytes(b'the older version of this file')
    dropped = app / 'old' / 'dropped' / 'plugin.dll'
    dropped.parent.mkdir(parents=True, exist_ok=True)
    dropped.write_bytes(b'only in the older version')
    older = listing.read_bytes() + f'{package_check._sha256(dropped)}  old/dropped/plugin.dll\n'.encode('ascii')
    listing.write_bytes(older)
    with blocked.open('rb'):                    # shared for reading only: it cannot be replaced
        expect(setup() != 0, 'an upgrade that cannot replace a file stops')
    expect(any(p.is_file() and p.read_bytes() != b'the older version of this file' for p in marked.values())
           or not all(p.is_file() for p in marked.values()), 'it had replaced part of the files by then')
    expect(listing.read_bytes() == older, "the older version's list is still there")
    expect(setup() == 0, 'running Setup again ends with 0')
    expect(differences() == [], 'every file is the packaged one')
    expect(not dropped.parent.exists(), 'and the file only the older version had is gone')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Try a built installer on a disposable machine.')
    ap.add_argument('setup', type=Path)
    ap.add_argument('--manifest', type=Path, required=True)
    ap.add_argument('--disposable-machine', action='store_true')
    args = ap.parse_args(argv)
    if not args.disposable_machine:
        sys.exit('This installs and removes Spindle for the signed-in user. Run it on a disposable machine only, '
                 'with --disposable-machine.')
    found = existing_spindle()
    if found:
        sys.exit('Spindle is already on this machine, so nothing was tried: ' + ', '.join(found))
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    app, profile, shortcut = folders()
    own = {'unins000.exe', 'unins000.dat', 'unins000.msg'}
    log = args.setup.resolve().with_suffix('.setup-log.txt')

    def setup(*extra) -> int:
        return subprocess.run([str(args.setup.resolve()), *SILENT, f'/LOG={log}', *extra], timeout=600).returncode

    def differences(allow=()):
        return package_check.compare(package_check.hash_tree(app), manifest, allow={*own, *allow})

    profile.mkdir()
    (profile / 'settings.json').write_text('{"invented": true}', encoding='utf-8')
    (profile / 'requests.db').write_bytes(b'invented')
    kept = snapshot(profile)

    expect(setup(f'/DIR={profile}') != 0 and snapshot(profile) == kept, 'the profile folder is refused as a place')
    expect(setup() == 0, 'a clean install ends with 0')
    expect(differences() == [], 'the installed files are the packaged ones')
    expect(registered(), 'Windows lists Spindle for this user')
    from spindle.gui.system import APP_USER_MODEL_ID
    expect(shortcut.is_file() and APP_USER_MODEL_ID.encode('utf-16-le') in shortcut.read_bytes(),
           "the Start Menu shortcut carries Spindle's own identity")

    (app / 'NOTICE.md').unlink()
    (app / 'my note.txt').write_text('kept', encoding='utf-8')
    (app / 'old' / 'deep').mkdir(parents=True)
    (app / 'old' / 'deep' / 'gone.dll').write_bytes(b'older version')
    (app / 'old' / 'edited.dll').write_bytes(b'changed since')
    outside = app.parent / 'outside.txt'
    outside.write_bytes(b'outside')
    listing = (app / package_check.FILE_LIST).read_text(encoding='ascii')
    digest = {name: hashlib.sha256(name.encode()).hexdigest() for name in ('older version', 'outside')}
    (app / package_check.FILE_LIST).write_text(
        listing + f'{digest["older version"]}  old/deep/gone.dll\n{digest["older version"]}  old/edited.dll\n'
        f'{digest["outside"]}  ../outside.txt\n', encoding='ascii')

    from spindle import running_mutex
    before = snapshot(app)
    child = subprocess.Popen([sys.executable, '-c', 'import sys; from spindle.running_mutex import hold; '
                              'print(hold(), flush=True); sys.stdin.read()'], cwd=ROOT, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    expect(child.stdout.readline().strip() == 'True', f'{running_mutex.NAME} is held')
    expect(setup() != 0 and snapshot(app) == before, 'Setup stops, changing nothing, while Spindle is open')
    removed = subprocess.run([str(app / 'unins000.exe'), *SILENT], timeout=600).returncode
    expect(removed != 0 and snapshot(app) == before, 'the uninstaller stops while Spindle is open')
    child.stdin.close()
    child.wait(timeout=60)

    expect(setup() == 0, 'installing again ends with 0')
    expect(differences({'my note.txt', 'old/edited.dll'}) == [], 'it repairs what was missing')
    expect(not (app / 'old' / 'deep').exists(), "the older version's file and its empty folder are gone")
    expect((app / 'old' / 'edited.dll').is_file() and (app / 'my note.txt').is_file(), 'other files are left alone')
    expect(outside.read_bytes() == b'outside', 'nothing outside the folder is touched')

    interrupted_upgrade(app, setup, lambda: differences({'my note.txt', 'old/edited.dll'}))

    target = app.parent / 'moved-internal'
    (app / '_internal').rename(target)
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(app / '_internal'), str(target)], check=True, capture_output=True)
    before = snapshot(target)
    expect(setup() != 0 and snapshot(target) == before, 'Setup does not write through a linked folder')
    removed = subprocess.run([str(app / 'unins000.exe'), *SILENT], timeout=600).returncode
    expect(removed != 0 and snapshot(target) == before, 'the uninstaller does not delete through one')
    os.rmdir(app / '_internal')
    target.rename(app / '_internal')

    expect(subprocess.run([str(app / 'unins000.exe'), *SILENT], timeout=600).returncode == 0, 'uninstalling ends with 0')
    deadline = time.monotonic() + 60                 # the uninstaller's last step runs after it returns
    while (app / 'unins000.exe').exists() and time.monotonic() < deadline:
        time.sleep(0.25)
    expect(sorted(snapshot(app)) == ['my note.txt', 'old/edited.dll'], 'only files Setup did not install remain')
    expect(not shortcut.exists() and not registered(), 'the shortcut and the Windows entry are gone')
    expect(snapshot(profile) == kept, 'the profile is untouched')
    print('The installer behaves as described.')


if __name__ == '__main__':
    main()
