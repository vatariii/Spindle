"""tools/stage2_dpi.py (D-07): a labelled capture shows the whole grabbed window at its own pixels.

A grab of a window on a scaled display carries its device pixel ratio. The image it is copied onto
counts physical pixels, so the two must be drawn in one coordinate space: otherwise the window lands
shrunk in the top left corner. Known corner markers show where the grab really went.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from tools import stage2_dpi

SCALES = (1, 1.25, 1.5, 2)
LOGICAL = (400, 240)
MARK = 10                                   # a corner marker's side, in logical pixels
CORNERS = {'top left': '#ff0000', 'top right': '#00ff00', 'bottom left': '#0000ff', 'bottom right': '#ffff00'}
FIELD, BAND = QColor('#808080'), QColor(20, 19, 24)
LABEL = ('SYNTHETIC offscreen render, simulated scale {} | 400x240 logical | sample-400x240-now')


def marker_places(width, height, side):
    return {'top left': QRect(0, 0, side, side), 'top right': QRect(width - side, 0, side, side),
            'bottom left': QRect(0, height - side, side, side),
            'bottom right': QRect(width - side, height - side, side, side)}


def grab(scale, logical=LOGICAL):
    """What QWidget.grab() gives on a display at ``scale``: physical pixels, tagged with the ratio."""
    width, height = round(logical[0] * scale), round(logical[1] * scale)
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(FIELD)
    p = QPainter(image)
    for corner, place in marker_places(width, height, round(MARK * scale)).items():
        p.fillRect(place, QColor(CORNERS[corner]))
    # Single-pixel lines: any resampling at all would blur them.
    for x in range(width // 2, width // 2 + 20, 2):
        p.fillRect(x, height // 2, 1, 10, QColor('#ffffff'))
    p.end()
    image.setDevicePixelRatio(scale)
    return image


def ink_bounds(image, area, background):
    """The rectangle in ``area`` that holds every pixel clearly different from ``background``."""
    xs, ys = [], []
    for y in range(area.top(), area.bottom() + 1):
        for x in range(area.left(), area.right() + 1):
            c = image.pixelColor(x, y)
            if (abs(c.red() - background.red()) + abs(c.green() - background.green())
                    + abs(c.blue() - background.blue())) > 60:
                xs.append(x)
                ys.append(y)
    assert xs, 'nothing is drawn there'
    return QRect(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def flat(image):
    """The same pixels without the ratio, to compare with."""
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(1)
    return image


@pytest.mark.parametrize('scale', SCALES)
def test_all_four_corners_of_the_grab_are_where_they_belong(qapp, scale):
    raw = grab(scale)
    width, height = raw.width(), raw.height()
    out = stage2_dpi._label(raw, LABEL.format(scale))
    side = round(MARK * scale)
    assert out.width() == width and out.height() > height
    for corner, place in marker_places(width, height, side).items():
        for point in (place.topLeft(), place.topRight(), place.bottomLeft(), place.bottomRight(), place.center()):
            assert out.pixelColor(point).name() == CORNERS[corner], (corner, point)
    # The markers are exactly their size: just inside each one is the plain field.
    assert out.pixelColor(side, side).name() == FIELD.name()
    assert out.pixelColor(width - side - 1, height - side - 1).name() == FIELD.name()
    assert flat(out).copy(0, 0, width, height) == flat(raw)              # every pixel, unscaled
    assert raw.devicePixelRatio() == scale and out.devicePixelRatio() == 1


@pytest.mark.parametrize('scale', SCALES)
@pytest.mark.parametrize('logical', (LOGICAL, (200, 60)), ids=('page', 'micro'))
def test_the_label_is_whole_and_outside_the_grab(qapp, scale, logical):
    raw = grab(scale, logical)
    out = stage2_dpi._label(raw, LABEL.format(scale))
    band = QRect(0, raw.height(), out.width(), out.height() - raw.height())
    ink = ink_bounds(out, band, BAND)
    margin = int(8 * scale)
    assert ink.left() >= margin - 1 and ink.right() <= out.width() - margin
    assert ink.top() > band.top() and ink.bottom() < band.bottom()       # no line cut off above or below
    assert ink.height() >= 8 * scale                                     # readable: it grows with the scale
    assert out.pixelColor(0, raw.height()) == BAND                       # the band starts right under the grab


def test_a_shrunk_or_shifted_grab_is_noticed_before_saving(qapp):
    raw = grab(1.5)
    out = stage2_dpi._label(raw, 'SYNTHETIC')
    assert stage2_dpi._shows_whole_grab(out, raw)
    shrunk = QImage(out)
    p = QPainter(shrunk)
    p.fillRect(0, 0, raw.width(), raw.height(), BAND)
    p.drawImage(0, 0, raw)                              # as it was drawn before: 1/ratio of the size
    p.end()
    assert not stage2_dpi._shows_whole_grab(shrunk, raw)


def test_a_2x_run_must_hold_every_page_and_compact_window_at_twice_its_size():
    def entry(name, logical, physical=None, scale=2.0):
        return {'file': f'{name}@{scale:g}x.png', 'scale': scale, 'logical': list(logical),
                'physical': list(physical or (2 * logical[0], 2 * logical[1]))}
    pages = [f'sample-1100x700-{page}' for page in (*stage2_dpi.PAGES, 'listen')]
    entries = [entry(name, (1100, 700)) for name in pages] + [entry('sample-mini', (380, 164))]
    assert stage2_dpi.missing_at_2x(entries, [(1100, 700)], ['sample']) == ['sample-micro@2x.png']
    entries.append(entry('sample-micro', (320, 64)))
    assert stage2_dpi.missing_at_2x(entries, [(1100, 700)], ['sample']) == []
    entries[0]['physical'] = [1100, 700]                # there, but not at 2x
    assert stage2_dpi.missing_at_2x(entries, [(1100, 700)], ['sample']) == ['sample-1100x700-now@2x.png']


def test_a_see_through_corner_shows_the_backing_and_is_kept_in_the_raw_grab(qapp):
    raw = QImage(200, 100, QImage.Format.Format_ARGB32_Premultiplied)
    raw.fill(Qt.GlobalColor.transparent)
    p = QPainter(raw)
    p.fillRect(10, 10, 180, 80, QColor('#ff0000'))
    p.end()
    raw.setDevicePixelRatio(2)
    out = stage2_dpi._label(raw, 'SYNTHETIC')
    assert out.pixelColor(2, 2) == BAND and out.pixelColor(189, 89).name() == '#ff0000'
    assert raw.pixelColor(2, 2).alpha() == 0


GRAB_A_WIDGET = '''
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget
sys.path.insert(0, sys.argv[1])
from tools import stage2_dpi

class Marked(QWidget):
    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#808080'))
        w, h = self.width(), self.height()
        for x, y, colour in ((0, 0, '#ff0000'), (w - 12, 0, '#00ff00'), (0, h - 12, '#0000ff'),
                             (w - 12, h - 12, '#ffff00')):
            p.fillRect(x, y, 12, 12, QColor(colour))

app = QApplication([])
widget = Marked()
widget.resize(400, 240)
raw = widget.grab().toImage()
out = stage2_dpi._label(raw, 'SYNTHETIC offscreen render')
w, h = raw.width(), raw.height()
print(raw.devicePixelRatio(), w, h, *(out.pixelColor(x, y).name() for x, y in
      ((3, 3), (w - 4, 3), (3, h - 4), (w - 4, h - 4), (w // 2, h // 2))))
'''


@pytest.mark.parametrize('scale', SCALES)
def test_a_real_widget_grab_at_each_simulated_scale_fills_the_capture(scale):
    """The scale is read once, when Qt starts, so each one needs its own process (as the tool does)."""
    env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_QPA_PLATFORM='offscreen')
    root = str(Path(stage2_dpi.__file__).resolve().parents[1])
    done = subprocess.run([sys.executable, '-c', GRAB_A_WIDGET, root], env=env, capture_output=True, text=True,
                          timeout=60, check=True)
    ratio, width, height, *colours = done.stdout.split()
    assert float(ratio) == scale and (int(width), int(height)) == (400 * scale, 240 * scale)
    assert colours == [*CORNERS.values(), '#808080']
