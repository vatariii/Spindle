"""D-04: Windows contrast themes, light and dark, at runtime.

The pictures, the palettes and the checker are tools/contrast_check.py's. Its three checks run there
as programs, in their own processes: they draw every surface with real glyphs, which offscreen Qt
only has when it is told where the fonts are before it starts. What is asserted here in this process
needs no particular font. A rendering check with stand-in palettes: not a WCAG conformance claim.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

import contrast_check as check  # noqa: E402

# What GetSysColor answers under the contrast themes that come with Windows 11, and pairs an owner
# could make: one of them unreadable, and one whose selection is the window's own colour.
SYSTEM = {
    'desert': {'window': (255, 250, 239), 'text': (61, 61, 61), 'highlight': (144, 57, 9),
               'highlight_text': (255, 245, 227), 'hotlight': (28, 94, 117), 'gray': (103, 103, 103),
               'button': (255, 250, 239), 'button_text': (32, 32, 32)},
    'dusk': {'window': (45, 50, 54), 'text': (255, 255, 255), 'highlight': (161, 191, 222),
             'highlight_text': (33, 45, 59), 'hotlight': (112, 235, 222), 'gray': (166, 166, 166),
             'button': (45, 50, 54), 'button_text': (182, 246, 240)},
    'night sky': {'window': (0, 0, 0), 'text': (255, 255, 255), 'highlight': (214, 180, 253),
                  'highlight_text': (43, 43, 43), 'hotlight': (128, 128, 255), 'gray': (166, 166, 166),
                  'button': (0, 0, 0), 'button_text': (255, 238, 50)},
    'aquatic': {'window': (32, 32, 32), 'text': (255, 255, 255), 'highlight': (142, 227, 240),
                'highlight_text': (38, 59, 80), 'hotlight': (117, 233, 252), 'gray': (166, 166, 166),
                'button': (32, 32, 32), 'button_text': (255, 255, 255)},
    'unreadable selection': {'window': (255, 255, 255), 'text': (0, 0, 0), 'highlight': (200, 200, 200),
                             'highlight_text': (255, 255, 255), 'hotlight': (220, 220, 0), 'gray': (240, 240, 240),
                             'button': (0, 0, 120), 'button_text': (0, 0, 160)},
    'selection like the window': {'window': (0, 0, 0), 'text': (255, 255, 255), 'highlight': (20, 20, 20),
                                  'highlight_text': (255, 255, 255), 'hotlight': (0, 255, 255), 'gray': (0, 255, 0)},
}
SYSTEM.update(check.PALETTES)


# ------------------------------------------------------------------------------- the checker itself

def drawn(ink, ground, *, size=13, words='Requests open', width=260, height=60, line=False):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(*ground))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    if line:
        p.setPen(QPen(QColor(*ink), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(10.5, 10.5, width - 21, height - 21))
    else:       # strokes like a letter's: thin, slanted, softened at their edges
        p.setPen(QPen(QColor(*ink), size / 8))
        for n in range(len(words)):
            x = 12 + n * size * 0.7
            p.drawLine(QPointF(x, 40), QPointF(x + size * 0.3, 40 - size * 0.7))
            p.drawLine(QPointF(x + size * 0.3, 40 - size * 0.7), QPointF(x + size * 0.3, 40))
    p.end()
    return image


@pytest.mark.parametrize('ink, ground, passes', [
    ((0, 0, 0), (255, 255, 255), True), ((255, 255, 255), (0, 0, 0), True),
    ((110, 110, 110), (255, 255, 255), True),           # 5.1:1
    ((130, 130, 130), (255, 255, 255), False),          # 3.8:1: readable as a line, too weak as a word
    ((200, 200, 200), (255, 255, 255), False),
    ((255, 255, 255), (0, 90, 158), True), ((112, 160, 200), (0, 90, 158), False),
])
def test_the_checker_judges_words_by_their_strokes(qapp, ink, ground, passes):
    found = check.marks(drawn(ink, ground))
    assert found and all(m.ground == check.pixel(ground) for m in found)
    # Its reading is the colour of the stroke, not of the blended edge around it.
    want = check.contrast(check.pixel(ink), check.pixel(ground))
    assert max(m.ratio for m in found) == pytest.approx(want, rel=0.12)
    assert (check.failures(drawn(ink, ground)) == []) is passes


def test_the_checker_judges_lines_at_three_to_one(qapp):
    good = check.failures(drawn((140, 140, 140), (255, 255, 255), line=True))       # 3.4:1
    weak = check.failures(drawn((170, 170, 170), (255, 255, 255), line=True))       # 2.3:1
    assert good == [] and len(weak) == 1 and weak[0].line


def test_the_checker_measures_against_the_ground_that_is_really_there(qapp):
    """White words are fine on the page and lost on a pale chip lying on it: an average over the
    picture, or the page's colour, would not notice."""
    image = drawn((255, 255, 255), (0, 0, 0), width=300, height=140)
    p = QPainter(image)
    p.fillRect(150, 70, 140, 60, QColor(210, 210, 210))
    p.drawImage(QRectF(155, 80, 130, 40), drawn((255, 255, 255), (210, 210, 210), size=16, words='abcd'),
                QRectF(0, 20, 130, 40))
    p.end()
    weak = check.failures(image)
    assert weak and all(m.x >= 150 and m.y >= 70 and m.ground == check.pixel((210, 210, 210)) for m in weak)


def test_a_faint_icon_is_found_beside_a_strong_word(qapp):
    """They stand close enough to be read as one word: the word's strokes must not speak for the icon."""
    image = drawn((255, 255, 255), (55, 0, 110))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(0, 0, 0), 1.6))
    p.drawPolyline([QPointF(1, 36), QPointF(4, 39), QPointF(9, 32)])
    p.end()
    assert check.failures(drawn((255, 255, 255), (55, 0, 110))) == []
    assert [m.ink for m in check.failures(image)] == [check.pixel((0, 0, 0))]


def test_words_in_the_colour_behind_them_are_named(qapp):
    """The worst pair there is: to the pixels it is only ground, so no mark is found to be judged."""
    from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget
    assert check.failures(drawn((255, 255, 255), (255, 255, 255))) == []
    page = QWidget()
    column = QVBoxLayout(page)
    for name, ink in (('Seen', '#000000'), ('Lost', '#ffffff')):
        part = QPushButton('-|-|-')
        part.setAccessibleName(name)
        part.setStyleSheet(f'background: #ffffff; border: none; color: {ink}; font-size: 24px;')
        column.addWidget(part)
    page.setStyleSheet('QWidget { background: #ffffff; }')
    page.show()
    found = check.unseen(page, page.grab().toImage())
    page.deleteLater()
    assert found == ['nothing is seen of QPushButton "Lost"']


def test_a_picture_is_left_out_and_a_ring_is_counted(qapp):
    image = drawn((0, 0, 0), (255, 255, 255))
    p = QPainter(image)
    for n in range(20):
        p.fillRect(200 + n, 5, 1, 20, QColor(225 + n, 230, 235))
    p.end()
    assert check.failures(image) and not check.failures(image, exclude=[(200, 5, 20, 20)])
    ring = QImage(image)
    p = QPainter(ring)
    p.setPen(QPen(QColor(0, 0, 160), 2))
    p.drawRect(3, 3, 150, 50)
    p.end()
    assert check.changed(image, image) == 0
    assert check.changed(image, ring) >= 2 * (150 + 50)
    assert check.same(image, QImage(image)) and not check.same(image, ring)
    tinted = QImage(image)
    p = QPainter(tinted)
    p.fillRect(150, 5, 40, 50, QColor(250, 250, 250))               # a tint no eye would find
    p.end()
    assert not check.same(image, tinted)
    faint = QImage(image)
    p = QPainter(faint)
    p.setPen(QPen(QColor(230, 230, 230), 2))
    p.drawRect(3, 3, 150, 50)
    p.end()
    assert check.changed(image, faint) == 0


# ------------------------------------------------------------------------------- the system's pairs

@pytest.mark.parametrize('name', SYSTEM)
def test_the_system_colours_are_used_in_the_pairs_it_defines(name):
    from spindle.gui import theme
    colors = SYSTEM[name]
    tk = theme.high_contrast_tokens(colors)
    # The window keeps its own light or dark ground: never a dark one of ours under a light theme.
    assert (tk.base, tk.text) == (colors['window'], colors['text'])
    on_window = {'accent': tk.accent, 'link': tk.link, 'disabled': tk.disabled, 'bad': tk.bad, 'text': tk.text}
    for what, rgb in on_window.items():
        assert theme.contrast(rgb, tk.base) >= 4.5, what
        assert rgb in colors.values(), what                         # a colour of the system's, not a mix
    for ground, words in ((tk.select, tk.select_text), (tk.button, tk.button_text)):
        assert theme.contrast(ground, words) >= 4.5
        system = {(colors.get('highlight'), colors.get('highlight_text')),
                  (colors.get('button'), colors.get('button_text')),
                  (colors['text'], colors['window']), (colors['window'], colors['text'])}
        assert (ground, words) in system                            # both halves from one pair
    assert theme.contrast(tk.focus, tk.base) >= 3.0 and theme.contrast(tk.select_edge, tk.base) >= 3.0
    assert theme.contrast(theme.over(tk.hair, tk.base), tk.base) >= 3.0


def test_the_normal_theme_is_exactly_the_colours_it_was():
    from spindle.gui import icons, theme
    from spindle.gui.atmosphere import qcolor
    from spindle.gui.widgets import stylesheet
    assert not theme.CONTRAST.high
    for alpha in (0.035, 0.1, 0.4, 0.86, 1.0):
        assert theme.ink(alpha) == theme.line(alpha) == theme.wash(alpha) == theme.TEXT + (alpha,)
    tk = theme.tokens_for(theme.NEUTRAL)
    assert theme.contrast_tokens() is None and theme.contrast_tokens(tk) is None
    sheet = stylesheet(tk)
    assert 'dashed' not in sheet and 'double' not in sheet and 'placeholder-text-color' not in sheet
    drawn_now, before = icons.themed('check'), icons.icon('check', qcolor(theme.TEXT, 0.86), 16)
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled, QIcon.Mode.Active):
        assert drawn_now.pixmap(16, 16, mode).toImage() == before.pixmap(16, 16, mode).toImage()


# --------------------------------------------------------------------------- state is a shape as well

@pytest.fixture
def contrast(qapp):
    from spindle.gui import theme
    theme.CONTRAST.set(True, check.PALETTES['light'])
    yield theme.CONTRAST.tokens()
    theme.CONTRAST.set(False)


def shape(widget):
    """Where something is drawn at all, whatever its colour."""
    image = widget.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    ground = image.pixel(0, 0)
    return frozenset((x, y) for y in range(image.height()) for x in range(image.width())
                     if check.contrast(image.pixel(x, y) | 0xff000000, ground | 0xff000000) > 3)


def test_the_lights_have_a_shape_for_each_state(qapp, contrast):
    from spindle.gui.widgets import Dot
    shapes = {}
    for state in ('ok', 'wait', 'bad', 'faint'):
        dot = Dot(lambda: contrast, state)
        shapes[state] = shape(dot)
        dot.deleteLater()
    assert all(shapes.values()) and len(set(shapes.values())) == 4
    values = list(shapes.values())
    assert min(len(a ^ b) for i, a in enumerate(values) for b in values[i + 1:]) >= 8      # not one stray pixel


def test_a_switch_shows_on_off_and_unusable_without_colour(qapp, contrast):
    from spindle.gui.widgets import Switch
    seen = []
    for on, usable in ((True, True), (False, True), (False, False)):
        switch = Switch()
        switch.setChecked(on)
        switch._pos = 1.0 if on else 0.0
        switch.setEnabled(usable)
        switch.resize(switch.sizeHint())
        seen.append(shape(switch))
        switch.deleteLater()
    on, off, unusable = seen
    assert len(on) > 1.5 * len(off)                     # filled, not only another colour
    assert off != unusable and len(on ^ off) >= 60


# ------------------------------------------------------------------------- every surface and palette

def run(*args):
    env = dict(os.environ, QT_QPA_FONTDIR=os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
               PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    env.pop('SPINDLE_HIGH_CONTRAST', None)
    return subprocess.Popen([sys.executable, str(ROOT / 'tools' / 'contrast_check.py'), *args], env=env, text=True,
                            encoding='utf-8', stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def answer(process):
    try:
        out, _ = process.communicate(timeout=300)
    finally:
        if process.poll() is None:
            process.kill()
    return process.returncode, out.strip()


@pytest.fixture(scope='module')
def measured():
    """The three palettes side by side: each draws every surface in its own process."""
    running = {name: run('--palette', name, '--check', '--rings') for name in check.PALETTES}
    return {name: answer(process) for name, process in running.items()}


@pytest.mark.parametrize('palette', check.PALETTES)
def test_every_surface_is_readable_and_shows_its_focus(measured, palette):
    """Words and icons 4.5:1 and lines 3:1 against the ground they lie on, the ground the system's
    window colour, and a ring on every control the Tab key reaches."""
    code, out = measured[palette]
    assert (code, out) == (0, '0 problems'), out[:4000]


def test_a_contrast_theme_does_not_change_what_tab_visits():
    running = [run('--palette', name, '--order') for name in ('normal', 'dark')]
    normal, dark = (answer(process) for process in running)
    assert normal == dark and normal[1].count(' > ') > 200


def test_a_live_change_leaves_nothing_behind():
    """Off to light, light to a coloured one, and off again, with the surface open: each step is, pixel
    by pixel, what a window that started in that theme draws."""
    code, out = answer(run('--live', 'normal,light,colour,normal', '--only',
                           'now,now-guide-twitch,studio,settings-music,listen,mini,micro,'
                           'dialog-support,menu-player,studio-look'))
    assert (code, out) == (0, '0 problems')


# ---------------------------------------------------------------------- the change itself, in one window

@pytest.fixture
def stage(qapp, tmp_path):
    font = qapp.font()
    made = check.Stage(tmp_path, None)
    yield made
    made.close()
    qapp.setFont(font)


def test_the_profile_can_be_deleted_whatever_timer_fires_last(qapp, tmp_path, monkeypatch):
    """The window's clock can fire once more after the shutdown. It reads the history again, and a database
    left open for that kept the throwaway profile from being deleted."""
    font = qapp.font()
    stage = check.Stage(tmp_path, None)
    win, pump, fired = stage.win, stage.pump, []

    def one_more(seconds=0.15):
        pump(seconds)
        if not win.isVisible():
            win._update_numbers()
            fired.append(win.history._conn is not None)
    monkeypatch.setattr(stage, 'pump', one_more)
    try:
        stage.close()
    finally:
        qapp.setFont(font)
    assert fired and fired[-1] and win.history._conn is None


def colours_of(icon, mode=QIcon.Mode.Normal, state=QIcon.State.Off):
    image = icon.pixmap(QSize(16, 16), 1.0, mode, state).toImage()
    return {image.pixelColor(x, y).getRgb()[:3] for x in range(image.width()) for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255}


def test_what_keeps_a_colour_follows_the_system(qapp, stage):
    from spindle.gui import theme
    from spindle.gui.modes import recovery_menu
    from spindle.gui.widgets import compact
    win = stage.win
    dialog = stage.show('dialog-confirm')
    menu = win.style_dialog(recovery_menu(win, win))
    button = win.studio_page.inspector.buttons['played']        # on a page that is not on screen
    before = (qapp.styleSheet(), colours_of(button.icon()))
    for name in ('light', 'dark', 'colour'):
        colors = check.PALETTES[name]
        stage.theme(name)
        window = theme.css(colors['window'])
        assert win.atmosphere.tokens.base == colors['window']
        for sheet in (qapp.styleSheet(), dialog.styleSheet(), menu.styleSheet(), win.rail.styleSheet(),
                      win.stats_page.styleSheet()):
            assert compact(f'background: {window}') in sheet
        assert colours_of(button.icon()) == {colors['button_text']}
        assert colours_of(button.icon(), QIcon.Mode.Disabled) == {colors['gray']}
    stage.theme(None)
    assert (qapp.styleSheet(), colours_of(button.icon())) == before
    menu.deleteLater()


def test_an_icon_is_drawn_for_the_ground_it_lies_on(qapp, stage):
    """The player menu's ticked line under the highlight had its icon in the window's text colour on the
    selection's fill: black on a dark violet."""
    from spindle.gui.modes import recovery_menu
    mini = stage.show('mini')
    mini.pin.setChecked(True)
    for name in check.PALETTES:
        stage.theme(name)
        menu = stage.win.style_dialog(recovery_menu(stage.win, stage.win, window=mini))
        stage._menu(menu)
        top = next(a for a in menu.actions() if a.data() == 'on_top')
        assert top.isChecked()
        menu.setActiveAction(top)
        assert colours_of(top.icon(), QIcon.Mode.Active, QIcon.State.On) == {check.PALETTES[name]['highlight_text']}
        assert stage.weak(menu) == [], name


def test_a_button_held_down_keeps_its_icon(qapp, stage):
    """Its icon is a picture in the face's own words' colour: on the selection's fill it was black on a
    dark violet. Holding it down shows in the outline."""
    stage.show('studio')
    button = stage.win.studio_page.inspector.buttons['played']
    assert button.isVisible() and not button.icon().isNull()
    for name in check.PALETTES:
        stage.theme(name)
        rest = button.grab().toImage()
        button.setDown(True)
        held = button.grab().toImage()
        button.setDown(False)
        assert check.failures(held) == [], name
        assert check.changed(rest, held) >= button.width(), name


def test_what_is_being_typed_in_settings_survives_a_change(qapp, stage):
    """A contrast theme is turned on from the keyboard, whatever is being done at that moment."""
    from PySide6.QtTest import QTest
    stage._settings('twitch')
    stage.pump()
    field = stage.win.settings_page.form.client
    field.setFocus()
    field.setCursorPosition(2)
    QTest.keyClicks(field, 'zq')
    typed = field.text()
    for name in ('light', 'dark', None):
        stage.theme(name)
        assert (field.text(), field.cursorPosition(), field.hasFocus()) == (typed, 4, True), name


def test_a_change_reaches_a_dashboard_in_the_tray(qapp, stage):
    from spindle.gui import theme
    from spindle.gui.widgets import compact
    win = stage.win
    win.hide()
    stage.theme('light')
    assert not win.isVisible()                                   # and nothing brings it forward
    ground = compact(f"background: {theme.css(check.PALETTES['light']['window'])}")
    assert ground in win.stats_page.styleSheet() and ground in win.rail.styleSheet()


def test_a_change_never_takes_the_focus_or_animates(qapp, stage, monkeypatch):
    from spindle.gui.anim import MOTION
    win = stage.win
    # A cover's colours that come late, from their worker, do fade in. Here only the change itself counts.
    monkeypatch.setattr(win.atmosphere, 'set_album', lambda *_a: None)
    MOTION.set_preference('off')                                 # motion allowed: a contrast change still jumps
    try:
        win.open_mini()
        stage.pump()
        mini = win.mini_window
        active, focus = qapp.activeWindow(), qapp.focusWidget()
        stage.theme('dark')
        assert win.atmosphere._animation is None and win.atmosphere.tokens.high_contrast
        assert win.atmosphere.mode('compact') == win.atmosphere.mode('listen') == 'off'
        assert (qapp.activeWindow(), qapp.focusWidget()) == (active, focus)
        assert mini.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        stage.theme(None)
        assert win.atmosphere._animation is None and not win.atmosphere.tokens.high_contrast
    finally:
        MOTION.set_preference('on')


def test_a_theme_event_that_changes_no_colour_restyles_nothing(qapp, stage):
    win = stage.win
    stage.theme('light')
    generation = win._style_generation
    stage.app.sendEvent(win, QEvent(QEvent.Type.ThemeChange))
    stage.pump()
    assert win._style_generation == generation


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows draws the title bar')
def test_the_title_bar_goes_back_to_windows_and_returns(qapp, stage, monkeypatch):
    from types import SimpleNamespace
    from spindle.gui import system
    calls = []

    class Dwm:
        @staticmethod
        def DwmSetWindowAttribute(hwnd, attribute, value, _size):
            calls.append((hwnd, attribute, value.value))
    real = system.ctypes
    monkeypatch.setattr(system, 'ctypes', SimpleNamespace(
        c_int=real.c_int, c_uint=real.c_uint, byref=lambda value: value, sizeof=real.sizeof,
        windll=SimpleNamespace(dwmapi=Dwm)))
    dialog = stage.show('dialog-confirm')
    calls.clear()
    stage.theme('light')
    stage.win.open_listen()             # opened under the contrast theme: its caption was never dark
    for window in (stage.win, dialog):
        said = dict((attribute, value) for hwnd, attribute, value in calls if hwnd == int(window.winId()))
        assert said[system.DWMWA_USE_IMMERSIVE_DARK_MODE] == 0
        assert said[system.DWMWA_CAPTION_COLOR] == system.DWMWA_COLOR_DEFAULT
    calls.clear()
    stage.theme(None)
    for window in (stage.win, dialog):
        said = [(attribute, value) for hwnd, attribute, value in calls if hwnd == int(window.winId())]
        assert (system.DWMWA_USE_IMMERSIVE_DARK_MODE, 1) in said
    r, g, b = stage.win.atmosphere.tokens.base[:3]
    for window in (stage.win, stage.win.listen_window):         # Windows writes white words on it
        assert dict((a, v) for h, a, v in calls if h == int(window.winId()))[
            system.DWMWA_CAPTION_COLOR] == r | g << 8 | b << 16
