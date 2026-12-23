"""1.0.0 trial long run, memory: what Spindle no longer keeps or makes for a moment, and that nothing else
about it changed: the same blocklist file, the same stylesheet, the same background, the same answers read.

Offscreen, in a throwaway profile. Nothing reaches the network or Windows Credential Manager.
"""
import json
import subprocess
import sys
import tracemalloc
from dataclasses import asdict
from pathlib import Path

import pytest

from spindle import policy
from spindle.policy import Blocklist, Rule, song_key
from spindle.settings import write_atomically
from test_gui_shell import window  # noqa: F401  (window is a fixture)

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ what stays after the imports

def test_the_interface_keeps_no_encoding_guesser_and_no_source_text():
    """In a process of its own, as the test run has loaded more than Spindle does."""
    code = '''
import json, linecache, sys
import spindle.ui
import requests
kept = sum(len(line) for entry in linecache.cache.values() if len(entry) > 1 for line in entry[2])    # its lines
answer = requests.Response()
answer._content = '{"name": "Beyonc\\u00e9 \\u2014 \\u3053\\u3093"}'.encode('utf-8')
print(json.dumps({'guesser': sys.modules.get('charset_normalizer') is not None, 'kept': kept,
                  'json': answer.json()['name'], 'text': answer.text}))
'''
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    told = json.loads(done.stdout)
    assert told['guesser'] is False and told['kept'] == 0
    assert told['json'] == 'Beyonc\u00e9 \u2014 \u3053\u3093' and told['json'] in told['text']
    assert 'Unable to find acceptable character detection' not in done.stderr


# ------------------------------------------------------------------ the blocklist's file

def many(count):
    return [Rule('viewer', f'v-{i}', f'viewer{i}', added_by='moderator x') if i % 2 else
            Rule('song', song_key(f'Song {i}', f'Band {i}'), f'Song {i} \u2014 Band {i}', added_by='Spindle')
            for i in range(count)]


ODD = [Rule('artist', 'beyonc\u00e9', 'Beyonc\u00e9 "Queen" \\ B', reason='tab\there\nand a line, \x00 and \u2028'),
       Rule('song', policy.id_key('spotify', 'x1'), '\u3053\u3093\u306b\u3061\u306f \U0001f3b5', 'spotify', 'x1', '{"a": [1]}', 'moderator y', '2026')]


@pytest.mark.parametrize('rules', [[], many(1), ODD, many(40) + ODD])
def test_the_file_is_the_same_to_the_byte_as_when_it_was_made_whole(tmp_path, rules):
    book = Blocklist(tmp_path)
    book._rules = rules
    book._save()
    whole = json.dumps({'version': 1, 'rules': [asdict(rule) for rule in rules]}, indent=2, ensure_ascii=False)
    write_atomically(tmp_path / 'whole.json', whole)
    assert book.path.read_bytes() == (tmp_path / 'whole.json').read_bytes()
    assert Blocklist(tmp_path).rules() == rules


def test_a_save_of_5000_rules_needs_little_memory(tmp_path):
    book = Blocklist(tmp_path)
    book._rules = many(5000)
    book._save()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        book._save()
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        tracemalloc.stop()
    assert peak < 1_000_000                             # it was 10 MB


def test_a_file_that_breaks_off_half_way_leaves_the_old_one(tmp_path):
    path = tmp_path / 'blocklist.json'
    write_atomically(path, 'old')

    def pieces():
        yield 'new, but '
        raise MemoryError
    with pytest.raises(MemoryError):
        write_atomically(path, pieces())
    assert path.read_text(encoding='utf-8') == 'old' and list(tmp_path.iterdir()) == [path]
    write_atomically(path, iter(('in ', 'pieces')))
    assert path.read_text(encoding='utf-8') == 'in pieces'


# ------------------------------------------------------------------ the stylesheet

@pytest.fixture(params=[False, True], ids=['album', 'contrast theme'])
def sheets(request, qapp, monkeypatch):
    """(as written, as Qt gets it) for one album, and for a contrast theme."""
    from spindle.gui import theme, widgets

    def written_out(rgb, alpha=None):                       # as theme.css() wrote a colour before
        alpha = rgb[3] if alpha is None and len(rgb) == 4 else alpha
        return (f'rgb({rgb[0]}, {rgb[1]}, {rgb[2]})' if alpha is None else
                f'rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha:.3f})')
    tk = theme.tokens_for(theme.extract([(255, 0, 200)] * 500 + [(0, 200, 60)] * 500))
    if request.param:
        theme.CONTRAST.set(True)
        tk = theme.CONTRAST.tokens()
        assert tk.high_contrast
    try:
        short = widgets.stylesheet(tk)
        monkeypatch.setattr(widgets, 'compact', lambda css: css)
        monkeypatch.setattr(theme, 'css', written_out)
        yield widgets.stylesheet(tk), short
    finally:
        theme.CONTRAST.set(False)


def controls():
    from PySide6.QtWidgets import (QCheckBox, QFrame, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
                                   QSpinBox, QVBoxLayout, QWidget)
    page = QWidget()
    page.setFixedWidth(420)
    column = QVBoxLayout(page)
    for name, value in (('kind', 'primary'), ('kind', 'quiet'), ('kind', 'ghost'), ('segment', 'true'), ('tab', 'true'),
                        ('nav', 'true'), ('toggle', 'true'), ('', '')):
        for enabled, checked in ((True, False), (True, True), (False, False)):
            button = QPushButton(f'{name} {value}')
            if name:
                button.setProperty(name, value)
            button.setCheckable(True)
            button.setChecked(checked)
            button.setEnabled(enabled)
            column.addWidget(button)
    for tone in ('muted', 'faint', 'accent', 'ok', 'wait', 'bad'):
        label = QLabel(tone)
        label.setProperty('tone', tone)
        column.addWidget(label)
    rows = QListWidget()
    rows.addItems([str(n) for n in range(40)])
    rows.setCurrentRow(1)
    rows.setFixedHeight(80)
    for widget in (QLineEdit('words'), QSpinBox(), QPlainTextEdit('words'), QCheckBox('choice'), rows):
        column.addWidget(widget)
    for name in ('panel', 'rule', 'segments'):
        frame = QFrame()
        frame.setProperty(name, 'true')
        frame.setMinimumHeight(1 if name == 'rule' else 16)
        column.addWidget(frame)
    return page


def test_the_shorter_stylesheet_draws_the_same_pixels(sheets, qapp):
    from PySide6.QtWidgets import QMenu
    long, short = sheets
    assert len(short) < 0.8 * len(long)
    menu = QMenu()
    menu.addAction('one')
    menu.addSeparator()
    menu.addAction('two').setEnabled(False)
    page = controls()
    for widget in (page, menu):
        shown = []
        for css in (long, short):
            widget.setStyleSheet(css)
            widget.adjustSize()
            shown.append(widget.grab().toImage())
        assert shown[0] == shown[1]
    page.setStyleSheet('')
    assert page.grab().toImage() != shown[0]                # it is the stylesheet that was compared


def test_every_transparent_colour_stays_the_colour_it_was(qapp):
    """Qt rounds the alpha of rgba(...) down, and takes the one of #aarrggbb as it is."""
    from PySide6.QtWidgets import QLabel
    from spindle.gui import theme
    label = QLabel()
    label.resize(2, 2)

    def drawn(css):
        label.setStyleSheet(css)
        return label.grab().toImage().pixel(0, 0)
    for n in range(1001):
        short = theme.css((250, n % 256, 90), n / 1000)
        assert short.startswith('#') and len(short) == 9
        long = f'rgba(250, {n % 256}, 90, {n / 1000:.3f})'
        assert drawn(f'QLabel {{ background: {short}; }}') == drawn(f'QLabel {{ background: {long}; }}'), long


# ------------------------------------------------------------------ the background

@pytest.mark.parametrize('mode', ['cinematic', 'fluid', 'static', 'subtle', 'off'])
@pytest.mark.parametrize('size, dpr', [((320, 200), 1.0), ((320, 200), 1.25), ((320, 200), 1.5), ((331, 187), 1.0)])
def test_the_background_painted_in_one_image_is_the_one_painted_in_two(qapp, mode, size, dpr):
    from types import SimpleNamespace
    from PySide6.QtCore import QPointF, QRectF, QSize
    from PySide6.QtGui import QImage, QPainter
    from spindle.gui import theme
    from spindle.gui.atmosphere import Field, FieldModel, render_overlay
    colours = theme.extract([(255, 0, 200)] * 500 + [(0, 200, 60)] * 500)
    tk, whole = theme.tokens_for(colours), QRectF(0, 0, *size)
    model = FieldModel(colours, tk, mode, 'album')
    frame = model.render(12.0, QSize(*size))
    overlay = render_overlay(QSize(*size), dpr, tk, model, mode, QRectF(40, 40, 90, 90), [QRectF(160, 60, 120, 40)],
                             QPointF(85, 85), 56.0)
    two = QImage(overlay.size(), QImage.Format.Format_ARGB32_Premultiplied)
    two.setDevicePixelRatio(dpr)
    p = QPainter(two)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage(whole, frame)
    p.drawImage(whole, overlay, QRectF(overlay.rect()))
    p.end()
    one = Field._composite(SimpleNamespace(width=lambda: size[0], height=lambda: size[1]), frame, overlay)
    assert one is overlay and one == two


def test_a_new_background_is_made_after_the_old_one_went(qapp, window, monkeypatch):  # noqa: F811
    """One image of the window's size is made for it, and only a fade keeps the one before."""
    from spindle.gui import atmosphere, theme
    field, held, real = window.field, [], atmosphere.render_overlay
    field._rebuild()
    assert field._gpu is None and field._static is not None

    def watch(*args):
        held.append((field._static, field._overlay))
        return real(*args)
    monkeypatch.setattr(atmosphere, 'render_overlay', watch)
    field._rebuild()
    assert held == [(None, None)] and field._static is not None
    before = field._static
    monkeypatch.setattr(field, 'isVisible', lambda: True)
    window.atmosphere.set_album(None, theme.extract([(20, 60, 220)] * 900))
    assert field._previous_static is before and field._static is not before


def test_a_picture_of_a_whole_page_is_not_kept_after_its_fade_step(qapp, window):  # noqa: F811
    from PySide6.QtGui import QPixmap, QPixmapCache
    small, page = QPixmap(200, 200), QPixmap(window.stack.size())
    assert QPixmapCache.insert('small', small) and not QPixmapCache.insert('page', page)
    QPixmapCache.remove('small')
