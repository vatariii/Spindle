"""0.8.0rc2: the larger dashboard type still fits at the smallest window Spindle allows (1100x700).

- Status lines give way: signals that are fine shrink to their light (the sentence moves to the
  tooltip); a signal that needs you keeps its words longest.
- Studio's search moves under its tabs, and button rows wrap, instead of overlapping or cutting words.
- On a short window Studio's request rules and order note give way (the rules are in Settings).
- Activity lines on Now end with an ellipsis on a whole line instead of being cut through.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QAbstractButton, QLabel, QPushButton, QWidget

from spindle.gui import fonts
from spindle.gui.now import ActivityLine, _wrapped_lines
from spindle.gui.widgets import flow_row
from spindle.models import Track

SMALLEST = (1100, 700)


def pump(app, seconds=0.1):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.005)


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    from spindle import ui
    w = ui.SpindleWindow(start_services=False)
    w.resize(*SMALLEST)
    w.show()
    pump(qapp)
    yield w
    for child in (w.mini_window, w.micro_window, w.listen_window):
        if child is not None:
            child.close()
    w.session.shutdown()
    w.thumbs.stop()
    if w.tray is not None:
        w.tray.hide()
    w.store.close()
    w.hide()
    w.deleteLater()
    pump(qapp)


def _requests(window):
    ids = []
    for n, (title, who) in enumerate((('Paper Comets', 'lofi_luna'), ('Velvet Interstate', 'tank_mom'),
                                      ('Glasshouse (feat. Ren Aoki)', 'pixelfox'), ('Undertow (Live)', 'driftwood'))):
        track = Track(title, 'Sample Artist', 'Sample Album', 200000, str(100 + n),
                      url=f'https://music.apple.com/us/song/x/{100 + n}')
        ids.append(window.store.add(track, who, who, cooldown_seconds=0)[0])
    window.store.mark_queued(ids[0])
    token = window.store.claim(ids[3], 'uia2')
    window.store.mark_add_in_flight(ids[3], token, {})
    window.store.quarantine(ids[3], 'Playing Next could not be read after Play Next was sent, so Spindle stopped '
                                    'instead of risking a duplicate.')
    window.refresh_queue()
    return ids


def _cut_off(page):
    """Visible buttons and one-line labels narrower than their own text."""
    cut = []
    for widget in page.findChildren(QWidget):
        if not widget.isVisible():
            continue
        if isinstance(widget, QAbstractButton) and widget.text().strip():
            if widget.width() < widget.sizeHint().width() - 1:
                cut.append(widget.text())
        elif isinstance(widget, QLabel) and widget.text() and not widget.wordWrap() and widget.pixmap().isNull():
            if widget.width() < widget.sizeHint().width() - 1:
                cut.append(widget.text())
    return cut


def test_status_line_gives_way_to_the_signal_that_needs_you(qapp, window):
    signals = window.now_page.signals
    window.show_page('now')
    signals.set('twitch', 'ok', 'Twitch chat connected')
    signals.set('apple', 'ok', 'Apple Music ready')
    signals.set('delivery', 'ok', 'Background delivery on')
    signals.set('attention', 'bad', '1 needs a look', link=True)
    pump(qapp)
    items = signals.items
    assert not items['attention'].compact and items['attention'].label.isVisible()
    compacted = [key for key, item in items.items() if item.compact]
    assert compacted, 'at the smallest window something has to give way'
    assert 'attention' not in compacted
    for key in compacted:            # the words move to the tooltip; the accessible name keeps them
        assert items[key].toolTip() == items[key].message
        assert items[key].accessibleName() == items[key].message
    assert _cut_off(signals) == []
    window.resize(2000, 1250)
    pump(qapp)
    assert not any(item.compact for item in items.values())
    assert all(item.label.isVisible() for item in items.values())


def test_rows_that_wrap_never_cut_a_button_at_the_smallest_window(qapp, window):
    ids = _requests(window)
    window.show_page('studio')
    assert window.studio_page.select_request(ids[0])
    pump(qapp, 0.3)
    studio = window.studio_page
    assert _cut_off(studio.signals) == []
    # A wrapping row gives a button less than its width only when it is alone on its line and the
    # row itself is narrower (possible only in the wide fallback font offscreen tests use; the check
    # in Windows' own fonts below finds nothing cut).
    rows = [studio.tab_row, studio.inspect_button.parentWidget(),
            *{b.parentWidget() for b in studio.inspector.buttons.values()}]
    for row in rows:
        for b in (row.layout().itemAt(i).widget() for i in range(row.layout().count())):
            if isinstance(b, QPushButton) and b.isVisible() and b.width() < b.sizeHint().width() - 1:
                assert b.x() == 0 and b.width() == row.width(), b.text()
    # The search wrapped under the tabs instead of overlapping the request panel.
    assert studio.search.mapTo(studio, studio.search.rect().topLeft()).y() > \
        studio.tab_buttons['next'].mapTo(studio, studio.tab_buttons['next'].rect().topLeft()).y()
    # (Stage 2: the Inspector sits in its own scroll area, so its place is mapped to the page.)
    assert studio.search.mapTo(studio, studio.search.rect().topRight()).x() < \
        studio.inspector.mapTo(studio, studio.inspector.rect().topLeft()).x()
    assert not studio.rules_box.isVisible() and not studio.foot.isVisible()


def test_a_roomy_window_keeps_the_rules_and_the_search_beside_the_tabs(qapp, window):
    _requests(window)
    window.resize(2600, 1400)       # roomy even with the wide fallback font offscreen tests use
    window.show_page('studio')
    pump(qapp, 0.3)
    studio = window.studio_page
    assert studio.rules_box.isVisible() and studio.foot.isVisible()
    search_y = studio.search.mapTo(studio, studio.search.rect().center()).y()
    tab_y = studio.tab_buttons['next'].mapTo(studio, studio.tab_buttons['next'].rect().center()).y()
    assert abs(search_y - tab_y) <= 2
    # The search keeps to the right end of the row, as before.
    right = studio.tab_row.mapTo(studio, studio.tab_row.rect().topRight()).x()
    assert abs(studio.search.mapTo(studio, studio.search.rect().topRight()).x() - right) <= 1


FULL_CHECK = r"""
import json, os, sys, time
from PySide6.QtWidgets import QApplication, QAbstractButton, QLabel, QWidget
app = QApplication([])
from spindle.gui import fonts
fonts.load_fonts()
app.setFont(fonts.font('body'))
sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
from test_rc2_small_window import _requests, _cut_off
from spindle import ui
window = ui.SpindleWindow(start_services=False)
window.resize(1100, 700)
window.show()
ids = _requests(window)
out = {}
for key in ('now', 'studio', 'activity', 'stats'):
    window.show_page(key)
    if key == 'studio':
        window.studio_page.select_request(ids[0])
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    out[key] = _cut_off(window.pages[key])
print(json.dumps(out))
window.store.close()
"""


@pytest.mark.skipif(not os.path.exists(r'C:\Windows\Fonts\segoeui.ttf'), reason="needs Windows' own fonts")
def test_nothing_is_cut_off_at_the_smallest_window_in_windows_fonts(tmp_path):
    """The pages at 1100x700 in Windows' own fonts (the in-process tests use a wider fallback font)."""
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QPA_FONTDIR=r'C:\Windows\Fonts',
               LOCALAPPDATA=str(tmp_path), PYTHONIOENCODING='utf-8')
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, '-c', FULL_CHECK], cwd=root, env=env, capture_output=True,
                            text=True, encoding='utf-8', timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    cut = json.loads(result.stdout.strip().splitlines()[-1])
    assert cut == {'now': [], 'studio': [], 'activity': [], 'stats': []}


def test_a_flow_row_wraps_only_when_short_of_room(qapp):
    holder, row = flow_row(spacing=8, push_last_right=True)
    first, second = QPushButton('Inspect Apple Music'), QPushButton('Open attempt records')
    row.addWidget(first)
    row.addWidget(second)
    wide = first.sizeHint().width() + second.sizeHint().width() + 200
    row.setGeometry(QRect(0, 0, wide, row.heightForWidth(wide)))
    assert first.y() == second.y()
    assert second.geometry().right() == wide - 1            # the last one sits at the right end
    narrow = max(first.sizeHint().width(), second.sizeHint().width()) + 10
    assert row.heightForWidth(narrow) > row.heightForWidth(wide)
    row.setGeometry(QRect(0, 0, narrow, row.heightForWidth(narrow)))
    assert second.y() > first.y() and second.x() == 0
    assert first.width() >= first.sizeHint().width() and second.width() >= second.sizeHint().width()
    second.hide()                                           # hidden items take no room
    assert row.heightForWidth(narrow) == row.heightForWidth(wide)
    holder.deleteLater()


def test_long_activity_lines_end_with_an_ellipsis_on_a_whole_line(qapp):
    body = fonts.font('body')
    message = ('Automatic queue request #6 pending; will retry without interrupting the active game. Apple Music '
               'search did not show an exact match for this song, so nothing was added.')
    parts = _wrapped_lines(message, body, 200, 2)
    assert len(parts) == 2 and parts[-1].endswith('…')
    assert _wrapped_lines('Request #2 is next.', body, 400, 3) == ['Request #2 is next.']
    line = ActivityLine(lambda: None, '01:46', message, 'attention')
    assert line.heightForWidth(300) <= 3 * line._fm.lineSpacing() + 8
    assert line.accessibleName().endswith('so nothing was added.')       # the full sentence stays available
    line.deleteLater()


def test_mini_caption_ends_with_an_ellipsis_beside_the_attention_pill(qapp, window, monkeypatch):
    """F-UI-1: in game-safe mode the caption "In Apple Music Up Next" was cut mid-word by the pill."""
    from PySide6.QtGui import QPainter
    from spindle.gui import modes
    window.settings.background_delivery_alpha = False             # the caption is longest in this mode
    _requests(window)                                             # one confirmed next, one needs a look
    window.open_mini()
    pump(qapp, 0.3)
    mini = window.mini_window
    assert mini.attention.isVisible()
    line = mini.next_line
    label = modes._next_label(line.ctx, line.ctx.next_view(), line.ctx.background_line())
    drawn = []

    class Recording(QPainter):
        def drawText(self, *args):
            if isinstance(args[-1], str):
                drawn.append((args[-1], self.fontMetrics(), args[0]))
            return super().drawText(*args)

    monkeypatch.setattr(modes, 'QPainter', Recording)
    line.grab()
    caption = [(text, metrics, rect) for text, metrics, rect in drawn if text == label or text.endswith('…')
               and label.startswith(text[:-1].rstrip())]
    assert caption, drawn
    text, metrics, rect = caption[0]
    assert metrics.horizontalAdvance(text) <= rect.width() + 1     # whole words, nothing cut by the edge
    if metrics.horizontalAdvance(label) > rect.width():
        assert text.endswith('…')
