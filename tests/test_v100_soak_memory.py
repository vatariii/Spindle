"""1.0.0 four-hour run, memory: the large background in fewer bytes, no Channel Points rows nobody can see,
one short set of SQL texts for the points of a list, and no list of looked-up requests that only grows.

Offscreen, in a throwaway profile. Nothing reaches the network, Twitch or Windows Credential Manager.
"""
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage, QRegion
from PySide6.QtWidgets import QWidget

from spindle.gui import theme
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)

RGB888 = QImage.Format.Format_RGB888


# ------------------------------------------------------------------ the background

def album(n):
    return theme.extract([(255 - 40 * n, 30 * n, 200)] * 500 + [(20 * n, 200 - 50 * n, 60)] * 500)


def drawn(field):
    dpr = field.devicePixelRatioF()
    image = QImage(field.size() * dpr, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(dpr)
    field.render(image, QPoint(), QRegion(), QWidget.RenderFlag(0))
    return image


def test_the_backgrounds_of_a_fade_take_three_bytes_a_pixel(qapp, window):  # noqa: F811
    """Each is as large as its window, and a fade keeps two of them in every window that is open."""
    window.open_listen()
    pump(qapp, 0.3)
    fields = (window.field, window.listen_window.field)
    for n in (1, 2):                                    # the second one fades from the first
        window.atmosphere.set_album(None, album(n))
    for field in fields:
        assert field._gpu is None
        for image in (field._static, field._previous_static):
            assert image.format() == RGB888
            assert image.sizeInBytes() <= (image.width() * 3 + 3) * image.height()


@pytest.mark.parametrize('mode', ['cinematic', 'fluid', 'static', 'subtle', 'off'])
@pytest.mark.parametrize('surface', ['dashboard', 'listen', 'mini', 'micro'])
def test_the_smaller_background_draws_the_same_pixels(qapp, window, monkeypatch, mode, surface):  # noqa: F811
    from spindle.gui.atmosphere import Field
    made, real = [], Field._composite

    def composite(self, frame, overlay):
        image = real(self, frame, overlay)
        made.append((self, QImage(image)))              # as it was kept before: 32 bits a pixel
        return image
    monkeypatch.setattr(Field, '_composite', composite)
    if surface != 'dashboard':
        getattr(window, f'open_{surface}')()
    field = (window if surface == 'dashboard' else getattr(window, f'{surface}_window')).field
    monkeypatch.setattr(window.atmosphere, 'mode', lambda _surface: mode)
    pump(qapp, 0.2)
    for n in (1, 2):
        window.atmosphere.set_album(None, album(n))
    small = field._previous_static, field._static
    large = [image for owner, image in made if owner is field][-2:]
    assert [i.format() for i in small] == [RGB888] * 2 and [i.format() for i in large] != [RGB888] * 2
    assert all(set(bytes(image.constBits())[3::4]) == {255} for image in large)     # nothing shines through it
    assert large[0] != large[1]
    key = field._key
    for progress in (0.0, 0.07, 0.5, 0.93, 1.0):
        monkeypatch.setattr(window.atmosphere, 'progress', progress)
        for stretched in (False, True):                 # a new size is drawn stretched until it is built
            field._key = ((1, 1), *key[1:]) if stretched else key
            shown = []
            for field._previous_static, field._static in (large, small):
                shown.append(drawn(field))
            assert shown[0] == shown[1], (progress, stretched)
