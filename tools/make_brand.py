"""Refresh Spindle's runtime brand assets from the Lead-in brand kit.

    python tools/make_brand.py PATH/TO/spindle-brand-kit

The brand kit (kept outside this repository) holds the canonical SVGs and
renders every raster from them, including the hand pixel-fitted 16 to 32 px
icons and the multi-resolution spindle.ico. This script copies the files the
app and the build need into spindle/assets/brand/ under their established
names, and regenerates spindle/gui/brand_paths.py from the canonical SVGs.
It needs no third-party packages.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'spindle' / 'assets' / 'brand'
PATHS = ROOT / 'spindle' / 'gui' / 'brand_paths.py'

COPIES = {
    'icons/spindle.ico': 'spindle.ico',
    'svg/spindle-app-tile.svg': 'spindle-app-icon.svg',
    'svg/spindle-mark-colour-dark.svg': 'spindle-mark.svg',
    'svg/spindle-mark-colour-light.svg': 'spindle-mark-light.svg',
    'svg/spindle-mark-ivory.svg': 'spindle-mark-white.svg',
    'svg/spindle-mark-obsidian.svg': 'spindle-mark-obsidian.svg',
    'svg/spindle-mark-small-colour-dark.svg': 'spindle-mark-small.svg',
    'svg/spindle-lockup-colour-dark.svg': 'spindle-wordmark-dark.svg',
    'svg/spindle-lockup-colour-light.svg': 'spindle-wordmark-light.svg',
    'svg/spindle-lockup-ivory.svg': 'spindle-wordmark-mono-white.svg',
    'guide/preview-sizes.png': 'preview-sizes.png',
}
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512)


def paths_of(svg: Path) -> list[str]:
    return re.findall(r'<path d="([^"]+)"', svg.read_text(encoding='utf-8'))


def literal(name: str, d: str) -> str:
    parts = [d[i:i + 96] for i in range(0, len(d), 96)]
    return f'{name} = (\n' + '\n'.join(f"    '{p}'" for p in parts) + '\n)\n'


def write_paths(kit: Path):
    svg = kit / 'svg'
    waiting, playing = paths_of(svg / 'spindle-mark-colour-dark.svg')
    s_waiting, s_playing = paths_of(svg / 'spindle-mark-small-colour-dark.svg')
    lockup = (svg / 'spindle-lockup-obsidian.svg').read_text(encoding='utf-8')
    viewbox = re.search(r'viewBox="([^"]+)"', lockup).group(1).split()
    word = paths_of(svg / 'spindle-lockup-obsidian.svg')[2]
    text = ('"""Path data for the approved Spindle Lead-in identity (brand kit v1.0).\n\n'
            'Generated from the canonical SVGs in spindle-brand-kit/svg by tools/make_brand.py;\n'
            'do not edit by hand. All marks sit on a 96-unit grid (y down). The lockup\'s\n'
            'wordmark is outlined lettering (customised from Crimson Text, SIL OFL 1.1);\n'
            'no font file is bundled.\n"""\n\n')
    text += literal('MARK_WAITING', waiting) + literal('MARK_PLAYING', playing)
    text += literal('SMALL_WAITING', s_waiting) + literal('SMALL_PLAYING', s_playing)
    text += f"LOCKUP_VIEWBOX = ({', '.join(viewbox)})\n" + literal('WORDMARK', word)
    PATHS.write_text(text, encoding='utf-8')


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    kit = Path(sys.argv[1])
    OUT.mkdir(parents=True, exist_ok=True)
    for src, dst in COPIES.items():
        shutil.copyfile(kit / src, OUT / dst)
    for size in ICON_SIZES:
        shutil.copyfile(kit / 'icons' / 'app' / f'spindle-app-{size}.png', OUT / f'icon-{size}.png')
    write_paths(kit)
    print(f'updated {OUT} and {PATHS}')


if __name__ == '__main__':
    main()
