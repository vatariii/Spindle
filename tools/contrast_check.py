"""Draw Spindle's own windows under Windows contrast palettes and measure what was drawn.

    python tools/contrast_check.py [OUTPUT_DIR] [--palette NAME] [--source ROOT] [--check] [--rings] [--order]
                                   [--live NAME,NAME,...] [--only NAME,...]

Every picture is an offscreen Qt render of the real widgets with invented songs and viewers (the
development preview's simulated Apple Music, tools/preview_sim.py) in a throwaway profile, with an
in-memory keyring and no network. ``--source`` draws another copy of the source (an older commit),
so before and after are the same scenes with the same data. ``--check`` prints what the checker
finds, ``--rings`` the controls whose keyboard focus cannot be seen, and ``--live`` changes the theme
while each surface is open and compares the result with a window that started in that theme. Each
prints nothing but a count when all is well; tests/test_v100_contrast.py runs all three.

The checker looks at pixels, not at the colours the code meant to use. A mark (a word, an icon, an
outline) is compared with the flat colour that really surrounds it, and is judged by its strongest
stable stroke: the edge pixels of every glyph are blends of both colours, so an average would call
good text faint, and a single pixel would call faint text good.

This is a rendering check with stand-in palettes. It is not a WCAG conformance claim, and it cannot
show how a real contrast theme looks or what Narrator says.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import tempfile
import time
from collections import Counter, namedtuple
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path

TOOLS = Path(__file__).resolve().parent

# What GetSysColor answers under a contrast theme. 'light' and 'dark' are Windows' classic High
# Contrast White and Black; 'colour' is an owner's own theme whose selection is a dark blue, close to
# the window colour: it shows whatever still leans on a selection's fill alone.
PALETTES = {
    'light': {'window': (255, 255, 255), 'text': (0, 0, 0), 'highlight': (55, 0, 110),
              'highlight_text': (255, 255, 255), 'hotlight': (0, 0, 159), 'gray': (96, 0, 0),
              'button': (255, 255, 255), 'button_text': (0, 0, 0)},
    'dark': {'window': (0, 0, 0), 'text': (255, 255, 255), 'highlight': (26, 235, 255),
             'highlight_text': (0, 0, 0), 'hotlight': (255, 255, 0), 'gray': (63, 242, 63),
             'button': (0, 0, 0), 'button_text': (255, 255, 255)},
    'colour': {'window': (45, 50, 54), 'text': (255, 255, 255), 'highlight': (0, 90, 158),
               'highlight_text': (255, 255, 255), 'hotlight': (112, 235, 222), 'gray': (166, 166, 166),
               'button': (45, 50, 54), 'button_text': (255, 238, 50)},
}


# ------------------------------------------------------------------------------------- colours

def luminance(rgb) -> float:
    def linear(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


_LUM: dict[int, float] = {}


def _lum(pixel: int) -> float:
    """The luminance of a 0xffRRGGBB pixel (remembered: a render has few distinct colours)."""
    value = _LUM.get(pixel)
    if value is None:
        value = _LUM[pixel] = luminance(((pixel >> 16) & 255, (pixel >> 8) & 255, pixel & 255))
    return value


def contrast(a: int, b: int) -> float:
    x, y = _lum(a), _lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def pixel(rgb) -> int:
    return 0xff000000 | rgb[0] << 16 | rgb[1] << 8 | rgb[2]


def hexed(value: int) -> str:
    return f'#{value & 0xffffff:06X}'


# ------------------------------------------------------------------------------------- the checker

GROUND_AREA = 220       # a flat area this large is a surface; anything smaller is drawn on one
THICK = 6               # a surface holds a solid square this wide; a rule or an outline does not
GLYPH_GAP = 9           # marks this close on one line are one word (or one icon)
STABLE = 3              # a stroke colour counts when at least this many pixels reach it
SPECK = 4               # fewer pixels than this is not a mark anyone reads
ICON = 8                # a part of a word this wide and high is looked at on its own too: it may be an icon
CUT = 6                 # how much of a line a scroll area's edge may leave: a tip too small to judge
HIDDEN = -1             # stands for a picture's pixels: never compared with anything

Mark = namedtuple('Mark', 'x y w h ink ground ratio pixels line')
Mark.__doc__ = """One thing drawn on a surface. ``ink`` is its strongest stable stroke, ``ground`` the flat
colour around it, ``ratio`` their contrast, ``line`` whether it is an outline or rule (not a glyph)."""


def rows_of(image):
    """The image's rows as sequences of 0xffRRGGBB pixels."""
    from PySide6.QtGui import QImage
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    width, height, stride = image.width(), image.height(), image.bytesPerLine() // 4
    data = memoryview(bytes(image.constBits())).cast('I')
    return [data[y * stride:y * stride + width].tolist() for y in range(height)], width, height


class _Sets:
    """Union-find over run numbers."""

    def __init__(self):
        self.parent = []

    def new(self) -> int:
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, i: int) -> int:
        parent = self.parent
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(self, a: int, b: int) -> None:
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def _runs(rows):
    out = []
    for y, row in enumerate(rows):
        x, line = 0, []
        for colour, same in groupby(row):
            n = len(list(same))
            line.append((x, x + n, colour | 0xff000000))
            x += n
        out.append(line)
    return out


def _joined(lines, together, diagonal: int):
    """Number every run and join the ones that touch (``diagonal`` 1 also joins corners) when
    ``together`` says so. Returns (sets, number of each run)."""
    sets, numbers, above, above_ids = _Sets(), [], [], []
    for line in lines:
        ids, j = [sets.new() for _ in line], 0
        for i, run in enumerate(line):
            if i and together(line[i - 1], run):
                sets.join(ids[i - 1], ids[i])
            while j < len(above) and above[j][1] + diagonal <= run[0]:
                j += 1
            k = j
            while k < len(above) and above[k][0] < run[1] + diagonal:
                if together(above[k], run):
                    sets.join(above_ids[k], ids[i])
                k += 1
        numbers.append(ids)
        above, above_ids = line, ids
    return sets, numbers


def _thick(lines, numbers) -> set[int]:
    """The numbers of runs that end a solid block at least THICK pixels wide and high."""
    out, above = set(), []
    for line, ids in zip(lines, numbers):
        here, j = [], 0
        for run, i in zip(line, ids):
            if run[1] - run[0] < THICK:
                continue
            deep = 1
            while j < len(above) and above[j][1] <= run[0]:
                j += 1
            k = j
            while k < len(above) and above[k][0] < run[1]:
                if above[k][2] == run[2] and min(above[k][1], run[1]) - max(above[k][0], run[0]) >= THICK:
                    deep = max(deep, above[k][3] + 1)
                k += 1
            if deep >= THICK:
                out.add(i)
            here.append((*run, deep))
        above = here
    return out


def marks(image, exclude=()) -> list[Mark]:
    """Everything drawn on the image's flat surfaces, words and icons whole. ``exclude`` are
    rectangles (x, y, w, h) that hold a picture (a cover), which has no single colour behind it."""
    rows, width, height = rows_of(image)
    for x, y, w, h in exclude:
        x0, x1 = max(0, x), min(width, x + w)
        for line in rows[max(0, y):min(height, y + h)]:
            line[x0:x1] = [HIDDEN] * max(0, x1 - x0)
    lines = _runs(rows)
    # 1. The surfaces: large areas of exactly one colour, and not only long: a rule across a page has
    # as many pixels as a small panel, but it is drawn on one.
    sets, numbers = _joined(lines, lambda a, b: a[2] == b[2], 0)
    area = Counter()
    for line, ids in zip(lines, numbers):
        for run, i in zip(line, ids):
            area[sets.find(i)] += run[1] - run[0]
    thick = {sets.find(i) for i in _thick(lines, numbers)}
    ground = [[run[2] == HIDDEN or area[sets.find(i)] >= GROUND_AREA and sets.find(i) in thick
               for run, i in zip(line, ids)]
              for line, ids in zip(lines, numbers)]
    # 2. What is drawn on them: everything else, joined where it touches (corners too).
    drawn = [[run for run, g in zip(line, flags) if not g] for line, flags in zip(lines, ground)]
    marks_, ids = _joined(drawn, lambda a, b: a[0] <= b[1] and b[0] <= a[1], 1)
    found: dict[int, dict] = {}
    for y, (line, flags) in enumerate(zip(lines, ground)):
        k = 0
        for n, (run, g) in enumerate(zip(line, flags)):
            if g:
                continue
            mark = found.setdefault(marks_.find(ids[y][k]), {'box': [run[0], y, run[1], y + 1],
                                                            'ink': Counter(), 'around': Counter()})
            k += 1
            box = mark['box']
            box[0], box[2], box[3] = min(box[0], run[0]), max(box[2], run[1]), y + 1
            mark['ink'][run[2]] += run[1] - run[0]
            for m in (n - 1, n + 1):                # the surface on either side
                if 0 <= m < len(line) and flags[m]:
                    mark['around'][line[m][2]] += 1
            for other in (y - 1, y + 1):            # and above and below
                if 0 <= other < height:
                    colour = rows[other][(run[0] + run[1]) // 2]
                    colour |= 0xff000000
                    if colour != run[2]:
                        mark['around'][colour] += 0 if colour not in mark['around'] else 1
    whole = _words(list(found.values()))
    out = []
    for mark in whole:
        around = mark['around']
        around.pop(HIDDEN, None)
        if not around:
            continue                                # the edge of a picture
        x0, y0, x1, y1 = mark['box']
        base = around.most_common(1)[0][0]
        pixels = sum(mark['ink'].values())
        if pixels < SPECK:
            continue
        ink, ratio = _stroke(mark['ink'], base)
        # A large letter's own body is a surface of its own: its edge belongs to it.
        for other, n in around.items():
            if other != base and n >= 4 and contrast(other, base) > ratio:
                ink, ratio = other, contrast(other, base)
        for part in mark.get('icons', ()):          # an icon close to its word is no better for the word
            weaker = _stroke(part, base)
            if weaker[1] < min(ratio, 3.0):         # lost, not only a thin letter softened at its edges
                ink, ratio = weaker
        w, h = x1 - x0, y1 - y0
        out.append(Mark(x0, y0, w, h, ink, base, ratio, pixels, h <= 3 or w <= 3 or pixels < 0.09 * w * h))
    return out


def _stroke(ink: Counter, ground: int):
    """The strongest stroke colour at least STABLE pixels reach (or all of a small mark's)."""
    need, seen = min(STABLE, sum(ink.values())), 0
    ranked = sorted(ink.items(), key=lambda item: -contrast(item[0], ground))
    for colour, n in ranked:
        seen += n
        if seen >= need:
            return colour, contrast(colour, ground)
    return ranked[-1][0], contrast(ranked[-1][0], ground)


def _words(found: list[dict]) -> list[dict]:
    """Join glyphs that stand on one line and close together, on the same surface, into words."""
    def base(mark):
        return mark['around'].most_common(1)[0][0] if mark['around'] else None

    small = [m for m in found if m['box'][3] - m['box'][1] <= 40 and m['box'][2] - m['box'][0] <= 60]
    rest = [m for m in found if m not in small] if len(small) != len(found) else []
    small.sort(key=lambda m: (m['box'][0], m['box'][1]))
    for mark in small:
        x0, y0, x1, y1 = mark['box']
        mark['icons'] = [mark['ink']] if x1 - x0 >= ICON and y1 - y0 >= ICON else []
    open_, done = [], []
    for mark in small:
        x0, y0, x1, y1 = mark['box']
        for word in reversed(open_):
            wx0, wy0, wx1, wy1 = word['box']
            overlap = min(y1, wy1) - max(y0, wy0)
            if x0 - wx1 <= GLYPH_GAP and overlap >= -2 and base(word) == base(mark):
                word['box'] = [wx0, min(y0, wy0), max(x1, wx1), max(y1, wy1)]
                word['ink'] = word['ink'] + mark['ink']
                word['icons'] = word['icons'] + mark['icons']
                word['around'] += mark['around']
                break
        else:
            open_.append(dict(mark))
        still = []
        for word in open_:
            (still if x0 - word['box'][2] <= GLYPH_GAP else done).append(word)
        open_ = still
    return done + open_ + rest


def failures(image, exclude=(), text=4.5, other=3.0, skip=()) -> list[Mark]:
    """The marks that are too weak: 4.5:1 for words and icons, 3:1 for outlines and rules."""
    return [m for m in marks(image, exclude) if m.ratio < (other if m.line else text) and not _inside(m, skip)]


def _inside(m: Mark, places) -> bool:
    return any(x <= m.x and y <= m.y and m.x + m.w <= x + w and m.y + m.h <= y + h for x, y, w, h in places)


def surfaces(image) -> Counter:
    """How many pixels each colour covers, the largest first (``most_common``)."""
    count = Counter()
    for row in rows_of(image)[0]:
        for colour, same in groupby(row):
            count[colour | 0xff000000] += len(list(same))
    return count


def changed(before, after, least=3.0) -> int:
    """How many pixels differ by at least ``least``:1 between two pictures of the same place: what a
    focus ring adds, measured on the ring itself."""
    a, w, h = rows_of(before)
    b, w2, h2 = rows_of(after)
    if (w, h) != (w2, h2):
        raise ValueError(f'The pictures differ in size: {w}x{h} and {w2}x{h2}.')
    return sum(1 for x, y in zip(a, b) if x != y for p, q in zip(x, y)
               if p != q and contrast(p | 0xff000000, q | 0xff000000) >= least)


def same(a, b) -> bool:
    """Whether two pictures show the same thing. Qt draws the edges of very large letters in two
    slightly different ways depending on what it drew before, so edge pixels may differ a little:
    never by 1.3:1, and never over an area (one pixel in 200)."""
    return a == b or (a.size() == b.size() and changed(a, b, 1.3) < STABLE
                      and changed(a, b, 1.0) * 200 < a.width() * a.height())


# ------------------------------------------------------------------------------------- the scenes

class Stage:
    """Spindle's window over the preview's invented Apple Music, posed one surface at a time.

    ``palette`` is a name in PALETTES, or None for the normal theme. The system's answers
    (system.high_contrast and system.system_colors) are replaced, so ``theme()`` can change them
    while the window is open, as Windows does.

    Python's collector is off while a stage is up, and runs before it opens and in ``leave()`` instead.
    Left alone it runs on any thread that allocates, and the palette worker would destroy the widgets of
    an earlier stage while Qt goes through its list of them to change the style: that crashes the process."""

    SIZE = (1280, 860)

    def __init__(self, folder: Path, palette: str | None, *, covers: bool = True):
        self.palette = palette
        self.world = None
        self._kept = []
        self._collects = gc.isenabled()
        gc.disable()
        try:
            gc.collect()
            self.app = _app()
            from spindle.gui import system
            self._replace(system, 'high_contrast', lambda preference='system': self.palette is not None)
            self._replace(system, 'system_colors', lambda: dict(PALETTES[self.palette]) if self.palette else {})
            self._stop_the_clock()
            import preview_sim
            self.sim = preview_sim
            self._build(Path(folder), covers)
        except BaseException:
            self.close()
            raise

    def _replace(self, where, name, value):
        self._kept.append((where, name, getattr(where, name)))
        setattr(where, name, value)

    def _stop_the_clock(self):
        """The same song position and the same time of day in every picture, so two can be compared
        pixel by pixel."""
        from spindle import ui
        from spindle.gui import data, widgets

        class Moment(ui.datetime):
            def strftime(self, _pattern):
                return '21:40'
        self._replace(widgets.Progress, 'current', lambda progress: progress.duration_ms * 0.4)
        self._replace(data, 'local_time', lambda _iso: '21:40')
        self._replace(ui, 'datetime', Moment)

    def _build(self, folder, covers):
        sim = self.sim
        look = folder / 'look'          # the preview writes its own ui.json: this stage's preferences live beside it
        look.mkdir(parents=True, exist_ok=True)
        (look / 'ui.json').write_text(json.dumps({'animated_artwork': False, 'artwork_notice_seen': True,
                                                  'reduce_motion': 'on', 'setup_guide': 'dismissed'}), encoding='utf-8')
        self.world = sim.build_preview(folder, prefs_dir=look)
        win = self.win = self.world.window
        self.dialogs = []
        if not covers:
            self.world.art.missing.update(self.world.art.albums)
        win.settings.twitch_client_id = 'sample'
        win.settings.save()
        self._points()
        sim.apply_scenario(self.world, 'apple')
        win.twitch_state = 'connected'
        win.twitch_connected_at = time.monotonic() - 41 * 60
        for user, message in (('quietfox', '!sr amber tram sable rooms'), ('harbourlight', '!sr northbound kite')):
            win.log(f'Received from @{user}: {message}')
            win.log(f'Replied to @{user}: Added to the list.')
        win.log('Twitch connection failed: no answer from Twitch.')
        for n in range(3):
            win.blocklist.add('artist', f'Sample Band {n}', reason='Asked to keep it off stream',
                              added_by='moderator mod_luna')
        win._update_signals()
        win.settings_page.reload()
        win.show()
        win.resize(*self.SIZE)
        self.pump()

    def _points(self):
        """Channel Points on, with an invented reward. No Twitch call is made."""
        win = self.win
        from spindle.channel_points import MANAGE_SCOPE
        s = win.settings
        s.channel_points_enabled = True
        s.channel_points_reward_id, s.channel_points_reward_title = 'reward-1', 'Request a song'
        s.channel_points_reward_managed = True
        s.save()
        win.points.granted_scopes = {'user:read:chat', 'user:write:chat', MANAGE_SCOPE}
        win.points.broadcaster_type = 'affiliate'

    def pump(self, seconds: float = 0.15) -> None:
        """Let queued restyles, layouts and 0 ms timers finish; longer waits are for the few timers
        that run by the clock."""
        end = time.monotonic() + seconds
        while time.monotonic() < end or getattr(self, 'win', None) is not None and self.win._style_queue:
            self.app.processEvents()
            time.sleep(0.002)

    # ------------------------------------------------------------------ the system changes its mind

    def theme(self, palette: str | None) -> None:
        """Windows' contrast theme changes while Spindle is open."""
        from PySide6.QtCore import QEvent
        self.palette = palette
        self.app.sendEvent(self.win, QEvent(QEvent.Type.ThemeChange))
        self.pump()

    # ------------------------------------------------------------------ surfaces

    def surfaces(self) -> list[str]:
        return [name[len('show_'):].replace('_', '-') for name in type(self).__dict__ if name.startswith('show_')]

    def show(self, name: str):
        """Pose one surface and return the widget to look at."""
        self.leave()
        widget = getattr(self, 'show_' + name.replace('-', '_'))()
        self.win.twitch_connected_at = time.monotonic() - 41.5 * 60
        self.win._refresh_status_now()
        self.pump()
        focus = self.app.focusWidget()
        if focus is not None:
            focus.clearFocus()
        self.pump(0.03)
        return widget

    def leave(self) -> None:
        for dialog in self.dialogs:
            dialog.close()
            if dialog.parent() is not None:         # a list that belongs to its field stays
                dialog.deleteLater()
        self.dialogs = []
        for window in (self.win.listen_window, self.win.mini_window, self.win.micro_window):
            if window is not None and window.isVisible():
                window.hide()
        if not self.win.isVisible():
            self.win.show()
        self.win.resize(*self.SIZE)
        gc.collect()

    def _page(self, key):
        self.win.show_page(key)
        self.pump(0.05)
        return self.win

    def _dialog(self, dialog):
        self.dialogs.append(dialog)
        dialog.show()
        return dialog

    def _settings(self, group):
        self._page('settings')
        self.win.settings_page.refresh()
        self.win.settings_page.scroll_to(group)
        return self.win

    def show_now(self):
        return self._page('now')

    def _guide(self, step):
        win = self.win
        self._page('now')
        win.guide.prefs.setup_guide = 'open'
        win.guide.refresh()
        win.now_page.guide.open_step(step)
        return win

    def show_now_guide_twitch(self):
        return self._guide('twitch')

    def show_now_guide_music(self):
        return self._guide('music')

    def show_now_guide_test(self):
        return self._guide('test')

    def show_now_guide_done(self):
        win = self._guide('test')
        win.guide.prefs.setup_guide, win.guide.finished_now = 'finished', True
        win.guide.refresh()
        return win

    def _no_guide(self):
        guide = self.win.guide
        guide.prefs.setup_guide, guide.finished_now = 'dismissed', False
        guide.refresh()

    def show_now_paused(self):
        self._no_guide()
        win = self._page('now')
        win.settings.requests_enabled = False
        win._update_signals()
        win.twitch_state = 'offline'
        win._update_signals()
        return win

    def _studio(self, tab, row=0):
        win = self.win
        self._no_guide()
        win.settings.requests_enabled, win.twitch_state = True, 'connected'
        win._update_signals()
        self._page('studio')
        win.show_studio_tab(tab)
        self.pump(0.05)
        table = win.studio_page.table
        if table.model_.rowCount() > row:
            table.setCurrentIndex(table.model_.index(row, 0))
        return win

    def show_studio(self):
        return self._studio('next', 1)

    def show_studio_points(self):
        """Channel Points opened over the request's details, with redemptions to look at. The rows are
        given to the interface only: nothing is written."""
        from spindle.channel_points import Redemption
        win = self._studio('next', 1)
        feed = win.points_feed
        feed._timer.stop()
        known = {'broadcaster_id': feed.identity.broadcaster_id, 'client_id': feed.identity.client_id,
                 'user_name': 'quietfox', 'user_input': 'amber tram', 'cost': 500,
                 'reward_title': 'Request a song'}
        feed.items = [(Redemption(reward_id='reward-1', redemption_id='r-1', managed=True, intake='refused',
                                  points='refund_held', **known), False),
                      (Redemption(reward_id='reward-2', redemption_id='r-2', managed=False, intake='refused',
                                  points='external', **known), False)]
        feed.total = 2
        feed.updated.emit()
        win.studio_page.points_attention.expand()
        return win

    def show_now_search(self):
        """The list under Now's request box."""
        win = self.show_now()
        field = win.now_page.command
        completer = field.completer()
        completer.setCompletionPrefix('open')
        completer.complete()
        popup = completer.popup()
        popup.setCurrentIndex(popup.model().index(0, 0))
        self.dialogs.append(popup)
        return popup

    def show_studio_played(self):
        return self._studio('played')

    def show_studio_chat(self):
        return self._studio('chat')

    def show_activity(self):
        return self._page('activity')

    def show_stats(self):
        return self._page('stats')

    def show_settings_music(self):
        return self._settings('music')

    def show_settings_delivery(self):
        return self._settings('delivery')

    def show_settings_rules(self):
        return self._settings('rules')

    def show_settings_blocklist(self):
        win = self._settings('blocklist')
        view = win.settings_page.blocklist_section.view
        view.setCurrentIndex(view.model().index(1, 0))
        return win

    def show_settings_points(self):
        section = self.win.settings_page.points_section
        section._finished('list', [
            {'id': 'reward-1', 'title': 'Request a song', 'cost': 500, 'managed': True, 'enabled': True,
             'input_required': True, 'skips_queue': False},
            {'id': 'reward-2', 'title': 'Hydrate!', 'cost': 100, 'managed': False, 'enabled': True,
             'input_required': False, 'skips_queue': True}])
        return self._settings('points')

    def show_settings_appearance(self):
        return self._settings('appearance')

    def show_settings_export(self):
        return self._settings('export')

    def show_settings_support(self):
        self.win.settings_page.updates._show('9.9.9')          # the update notice, and one found
        return self._settings('diagnostics')

    def show_listen(self):
        self._page('now')
        self.win.open_listen()
        self.win.listen_window.setGeometry(0, 0, *self.SIZE)
        self.win.listen_window.idle.setInterval(3_600_000)      # its controls stay: nobody moves the mouse here
        return self.win.listen_window

    def show_mini(self):
        self.win.open_mini()
        return self.win.mini_window

    def show_micro(self):
        self.win.open_micro()
        return self.win.micro_window

    def show_dialog_confirm(self):
        from spindle.gui.dialogs import ConfirmDialog
        return self._dialog(self.win.style_dialog(ConfirmDialog(
            'Clear waiting requests?', 'Three requests have not been sent yet. They are removed from Spindle.',
            'Clear waiting', detail='Songs already in Playing Next stay there.', parent=self.win)))

    def show_dialog_code(self):
        from spindle.gui.dialogs import DeviceCodeDialog
        return self._dialog(self.win.style_dialog(DeviceCodeDialog('ABCD-EFGH', 'https://example.invalid/', self.win)))

    def show_dialog_about(self):
        from spindle.gui.dialogs import AboutDialog
        return self._dialog(self.win.style_dialog(AboutDialog(self.win, on_guide=lambda: None)))

    def show_dialog_shortcuts(self):
        from spindle.gui.shortcuts import ShortcutsDialog
        return self._dialog(self.win.style_dialog(ShortcutsDialog(self.win)))

    def show_dialog_support(self):
        dialog = self.win.make_support_dialog(choose_path=lambda *_a: '')
        dialog.comment.setPlainText('Requests stopped after I switched scenes.')
        return self._dialog(dialog)

    def show_dialog_error(self):
        from spindle.gui.support import CrashDialog
        return self._dialog(self.win.style_dialog(CrashDialog(
            'KeyError@spindle.gui.studio:refresh:412', fatal=False, copy_text=lambda *_a: '', save_bundle=lambda: None,
            parent=self.win)))

    def show_menu(self):
        """A request's menu, one line chosen as the arrow keys would."""
        from spindle.gui.thread import request_menu
        win = self._studio('next', 1)
        table = win.studio_page.table
        view = table.model_.views[1]
        menu = request_menu(table, view, lambda *_a: None)
        return self._menu(menu)

    def show_menu_player(self):
        from spindle.gui.modes import recovery_menu
        return self._menu(recovery_menu(self.win, self.win))

    def _menu(self, menu):
        self.dialogs.append(menu)
        menu.popup(self.win.pos())
        choices = [a for a in menu.actions() if a.isEnabled() and not a.isSeparator()]
        if choices:
            menu.setActiveAction(choices[0])
        return menu

    # Last: this scenario replaces the requests (an add nobody can confirm, and one that failed).
    def show_studio_look(self):
        if self.world.runtime.session is self.world.apple_session:
            self.sim.apply_scenario(self.world, 'uncertain')
        return self._studio('look')

    def show_now_look(self):
        self.show_studio_look()
        return self._page('now')

    def show_mini_look(self):
        self.show_studio_look()
        return self.show_mini()

    def show_micro_look(self):
        self.show_studio_look()
        return self.show_micro()

    def show_menu_recovery(self):
        self.show_studio_look()
        return self.show_menu_player()

    # ------------------------------------------------------------------ pictures

    @staticmethod
    def picture(widget):
        return widget.grab().toImage()

    @staticmethod
    def pictures_in(widget) -> list:
        """Where covers are drawn: nothing there has one colour behind it."""
        from PySide6.QtCore import QPoint
        from spindle.gui.covers import CoverView
        out = []
        for cover in widget.findChildren(CoverView):
            if cover.isVisible():
                at = cover.mapTo(widget, QPoint(0, 0))
                out.append((at.x(), at.y(), cover.width(), cover.height()))
        return out

    def weak(self, widget, image=None) -> list[Mark]:
        """What is too weak in a surface shown by ``show``. Left out: covers (pictures), and what a
        scroll area's edge cuts through, where only the tip of a letter is left. The arrow of a
        submenu is a graphic, not a word: 3:1."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractScrollArea, QMenu
        cut, arrows = [], []
        for area in widget.findChildren(QAbstractScrollArea):
            view = area.viewport()
            if view.isVisible():
                at = view.mapTo(widget, QPoint(0, 0))
                cut += [(at.x(), y, view.width(), CUT) for y in (at.y(), at.y() + view.height() - CUT)]
        if isinstance(widget, QMenu):
            arrows = [(r.right() - 26, r.y(), 26, r.height())
                      for r in (widget.actionGeometry(a) for a in widget.actions() if a.menu())]
        image = self.picture(widget) if image is None else image
        return [m for m in failures(image, self.pictures_in(widget), skip=cut)
                if not (m.ratio >= 3 and _inside(m, arrows))]

    def close(self) -> None:
        try:
            if self.world is not None and getattr(self, 'win', None) is not None:
                self.leave()
                self.win.hide()
                self.sim.shutdown(self.world)
                self.pump(0.05)
                self.win.history.close()    # the window's clock may have fired in that time and read it again
                from spindle.gui import theme
                theme.CONTRAST.set(False)
                self.app.setStyleSheet('')  # Spindle sets it once: the next stage starts as the program does
        finally:
            while self._kept:
                setattr(*self._kept.pop())
            if self._collects:
                self._collects = False      # closed twice, it does not turn it on under a later stage
                gc.enable()


def _app():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(['spindle-contrast-check'])
    from spindle.gui import brand, fonts
    app.setStyle('Fusion')
    fonts.load_fonts()
    app.setFont(fonts.font('body'))
    app.setWindowIcon(brand.app_icon())
    return app


# ------------------------------------------------------------------------------------- the checks

def unseen(widget, image) -> list[str]:
    """Labels, buttons and fields whose words left no mark at all. Words in exactly the colour behind
    them are part of that colour to ``marks``, so ``failures`` cannot name the worst pair there is."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QAbstractButton, QLabel, QLineEdit, QWidget
    out = []
    for part in widget.findChildren(QWidget):
        if not isinstance(part, (QAbstractButton, QLabel, QLineEdit)) or not part.isVisible() or not part.text():
            continue
        if part.visibleRegion().boundingRect() != part.rect():
            continue                                # cut by a scroll area: its words may be outside
        if not any(m.ratio >= 3 for m in marks(image.copy(QRect(part.mapTo(widget, QPoint(0, 0)), part.size())))):
            out.append(f'nothing is seen of {type(part).__name__} "{part.accessibleName() or part.text()}"')
    return out


def check_marks(stage, widget, image) -> list[str]:
    """Words, icons and lines that are too weak or not there at all, and a ground that is not the
    system's window colour."""
    out = [f'{mark.ratio:.2f}:1 at {mark.x},{mark.y} {mark.w}x{mark.h} {hexed(mark.ink)} on {hexed(mark.ground)}'
           f'{" (line)" if mark.line else ""}' for mark in stage.weak(widget, image)] + unseen(widget, image)
    if stage.palette:
        window = pixel(PALETTES[stage.palette]['window'])
        ground = surfaces(image).most_common(1)[0][0]
        if ground != window:
            out.append(f'the ground is {hexed(ground)}, not the window colour {hexed(window)}')
    return out


def check_rings(stage, widget, seen: set) -> list[str]:
    """Controls the Tab key reaches whose focus cannot be seen: a ring changes at least as many pixels
    as the control is wide and high together (half its outline), by 3:1 each."""
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtWidgets import QAbstractSpinBox, QWidget
    out = []
    widget.window().activateWindow()
    for control in widget.findChildren(QWidget):
        if (not control.isVisible() or not control.isEnabled() or not control.focusPolicy() & Qt.FocusPolicy.TabFocus
                or isinstance(control.parent(), QAbstractSpinBox)):     # its field: the box draws the ring
            continue
        shown = control.visibleRegion().boundingRect()
        name = control.accessibleName() or (control.text() if hasattr(control, 'text') else '')
        kind = (type(control).__name__, name, control.width())
        if shown.isEmpty() or kind in seen:
            continue
        seen.add(kind)
        place = QRect(control.mapTo(widget, QPoint(0, 0)), control.size()).adjusted(-4, -4, 4, 4)
        focused = stage.app.focusWidget()
        if focused is not None:
            focused.clearFocus()
        stage.app.processEvents()
        before = widget.grab(place).toImage()
        control.setFocus(Qt.FocusReason.TabFocusReason)
        stage.app.processEvents()
        got, need = changed(before, widget.grab(place).toImage()), shown.width() + shown.height()
        if not control.hasFocus() or got < need:
            out.append(f'no visible focus ring on {kind[0]} "{name}": {got} pixels of {need}')
    return out


def tab_order(widget) -> list[str]:
    """What the Tab key visits, in order."""
    from PySide6.QtCore import Qt
    out, at = [], widget.window()
    while True:
        at = at.nextInFocusChain()
        if at is None or at is widget.window():
            return out
        if widget.isAncestorOf(at) and at.isVisible() and at.focusPolicy() & Qt.FocusPolicy.TabFocus:
            out.append(f'{type(at).__name__} {at.accessibleName() or (at.text() if hasattr(at, "text") else "")}')


def check_live(make_stage, start, turns, only) -> list[str]:
    """Change the theme while each surface is open, and compare every step, pixel by pixel, with the
    same surface in a window that started in that theme."""
    fresh = {}
    for turn in dict.fromkeys(turns):
        with make_stage(turn) as stage:
            for surface in only or stage.surfaces():
                fresh[surface, turn] = stage.picture(stage.show(surface))
    out = []
    with make_stage(start) as stage:
        for surface in only or stage.surfaces():
            stage.theme(start)
            widget = stage.show(surface)
            for turn in turns:
                stage.theme(turn)
                for _ in range(20):         # long titles are laid out again a few passes later
                    if same(stage.picture(widget), fresh[surface, turn]):
                        break
                    stage.pump()
                if not same(stage.picture(widget), fresh[surface, turn]):
                    out.append(f'{surface}: changed to {turn or "normal"}, it differs from a window started there')
    return out


# ------------------------------------------------------------------------------------- command line

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('out', type=Path, nargs='?', help='a folder for the pictures')
    parser.add_argument('--palette', default='', help='light, dark, colour or normal (default: the first three)')
    parser.add_argument('--source', type=Path, default=TOOLS.parent, help='the source tree to draw')
    parser.add_argument('--check', action='store_true', help='print the words, icons and lines that are too weak')
    parser.add_argument('--rings', action='store_true', help='print the controls whose keyboard focus cannot be seen')
    parser.add_argument('--order', action='store_true', help='print what the Tab key visits')
    parser.add_argument('--live', default='', help='change through these palettes while each surface is open, '
                                                   'e.g. normal,light,dark,normal, and compare')
    parser.add_argument('--only', default='', help='surfaces to draw, separated by commas')
    args = parser.parse_args(argv)
    if any(name == 'spindle' or name.startswith('spindle.') for name in sys.modules):
        raise RuntimeError('Spindle was imported before the throwaway profile was set.')
    source = args.source.resolve()
    sys.path[:0] = [str(source), str(source / 'tools')]
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')        # offscreen Qt finds no fonts otherwise
    os.environ.pop('QT_SCALE_FACTOR', None)
    import stage2_evidence as evidence
    evidence._memory_keyring()
    evidence._no_network()

    @contextmanager
    def make_stage(palette, covers=True):
        folder = Path(tempfile.mkdtemp(prefix='spindle-contrast-'))
        os.environ['LOCALAPPDATA'] = str(folder)
        stage = Stage(folder, palette, covers=covers)
        try:
            yield stage
        finally:
            stage.close()
            evidence._remove(folder)

    def named(palette):
        return None if palette == 'normal' else palette

    only = [name for name in args.only.split(',') if name]
    problems = 0

    def say(where, lines):
        nonlocal problems
        problems += len(lines)
        for line in lines:
            print(f'{where}: {line}', flush=True)
    if args.live:
        start, *turns = (named(p) for p in args.live.split(','))
        say('live', check_live(make_stage, start, turns, only))
        print(f'{problems} problems', flush=True)
        return 1 if problems else 0
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    for name in [args.palette] if args.palette else list(PALETTES):
        with make_stage(named(name), covers=not args.check) as stage:
            seen = set()
            for surface in only or stage.surfaces():
                widget = stage.show(surface)
                image = stage.picture(widget)
                if args.out:
                    image.save(str(args.out / f'{surface}--{name}.png'))
                if args.check:
                    say(f'{surface}--{name}', check_marks(stage, widget, image))
                if args.order:
                    print(f'{surface}: ' + ' > '.join(tab_order(widget)), flush=True)
                if args.rings:
                    say(f'{surface}--{name}', check_rings(stage, widget, seen))
    if args.check or args.rings:
        print(f'{problems} problems', flush=True)
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
