"""The parts of Settings get only the stylesheet rules for what is in them (spindle/gui/part_styles.py).

Qt keeps a parsed copy of the sheet for every widget that was given one: the whole sheet for 65 parts was
14 MB. A widget's own stylesheet beats the application's whatever the rules say, so a rule left out by
mistake is not found elsewhere: a plainer one wins, and a hover, a focus ring or a disabled look is gone.
"""
import re
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QCompleter, QFrame, QHBoxLayout, QLineEdit, QMenu,
                               QPushButton, QToolTip, QWidget)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

import contrast_check as check  # noqa: E402

THEMES = (None, 'light', 'dark')


@pytest.fixture
def stage(qapp, tmp_path):
    font = qapp.font()
    made = check.Stage(tmp_path, None)
    made.show('settings-points')
    made.show('settings-blocklist')
    yield made
    made.close()
    qapp.setFont(font)


def wear(stage, palette):
    """A contrast theme, or an album the application's own stylesheet knows nothing of: that one keeps the
    colours of the start, so a rule missing from a part shows."""
    from spindle.gui import theme
    stage.theme(palette)
    if palette is None:
        stage.win.atmosphere.set_album(None, theme.extract([(20, 90, 220)] * 400))
        stage.pump(0.6)
        assert stage.app.styleSheet() != stage.win._css


def parts_of(stage):
    return stage.win._style_parts(stage.win.settings_page)


def restyle(stage, whole=False):
    """Every part again, with its own rules or (as before) with the whole sheet."""
    from spindle.gui.part_styles import PartStyles
    with pytest.MonkeyPatch.context() as patch:
        if whole:
            patch.setattr(PartStyles, 'sheet', lambda styles, _part: styles.css)
        stage.win._style_generation += 1
        for part in parts_of(stage):
            stage.win._style_container(part)
    stage.pump(0.03)
    assert whole == all(part.styleSheet() == stage.win._css for part in parts_of(stage))


def both(stage, pictures):
    """``pictures()`` with the whole sheet and with the parts' own: {name: image} twice."""
    restyle(stage, whole=True)
    before = pictures()
    restyle(stage)
    return before, pictures()


def different(before, after):
    assert before.keys() == after.keys() and before
    return [name for name in before if before[name] != after[name]]


# ------------------------------------------------------------------ a small reading of Qt's selectors

COMPOUND = re.compile(r'(?P<type>[A-Za-z_]\w*|\*)?(?P<props>(?:\[[^\]]*\])*)(?:::(?P<element>[\w-]+))?(?P<states>(?::!?[\w-]+)*)$')


def rules_of(sheet):
    """[(rule, [selector, ...])]; a selector is its compounds, the widget's own last."""
    out = []
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', sheet):
        read = []
        for selector in selectors.split(','):
            compounds = []
            for word in selector.replace('>', ' ').split():
                m = COMPOUND.match(word)
                assert m, f'this test cannot read {word!r}'
                compounds.append((m['type'] or '*', frozenset(re.findall(r'\[(\w+)="([^"]*)"\]', m['props'])),
                                  frozenset(re.findall(r':(!?[\w-]+)', m['states'])), m['element']))
            read.append(compounds)
        out.append((' '.join((selectors + '{' + body + '}').split()), read))
    return out


def is_a(widget, name):
    return name == '*' or widget.inherits(name)         # Qt's own answer, which its selectors use


def applying(rules, widget, props, states):
    """The rules for ``widget`` with these property values and states, in order. What is around it is
    taken as it is, whatever its properties."""
    around = []
    above = widget.parentWidget()
    while above is not None:
        around.append(above)
        above = above.parentWidget()

    def matches(compounds):
        *outer, (kind, wants, needs, _element) = compounds
        return (is_a(widget, kind) and wants <= props and needs <= states
                and all(any(is_a(w, o[0]) for w in around) for o in outer))
    return [rule for rule, selectors in rules if any(matches(s) for s in selectors)]


@pytest.mark.parametrize('palette', THEMES)
def test_taking_the_sheet_apart_loses_nothing(stage, palette):
    """What the pattern in part_styles cannot read (an @rule, a brace in quotes) would be gone without a word."""
    from spindle.gui.part_styles import PartStyles
    wear(stage, palette)
    styles = PartStyles(stage.win._css)
    assert ''.join(rule for rule, _types in styles.rules) == stage.win._css
    assert all(types and '*' not in types for _rule, types in styles.rules)     # every selector names a type


@pytest.mark.parametrize('palette', THEMES)
def test_no_rule_that_can_apply_in_a_part_is_left_out(stage, palette):
    wear(stage, palette)
    whole = rules_of(stage.win._css)
    # Every set of property values the sheet names with every set of states it names, none included.
    last = [s[-1] for _rule, selectors in whole for s in selectors]
    asked = {(props, states) for props in {c[1] for c in last} for states in {c[2] for c in last}}
    assert (frozenset(), frozenset()) in asked and len(asked) > 60
    seen, read, widgets = {}, {}, 0
    for part in parts_of(stage):
        sheet = part.styleSheet()
        for widget in (part, *part.findChildren(QWidget)):
            widgets += 1
            key = (sheet, type(widget), type(widget.parentWidget()))
            if key in seen:
                continue
            cut = read.setdefault(sheet, rules_of(sheet))
            seen[key] = wanted = 0
            for props, states in asked:
                want = applying(whole, widget, props, states)
                assert applying(cut, widget, props, states) == want, (widget, props, states)
                wanted += len(want)
            assert wanted
    assert widgets > 250 and len(seen) > 20
    opened = [rule for rule, selectors in whole if any(s[-1][0] in ('QToolTip', 'QMenu') for s in selectors)]
    for cut in read.values():                           # a tip or a menu can open over any of them
        assert len(opened) >= 6 and [r for r, _s in cut if r in opened] == opened


# ----------------------------------------------------------------------------- what Qt draws with it

@pytest.mark.parametrize('palette', THEMES)
def test_every_part_looks_the_same_in_every_state(qapp, stage, palette):
    wear(stage, palette)
    page = stage.win.settings_page
    flash = qapp.cursorFlashTime()
    qapp.setCursorFlashTime(0)

    def hover(widgets, on):
        for w in widgets:
            w.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, on)

    def pictures():
        stage.win.activateWindow()
        stage.pump(0.03)
        out = {}
        for name, box in (('nav', page.nav_wrap), *page.groups.items()):
            controls = [w for w in box.findChildren(QWidget) if w.isEnabled() and w.isVisibleTo(box)
                        and (isinstance(w, QAbstractButton) or w.focusPolicy() != Qt.FocusPolicy.NoFocus)]
            buttons = [w for w in controls if isinstance(w, QAbstractButton)]
            out[name, 'plain'] = box.grab().toImage()
            hover(controls, True)
            out[name, 'hover'] = box.grab().toImage()
            hover(controls, False)
            for b in buttons:
                b.setDown(True)
            out[name, 'pressed'] = box.grab().toImage()
            for b in buttons:
                b.setDown(False)
            for w in controls:
                w.setEnabled(False)
            out[name, 'disabled'] = box.grab().toImage()
            for w in controls:
                w.setEnabled(True)
            for n, w in enumerate(controls):
                w.setFocus(Qt.FocusReason.TabFocusReason)
                if w.hasFocus():
                    out[name, f'focus {n}'] = w.grab().toImage()
                    if isinstance(w, QAbstractButton) and w.isCheckable():      # the other way round
                        kept, group = w.blockSignals(True), w.group()
                        if group is not None:
                            group.setExclusive(False)
                        w.setChecked(not w.isChecked())
                        out[name, f'focus and switched {n}'] = w.grab().toImage()
                        w.clearFocus()
                        out[name, f'switched {n}'] = w.grab().toImage()
                        w.setChecked(not w.isChecked())
                        if group is not None:
                            group.setExclusive(True)
                        w.blockSignals(kept)
                    w.clearFocus()
        return out
    try:
        before, after = both(stage, pictures)
    finally:
        qapp.setCursorFlashTime(flash)
    assert different(before, after) == []
    assert sum(state.startswith('focus') for _box, state in after) > 60
    for state in ('hover', 'pressed', 'disabled'):       # the states were really on
        assert sum(after[box, state] != after[box, 'plain'] for box, s in after if s == state) >= 5


@pytest.mark.parametrize('palette', THEMES)
def test_tips_menus_and_lists_that_open_over_a_part_look_the_same(qapp, stage, palette):
    """They are not in the part, or not yet, when its rules are chosen, and take their style from it."""
    wear(stage, palette)
    page = stage.win.settings_page
    row = page.form_rows['native']
    box = QComboBox(row)
    box.addItems(['One', 'Two'])
    field = QLineEdit(row)
    field.setCompleter(QCompleter(['open one', 'open two'], field))
    box.show()
    field.show()
    stage.pump(0.03)

    def picture(shown):
        shown.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        image = shown.grab().toImage()
        shown.hide()
        return image

    def pictures():
        out = {}
        for n, part in enumerate(parts_of(stage)):
            QToolTip.showText(QPoint(20, 20), f'A tip {n}', part)
            tip, = (w for w in qapp.topLevelWidgets() if w.metaObject().className() == 'QTipLabel' and w.isVisible())
            out['tip', n] = picture(tip)
            menu = QMenu(part)
            first = menu.addAction('First')
            menu.addSeparator()
            menu.addAction('Second').setEnabled(False)
            menu.popup(QPoint(0, 0))
            menu.setActiveAction(first)
            out['menu', n] = picture(menu)
            menu.setParent(None)
            menu.deleteLater()
        for n, edit in enumerate(page.findChildren(QLineEdit)):
            menu = edit.createStandardContextMenu()
            assert isinstance(menu, QMenu)              # nothing looked at it while Qt was building it
            menu.popup(QPoint(0, 0))
            out['field menu', n] = picture(menu)
            menu.deleteLater()
        box.showPopup()
        out['combo box list'] = picture(box.view().window())
        box.hidePopup()
        field.completer().setCompletionPrefix('open')
        field.completer().complete()
        out['completer list'] = picture(field.completer().popup())
        return out
    pictures()                                          # the first time each is opened, it is built
    before, after = both(stage, pictures)
    assert different(before, after) == []


def test_the_first_opening_of_a_list_has_its_rules(stage):
    row = label_row(stage)
    assert 'QListView' not in row.styleSheet()
    box = QComboBox(row)
    box.addItems(['One', 'Two'])
    box.show()
    box.showPopup()                                     # Qt builds the list now
    assert 'QListView' in row.styleSheet() and 'QScrollBar' in row.styleSheet()
    box.hidePopup()


# --------------------------------------------------------------------------------- what comes later

def label_row(stage):
    """A part on screen with nothing but words in it."""
    return next(p for p in parts_of(stage) if p.isVisible() and p.layout() is not None
                and not p.findChildren(QAbstractButton) and 'QPushButton' not in p.styleSheet())


@pytest.mark.parametrize('palette', THEMES)
def test_a_widget_added_later_is_right_before_it_is_first_drawn(stage, palette):
    wear(stage, palette)
    row = label_row(stage)
    added = QPushButton('Later', row)
    added.setProperty('kind', 'primary')
    added.show()                                        # no pass of the event loop
    assert 'QPushButton[kind="primary"]:hover' in row.styleSheet()
    now = added.grab().toImage()
    row.setStyleSheet(stage.win._css)
    assert added.grab().toImage() == now
    if palette is None:
        row.setStyleSheet('')
        assert added.grab().toImage() != now            # what it would have looked like


def test_what_is_put_in_a_box_that_was_added_later_is_right_too(stage):
    row = label_row(stage)
    box = QFrame()
    QHBoxLayout(box)
    row.layout().addWidget(box)
    stage.pump(0.03)
    assert 'QPushButton' not in row.styleSheet()        # a frame needs no more than a label
    inner = QWidget()
    QHBoxLayout(inner)
    box.layout().addWidget(inner)
    stage.pump(0.03)
    inner.layout().addWidget(QPushButton('Later'))
    stage.pump(0.03)
    assert 'QPushButton[kind="primary"]:hover' in row.styleSheet()


def test_a_widget_that_was_on_screen_elsewhere_is_right_when_it_moves_in(stage):
    """Qt polishes a widget once, so nothing says that this one is about to be drawn."""
    row = label_row(stage)
    moved = QPushButton('Moved', stage.win.stats_page)
    moved.show()
    stage.pump(0.03)
    moved.setParent(row)
    moved.show()
    stage.pump(0.03)
    assert 'QPushButton[kind="primary"]:hover' in row.styleSheet()


def test_another_services_panel_in_settings_never_gets_a_sheet_without_its_rules(stage):
    """It is put in Support at the first switch, with Settings open. Its row is in no part (Support is given
    its colours row by row, and this is not one of its rows), so it has the application's whole sheet."""
    page = stage.win.settings_page
    stage.show('settings-support')
    assert page.provider_box.count() == 0
    assert stage.win.switch_provider(stage.world.synthetic_session)
    stage.pump()
    assert page.provider_box.count() == 1
    buttons = page.provider_row.findChildren(QPushButton)
    assert buttons
    for holder in buttons:
        while holder is not None and not holder.styleSheet():
            holder = holder.parentWidget()
        assert holder is None or 'QPushButton[kind="primary"]:hover' in holder.styleSheet()
    assert 'QPushButton[kind="primary"]:hover' in stage.app.styleSheet()


def test_a_label_added_later_restyles_nothing(stage, monkeypatch):
    row = label_row(stage)
    sheet, calls = row.styleSheet(), []
    monkeypatch.setattr(type(row), 'setStyleSheet', lambda self, css: calls.append(css), raising=False)
    from spindle.gui.widgets import text
    row.layout().addWidget(text('One more line', 'small', 'muted'))
    stage.pump(0.03)
    assert calls == [] and row.styleSheet() == sheet and row not in stage.win._style_queue


def test_a_part_that_waits_for_its_colours_is_not_styled_early(stage):
    """Settings is hidden: an album change reaches it when it is shown, whatever is added meanwhile."""
    row = label_row(stage)
    stage.show('now')
    stage.win._style_generation += 1
    sheet = row.styleSheet()
    row.layout().addWidget(QPushButton('Later'))
    stage.pump(0.03)
    assert row.styleSheet() == sheet
    stage.show('settings-blocklist')
    assert 'QPushButton[kind="primary"]:hover' in row.styleSheet()


# ------------------------------------------------------------------------------------------ the size

@pytest.mark.parametrize('palette', THEMES)
def test_the_parts_hold_less_than_half_of_what_they_did(stage, palette, monkeypatch):
    from spindle import ui
    taken_apart = []

    class Counted(ui.PartStyles):
        def __init__(self, css):
            taken_apart.append(self)
            super().__init__(css)
    monkeypatch.setattr(ui, 'PartStyles', Counted)
    stage.theme('colour')
    taken_apart.clear()
    stage.theme(palette)
    parts, whole = parts_of(stage), len(stage.win._css)
    sizes = [len(part.styleSheet()) for part in parts]
    assert len(parts) > 40
    assert sum(sizes) < 0.45 * whole * len(parts)
    assert min(sizes) < 0.27 * whole
    assert len(taken_apart) == 1                        # once for all of them
    assert len(taken_apart[0]._sheets) <= 12            # and parts with the same kinds share one string
    for sheet in {part.styleSheet() for part in parts}:
        assert sheet in taken_apart[0]._sheets.values()


def test_pages_and_windows_keep_the_whole_sheet(stage):
    win = stage.win
    for page in ('now', 'studio', 'activity', 'stats'):
        stage.show(page)
    listen, mini = stage.show('listen'), stage.show('mini')
    for widget in (win.rail, win.now_page, win.studio_page, win.activity_page, win.stats_page, listen, mini):
        assert widget.styleSheet() == win._css
