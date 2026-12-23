"""The stylesheet for one part of a page: only the rules that can apply to a widget in it.

Qt keeps a parsed copy of the stylesheet for every widget that was given one, about 0.2 MB for the whole
sheet, and Settings gives the album colours to more than 60 parts so that no single restyle is long.
"""
from __future__ import annotations

import re
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget

# Never left out: a tool tip and a context menu take their style from the widget they open over, without
# being in the part, and a label can be added to any row (settings_page.Row.set_detail).
ALWAYS = frozenset({'QWidget', 'QFrame', 'QLabel', 'QToolTip', 'QMenu'})
_RULE = re.compile(r'([^{}]+)\{[^{}]*\}\s*')
_TYPE = re.compile(r'[A-Za-z_]\w*')


@lru_cache(maxsize=256)         # only the colours differ from one album to the next
def _types(selectors: str) -> frozenset:
    """The widget types a rule is for: the last one of each selector (those before it, as in
    ``QAbstractScrollArea > QWidget``, can be outside the part). '*' stands for any."""
    found = set()
    for selector in selectors.split(','):
        name = _TYPE.match(re.split(r'[\s>]+', selector.strip())[-1])
        found.add(name[0] if name else '*')
    return frozenset(found)


class PartStyles:
    """One album's stylesheet, taken apart once. A widget's own stylesheet beats the application's however
    specific the rules are, so a part gets every rule for the types in it, in the sheet's order. Properties
    and states are not looked at: they change while the part is on screen."""

    def __init__(self, css: str):
        self.css = css
        self.rules = [(m[0], _types(m[1])) for m in _RULE.finditer(css)]
        self.names = frozenset().union(*(types for _rule, types in self.rules))
        self._sheets = {}

    def sheet(self, part: QWidget) -> str:
        names = set(ALWAYS)
        for kind in {type(w) for w in (part, *part.findChildren(QWidget))}:
            names.update(base.__name__ for base in kind.__mro__)      # a rule for a type is for its subclasses too
        key = frozenset(names & self.names) | {'*'}
        if key not in self._sheets:
            self._sheets[key] = ''.join(rule for rule, types in self.rules if types & key)
        return self._sheets[key]


class PartWatcher(QObject):
    """Notices a widget added to a part that already has its stylesheet, which may have no rules for it.
    Labels and buttons are not watched: a dialog opened over one needs ``style_dialog``, as every dialog does."""

    def __init__(self, grew, parent: QObject):
        super().__init__(parent)
        self._grew = grew           # called with the widget it was added to, and whether it is about to show

    def watch(self, part: QWidget) -> None:
        for widget in (part, *part.findChildren(QWidget)):
            if not isinstance(widget, (QLabel, QAbstractButton)):       # most of them; nothing is put in one
                widget.installEventFilter(self)     # once each, however often it is called

    def eventFilter(self, watched, event):
        kind = event.type()
        # Added: perhaps still being built, so it is not touched here. Polished: complete, not yet drawn.
        if kind == QEvent.Type.ChildAdded or kind == QEvent.Type.ChildPolished:
            self._grew(watched, kind == QEvent.Type.ChildPolished)
        return False
