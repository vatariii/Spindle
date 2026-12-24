"""What Qt would draw in its own colours is drawn in Spindle's: a chosen row of a plain list and chosen
text in a text box (Qt's is a bright blue with white words on it at 3.7:1), and a tick box (Qt's is a
white square while it is off, which reads as on)."""
import colorsys

import pytest
from PySide6.QtCore import QStringListModel
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QCheckBox, QListView, QListWidget, QPlainTextEdit, QVBoxLayout, QWidget

from spindle.gui import theme, widgets

QT_BLUE = (0x30, 0x8C, 0xC6)


def tokens(rgb=None):
    if rgb is None:
        return theme.tokens_for(theme.NEUTRAL)
    return theme.tokens_for(theme.extract([rgb] * 1200 + [tuple(min(255, v + 20) for v in rgb)] * 400))


def chosen(tk):
    return theme.over(tk.accent + (0.30,), tk.base)


def rgb_of(colour):
    return colour.red(), colour.green(), colour.blue()


def test_words_on_a_chosen_row_are_readable_with_any_cover():
    covers = [None] + [tuple(round(v * 255) for v in colorsys.hls_to_rgb(h / 360, light, s))
                       for h in range(0, 360, 30) for light in (0.1, 0.4, 0.7, 0.9) for s in (0.3, 1)]
    for rgb in covers:
        tk = tokens(rgb)
        assert theme.contrast(tk.text, chosen(tk)) >= 4.5, rgb
        assert chosen(tk) != tk.base, rgb                    # and the row can be told from the others


@pytest.mark.parametrize('kind', [QListView, QListWidget, QPlainTextEdit])
def test_lists_and_text_boxes_use_the_albums_colour(qapp, kind):
    tk, before, box = tokens((200, 90, 40)), qapp.styleSheet(), kind()
    try:
        qapp.setStyleSheet(widgets.stylesheet(tk))
        box.ensurePolished()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):    # with and without the keyboard
            assert rgb_of(box.palette().color(group, QPalette.ColorRole.Highlight)) == chosen(tk)
            assert rgb_of(box.palette().color(group, QPalette.ColorRole.HighlightedText)) == tk.text
    finally:
        qapp.setStyleSheet(before)
        box.deleteLater()


def test_a_chosen_row_is_drawn_without_qts_blue(qapp):
    tk, before, view = tokens((200, 90, 40)), qapp.styleSheet(), QListView()
    model = QStringListModel(['one', 'two', 'three'], view)
    try:
        qapp.setStyleSheet(widgets.stylesheet(tk))
        view.setModel(model)
        view.resize(300, 120)
        view.setCurrentIndex(model.index(1, 0))
        image = view.grab().toImage()
        seen = {rgb_of(image.pixelColor(x, y)) for x in range(0, 300, 3) for y in range(image.height())}
        assert QT_BLUE not in seen and chosen(tk) in seen
    finally:
        qapp.setStyleSheet(before)
        view.deleteLater()


def test_a_tick_box_is_empty_when_off_and_filled_when_on(qapp):
    """The confirmation in Local integrations is a tick box: off must not look like on."""
    tk, before, page = tokens((200, 90, 40)), qapp.styleSheet(), QWidget()
    box = QCheckBox('Confirmed')
    QVBoxLayout(page).addWidget(box)
    try:
        qapp.setStyleSheet(widgets.stylesheet(tk) + f'QWidget {{ background: {theme.css(tk.base)}; }}')
        page.resize(200, 60)
        middle = {}
        for on in (False, True):
            box.setChecked(on)
            image = box.grab().toImage()
            y = image.height() // 2
            line = [rgb_of(image.pixelColor(x, y)) for x in range(20)]
            left = next(x for x, c in enumerate(line) if c != tk.base)          # the outline
            middle[on] = line[left + 8]
            assert theme.contrast(line[left], tk.base) >= theme.CONTROL_CONTRAST
        assert middle == {False: tk.base, True: tk.accent}
    finally:
        qapp.setStyleSheet(before)
        page.deleteLater()


def test_a_row_is_as_tall_as_the_words_drawn_in_it(qapp):
    """Up next measured a status four pixels wider than it drew it: one that only just fitted took a
    second line the row had no room for."""
    from test_v100_responsive import lines_of
    from spindle.gui.atmosphere import Atmosphere
    from spindle.gui.thread import ThreadView
    atmosphere = Atmosphere('fluid', 'fluid')
    for compact in (False, True):
        view = ThreadView(lambda: atmosphere.tokens, compact=compact)
        view.resize(360, 300)
        view.show()
        view.set_views(lines_of(3))
        view.grab()
        kept = view.delegate._wrapped
        assert kept and all(len(widths) == 1 for _words, widths in kept.values()), kept
        view.close()
        view.deleteLater()
