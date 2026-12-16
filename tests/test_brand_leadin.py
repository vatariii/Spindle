"""The approved Lead-in identity: geometry, icons, wordmark and notices."""
import os
import struct
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'spindle' / 'assets' / 'brand'


def test_version_is_the_release_candidate():
    from spindle import __version__
    assert __version__ == '1.0.0.dev1'


def test_mark_and_small_master_stay_on_the_96_unit_grid(qapp):
    from spindle.gui import brand, brand_paths as P
    for d in (P.MARK_WAITING, P.MARK_PLAYING, P.SMALL_WAITING, P.SMALL_PLAYING):
        box = brand.path_from_svg(d).boundingRect()
        assert box.width() > 10 and box.height() > 40
        assert 7.5 <= box.left() and box.right() <= 88.5 and 7.5 <= box.top() and box.bottom() <= 88.5


def test_the_playing_record_keeps_its_centre_and_the_gap_stays_open(qapp):
    from PySide6.QtCore import QPointF
    from spindle.gui import brand, brand_paths as P
    playing = brand.path_from_svg(P.MARK_PLAYING)
    waiting = brand.path_from_svg(P.MARK_WAITING)
    assert not playing.contains(QPointF(57.14, 48))          # the centre hole
    assert playing.contains(QPointF(57.14, 30))
    assert not playing.intersects(waiting)                   # the shared gap


def test_paint_modes_use_the_approved_palette(qapp):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from spindle.gui import brand
    img = QImage(96, 96, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    brand.paint_mark(p, QRectF(0, 0, 96, 96), 'gradient', pixels=96)
    p.end()
    assert img.pixelColor(70, 48).name() == '#e0ae8d'      # playing record, copper
    assert img.pixelColor(14, 48).name() == '#f4efe6'      # waiting request, ivory
    assert img.pixelColor(57, 48).alpha() == 0             # centre stays open


def test_app_icon_uses_the_pixel_fitted_assets(qapp):
    from PySide6.QtGui import QImage
    from spindle.gui import brand
    for size in (16, 20, 24, 32):
        shipped = QImage(str(ASSETS / f'icon-{size}.png')).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        assert brand.icon_image(size) == shipped
    assert len(brand.app_icon().availableSizes()) == len(brand.ICON_SIZES)


def test_windows_icon_holds_every_size_once():
    data = (ASSETS / 'spindle.ico').read_bytes()
    _, kind, count = struct.unpack('<HHH', data[:6])
    sizes = [data[6 + 16 * i] or 256 for i in range(count)]
    assert kind == 1 and sizes == [16, 20, 24, 32, 40, 48, 64, 128, 256]


def test_no_font_files_are_bundled_and_notices_name_the_wordmark_source():
    assert not list((ROOT / 'spindle' / 'assets').rglob('*.otf'))
    assert not list((ROOT / 'spindle' / 'assets').rglob('*.ttf'))
    notice = (ROOT / 'NOTICE.md').read_text(encoding='utf-8')
    assert 'Crimson Text' in notice and 'No trademark search' in notice


def test_old_identity_assets_are_gone():
    for svg in ASSETS.glob('*.svg'):
        text = svg.read_text(encoding='utf-8').lower()
        assert '#b9a5f0' not in text and '#f5b78e' not in text      # the retired apricot and lavender


def test_about_dialog_shows_the_outlined_wordmark(qapp):
    from PySide6.QtWidgets import QLabel
    from spindle.gui.dialogs import AboutDialog, WordmarkLabel
    dialog = AboutDialog()
    assert dialog.findChildren(WordmarkLabel)
    texts = ' '.join(label.text() for label in dialog.findChildren(QLabel))
    from spindle import __version__
    assert 'Crimson Text' in texts and f'version {__version__}' in texts and 'Inter Display' not in texts
    dialog.deleteLater()
