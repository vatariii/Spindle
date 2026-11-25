"""Make a copy of the Python interpreter that runs on Windows' segment heap, for soak tests.

    python tools/segment_heap_python.py OUT_FOLDER

Spindle.exe asks Windows for the segment heap in its manifest (tools/spindle.manifest.xml).
A plain python.exe uses the older default heap, so tests run with it would not measure
memory the way the shipped app behaves. This copies the base interpreter (python.exe and
its DLLs) into OUT_FOLDER and adds the same heapType setting to the copy's manifest. The
original interpreter is not modified.

Run the copy with PYTHONHOME set to the base installation and SOAK_SITE set to the venv's
site-packages (tools/soak_run.py does this with --python).
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

HEAP = '<heapType xmlns="http://schemas.microsoft.com/SMI/2020/WindowsSettings">SegmentHeap</heapType>'


def main():
    out = Path(sys.argv[1])
    base = Path(sys._base_executable).parent
    out.mkdir(parents=True, exist_ok=True)
    for name in ('python.exe', 'python3.dll', f'python{sys.version_info.major}{sys.version_info.minor}.dll',
                 'vcruntime140.dll', 'vcruntime140_1.dll'):
        if (base / name).exists():
            shutil.copyfile(base / name, out / name)
    from PyInstaller.utils.win32 import winmanifest
    exe = out / 'python.exe'
    _lang, xml = winmanifest.read_manifest_from_executable(str(exe))
    text = xml.decode('utf-8')
    if HEAP not in text:
        anchor = '</windowsSettings>'
        if anchor not in text:
            sys.exit('The interpreter manifest has no windowsSettings section to extend.')
        text = text.replace(anchor, '  ' + HEAP + '\n    ' + anchor, 1)
        winmanifest.write_manifest_to_executable(str(exe), text.encode('utf-8'))
    print(f'{exe} (PYTHONHOME={base})')


if __name__ == '__main__':
    main()
