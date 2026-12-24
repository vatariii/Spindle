"""Activity measures a line once. A change of the album's colours lays the whole list out again, and each
row was measured in Python every time: seen as a late tick beside a busy thread."""
from types import SimpleNamespace

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QListView, QStyleOptionViewItem

from spindle.gui import pages


def lines(n, words=30):
    return [('12:00', f'Line {i}: ' + 'some words that wrap ' * (i % words), 'activity') for i in range(n)]


def build(entries, width=700):
    model = pages.ActivityModel()
    view = QListView()
    delegate = pages.ActivityDelegate(view, lambda: None)         # colours are not needed to measure
    view.resize(width, 400)
    model.set_entries(entries)
    view.setModel(model)
    return SimpleNamespace(model=model, view=view, delegate=delegate)


class Counting:
    def __init__(self, fm):
        self.fm, self.calls = fm, 0

    def boundingRect(self, *args):
        self.calls += 1
        return self.fm.boundingRect(*args)

    def lineSpacing(self):
        return self.fm.lineSpacing()


def sizes(w):
    return [w.delegate.sizeHint(QStyleOptionViewItem(), w.model.index(i)) for i in range(w.model.rowCount())]


def fresh(w):
    """What measuring every row now gives."""
    d, fm = w.delegate, QFontMetrics(pages.fonts.font('body'))
    width = max(200, w.view.viewport().width() - d._text_left() - 6)
    out = []
    for _when, message, _kind in w.model.entries:
        rect = fm.boundingRect(QRect(0, 0, width, 4000), int(Qt.TextFlag.TextWordWrap), pages.friendly(message))
        n = min(4, max(1, -(-rect.height() // fm.lineSpacing())))
        out.append((width, n * fm.lineSpacing() + 18))
    return out


def test_a_line_is_measured_once_and_the_heights_are_the_same(qapp):
    w = build(lines(200))
    w.delegate.fm = Counting(w.delegate.fm)
    first = sizes(w)
    assert w.delegate.fm.calls == 200
    assert [(s.width(), s.height()) for s in first] == fresh(w)
    assert len({s.height() for s in first}) > 1                   # some lines do wrap
    for _ in range(3):
        assert sizes(w) == first
    assert w.delegate.fm.calls == 200                             # nothing was measured again


def test_another_width_and_new_lines_are_measured(qapp):
    w = build(lines(60))
    sizes(w)
    for width in (420, 1100, 700):
        w.view.resize(width, 400)
        assert [(s.width(), s.height()) for s in sizes(w)] == fresh(w)
    w.model.set_entries([('12:01', 'A new line ' * 25, 'activity')] + w.model.entries[:-1])
    assert [(s.width(), s.height()) for s in sizes(w)] == fresh(w)


def test_lines_that_left_the_list_are_not_kept_for_ever(qapp):
    w = build(lines(50))
    for start in range(40):
        w.model.set_entries([('12:00', f'Round {start} line {i}', 'activity') for i in range(50)])
        sizes(w)
    assert len(w.delegate._lines) <= 200


def test_no_words_are_kept(qapp):
    """Disconnect and delete takes Spotify's words off the list; none may stay behind here."""
    w = build(lines(5))
    sizes(w)
    assert w.delegate._lines and all(isinstance(key, int) for key in w.delegate._lines)
