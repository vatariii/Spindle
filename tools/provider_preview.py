"""Spindle's desktop UI over a simulated provider, for developers.

    python tools/provider_preview.py                  # throwaway profile, removed on exit
    python tools/provider_preview.py --keep DIR       # keep the profile in DIR (marked as a preview)
    python tools/provider_preview.py --clean DIR      # delete a kept preview profile
    python tools/provider_preview.py --scenario held  # start in a scenario (see --list)

The real Spindle window, Listen, Mini and Micro run on top of a simulated Apple Music and a
synthetic append-only provider, with invented songs and locally drawn covers. Nothing reaches the
network, Twitch, Apple Music or any music service, and the real Spindle profile is never read or
written: LOCALAPPDATA points at a throwaway folder before anything from Spindle is imported.

This is the only way to turn on another provider. A normal run of Spindle (app.py, the packaged
build) is Apple Music only, and this tool refuses to run in a packaged build.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

MARKER = 'PREVIEW_PROFILE.txt'
MARKER_TEXT = ('This folder is a throwaway profile of the Spindle development preview '
               '(tools/provider_preview.py). It holds invented requests only and is safe to delete.\n')
ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent


def refuse_if_frozen() -> None:
    if getattr(sys, 'frozen', False):
        raise SystemExit('The development preview never runs in a packaged build.')


def is_preview_profile(folder: Path) -> bool:
    return (Path(folder) / MARKER).is_file()


def clean(folder: Path) -> str:
    """Delete a kept preview profile, and only one: the folder must carry the preview marker."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        return f'Nothing to clean: {folder} does not exist.'
    if not is_preview_profile(folder):
        raise SystemExit(f'Refusing to delete {folder}: it has no {MARKER}, so it is not a preview profile.')
    shutil.rmtree(folder)
    return f'Deleted preview profile {folder}.'


def prepare_profile(keep: str | None) -> tuple[Path, bool]:
    """The profile folder and whether to keep it. A kept folder must be new, empty or an earlier
    preview profile, so a real profile (or anything else) is never used."""
    if keep:
        folder = Path(keep).resolve()
        if folder.exists() and any(folder.iterdir()) and not is_preview_profile(folder):
            raise SystemExit(f'Refusing to use {folder}: it is not empty and has no {MARKER}.')
        folder.mkdir(parents=True, exist_ok=True)
        (folder / MARKER).write_text(MARKER_TEXT, encoding='utf-8')
        return folder, True
    return Path(tempfile.mkdtemp(prefix='spindle-preview-')), False


def point_profile_at(folder: Path) -> None:
    """Every Spindle path comes from LOCALAPPDATA: set it before Spindle is imported."""
    if any(name == 'spindle' or name.startswith('spindle.') for name in sys.modules):
        raise RuntimeError('Spindle was imported before the preview profile was set.')
    os.environ['LOCALAPPDATA'] = str(folder)
    for path in (str(ROOT), str(TOOLS)):
        if path not in sys.path:
            sys.path.insert(0, path)


def parse(argv=None):
    parser = argparse.ArgumentParser(description='Spindle desktop UI over a simulated provider (developers only).')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--keep', metavar='DIR', help='keep the preview profile in DIR')
    group.add_argument('--clean', metavar='DIR', help='delete a kept preview profile and exit')
    parser.add_argument('--scenario', default='first_launch', help='scenario to start in')
    parser.add_argument('--list', action='store_true', help='list the scenarios and exit')
    return parser.parse_args(argv)


def main(argv=None) -> int:
    refuse_if_frozen()
    args = parse(argv)
    if args.clean:
        print(clean(Path(args.clean)))
        return 0
    folder, keep = prepare_profile(args.keep)
    point_profile_at(folder)
    try:
        from PySide6.QtWidgets import QApplication
        import preview_sim as sim
        if args.list:
            for key, (title, desc) in sim.SCENARIOS.items():
                print(f'{key:14} {title}: {desc}')
            return 0
        if args.scenario not in sim.SCENARIOS:
            raise SystemExit(f'Unknown scenario {args.scenario!r}. Use --list.')
        from spindle.gui import brand, fonts
        app = QApplication.instance() or QApplication(sys.argv[:1])
        app.setApplicationName('Spindle preview')
        app.setStyle('Fusion')                       # the same look as the app (spindle.ui.launch)
        fonts.load_fonts()
        app.setFont(fonts.font('body'))
        app.setWindowIcon(brand.app_icon())
        import preview_panel
        world = sim.build_preview(folder, start_services=True)
        panel = preview_panel.PreviewPanel(world)
        world.window.show()
        geometry = world.window.frameGeometry()
        panel.move(geometry.right() + 12, geometry.top())
        panel.show()
        panel.apply(args.scenario)
        code = app.exec()
        sim.shutdown(world)
        return code
    finally:
        if not keep:
            if 'preview_sim' in sys.modules:
                removed = sys.modules['preview_sim'].remove_profile(folder)
            else:
                shutil.rmtree(folder, ignore_errors=True)
                removed = not folder.exists()
            if not removed:
                print(f'Could not delete the preview profile {folder}; delete it by hand.', file=sys.stderr)


if __name__ == '__main__':
    sys.exit(main())
