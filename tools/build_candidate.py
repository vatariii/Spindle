"""Build a Spindle package from one commit, into a NEW folder. The only way Spindle is packaged:
releases, the main branch's preview and the CI check all go through here.

    python tools/build_candidate.py OUT_FOLDER --version 1.0.0 [--commit HEAD]
        [--iscc PATH | --no-installer | --require-installer] [--sign-with SCRIPT] [--work DIR]

It takes a clean ``git archive`` of that commit (never the working folder), writes
spindle/_build.py into that copy only, builds once with PyInstaller, inspects the result
(tools/package_check.py), and packs the same files as a zip and, when Inno Setup is there, an
installer (packaging/spindle.iss). OUT_FOLDER then holds:

    Spindle/                                   the packaged files, unpacked
    Spindle-vX-Windows-x64.zip
    Spindle-vX-Setup-x64.exe                   when Inno Setup was found
    Spindle-vX-build-manifest.json             commit, versions, and the SHA-256 of every file
    SHA256SUMS.txt                             written last

It refuses, and leaves no OUT_FOLDER behind, when: the folder exists; the commit is unknown;
--version, spindle.__version__ and that commit do not agree; shipped files have uncommitted
changes; this script differs from the commit's own; installed libraries differ from
packaging/build-lock.txt; or a check fails. Embeds the Spindle icon, Windows version information
and tools/spindle.manifest.xml (which asks Windows for the segment heap).

Signing is off unless --sign-with names a script (.exe, .ps1 or .py) that signs the one file given
as its last argument. Keys and accounts stay in that script. Files without a signature are signed
before packing and the installer after; every signature is then checked by Windows, and
anything but a valid, time-stamped one stops the build.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import package_check  # noqa: E402

HIDDEN = ['keyring.backends.Windows', 'PySide6.QtMultimedia', 'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets',
          'PySide6.QtNetwork']
COLLECT = [('--collect-submodules', 'winsdk'), ('--collect-all', 'uiautomation'),
           ('--collect-submodules', 'comtypes'), ('--collect-submodules', 'spindle')]
# Never packaged: the synthetic provider used by tests and developer tools. (The separate
# experimental harness lives outside spindle/ and is never collected in the first place.)
EXCLUDE = ['spindle.providers.fake']
# A library's own test suite, which collecting its submodules would bring along.
EXCLUDE_LIBRARY_TESTS = ['comtypes.test']

VERSION = r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:(\.dev|rc)(0|[1-9]\d*))?'
SHIPPED = ('app.py', 'spindle', 'NOTICE.md', 'LICENSE', 'requirements.txt', 'packaging', 'tools/build_candidate.py',
           'tools/package_check.py', 'tools/spindle.manifest.xml')
BUILD_TOOLS = ('tools/build_candidate.py', 'tools/package_check.py')
INNO_FOLDERS = [Path(os.environ[name]) / folder for name in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')
                if os.environ.get(name) for folder in ('Inno Setup 7', 'Inno Setup 6', 'Programs/Inno Setup 7',
                                                       'Programs/Inno Setup 6')]


class BuildRefused(Exception):
    """The build stopped, with nothing written to the output folder."""


# ------------------------------------------------------------------------------ the commit

def git(repo: Path, *args, check=True) -> subprocess.CompletedProcess:
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True)
    if check and result.returncode:
        raise BuildRefused(f'git {args[0]} failed: {result.stderr.decode("utf-8", "replace").strip()}')
    return result


def resolve_commit(repo: Path, rev: str) -> str:
    result = git(repo, 'rev-parse', '--verify', '--quiet', '--end-of-options', f'{rev}^{{commit}}', check=False)
    sha = result.stdout.decode('ascii', 'replace').strip()
    # An unknown full hash passes rev-parse on its own; ^{commit} makes git look the object up.
    if not rev or result.returncode or not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise BuildRefused(f'{rev!r} is not a commit in this repository.')
    return sha


def refuse_uncommitted(repo: Path):
    lines = git(repo, '-c', 'core.quotepath=false', 'status', '--porcelain', '--untracked-files=all', '--',
                *SHIPPED).stdout.decode('utf-8').splitlines()
    if lines:
        raise BuildRefused('Shipped files have uncommitted changes, which a build from a commit would leave out:\n  '
                           + '\n  '.join(lines))


def stage_commit(repo: Path, sha: str, stage: Path) -> dict:
    """The commit's own files, byte for byte, in a new folder. Returns path -> SHA-256.

    ``git archive`` applies this machine's line-ending settings, so they are switched off, and
    every file is then checked against the commit's own list of blobs."""
    data = git(repo, '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', 'archive', '--format=tar', sha).stdout
    stage.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(stage, filter='data')
    blobs, files = {}, {}
    for entry in git(repo, 'ls-tree', '-r', '-z', '--full-tree', sha).stdout.split(b'\0'):
        if entry:
            head, name = entry.split(b'\t', 1)
            blobs[name.decode('utf-8')] = head.split()[2].decode('ascii')
    for path in stage.rglob('*'):
        if path.is_file():
            body, name = path.read_bytes(), path.relative_to(stage).as_posix()
            if hashlib.sha1(b'blob %d\0' % len(body) + body).hexdigest() != blobs.get(name):
                raise BuildRefused(f'The staged copy of {name} differs from the commit.')
            files[name] = hashlib.sha256(body).hexdigest()
    if files.keys() != blobs.keys():
        raise BuildRefused(f'Files missing from the staged copy: {sorted(blobs.keys() - files.keys())[:5]}')
    return files


# ------------------------------------------------------------------------------ the version

def check_version_text(version: str):
    if not re.fullmatch(VERSION, version):
        raise BuildRefused(f'{version!r} is not a version Spindle uses. Examples: 1.0.0, 1.0.0rc1, 1.0.0.dev3')


def check_version(stage: Path, version: str):
    check_version_text(version)
    found = re.findall(r"^__version__ = '([^']*)'$", (stage / 'spindle' / '__init__.py').read_text(encoding='utf-8'),
                       re.MULTILINE)
    if found != [version]:
        raise BuildRefused(f'--version is {version}, but this commit is version {", ".join(found) or "unknown"}.')


def write_build_file(stage: Path, version: str, sha: str):
    path = stage / 'spindle' / '_build.py'
    if path.exists():
        raise BuildRefused('The commit carries spindle/_build.py. Only a build writes that file.')
    path.write_bytes(f"BUILD_SHA = '{sha}'\nVERSION = '{version}'\n".encode('ascii'))


def numeric_version(version: str) -> tuple:
    major, minor, patch, kind, number = re.fullmatch(VERSION, version).groups()
    return int(major), int(minor), int(patch), int(number) if kind == 'rc' else 0


def version_file(version: str, sha: str, path: Path):
    note = {'rc': ' (release candidate, not published)', '.dev': ' (development build, not published)'}
    label = version + note.get(re.fullmatch(VERSION, version).group(4), '')
    parts = numeric_version(version)
    path.write_text(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('Comments', 'Build {sha}'),
      StringStruct('CompanyName', 'Vatari'), StringStruct('FileDescription', 'Spindle'),
      StringStruct('FileVersion', '{version}'), StringStruct('InternalName', 'Spindle'),
      StringStruct('OriginalFilename', 'Spindle.exe'), StringStruct('ProductName', 'Spindle'),
      StringStruct('ProductVersion', '{label}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
''', encoding='utf-8')


# ------------------------------------------------------------------------------ the toolchain

def check_builder(ours: Path, stage: Path):
    """The build that runs is the one the commit describes (line endings aside)."""
    for name in BUILD_TOOLS:
        staged = stage / name
        if not staged.is_file() or (ours / name).read_bytes().replace(b'\r\n', b'\n') != \
                staged.read_bytes().replace(b'\r\n', b'\n'):
            raise BuildRefused(f'{name} differs from the one in the commit. Build from a checkout of that commit.')


def check_machine():
    if sys.platform != 'win32' or platform.machine().upper() != 'AMD64' or struct.calcsize('P') != 8 \
            or sys.version_info[:2] != (3, 12):
        raise BuildRefused('Spindle is packaged with 64-bit (x64) Python 3.12 on Windows.')


def read_lock(path: Path) -> dict:
    pins = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip() and not line.startswith('#'):
            match = re.fullmatch(r'([A-Za-z0-9._-]+)==([A-Za-z0-9.+!]+)', line.strip())
            if not match:
                raise BuildRefused(f'{path.name} must pin exact versions; this line does not: {line}')
            pins[match.group(1)] = match.group(2)
    return pins


def installed_version(name: str):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def lock_problems(pins: dict, installed) -> list[str]:
    out = []
    for name, wanted in pins.items():
        found = installed(name)
        if found != wanted:
            out.append(f'{name} is {found}, the lock says {wanted}' if found
                       else f'{name} is not installed, the lock says {wanted}')
    return out


# ------------------------------------------------------------------------------ PyInstaller

def pyinstaller_command(stage: Path, work: Path) -> list[str]:
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--windowed',
           '--name', 'Spindle', '--icon', str(stage / 'spindle' / 'assets' / 'brand' / 'spindle.ico'),
           '--version-file', str(work / 'version.txt'),
           '--manifest', str(stage / 'tools' / 'spindle.manifest.xml'),
           '--add-data', f'{stage / "spindle" / "assets"};spindle/assets',
           '--distpath', str(work / 'dist'), '--workpath', str(work / 'work'), '--specpath', str(work)]
    for name in HIDDEN:
        cmd += ['--hidden-import', name]
    for flag, name in COLLECT:
        cmd += [flag, name]
    for name in EXCLUDE + EXCLUDE_LIBRARY_TESTS:
        cmd += ['--exclude-module', name]
    return [*cmd, str(stage / 'app.py')]


def run_pyinstaller(stage: Path, work: Path, timestamp: int) -> list[str]:
    cmd = pyinstaller_command(stage, work)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('PYTHON', 'PYINSTALLER'))}
    # PyInstaller also takes DLLs it finds on PATH, so nothing installed on this machine is on it.
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    env = {k: v for k, v in env.items() if k.upper() != 'PATH'}
    env['PATH'] = os.pathsep.join(map(str, (windows / 'System32', windows)))
    env.update(PYTHONNOUSERSITE='1', PYTHONHASHSEED='1', PYTHONDONTWRITEBYTECODE='1', SOURCE_DATE_EPOCH=str(timestamp),
               PYINSTALLER_CONFIG_DIR=str(work / 'cache'))
    with (work / 'build.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=stage, env=env)
    if result.returncode:
        raise BuildRefused(f'PyInstaller failed ({result.returncode}); see {work / "build.log"}')
    return cmd


def foreign_files(toc: Path, folders) -> list[str]:
    """Collected files that come from none of ``folders``, from PyInstaller's own record."""
    roots = [os.path.normcase(os.path.abspath(f)) + os.sep for f in folders]

    def rows(value):
        if isinstance(value, tuple) and len(value) == 3 and all(isinstance(v, str) for v in value):
            yield value
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from rows(item)
    return sorted(name for name, source, _ in rows(ast.literal_eval(toc.read_text(encoding='utf-8')))
                  if not os.path.normcase(os.path.abspath(source)).startswith(tuple(roots)))


def source_modules(stage: Path) -> list[str]:
    """Every module of the app in the commit that a package must hold."""
    out = []
    for path in (stage / 'spindle').rglob('*.py'):
        parts = path.relative_to(stage).with_suffix('').parts
        name = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
        if name not in EXCLUDE:
            out.append(name)
    return sorted(out)


def add_notices(stage: Path, app: Path, pins: dict) -> list[str]:
    """NOTICE.md, the owner's LICENSE once the commit has one, and the licence text of everything
    bundled. Returns the bundled libraries as ``name version``."""
    shutil.copyfile(stage / 'NOTICE.md', app / 'NOTICE.md')
    if (stage / 'LICENSE').is_file():
        shutil.copyfile(stage / 'LICENSE', app / 'LICENSE.txt')
    folder = app / 'licenses'
    folder.mkdir()
    for path in sorted((stage / 'packaging' / 'licenses').glob('*.txt')):
        shutil.copyfile(path, folder / path.name)
    (folder / 'Python').mkdir()
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', folder / 'Python' / 'LICENSE.txt')

    owners = importlib.metadata.packages_distributions()
    _, modules = package_check.read_program(app / 'Spindle.exe')
    names = {re.sub(r'[-_.]+', '-', owner).lower(): owner
             for package in {*(m.split('.')[0] for m in modules), 'shiboken6'} for owner in owners.get(package, [])}
    names['pyinstaller'] = 'pyinstaller'              # the program file starts with PyInstaller's own loader
    locked = {re.sub(r'[-_.]+', '-', name).lower() for name in pins}
    unknown = sorted(names[key] for key in names.keys() - locked)
    if unknown:
        raise BuildRefused(f'Bundled, but not in packaging/build-lock.txt: {", ".join(unknown)}')
    bundled, present = [], {p.name for p in program_files(app)}
    for _, name in sorted(names.items()):
        dist, qt = importlib.metadata.distribution(name), name.lower().startswith(('pyside6', 'shiboken6'))
        if qt and not any(f.name in present for f in dist.files or [] if f.suffix in ('.dll', '.pyd')):
            continue                                  # a part of Qt for Python the package leaves out
        texts = [f for f in dist.files or [] if '.dist-info' in str(f)
                 and re.match(r'(?i)(licen[cs]e|copying|notice|authors)', f.name) and 'Commercial' not in f.name]
        # Qt for Python's wheels name the LGPL without its text: that is in packaging/licenses.
        if not texts and not qt:
            raise BuildRefused(f'{name} is bundled, and its licence text was not found.')
        for text in texts:
            info = next(part for part in text.parts if part.endswith('.dist-info'))
            target = folder / name if text.parts[0] == info else folder / name / info.removesuffix('.dist-info')
            target.mkdir(parents=True, exist_ok=True)          # a library inside a library has its own folder
            shutil.copyfile(dist.locate_file(text), target / text.name)
        bundled.append(f'{name} {dist.version}')
    return bundled


# ------------------------------------------------------------------------------ signing (optional)

def signing_command(script: Path) -> list[str]:
    script = Path(script)
    kind = script.suffix.lower()
    if not script.is_file() or kind not in ('.exe', '.ps1', '.py'):
        raise BuildRefused('--sign-with needs an existing .exe, .ps1 or .py file.')
    path = str(script.resolve())
    if kind == '.ps1':
        return [_powershell(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', path]
    return [sys.executable, path] if kind == '.py' else [path]


def _powershell() -> str:
    return str(Path(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0',
                    'powershell.exe'))


def signatures(paths) -> dict:
    """What Windows says about each file's Authenticode signature."""
    script = ('$ErrorActionPreference = "Stop"; [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); '
              '$out = foreach ($p in ([Console]::In.ReadToEnd() | ConvertFrom-Json).paths) { '
              '$s = Get-AuthenticodeSignature -LiteralPath $p; '
              '[pscustomobject]@{ path = $p; status = [string]$s.Status; '
              'signer = [string]$s.SignerCertificate.Subject; timestamped = [bool]$s.TimeStamperCertificate } }; '
              'ConvertTo-Json -Compress -InputObject @($out)')
    # PowerShell 7 hands its own module path to Windows PowerShell, which then cannot load this command.
    env = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
    result = subprocess.run([_powershell(), '-NoProfile', '-NonInteractive', '-Command', script], capture_output=True,
                            env=env, input=json.dumps({'paths': [str(p) for p in paths]}).encode('ascii'))
    if result.returncode:
        raise BuildRefused('Windows could not read the signatures: ' + result.stderr.decode('utf-8', 'replace')[:400])
    rows = json.loads(result.stdout.decode('utf-8'))
    found = {row['path']: {k: row[k] for k in ('status', 'signer', 'timestamped')} for row in rows}
    if set(found) != {str(p) for p in paths}:
        raise BuildRefused('Windows did not report on every signature.')
    return found


def check_signatures(paths) -> dict:
    found = signatures(paths)
    for path, state in found.items():
        if state['status'] != 'Valid':
            raise BuildRefused(f'{Path(path).name}: the signature is not valid ({state["status"]}).')
        if not state['timestamped']:
            raise BuildRefused(f'{Path(path).name}: the signature has no time stamp, so it would expire.')
    return found


def sign(paths, command: list[str]) -> dict:
    for path in paths:
        result = subprocess.run([*command, str(path)], capture_output=True)
        if result.returncode:
            raise BuildRefused(f'Signing {Path(path).name} failed: the signing script ended with {result.returncode}.')
    return check_signatures(paths)


def program_files(app: Path) -> list[Path]:
    return [p for p in sorted(app.rglob('*')) if p.suffix.lower() in ('.exe', '.dll', '.pyd')]


def sign_app(app: Path, command: list[str]) -> dict:
    """Spindle.exe and every bundled program file nobody has signed yet. A vendor's own signature
    is left alone."""
    before = signatures(program_files(app))
    return sign([Path(p) for p, state in before.items() if state['status'] == 'NotSigned'], command)


# ------------------------------------------------------------------------------ the installer

def find_iscc(given: str):
    if given:
        if not Path(given).is_file():
            raise BuildRefused(f'{given} does not exist.')
        return Path(given)
    on_path = shutil.which('ISCC.exe')
    candidates = [Path(on_path)] if on_path else []
    return next((p for p in (*candidates, *(folder / 'ISCC.exe' for folder in INNO_FOLDERS)) if p.is_file()), None)


def build_installer(iscc: Path, stage: Path, app: Path, folder: Path, name: str, version: str, sha: str,
                    signing: list[str], work: Path) -> tuple[Path, list[str], str]:
    cmd = [str(iscc), f'/DAppVersion={version}', f'/DAppVersionNumeric={".".join(map(str, numeric_version(version)))}',
           f'/DBuildSha={sha}', f'/DAppTree={app}', f'/O{folder}', f'/F{Path(name).stem}']
    if signing:
        # $q is a quote and $f the quoted file, in Inno Setup's own notation.
        words = ' '.join(f'$q{word.replace("$", "$$")}$q' for word in signing)
        cmd += ['/DSigned', f'/Sspindlesign={words} $f']
    cmd.append(str(stage / 'packaging' / 'spindle.iss'))
    with (work / 'installer.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=stage)
    text = (work / 'installer.log').read_text(encoding='utf-8', errors='replace')
    if result.returncode or not (folder / name).is_file():
        raise BuildRefused(f'Inno Setup failed ({result.returncode}); see {work / "installer.log"}\n{text[-600:]}')
    strings = package_check.program_facts(folder / name)['strings']
    if strings.get('ProductVersion', '').strip() != version:
        raise BuildRefused("The installer's version information does not name this version.")
    match = re.search(r'Inno Setup (\d+\.\d+\.\d+)', text)
    return folder / name, cmd, match.group(1) if match else 'unknown'


# ------------------------------------------------------------------------------ putting it together

def public_command(words, folders: dict) -> list[str]:
    """A command line without this machine's folders."""
    out = []
    for word in words:
        for folder, name in sorted(folders.items(), key=lambda kv: -len(kv[0])):
            if folder and folder in word:
                word = word.replace(folder, name).replace('\\', '/')
        out.append(word)
    return out


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def build(args, work: Path) -> Path:
    """Everything into ``work``; the finished folder's path."""
    check_machine()
    check_version_text(args.version)
    sha = resolve_commit(ROOT, args.commit)
    refuse_uncommitted(ROOT)
    timestamp = int(git(ROOT, 'show', '-s', '--format=%ct', sha).stdout)
    stage, folder = work / 'stage', work / 'out'
    staged = stage_commit(ROOT, sha, stage)
    check_version(stage, args.version)
    check_builder(ROOT, stage)
    pins = read_lock(stage / 'packaging' / 'build-lock.txt')
    wrong = lock_problems(pins, installed_version)
    if wrong:
        raise BuildRefused('Installed libraries differ from packaging/build-lock.txt:\n  ' + '\n  '.join(wrong))
    signing = signing_command(args.sign_with) if args.sign_with else []
    iscc = None if args.no_installer else find_iscc(args.iscc)
    if args.require_installer and iscc is None:
        raise BuildRefused('Inno Setup was not found, and --require-installer was given.')

    modules, assets = source_modules(stage), sorted(n for n in staged if n.startswith('spindle/assets/'))
    write_build_file(stage, args.version, sha)
    version_file(args.version, sha, work / 'version.txt')
    print(f'building Spindle {args.version} from {sha}', flush=True)
    command = run_pyinstaller(stage, work, timestamp)
    foreign = foreign_files(work / 'work' / 'Spindle' / 'COLLECT-00.toc', [work, sys.prefix, sys.base_prefix])
    if foreign:
        raise BuildRefused(f'Files of other programs on this machine were collected: {", ".join(foreign)}')
    folder.mkdir()
    app = folder / 'Spindle'
    shutil.move(work / 'dist' / 'Spindle', app)
    bundled = add_notices(stage, app, pins)
    signed = sign_app(app, signing) if signing else {}
    package_check.write_file_list(app)
    # On a person's PC also the home folder and Python's; a shared runner's are in wheels built there.
    person = Path.home().name.lower() not in package_check.KNOWN_HOMES
    private = [work, ROOT, *((Path.home(), sys.prefix, sys.base_prefix) if person else ())]
    report = package_check.inspect_tree(app, version=args.version, sha=sha, source_modules=modules,
                                        assets=[f'_internal/{name}' for name in assets], private_folders=private)
    files = package_check.hash_tree(app)

    base = f'Spindle-v{args.version}'
    archive = folder / f'{base}-Windows-x64.zip'
    package_check.write_zip(app, archive, timestamp)
    if package_check.compare(package_check.hash_zip(archive), {'files': files}):
        raise BuildRefused('The zip does not hold the inspected files.')
    artifacts, inno, inno_command = [archive], '', []
    if iscc:
        setup, inno_command, inno = build_installer(iscc, stage, app, folder, f'{base}-Setup-x64.exe', args.version,
                                                    sha, signing, work)
        if signing:
            signed.update(check_signatures([setup]))
        artifacts.append(setup)
    if package_check.compare(package_check.hash_tree(app), {'files': files}):
        raise BuildRefused('The packaged files changed after they were inspected.')

    # The longest folder first: the build's own folders are usually inside the home folder.
    places = {str(stage): '<staging>', str(work): '<work>', str(ROOT): '<repository>', sys.executable: '<python>',
              str(Path.home()): '<home>'}
    if iscc:
        places[str(iscc)] = '<inno setup>/ISCC.exe'
    if signing:
        places[' '.join(f'$q{w.replace("$", "$$")}$q' for w in signing)] = '<signing script>'
    manifest = {
        'schema_version': 1, 'product': 'Spindle', 'version': args.version, 'commit': sha,
        'commit_time_utc': datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
        'source_tree': git(ROOT, 'rev-parse', f'{sha}^{{tree}}').stdout.decode('ascii').strip(),
        'architecture': 'x64',
        'toolchain': {'python': sys.version.split(' (')[0], 'python_compiler': platform.python_compiler(),
                      'pyinstaller': pins['pyinstaller'], 'inno_setup': inno or None,
                      'built_on': platform.platform()},
        'locked_dependencies': pins, 'bundled': bundled,
        'commands': [public_command(cmd, places) for cmd in (command, inno_command) if cmd],
        'staging': {'files': staged, 'generated': {'spindle/_build.py': sha256(stage / 'spindle' / '_build.py')}},
        'signing': {'signed': bool(signing), 'state': 'signed and verified' if signing else 'not code-signed',
                    'files': {Path(p).name: s for p, s in signed.items()}},
        'project_license': 'LICENSE.txt' if 'LICENSE' in staged else 'not chosen by the owner yet',
        'installer': 'built' if iscc else 'not built: Inno Setup was not used',
        'inspection': report, 'files': files,
        'artifacts': [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': sha256(p)} for p in artifacts],
    }
    text = json.dumps(manifest, indent=1, sort_keys=False) + '\n'
    if package_check.personal_paths(text.encode('utf-8'), package_check.personal_needles(private)):
        raise BuildRefused('The build manifest would name a folder of this machine.')
    record = folder / f'{base}-build-manifest.json'
    record.write_bytes(text.encode('utf-8'))
    (folder / 'SHA256SUMS.txt').write_bytes(
        ''.join(f'{sha256(p)}  {p.name}\n' for p in (*artifacts, record)).encode('ascii'))
    return folder


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description='Build a Spindle package from one commit, into a new folder.')
    ap.add_argument('out', type=Path)
    ap.add_argument('--version', required=True, help='must be the version of that commit')
    ap.add_argument('--commit', default='HEAD', help='the commit to package (default: HEAD)')
    ap.add_argument('--work', default='', help='a new folder for logs and intermediate files, kept afterwards')
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--iscc', default='', help="Inno Setup's ISCC.exe, when it is not found by itself")
    group.add_argument('--no-installer', action='store_true')
    ap.add_argument('--require-installer', action='store_true', help='refuse when Inno Setup is not there')
    ap.add_argument('--sign-with', default='', help='sign with this script (see above); off by default')
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    out = args.out.resolve()
    if out.exists():
        sys.exit(f'{out} already exists: not overwriting an existing build.')
    work = Path(args.work).resolve() if args.work else Path(tempfile.mkdtemp(prefix='spindle-build-'))
    if args.work:
        if work.exists():
            sys.exit(f'{work} already exists: give --work a new folder.')
        work.mkdir(parents=True)
    try:
        folder = build(args, work)
    except BuildRefused as problem:
        sys.exit(f'Not built. {problem}\nWork folder: {work}')
    except package_check.PackageProblem as problem:
        sys.exit('Not built. The package failed its checks:\n  ' + '\n  '.join(problem.args[0]) + f'\nWork folder: {work}')
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(folder, out)
    for line in (out / 'SHA256SUMS.txt').read_text(encoding='ascii').splitlines():
        digest, name = line.split('  ', 1)
        if sha256(out / name) != digest:
            sys.exit(f'{out / name} changed while it was moved. Do not use this folder.')
    print(f'built {out}\n' + (out / 'SHA256SUMS.txt').read_text(encoding='ascii'), end='')
    print(f'logs in {work}')


if __name__ == '__main__':
    main()
