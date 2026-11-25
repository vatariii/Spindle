"""Export the Spindle brand: vector masters, PNG sizes and the Windows icon.

Run from the repository root: python tools/make_brand.py
Writes spindle/assets/brand/. The wordmark uses Inter Display SemiBold
(SIL Open Font License 1.1), converted to outlines.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QPainterPath  # noqa: E402

from spindle.gui import brand  # noqa: E402

OUT = ROOT / 'spindle' / 'assets' / 'brand'
FONT = ROOT / 'spindle' / 'assets' / 'fonts' / 'InterDisplay-SemiBold.otf'

GRADIENT_DEFS = ('<defs><linearGradient id="g" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">'
                 '<stop offset="0" stop-color="#f5b78e"/><stop offset="1" stop-color="#b9a5f0"/></linearGradient></defs>')


def mark_svg(fill='url(#g)', rings=True, stroke=3.2, defs=GRADIENT_DEFS):
    ring = (f'<circle cx="24" cy="24" r="12.6" fill="none" stroke="{fill}" stroke-opacity=".28" stroke-width="1.1"/>'
            if rings else '')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" width="48" height="48">{defs}{ring}'
            f'<path d="{brand.svg_thread_d()}" fill="none" stroke="{fill}" stroke-width="{stroke}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
            f'<circle cx="24" cy="24" r="{brand.BEAD}" fill="{fill}"/></svg>')


def tile_svg():
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" width="256" height="256"><defs>'
            '<linearGradient id="t" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1d1629"/>'
            '<stop offset="1" stop-color="#0e0b15"/></linearGradient>'
            '<radialGradient id="a" cx=".22" cy=".18" r=".7"><stop offset="0" stop-color="#f5b78e" stop-opacity=".3"/>'
            '<stop offset="1" stop-color="#f5b78e" stop-opacity="0"/></radialGradient>'
            '<radialGradient id="l" cx=".85" cy=".9" r=".7"><stop offset="0" stop-color="#b9a5f0" stop-opacity=".34"/>'
            '<stop offset="1" stop-color="#b9a5f0" stop-opacity="0"/></radialGradient>'
            '<linearGradient id="g" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">'
            '<stop offset="0" stop-color="#f5b78e"/><stop offset="1" stop-color="#b9a5f0"/></linearGradient></defs>'
            '<rect width="48" height="48" rx="11" fill="url(#t)"/><rect width="48" height="48" rx="11" fill="url(#a)"/>'
            '<rect width="48" height="48" rx="11" fill="url(#l)"/>'
            '<g transform="translate(7.68 7.68) scale(.68)">'
            f'<circle cx="24" cy="24" r="12.6" fill="none" stroke="url(#g)" stroke-opacity=".28" stroke-width="1.1"/>'
            f'<path d="{brand.svg_thread_d()}" fill="none" stroke="url(#g)" stroke-width="3.2" stroke-linecap="round"/>'
            f'<circle cx="24" cy="24" r="{brand.BEAD}" fill="url(#g)"/></g></svg>')


def path_to_svg(path: QPainterPath) -> str:
    out = []
    i = 0
    n = path.elementCount()
    while i < n:
        e = path.elementAt(i)
        if e.type == QPainterPath.ElementType.MoveToElement:
            out.append(f'M{e.x:.2f} {e.y:.2f}')
            i += 1
        elif e.type == QPainterPath.ElementType.LineToElement:
            out.append(f'L{e.x:.2f} {e.y:.2f}')
            i += 1
        elif e.type == QPainterPath.ElementType.CurveToElement:
            c1, c2, end = path.elementAt(i), path.elementAt(i + 1), path.elementAt(i + 2)
            out.append(f'C{c1.x:.2f} {c1.y:.2f} {c2.x:.2f} {c2.y:.2f} {end.x:.2f} {end.y:.2f}')
            i += 3
        else:
            i += 1
    return ' '.join(out) + 'Z'


def wordmark_svg(text_fill='#f4eee8', mark_fill='url(#g)'):
    families = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONT)))
    font = QFont(families[0] if families else 'Segoe UI', 64)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -1.2)
    text = QPainterPath()
    text.addText(0, 0, font, 'Spindle')
    box = text.boundingRect()
    scale = 34 / box.height()
    x0 = 58
    d = path_to_svg(text.translated(-box.left(), -box.top()))
    width = x0 + box.width() * scale + 4
    mark = (f'<g><path d="{brand.svg_thread_d()}" fill="none" stroke="{mark_fill}" stroke-width="3.2" '
            f'stroke-linecap="round"/><circle cx="24" cy="24" r="{brand.BEAD}" fill="{mark_fill}"/></g>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.1f} 48" width="{width * 4:.0f}" height="192">'
            f'{GRADIENT_DEFS if mark_fill.startswith("url") else ""}{mark}'
            f'<path transform="translate({x0} {7 + (34 - box.height() * scale) / 2:.2f}) scale({scale:.4f})" '
            f'd="{d}" fill="{text_fill}"/></svg>')


def main():
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'spindle-mark.svg').write_text(mark_svg(), encoding='utf-8')
    (OUT / 'spindle-mark-white.svg').write_text(mark_svg('#f6f1ea', defs=''), encoding='utf-8')
    (OUT / 'spindle-mark-obsidian.svg').write_text(mark_svg('#15111d', defs=''), encoding='utf-8')
    (OUT / 'spindle-mark-small.svg').write_text(mark_svg(rings=False, stroke=4.6), encoding='utf-8')
    deep = GRADIENT_DEFS.replace('#f5b78e', '#d27c4f').replace('#b9a5f0', '#7d63cf')
    (OUT / 'spindle-mark-light.svg').write_text(mark_svg(defs=deep), encoding='utf-8')
    (OUT / 'spindle-app-icon.svg').write_text(tile_svg(), encoding='utf-8')
    (OUT / 'spindle-wordmark-dark.svg').write_text(wordmark_svg('#f4eee8'), encoding='utf-8')
    (OUT / 'spindle-wordmark-light.svg').write_text(wordmark_svg('#15111d'), encoding='utf-8')
    (OUT / 'spindle-wordmark-mono-white.svg').write_text(wordmark_svg('#f6f1ea', '#f6f1ea'), encoding='utf-8')
    for size in brand.ICON_SIZES:
        brand.icon_image(size).save(str(OUT / f'icon-{size}.png'))
    images = [brand.icon_image(s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
    # Windows icon: write each size, then combine into one .ico.
    ico = OUT / 'spindle.ico'
    write_ico(ico, images)
    # A preview sheet: the mark at small sizes on dark and light grounds.
    sheet = QImage(560, 180, QImage.Format.Format_ARGB32_Premultiplied)
    sheet.fill(QColor('#0d0b12'))
    p = QPainter(sheet)
    p.fillRect(280, 0, 280, 180, QColor('#f4efe8'))
    x = 16
    for size in (16, 24, 32, 48, 64):
        p.drawImage(x, 20, brand.icon_image(size))
        x += size + 14
    x = 16
    for size in (16, 24, 32, 48, 64):
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        q = QPainter(img)
        brand.paint_mark(q, QRectF(0, 0, size, size), 'white', pixels=size)
        q.end()
        p.drawImage(x, 100, img)
        x += size + 14
    x = 296
    for size in (16, 24, 32, 48, 64):
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        q = QPainter(img)
        brand.paint_mark(q, QRectF(0, 0, size, size), 'obsidian' if size < 48 else 'gradient-light', pixels=size)
        q.end()
        p.drawImage(x, 60, img)
        x += size + 14
    p.end()
    sheet.save(str(OUT / 'preview-sizes.png'))
    big = QImage(512, 512, QImage.Format.Format_ARGB32_Premultiplied)
    big.fill(Qt.GlobalColor.transparent)
    p = QPainter(big)
    brand.paint_tile(p, QRectF(0, 0, 512, 512))
    brand.paint_mark(p, QRectF(82, 82, 348, 348), pixels=512)
    p.end()
    big.save(str(OUT / 'icon-512.png'))
    print('brand written to', OUT)


def write_ico(path: Path, images):
    """Write a multi-size .ico with PNG-compressed entries (supported since Windows Vista)."""
    import struct
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    blobs = []
    for image in images:
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, 'PNG')
        blobs.append((image.width(), bytes(data)))
    header = struct.pack('<HHH', 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b''
    for width, blob in blobs:
        dim = 0 if width >= 256 else width
        entries += struct.pack('<BBBBHHII', dim, dim, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(header + entries + b''.join(b for _, b in blobs))


if __name__ == '__main__':
    main()
