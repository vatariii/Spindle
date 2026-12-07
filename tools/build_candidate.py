"""Build a local Spindle candidate (one-folder PyInstaller build) into a NEW folder.

    python tools/build_candidate.py OUT_FOLDER --version 0.7.0 [--work DIR]

Embeds the Spindle icon, Windows version information and tools/spindle.manifest.xml
(which asks Windows for the segment heap), and bundles Qt Multimedia, OpenGL widgets
and networking. Refuses to write into an existing folder, so an earlier candidate or
an installed build is never overwritten.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = ['keyring.backends.Windows', 'PySide6.QtMultimedia', 'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets',
          'PySide6.QtNetwork']
COLLECT = [('--collect-submodules', 'winsdk'), ('--collect-all', 'uiautomation'),
           ('--collect-submodules', 'comtypes'), ('--collect-submodules', 'spindle')]
# Never packaged: the synthetic provider used by tests and developer tools. (The separate
# experimental harness lives outside spindle/ and is never collected in the first place.)
EXCLUDE = ['spindle.providers.fake']


def version_file(version: str, path: Path):
    label = f'{version} (release candidate, not published)' if 'rc' in version else version
    match = re.match(r'(\d+)\.(\d+)\.(\d+)(?:rc(\d+))?', version)
    parts = tuple(int(x or 0) for x in match.groups())
    path.write_text(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Vatari'), StringStruct('FileDescription', 'Spindle'),
      StringStruct('FileVersion', '{version}'), StringStruct('InternalName', 'Spindle'),
      StringStruct('OriginalFilename', 'Spindle.exe'), StringStruct('ProductName', 'Spindle'),
      StringStruct('ProductVersion', '{label}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
''', encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--version', required=True)
    ap.add_argument('--work', default='')
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists():
        sys.exit(f'{out} already exists: not overwriting an existing build.')
    work = Path(args.work or tempfile.mkdtemp(prefix='spindle-build-'))
    work.mkdir(parents=True, exist_ok=True)
    version_file(args.version, work / 'version.txt')
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--windowed',
           '--name', 'Spindle', '--icon', str(ROOT / 'spindle' / 'assets' / 'brand' / 'spindle.ico'),
           '--version-file', str(work / 'version.txt'),
           '--manifest', str(ROOT / 'tools' / 'spindle.manifest.xml'),
           '--add-data', f'{ROOT / "spindle" / "assets"};spindle/assets',
           '--distpath', str(work / 'dist'), '--workpath', str(work / 'work'), '--specpath', str(work)]
    for name in HIDDEN:
        cmd += ['--hidden-import', name]
    for flag, name in COLLECT:
        cmd += [flag, name]
    for name in EXCLUDE:
        cmd += ['--exclude-module', name]
    cmd.append(str(ROOT / 'app.py'))
    with (work / 'build.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    if result.returncode:
        sys.exit(f'PyInstaller failed ({result.returncode}); see {work / "build.log"}')
    shutil.copytree(work / 'dist' / 'Spindle', out)
    shutil.copyfile(ROOT / 'NOTICE.md', out / 'NOTICE.md')
    print(f'built {out}')


if __name__ == '__main__':
    main()
