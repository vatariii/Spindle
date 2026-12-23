"""What a Spindle package must hold, what it must never hold, and whether a copy is intact.

tools/build_candidate.py runs ``inspect_tree`` on every build. By itself this compares an extracted
package, an installed Spindle or a zip with the manifest of its build:

    python tools/package_check.py FOLDER_OR_ZIP --manifest Spindle-v1.0.0-build-manifest.json

Nothing here starts Spindle: the program file and its bundled archive are read as data.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import io
import json
import marshal
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

FILE_LIST = 'packaged-files.txt'          # packaging/spindle.iss reads the same file
AMD64 = 0x8664

REQUIRED = (
    'Spindle.exe', 'NOTICE.md', FILE_LIST,
    '_internal/python312.dll', '_internal/base_library.zip', '_internal/sqlite3.dll', '_internal/_ssl.pyd',
    '_internal/certifi/cacert.pem',
    '_internal/uiautomation/bin/UIAutomationClient_VC140_X64.dll',        # Apple Music delivery
    '_internal/winsdk/_winrt.pyd',                                        # Windows media sessions
    '_internal/PySide6/Qt6Core.dll', '_internal/PySide6/Qt6Multimedia.dll', '_internal/PySide6/QtMultimedia.pyd',
    '_internal/PySide6/QtOpenGLWidgets.pyd', '_internal/PySide6/QtNetwork.pyd',
    '_internal/PySide6/plugins/platforms/qwindows.dll',
    '_internal/PySide6/plugins/multimedia/ffmpegmediaplugin.dll',
    '_internal/PySide6/plugins/imageformats/qjpeg.dll', '_internal/PySide6/plugins/imageformats/qwebp.dll',
    '_internal/PySide6/plugins/imageformats/qsvg.dll', '_internal/PySide6/plugins/imageformats/qico.dll',
    '_internal/PySide6/plugins/tls/qschannelbackend.dll',
    '_internal/spindle/assets/brand/spindle.ico', '_internal/spindle/assets/brand/spindle-mark.svg',
    '_internal/spindle/assets/brand/icon-256.png',
    'licenses/LGPL-3.0.txt', 'licenses/GPL-3.0.txt', 'licenses/LGPL-2.1.txt', 'licenses/Python/LICENSE.txt',
)
REQUIRED_MODULES = ('spindle._build', 'spindle.ui', 'spindle.build_info', 'spindle.running_mutex', 'spindle.uia2',
                    'spindle.restore', 'spindle.support_bundle', 'keyring.backends.Windows', 'comtypes.client',
                    'uiautomation', 'winsdk')

# Development code: whole packages by their first name, and single modules.
FORBIDDEN_PACKAGES = ('tests', 'test', 'experiments', 'tools', 'pytest', '_pytest', 'PyInstaller')
FORBIDDEN_MODULES = ('spindle.providers.fake', 'comtypes.test')
FORBIDDEN_FOLDERS = ('tests', 'test', 'experiments', 'tools', '.git', '__pycache__', 'docs')
FORBIDDEN_NAMES = ('*.db', '*.db-*', '*.db.*', '*.sqlite*', '*.log', '*.bak', '*.dmp', '.env*', '*.pem', '*.key',
                   '*.pfx', '*.p12', '*.pyc', '*.pdb', 'settings.json', 'spindle.lock', '*.jsonl', '*.zip',
                   'fake.py', 'state.json', 'now_playing.txt', 'direct_url.json')
ALLOWED_NAMES = ('_internal/certifi/cacert.pem', '_internal/base_library.zip')

# Home folders that are a vendor's build machine or an example in the standard library, not a person.
KNOWN_HOMES = {'qt', 'barney', 'public', 'runneradmin'}
CREDENTIALS = (r'\bgh[pousr]_[A-Za-z0-9]{30,}', r'\bgithub_pat_[A-Za-z0-9_]{30,}', r'\bAKIA[0-9A-Z]{16}\b',
               r'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----', r'\boauth:[a-z0-9]{25,}\b',
               r'(?i)\bbearer\s+[a-z0-9._~+/-]{30,}', r'\bAQ[A-Za-z0-9_-]{80,}')
TEXT_SUFFIXES = {'.txt', '.md', '.json', '.py', '.pyi', '.xml', '.svg', '.toml', '.cfg', '.ini', '.typed', ''}


class PackageProblem(Exception):
    """The package holds something it must not, or lacks something it needs."""


# ---------------------------------------------------------------------------------- file lists

def relative_files(app: Path) -> list[str]:
    return sorted(p.relative_to(app).as_posix() for p in app.rglob('*') if p.is_file())


def _sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def hash_tree(app: Path) -> list[dict]:
    return [{'path': name, 'bytes': (app / name).stat().st_size, 'sha256': _sha256(app / name)}
            for name in relative_files(app)]


def hash_zip(path: Path) -> list[dict]:
    with zipfile.ZipFile(path) as archive:
        return sorted(({'path': info.filename, 'bytes': info.file_size,
                        'sha256': hashlib.sha256(archive.read(info)).hexdigest()}
                       for info in archive.infolist() if not info.is_dir()), key=lambda f: f['path'])


def write_file_list(app: Path):
    """The list Setup keeps with an installed Spindle, so a later Setup can tell which files came
    from the older version. Read there as plain ASCII, one ``sha256  path`` a line."""
    lines = []
    for item in hash_tree(app):
        name = item['path']
        if name == FILE_LIST:
            continue
        if not name.isascii() or '..' in name:
            raise PackageProblem([f'a file name Setup cannot record: {ascii(name)}'])
        lines.append(f'{item["sha256"]}  {name}\n')
    (app / FILE_LIST).write_bytes(''.join(lines).encode('ascii'))


def write_zip(app: Path, target: Path, timestamp: int):
    """The same tree always gives the same bytes: sorted names, one date for every file."""
    date = time.gmtime(timestamp)[:6]
    with zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in relative_files(app):
            info = zipfile.ZipInfo(name, date)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            archive.writestr(info, (app / name).read_bytes())


def compare(found: list[dict], manifest: dict, allow=()) -> list[str]:
    """What differs from the build's manifest, one line a file."""
    want = {f['path']: f['sha256'] for f in manifest['files']}
    have = {f['path']: f['sha256'] for f in found}
    return sorted([f'changed: {n}' for n in want.keys() & have.keys() if want[n] != have[n]]
                  + [f'missing: {n}' for n in want.keys() - have.keys()]
                  + [f'not in the manifest: {n}' for n in have.keys() - want.keys() - set(allow)])


# --------------------------------------------------------------------------- required, forbidden

def missing_files(files, assets=()) -> list[str]:
    have = {f.lower() for f in files}
    return [f'missing file: {name}' for name in (*REQUIRED, *assets) if name.lower() not in have]


def forbidden_modules(modules) -> list[str]:
    return sorted(m for m in modules if m.split('.')[0] in FORBIDDEN_PACKAGES
                  or any(m == bad or m.startswith(bad + '.') for bad in FORBIDDEN_MODULES))


def forbidden_files(files) -> list[str]:
    out = []
    for name in files:
        *folders, last = name.lower().split('/')
        if name in ALLOWED_NAMES:
            continue
        if any(f in FORBIDDEN_FOLDERS for f in folders) or any(fnmatch.fnmatchcase(last, p) for p in FORBIDDEN_NAMES):
            out.append(name)
    return sorted(out)


# --------------------------------------------------------------------------------- private data

def personal_needles(folders) -> list[bytes]:
    """The folders of this build, in the one spelling ``personal_paths`` compares with."""
    return [_plain(str(f).encode('utf-8', 'replace')) for f in folders if len(str(f)) > 4]


def _plain(data: bytes) -> bytes:
    """Lower case, one forward slash for every run of either slash."""
    return re.sub(rb'[\\/]+', b'/', data.lower())


def personal_paths(data: bytes, needles) -> list[str]:
    """Folders of the build machine, or anybody's home folder, in ``data`` as UTF-8 or UTF-16."""
    found = set()
    for text in (_plain(data), _plain(data[::2]), _plain(data[1::2])):
        found.update(n.decode('utf-8', 'replace') for n in needles if n in text)
        for match in re.finditer(rb'[a-z]:/users/([a-z0-9][^/\x00-\x1f"<>|:*?%{]{0,40})/', text):
            name = match.group(1).decode('latin-1')
            if name not in KNOWN_HOMES:
                found.add(match.group(0).decode('latin-1'))
    return sorted(found)


def credential_hits(text: str) -> list[str]:
    return [pattern for pattern in CREDENTIALS if re.search(pattern, text)]


# ------------------------------------------------------------------------- inside the program file

def read_program(exe: Path):
    """(start-up scripts, bundled modules) of a PyInstaller program: name -> marshalled code."""
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(exe))
    scripts, modules = {}, {}
    for name, entry in archive.toc.items():
        if entry[-1] in ('z', 'Z'):
            inner = archive.open_embedded_archive(name)
            for module in inner.toc:
                modules[module] = inner.extract(module, raw=True) or b''     # a folder without code gives None
        else:
            scripts[name] = archive.extract(name)
    return scripts, modules


def constants(code_bytes: bytes) -> dict:
    """The plain ``NAME = 'text'`` lines of a compiled module, read without importing the app."""
    values = {}
    exec(marshal.loads(code_bytes), {'__builtins__': {}, '__name__': 'spindle._build'}, values)
    return {k: v for k, v in values.items() if isinstance(v, str) and not k.startswith('__')}


def program_facts(exe: Path) -> dict:
    """Architecture, version strings and the embedded manifest's heap type of a Windows program."""
    import pefile
    pe = pefile.PE(str(exe), fast_load=True)
    try:
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
        strings, heap = {}, ''
        for group in getattr(pe, 'FileInfo', None) or []:
            for info in group:
                for table in getattr(info, 'StringTable', []):
                    strings.update({k.decode(): v.decode() for k, v in table.entries.items()})
        for kind in getattr(getattr(pe, 'DIRECTORY_ENTRY_RESOURCE', None), 'entries', []):
            if kind.id != pefile.RESOURCE_TYPE['RT_MANIFEST']:
                continue
            leaf = kind.directory.entries[0].directory.entries[0].data.struct
            root = ET.fromstring(pe.get_data(leaf.OffsetToData, leaf.Size))
            found = root.find('.//{http://schemas.microsoft.com/SMI/2020/WindowsSettings}heapType')
            heap = (found.text or '').strip() if found is not None else ''
        return {'machine': pe.FILE_HEADER.Machine, 'strings': strings, 'heap': heap}
    finally:
        pe.close()


# ----------------------------------------------------------------------------- the whole package

def inspect_tree(app: Path, *, version: str, sha: str, source_modules, assets=(), private_folders=()) -> dict:
    """Every check on a finished tree. Returns what was found; raises PackageProblem with all the
    problems at once."""
    problems, files = [], relative_files(app)
    problems += missing_files(files, assets)
    problems += [f'forbidden file: {n}' for n in forbidden_files(files)]
    if not (app / 'Spindle.exe').is_file():
        raise PackageProblem(problems)
    scripts, modules = read_program(app / 'Spindle.exe')
    problems += [f'missing module: {m}' for m in sorted({*source_modules, *REQUIRED_MODULES} - set(modules))]
    problems += [f'forbidden module: {m}' for m in forbidden_modules([*modules, *scripts])]
    extra = {m for m in modules if m == 'spindle' or m.startswith('spindle.')} - {*source_modules, 'spindle._build'}
    problems += [f'module not in the commit: {m}' for m in sorted(extra)]
    baked = constants(modules['spindle._build']) if 'spindle._build' in modules else {}
    if baked != {'BUILD_SHA': sha, 'VERSION': version}:
        problems.append('the packaged build file does not name this version and commit')
    facts = program_facts(app / 'Spindle.exe')
    if facts['machine'] != AMD64:
        problems.append('Spindle.exe is not an x64 program')
    if facts['heap'] != 'SegmentHeap':
        problems.append('Spindle.exe does not ask Windows for the segment heap')
    if facts['strings'].get('FileVersion') != version or facts['strings'].get('Comments') != f'Build {sha}':
        problems.append("Spindle.exe's version information does not name this version and commit")

    needles = personal_needles(private_folders)
    contents = [(n, (app / n).read_bytes()) for n in files]
    contents += [(f'Spindle.exe:{n}', data) for n, data in (*scripts.items(), *modules.items())]
    library = next((data for n, data in contents if n == '_internal/base_library.zip'), None)
    if library:
        with zipfile.ZipFile(io.BytesIO(library)) as archive:
            contents += [(f'_internal/base_library.zip:{n}', archive.read(n)) for n in archive.namelist()]
    for name, data in contents:
        problems += [f'personal path in {name}: {hit}' for hit in personal_paths(data, needles)]
        ours = name.startswith(('Spindle.exe:spindle', 'Spindle.exe:app', '_internal/spindle/'))
        if ours or ':' not in name and Path(name).suffix.lower() in TEXT_SUFFIXES:
            if credential_hits(data.decode('utf-8', 'replace')):
                problems.append(f'looks like a credential: {name}')
    if problems:
        raise PackageProblem(problems)
    return {'modules': sorted(modules), 'scripts': sorted(scripts), 'version_info': facts['strings'],
            'heap_type': facts['heap'], 'build_file': baked, 'files': len(files),
            'searched_for_private_data': len(contents)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Compare a Spindle folder or zip with the manifest of its build.')
    ap.add_argument('target', type=Path)
    ap.add_argument('--manifest', type=Path, required=True)
    args = ap.parse_args(argv)
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    if not manifest['files']:
        ap.error('this manifest lists no files, so nothing would be compared')
    installed = {'unins000.exe', 'unins000.dat', 'unins000.msg'}         # Setup's own uninstaller
    found = hash_zip(args.target) if args.target.is_file() else hash_tree(args.target)
    problems = compare(found, manifest, allow=() if args.target.is_file() else installed)
    print('\n'.join(problems) or f'{len(manifest["files"])} files, all as built')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
