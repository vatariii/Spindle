"""The Now page: the current song as the room, with Up next on its thread."""
from __future__ import annotations

import html

from datetime import datetime

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QLinearGradient, QPainter, QPen,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QCompleter, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

from ..request_mode import how_viewers_request
from . import anim, fonts, icons, theme
from .anim import MOTION
from .atmosphere import qcolor
from .covers import CoverView, rounded
from .theme import TEXT
from .thread import ThreadView
from .widgets import (Avatar, ElidedLabel, Panel, Progress, SignalLine, button, clear_scroll, discard, hbox, plain_tip,
                      rule, text, tone_color, vbox)
from .widgets import wrapped_lines as _wrapped_lines

ACTIVITY_ICONS = {'request': 'chat', 'confirmed': 'check', 'accepted': 'delivery', 'playing': 'now', 'attention': 'retry',
                  'twitch': 'twitch', 'settings': 'settings', 'info': 'activity'}


def classify(message: str) -> str:
    """The kind of an activity line. Three kinds are kept apart, as everywhere in Spindle:
    'confirmed' (Spindle read the song back in Apple Music after placing it), 'accepted' (Spotify
    acknowledged an add: not proof of where it landed) and 'playing' (a matching song was seen
    playing: not proof it was the request's own copy). A line that says nothing was added or sent
    is never shown as a success."""
    lower = message.lower()
    if lower.startswith('received from @') or 'requested' in lower:
        return 'request'
    if ' accepted request #' in lower:
        return 'accepted'
    if 'nothing was added' in lower or 'nothing was sent' in lower or 'needs a look' in lower \
            or 'could not' in lower or 'error' in lower or 'turned off' in lower or 'failed' in lower:
        return 'attention'
    if 'observed playing' in lower or 'seen playing' in lower or 'seen starting again' in lower:
        return 'playing'
    if 'confirmed' in lower or 'is next in apple music' in lower or 'added to' in lower:
        return 'confirmed'
    if 'twitch' in lower:
        return 'twitch'
    if 'started playing' in lower or 'now playing' in lower:
        return 'playing'
    if 'settings' in lower or 'enabled' in lower or 'disabled' in lower:
        return 'settings'
    return 'info'


def friendly(message: str) -> str:
    """Chat lines read as sentences; every other message is the backend's own wording."""
    if message.startswith('Received from @') and ': ' in message:
        who, said = message[len('Received from @'):].split(': ', 1)
        if said.lower().startswith('!sr ') and len(said) > 4:
            return f'@{who} requested “{said[4:].strip()}”'
        return f'@{who} in chat: {said}'
    return message


class ActivityLine(QWidget):
    """One line of the activity feed: time, a small icon, the backend's own sentence."""

    def __init__(self, tokens, when: str, message: str, kind: str, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.when, self.message, self.kind = when, friendly(message), kind
        self.setAccessibleName(f'{when} {message}')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._fm = QFontMetrics(fonts.font('body'))
        self.setMinimumHeight(self._fm.lineSpacing() + 8)

    def set_entry(self, when: str, message: str, kind: str) -> None:
        """Show another entry in this same line (the feed reuses its lines)."""
        message = friendly(message)
        if (when, message, kind) == (self.when, self.message, self.kind):
            return
        self.when, self.message, self.kind = when, message, kind
        self.setAccessibleName(f'{when} {message}')
        self.updateGeometry()
        self.update()

    MAX_LINES = 3

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        lines = len(_wrapped_lines(self.message, fonts.font('body'), max(80, width - 78), self.MAX_LINES))
        return max(1, lines) * self._fm.lineSpacing() + 8

    def sizeHint(self):
        return QSize(400, self.heightForWidth(400))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        line = self._fm.lineSpacing()
        p.setFont(fonts.font('number_small'))
        p.setPen(qcolor(tk.muted))
        p.drawText(QRectF(0, 1, 50, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.when)
        color = tone_color(tk, {'attention': 'bad', 'confirmed': 'ok'}.get(self.kind, 'muted'))
        icons.paint(p, ACTIVITY_ICONS.get(self.kind, 'activity'), QRectF(54, 1 + (line - 15) / 2, 15, 15), color, 1.4)
        body = fonts.font('body')
        p.setFont(body)
        p.setPen(qcolor(theme.ink(0.94, tk)))
        # Whole lines only: when the panel is short of room, the last line that fits ends with an
        # ellipsis instead of being cut through (the full sentence is the accessible name).
        room = max(1, min(self.MAX_LINES, (self.height() - 8 + 2) // line))
        for n, part in enumerate(_wrapped_lines(self.message, body, max(80, self.width() - 78), room)):
            p.drawText(QRectF(78, 1 + n * line, self.width() - 78, line),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), part)
        p.end()


def _elide_lines(text, font, width, lines):
    """Wrap `text` at `width` and end it after `lines` lines with an ellipsis on the last one."""
    from PySide6.QtGui import QTextLayout, QTextOption
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    starts = []
    while len(starts) < lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        starts.append(line.textStart())
    layout.endLayout()
    if not starts:
        return text
    last = starts[-1]
    tail = QFontMetrics(font).elidedText(text[last:].strip(), Qt.TextElideMode.ElideRight, int(width))
    # A line broken inside one long word is broken for the label too: it wraps between words only.
    for start in reversed(starts[1:]):
        if not text[start - 1].isspace():
            text = text[:start] + '\n' + text[start:]
            last += 1
    return text[:last] + tail


class TitleLabel(QLabel):
    """The song title in serif display type, shrinking to fit at most two lines."""

    # With fit_height, the label's own height is a limit too, and the type may go below min_px
    # (to this floor) rather than be clipped. Only for labels placed with setGeometry (Listen):
    # inside a layout the height follows the font, so it must not limit it.
    HEIGHT_FLOOR = 28

    def __init__(self, role='hero', max_px=54, min_px=30, parent=None, fit_height=False):
        super().__init__(parent)
        self.role, self.max_px, self.min_px = role, max_px, min_px
        self.fit_height = fit_height
        self.room = None        # a height limit set by the parent (the Now hero in a small window)
        self.setWordWrap(True)
        self.setFont(fonts.font(role, max_px))
        self.setTextFormat(Qt.TextFormat.PlainText)

    def fit(self):
        full = getattr(self, '_full', None)
        full = self.text() if full is None else full
        width = max(100, self.width())
        room = self.height() if self.fit_height and self.height() > 0 else self.room
        floor = self.min_px if room is None else min(self.min_px, self.HEIGHT_FLOOR)
        size = self.max_px
        while size > floor:
            fm = QFontMetrics(fonts.font(self.role, size))
            rect = fm.boundingRect(QRect(0, 0, width, 2000), int(Qt.TextFlag.TextWordWrap), full)
            if (rect.height() <= fm.lineSpacing() * 2 + 2 and rect.width() <= width
                    and (room is None or rect.height() <= room)):
                break
            size = max(floor, size - 2)
        font = fonts.font(self.role, size)
        self.setFont(font)
        # Still too tall at the floor (a very long title, or a small window): end the last line
        # that fits with an ellipsis instead of clipping, and keep the full title as a tooltip.
        fm = QFontMetrics(font)
        rect = fm.boundingRect(QRect(0, 0, width, 4000), int(Qt.TextFlag.TextWordWrap), full)
        fits = (rect.height() <= fm.lineSpacing() * 2 + 2 and rect.width() <= width
                and (room is None or rect.height() <= room))
        lines = 2 if room is None or fm.height() + fm.lineSpacing() <= room else 1
        shown = full if fits else _elide_lines(full, font, width, lines)
        if shown != QLabel.text(self):
            QLabel.setText(self, shown)
        self.setToolTip(plain_tip(full) if shown != full else '')

    def setText(self, value):
        self._full = value or ''
        super().setText(self._full)
        self.fit()

    def least_height(self, width: int) -> int:
        """What the whole title needs at the smallest size it is meant for, up to two lines."""
        fm = QFontMetrics(fonts.font(self.role, self.min_px))
        full = getattr(self, '_full', None) or self.text()
        two = len(_wrapped_lines(full, fonts.font(self.role, self.min_px), max(100, width), 2)) > 1
        return fm.height() + (fm.lineSpacing() if two else 0) + 2

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class Attribution(QWidget):
    def __init__(self, tokens, parent=None, player=None):
        super().__init__(parent)
        self.tokens = tokens
        self.player = player or (lambda: 'Apple Music')
        row = hbox(self, spacing=12)
        self.avatar = Avatar(tokens, 36)
        row.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignTop)
        col = vbox(spacing=1)
        self.line = QLabel()
        self.line.setTextFormat(Qt.TextFormat.RichText)
        # The column decides the width; a long handle is shortened to it, never clipped.
        self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.line.setMinimumWidth(1)
        self.detail = text('', 'small', 'muted')
        col.addWidget(self.line)
        col.addWidget(self.detail)
        row.addLayout(col, 1)
        self.kind, self.who, self.sub = 'none', '', ''

    def set(self, kind: str, who: str, detail: str):
        self.kind, self.who, self.sub = kind, who, detail
        self.render()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.kind != 'you':
            self.render()       # a long handle or player name is shortened to the new width

    def render(self):
        tk = self.tokens()
        serif = fonts.font('attribution')
        sans = fonts.font('handle', 17)
        muted = 'rgba({},{},{},{:.2f})'.format(*tk.muted[:3], tk.muted[3])
        accent = 'rgb({},{},{})'.format(*tk.accent[:3])
        serif_css = f"font-family:'{serif.family()}'; font-style:italic; font-size:{serif.pixelSize()}px; color:{muted};"
        sans_css = f"font-family:'{sans.family()}'; font-weight:600; font-size:{sans.pixelSize() - 1}px; color:{accent};"
        if self.kind != 'viewer':
            self.line.setToolTip('')        # an earlier song's requester
        if self.kind == 'viewer':
            who = self.who
            room = self.line.width()
            if room > 1:
                handle = QFont(sans)
                handle.setPixelSize(max(1, sans.pixelSize() - 1))
                lead = QFontMetrics(serif).horizontalAdvance('requested by ')
                who = QFontMetrics(handle).elidedText(who, Qt.TextElideMode.ElideRight, max(40, room - lead - 6))
            self.line.setToolTip(plain_tip(self.who) if who != self.who else '')
            self.line.setText(f'<span style="{serif_css}">requested by </span>'
                              f'<span style="{sans_css}">{html.escape(who)}</span>')
            self.avatar.set_letter(self.who.lstrip('@'))
            self.detail.setText(self.sub)
        elif self.kind == 'you':
            self.line.setText(f'<span style="{serif_css}">added by </span><span style="{sans_css}">you</span>')
            self.avatar.set_letter('Y')
            self.detail.setText('Requested in Spindle')
        else:
            line = f'from your own {self.player()}'
            if self.line.width() > 1:
                line = QFontMetrics(serif).elidedText(line, Qt.TextElideMode.ElideRight, self.line.width() - 6)
            self.line.setText(f'<span style="{serif_css}">{html.escape(line)}</span>')
            self.avatar.set_letter('')
            self.detail.setText('Not a viewer request')
        self.setAccessibleName(self.line.text() and (f'Requested by {self.who}' if self.kind == 'viewer'
                                                     else 'Added by you' if self.kind == 'you'
                                                     else 'Not a viewer request'))


class Hero(QWidget):
    """Cover on the left, the song in editorial type on the right."""

    ARTIST_LINES = 2        # a long credit ends with an ellipsis; the title keeps the room

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        tokens = ctx.tokens
        self.cover = CoverView(ctx.session, ctx.atmosphere, parent=self)
        self.block = QWidget(self)
        col = vbox(self.block, spacing=6)
        col.addStretch(1)
        self.title = TitleLabel('hero', 56, 32)
        self.artist = ElidedLabel('artist', lines=self.ARTIST_LINES)
        self.album = text('', 'album', 'muted')
        self._album_full = ''
        self.attribution = Attribution(tokens, player=getattr(ctx, 'player_name', None))
        self.progress = Progress(tokens)
        col.addWidget(self.title)
        col.addSpacing(6)
        col.addWidget(self.artist)
        col.addWidget(self.album)
        col.addSpacing(18)
        col.addWidget(self.attribution)
        col.addStretch(2)
        col.addWidget(self.progress)
        self.setMinimumHeight(300)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        side = int(min(h, w * 0.47, 470))
        self.cover.setGeometry(0, (h - side) // 2, side, side)
        self.fit_text()
        self.ctx.field_geometry_changed()

    def fit_text(self):
        """Place the words beside the cover for the song shown now (its lines, and who asked for it)."""
        w, h, side = self.width(), self.height(), self.cover.width()
        gap = 40
        bx = side + gap
        block_w, block_h = max(160, w - bx), int(side * 0.92)
        # In a small window the title gets the height the other lines leave, so it shrinks or ends
        # with an ellipsis instead of being squeezed and clipped. The block is as tall as the cover,
        # or a little taller when the title's two lines need it.
        others = 8 * 6 + 24 + sum(
            x.heightForWidth(block_w) if x.hasHeightForWidth() else x.sizeHint().height()
            for x in (self.artist, self.album, self.attribution, self.progress) if not x.isHidden())
        block_h = max(block_h, min(h, others + self.title.least_height(block_w)))
        self.block.setGeometry(bx, (h - block_h) // 2, block_w, block_h)
        self._fit_album(block_w)
        self.title.room = max(self.title.HEIGHT_FLOOR, block_h - others)
        self.title.fit()

    def set_album(self, value: str):
        self._album_full = value or ''
        self._fit_album(self.block.width())

    def _fit_album(self, width: int):
        """One line: a long album name ends with an ellipsis instead of being cut mid-letter; the full
        name stays in the tooltip and the accessible name."""
        full = self._album_full
        shown = self.album.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, max(0, int(width)))
        if shown != self.album.text():
            self.album.setText(shown)
        self.album.setToolTip(plain_tip(full) if shown != full else '')
        self.album.setAccessibleName(full)

    def cover_center_in(self, widget) -> QPointF:
        rect = self.cover.geometry()
        center = self.mapTo(widget, rect.center())
        return QPointF(center)

    def cover_radius(self) -> float:
        return self.cover._cover_rect().width() / 2


class Flight(QWidget):
    """A waiting request's cover flying into the hero as its song starts (520 ms)."""

    def __init__(self, parent, image: QImage, start: QRectF, end: QRectF, radius_end: float):
        super().__init__(parent)
        self.image, self.start, self.end, self.radius_end = image, start, end, radius_end
        self.t = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        MOTION.run(self, anim.BASE, self._step, on_done=self.deleteLater)

    def _step(self, t):
        self.t = t
        self.update()

    def paintEvent(self, event):
        t = self.t
        r = QRectF(self.start.x() + (self.end.x() - self.start.x()) * t,
                   self.start.y() + (self.end.y() - self.start.y()) * t,
                   self.start.width() + (self.end.width() - self.start.width()) * t,
                   self.start.height() + (self.end.height() - self.start.height()) * t)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setOpacity(1.0 - max(0.0, t - 0.85) / 0.15)
        p.setClipPath(rounded(r, 6 + (self.radius_end - 6) * t))
        p.drawImage(r, self.image)
        p.end()


PLACEHOLDER = 'Request a song: title and artist'
APPEAR_HERE = 'Requests appear here in the order they play.'


def up_next_summary(views, held: int, player: str) -> str:
    """One line over Up next, counted by what is actually known about each request: confirmed in Apple
    Music, accepted by another service (not proof), being sent, in line, waiting while sending is
    paused, needing a look, and held for a provider that is not active."""
    counts = {}
    for v in views:
        counts[v.key] = counts.get(v.key, 0) + 1
    accepted = sum(v.key == 'next' and getattr(v, 'provider', 'apple_music') != 'apple_music' for v in views)
    parts = []
    if counts.get('next', 0) - accepted:
        parts.append(f"{counts['next'] - accepted} next in Apple Music")
    if accepted:
        parts.append(f'{accepted} accepted by {player}')
    sending = counts.get('placing', 0) + counts.get('checking', 0)
    if sending:
        parts.append(f'{sending} being sent')
    if counts.get('line'):
        parts.append(f"{counts['line']} in Spindle's line")
    if counts.get('off'):
        parts.append(f"{counts['off']} waiting while sending is paused")
    if counts.get('look'):
        parts.append(f"{counts['look']} {'needs' if counts['look'] == 1 else 'need'} a look")
    if held:
        parts.append(f'{held} held for another provider')
    return ', '.join(parts)
REQUEST_COMMANDS = ('!sr', '!request', '!songrequest')


def local_request_text(raw: str) -> tuple[str, str]:
    """What the request box sends, from what was typed or pasted: (song, problem).

    A pasted chat command ("!sr Paper Comets Juniper Vale") is a request for the words after it.
    Any other chat command is not something the box can do, and nothing is sent; nor is a bare
    "!sr". ``problem`` says why in plain words, and is '' when there is a song to request."""
    value = (raw or '').strip()
    if not value.startswith('!'):
        return value, ''
    head, _, rest = value.partition(' ')
    if head.lower() in REQUEST_COMMANDS:
        rest = rest.strip()
        if not rest:
            return '', f'Type a song title and artist after {head}.'
        return rest, ''
    return '', (f'{head} is a chat command. Type it in your Twitch chat; this box only takes song requests '
                '(title and artist).')


class StatePill(QPushButton):
    """A short state on Now's top strip that is also a control: a light or a pause mark, then
    words. The words and the mark carry the state, never colour alone."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.word, self.tone, self.mark = '', 'muted', 'dot'
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(fonts.font('small'))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_state(self, word: str, tone: str, mark: str, name: str, description: str):
        changed = (word, tone, mark) != (self.word, self.tone, self.mark)
        self.word, self.tone, self.mark = word, tone, mark
        self.setText(word)
        self.setAccessibleName(name)
        self.setAccessibleDescription(description)
        self.setToolTip(description)
        if changed:
            self.updateGeometry()
            self.update()

    def sizeHint(self):
        fm = QFontMetrics(fonts.font('small'))
        return QSize(fm.horizontalAdvance(self.word) + 40, max(30, fm.height() + 14))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hover = self.underMouse()
        if tk.high_contrast:
            p.setPen(QPen(qcolor(tk.focus if self.hasFocus() or hover else tk.text), 2 if self.hasFocus() else 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if self.hasFocus():
                r = r.adjusted(0.5, 0.5, -0.5, -0.5)
        else:
            p.setPen(QPen(qcolor(tk.focus) if self.hasFocus() else qcolor(TEXT, 0.26 if hover else 0.16),
                          1.4 if self.hasFocus() else 1))
            p.setBrush(qcolor(TEXT, 0.07 if hover else 0.035))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        color = tone_color(tk, self.tone)
        cx, cy = 16, r.center().y()
        if self.mark == 'pause':
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(cx - 4.5, cy - 5, 3.2, 10), 1, 1)
            p.drawRoundedRect(QRectF(cx + 1.3, cy - 5, 3.2, 10), 1, 1)
        else:
            # Open is a full light, closed an empty one, in a contrast theme (one colour for both).
            hollow = tk.high_contrast and self.tone != 'ok'
            p.setPen(QPen(color, 1.5) if hollow else Qt.PenStyle.NoPen)
            p.setBrush(Qt.BrushStyle.NoBrush if hollow else color)
            p.drawEllipse(QPointF(cx, cy), 4, 4)
        p.setFont(fonts.font('small'))
        p.setPen(qcolor(theme.ink(0.92, tk)))
        p.drawText(QRectF(28, 0, self.width() - 36, self.height()), Qt.AlignmentFlag.AlignVCenter, self.word)
        p.end()


class NoteLine(QWidget):
    """One note Now keeps while a state needs the owner: a mark, a sentence and its action."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        row = hbox(self, (0, 2, 0, 2), 10)
        self.mark = QLabel()
        self.mark.setFixedSize(16, 16)
        row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        self.label = text('', 'small', None, wrap=True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.label, 1)
        self.button = button('')
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        self.note = None

    def set_note(self, note):
        self.note = note
        tk = self.tokens()
        icon = {'bad': 'diamond', 'wait': 'info'}.get(note.tone, 'info')
        self.mark.setPixmap(icons.icon(icon, tone_color(tk, note.tone), 16).pixmap(16, 16))
        self.label.setText(note.text)
        self.setAccessibleName(note.text)
        self.button.setVisible(bool(note.action))
        if note.action:
            self.button.setText(note.label)
            self.button.setAccessibleName(f'{note.label}: {note.text}')


class CommandField(QLineEdit):
    """Request a song (the existing local request) or run an existing action."""

    def __init__(self, actions: dict, parent=None):
        super().__init__(parent)
        self.actions = actions
        self.setProperty('search', True)
        self.setFont(fonts.font('body'))
        self.setPlaceholderText(PLACEHOLDER)
        self.setAccessibleName('Request a song by title and artist, or type a page name to open it')
        self.setMinimumWidth(320)
        self.setMaximumWidth(520)
        self.setClearButtonEnabled(True)
        completer = QCompleter(sorted(actions), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.popup().setFont(fonts.font('body'))
        completer.popup().setProperty('popup', True)    # a window of its own: a contrast theme gives it a ground
        self.setCompleter(completer)
        completer.activated.connect(self._run_action)

    def _run_action(self, name):
        action = self.actions.get(name)
        if action:
            # The completer also forwards its Enter key to this field: without this,
            # returnPressed would run the same action a second time.
            self._just_ran = True
            QTimer.singleShot(0, self._settle)
            action()

    def _settle(self):
        self._just_ran = False
        self.clear()

    def refresh_actions(self):
        """The actions changed (for example a provider's own): offer the current ones."""
        model = self.completer().model()
        if hasattr(model, 'setStringList'):
            model.setStringList(sorted(self.actions))

    def run_or_none(self) -> bool:
        if getattr(self, '_just_ran', False):
            return True
        action = self.actions.get(self.text().strip())
        if action:
            self.clear()
            action()
            return True
        return False

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        icons.paint(p, 'search', QRectF(11, (self.height() - 16) / 2, 16, 16), qcolor(theme.ink(0.55)), 1.5)
        if not self.text() and not self.hasFocus():
            p.setFont(fonts.font('caption'))
            hint = 'Ctrl K'
            fm = p.fontMetrics()
            w = fm.horizontalAdvance(hint) + 12
            r = QRectF(self.width() - w - 10, (self.height() - 20) / 2, w, 20)
            p.setPen(qcolor(theme.line(0.18)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 4, 4)
            p.setPen(qcolor(theme.ink(0.5)))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, hint)
        p.end()


class Notice(Panel):
    """The first-launch artwork notice. Nothing is looked up until it has been answered."""

    accepted = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        row = hbox(self, (16, 14, 16, 14), 14)
        shield = QLabel()
        shield.setFixedSize(20, 20)
        icons.give(shield, 'shield', 0.8, 20, role='label')
        row.addWidget(shield, 0, Qt.AlignmentFlag.AlignTop)
        col = vbox(spacing=8)
        col.addWidget(text('Animated covers', 'body_strong'))
        col.addWidget(text(
            "To find an album's motion cover, Spindle sends the current song's artist and album name to "
            'artwork.m8tec.top, an independent artwork service that isn’t run by Apple or Spindle (and, if it has '
            "no answer, to Apple's iTunes catalog). Covers for requests in the list come from Apple by song ID. "
            "Your Twitch account, viewers' names, Apple ID, queue and history are never sent. Videos are kept on "
            'this PC. You can change this any time in Settings, Appearance and artwork.', 'small', 'muted', wrap=True))
        buttons = hbox(spacing=8)
        self.allow = button('Use animated covers', 'primary')
        self.still = button('Keep still covers')
        buttons.addWidget(self.allow)
        buttons.addWidget(self.still)
        buttons.addStretch(1)
        col.addLayout(buttons)
        row.addLayout(col, 1)
        self.allow.clicked.connect(lambda: self.accepted.emit(True))
        self.still.clicked.connect(lambda: self.accepted.emit(False))


class GuideEdge(QWidget):
    """Drawn over the setup guide's scroll area: the lower edge fades, with a chevron, while more of
    the guide is below, and a ring shows when the area itself has the keyboard. Never takes a click."""

    FADE = 52

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def more_below(self) -> bool:
        bar = self.area.verticalScrollBar()
        return bar.value() < bar.maximum()

    def paintEvent(self, event):
        tk = self.area.card.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.more_below():
            width = self.area.viewport().width()
            r = QRectF(1, self.height() - self.FADE, width - 2, self.FADE)
            if tk.high_contrast:
                # No fade: words half gone are the one thing a contrast theme must not show. A plain
                # band under a line says the same.
                r = QRectF(1, self.height() - 26, width - 2, 25)
                p.fillRect(r, qcolor(tk.base))
                p.fillRect(QRectF(r.left(), r.top(), r.width(), 1), qcolor(tk.text))
            else:
                fade = QLinearGradient(r.topLeft(), r.bottomLeft())
                fade.setColorAt(0.0, qcolor(tk.base, 0.0))
                fade.setColorAt(0.55, qcolor(tk.base, 0.88))
                fade.setColorAt(1.0, qcolor(tk.base, 0.98))
                p.fillRect(r, fade)
            icons.paint(p, 'chevron', QRectF(r.center().x() - 9, r.bottom() - 21, 18, 18),
                        qcolor(theme.ink(0.86, tk)), 1.7)
        if self.area.hasFocus():
            p.setPen(QPen(qcolor(tk.focus), 2 if tk.high_contrast else 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        p.end()


class GuideScroll(QScrollArea):
    """Holds the setup guide in Now's right column: as tall as the card wants when there is room,
    never taller, and scrolling (not cutting) when a short window gives it less. It says so (a
    bar that is easy to see and a faded lower edge), and all of it can be reached from the keyboard:
    the area scrolls with the arrow, Page, Home and End keys, and a control that takes the focus is
    brought into view."""

    def __init__(self, card, parent=None):
        super().__init__(parent)
        self.card = card
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.setProperty('guide', True)         # its bar is drawn stronger (widgets.stylesheet)
        self.setAccessibleName('Setup guide')
        self.setWidget(card)
        clear_scroll(self)
        card.installEventFilter(self)
        self.edge = GuideEdge(self)
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(lambda _v: self.edge.update())
        bar.rangeChanged.connect(self._range_changed)
        across = self.horizontalScrollBar()     # up and down only: a wide control never shifts the card
        across.valueChanged.connect(lambda v: across.setValue(0) if v else None)
        self._range_changed(bar.minimum(), bar.maximum())
        QApplication.instance().focusChanged.connect(self._follow_focus)

    def _range_changed(self, _low, high):
        """A stop for the keyboard only while there is something to scroll."""
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if high > 0 else Qt.FocusPolicy.NoFocus)
        self.edge.update()

    def _follow_focus(self, _old, now):
        """Tab inside the area already scrolls; this covers focus that comes in from outside it
        (Shift+Tab from below, a step opened from elsewhere)."""
        if now is not None and self.isVisible() and self.card.isAncestorOf(now):
            self.ensureWidgetVisible(now, 0, GuideEdge.FADE)

    def keyPressEvent(self, event):
        bar = self.verticalScrollBar()
        if event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End) and bar.maximum() > 0:
            bar.setValue(bar.minimum() if event.key() == Qt.Key.Key_Home else bar.maximum())
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.edge.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.edge.update()

    def _content_height(self) -> int:
        width = max(self.viewport().width(), self.width(), 200)
        h = self.card.heightForWidth(width)
        return h if h > 0 else self.card.sizeHint().height()

    def sizeHint(self):
        return QSize(self.card.sizeHint().width(), self._content_height())

    def minimumSizeHint(self):
        return QSize(0, min(self._content_height(), 160))

    def eventFilter(self, obj, event):
        if obj is self.card and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.edge.setGeometry(self.rect())
        self.edge.raise_()
        self.updateGeometry()


class NowPage(QWidget):
    # Up next: about 30 % of the page, at least 320 logical px (the smallest window) and at most 440.
    UP_NEXT_MIN, UP_NEXT_MAX, UP_NEXT_SHARE = 320, 440, 0.30

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.observer = None        # the setup guide (onboarding.SetupGuide), told when anything changes here
        tokens = ctx.tokens
        page = vbox(self, (40, 24, 36, 24), 14)
        top = hbox(spacing=12)
        self.command = CommandField(ctx.actions)
        top.addWidget(self.command, 1)
        self.request_button = button('Request', 'primary')
        self.request_button.setVisible(False)
        top.addWidget(self.request_button)
        top.addSpacing(4)
        # Requests open or paused (intake), a control; sending paused (delivery) shown apart from it.
        self.requests_pill = StatePill(tokens)
        self.requests_pill.setCheckable(True)
        self.requests_pill.setChecked(True)
        self.requests_pill.toggled.connect(self._intake_toggled)
        top.addWidget(self.requests_pill)
        self.sending_pill = StatePill(tokens)
        self.sending_pill.setVisible(False)
        self.sending_pill.clicked.connect(lambda: ctx.show_page('studio'))
        top.addWidget(self.sending_pill)
        self.signals = SignalLine(tokens)
        top.addWidget(self.signals, 0)
        page.addLayout(top)
        outer = hbox(spacing=40)
        page.addLayout(outer, 1)
        left = vbox(spacing=18)
        self.feedback = text('', 'small', 'muted', wrap=True)
        self.feedback.setVisible(False)
        left.addWidget(self.feedback)
        self.notes_box = QWidget()
        notes = vbox(self.notes_box, spacing=4)
        self.note_lines = []
        for _ in range(4):
            line = NoteLine(tokens)
            line.setVisible(False)
            line.button.clicked.connect(lambda _=False, l=line: self._note_action(l))
            notes.addWidget(line)
            self.note_lines.append(line)
        self.notes_box.setVisible(False)
        left.addWidget(self.notes_box)
        self.notice = Notice()
        self.notice.setVisible(False)
        left.addWidget(self.notice)
        self.hero = Hero(ctx)
        left.addWidget(self.hero, 5)
        left.addSpacing(8)
        left.addWidget(rule())
        bottom = hbox(spacing=40)
        activity_col = vbox(spacing=10)
        head = hbox()
        head.addWidget(text('Activity', 'section'))
        head.addStretch(1)
        activity_col.addLayout(head)
        self.activity_box = vbox(spacing=6)
        activity_col.addLayout(self.activity_box)
        activity_col.addStretch(1)
        bottom.addLayout(activity_col, 3)
        tonight = vbox(spacing=10)
        tonight.addWidget(text('Tonight', 'section'))
        self.numbers = []
        for caption in ('songs delivered and confirmed', 'viewers requested songs', 'minutes since chat connected'):
            row = hbox(spacing=14)
            n = text('0', 'number')
            n.setMinimumWidth(56)
            c = text(caption, 'body', 'muted', wrap=True)     # wraps on a narrow window instead of cutting
            row.addWidget(n, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(c, 1)
            tonight.addLayout(row)
            self.numbers.append((n, c))
        tonight.addStretch(1)
        bottom.addLayout(tonight, 2)
        left.addLayout(bottom, 2)
        outer.addLayout(left, 1)

        right = vbox(spacing=6)
        right.addSpacing(10)
        from .onboarding import GuideCard
        self.guide = GuideCard(tokens)
        # The card is as tall as its text; on a short window (1100x700) the column cannot give it
        # all of that, so it scrolls inside its own area instead of being squeezed and cut off.
        self.guide_scroll = GuideScroll(self.guide)
        self.guide_scroll.setVisible(False)
        right.addWidget(self.guide_scroll)
        self.guide_gap = QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        right.addItem(self.guide_gap)
        right.addWidget(text('Up next', 'section'))
        self.summary = text('', 'small', 'muted', wrap=True)
        right.addWidget(self.summary)
        self.summary_gap = QSpacerItem(0, 10, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        right.addItem(self.summary_gap)
        self.up_next_column = right
        self.thread = ThreadView(tokens, ctx.thumbs)
        right.addWidget(self.thread, 1)
        self.empty = QWidget()
        empty_col = vbox(self.empty, (0, 4, 0, 20), 6)
        self.empty_title = text('No requests waiting', 'body_strong')
        empty_col.addWidget(self.empty_title)
        self.empty_body = text(APPEAR_HERE, 'body', 'muted', wrap=True)
        empty_col.addWidget(self.empty_body)
        empty_col.addStretch(1)
        right.addWidget(self.empty, 1)
        self.earlier_title = text('Earlier tonight', 'section')
        right.addWidget(self.earlier_title)
        right.addSpacing(4)
        self.earlier = ThreadView(tokens, ctx.thumbs, past=True)
        self.earlier.setFixedHeight(0)
        right.addWidget(self.earlier)
        right_wrap = QWidget()
        right_wrap.setLayout(right)
        right_wrap.setFixedWidth(self.UP_NEXT_MIN + 40)
        self.right_wrap = right_wrap
        outer.addWidget(right_wrap, 0)
        self.shortcut = QShortcut(QKeySequence('Ctrl+K'), self, activated=self._focus_command)
        self._earlier_shown = []
        self._context = ('offline', '')
        self._sync_intake()

    def up_next_width(self, page_width: int | None = None) -> int:
        """Up next's width for a page this wide: a share of the room beside the margins, never less
        than the smallest window allows nor more than reads well."""
        width = self.width() if page_width is None else page_width
        room = width - 40 - 36 - 40
        return int(max(self.UP_NEXT_MIN, min(self.UP_NEXT_MAX, room * self.UP_NEXT_SHARE)))

    def resizeEvent(self, event):
        width = self.up_next_width(event.size().width())
        if self.right_wrap.width() != width:
            self.right_wrap.setFixedWidth(width)
        super().resizeEvent(event)

    # ------------------------------------------------------------- the top strip

    def _intake_toggled(self, open_: bool):
        if getattr(self, '_syncing', False):
            return
        if bool(open_) != bool(self.ctx.settings.requests_enabled):
            self.ctx.set_intake_open(bool(open_))
        self._sync_intake()

    def _sync_intake(self):
        """The two pills from Settings as they are: requests open or paused, and sending paused."""
        settings = getattr(self.ctx, 'settings', None)
        if settings is None:
            return
        open_ = bool(settings.requests_enabled)
        self._syncing = True
        try:
            self.requests_pill.setChecked(open_)
        finally:
            self._syncing = False
        if open_:
            self.requests_pill.set_state('Requests open', 'ok', 'dot', 'Requests open',
                                         'New requests are taken. Press to pause new requests; waiting requests '
                                         'still go out.')
        else:
            self.requests_pill.set_state('Requests paused', 'wait', 'pause', 'Requests paused',
                                         'New requests are turned away. Press to open requests again.')
        sending = bool(settings.native_queue_enabled)
        if not sending:
            self.sending_pill.set_state('Sending paused', 'wait', 'pause', 'Sending paused',
                                        'Waiting requests are not sent until sending resumes. Requests are still '
                                        'taken unless they are paused too. Press to open Studio, where sending is '
                                        'resumed.')
        self.sending_pill.setVisible(not sending)
        # The pill says it, and leads to where sending is resumed: the light beside it would only repeat it.
        self.signals.said_elsewhere('delivery', not sending)

    # ------------------------------------------------------------- notes, guide and empty states

    def show_guide(self, shown: bool):
        if self.guide_scroll.isHidden() == shown:
            self.guide_scroll.setVisible(shown)
        self.guide_gap.changeSize(0, 18 if shown else 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.up_next_column.invalidate()
        self._show_earlier()

    def set_notes(self, notes):
        notes = list(notes)[:len(self.note_lines)]
        for n, line in enumerate(self.note_lines):
            if n < len(notes):
                if line.note != notes[n]:
                    line.set_note(notes[n])
                line.setVisible(True)
            else:
                line.note = None
                line.setVisible(False)
        self.notes_box.setVisible(bool(notes))

    def _note_action(self, line):
        if line.note is not None and line.note.action and self.observer is not None:
            self.observer.act(line.note.action)

    def set_context(self, *, twitch: str, music_problem: str = ''):
        """What the empty states say depends on how requests can reach Spindle now."""
        self._context = (twitch, music_problem)
        settings = self.ctx.settings
        if not settings.requests_enabled:
            body = ('Requests are paused: new requests are turned away. Waiting requests still go out. You '
                    'can still add a song from the box above.')
        elif twitch == 'connected':
            how = getattr(self.ctx, 'how_viewers_request', None)
            body = f'{how() if callable(how) else how_viewers_request(settings)} {APPEAR_HERE}'
        elif twitch in ('connecting', 'reconnecting'):
            body = 'Connecting to Twitch chat. Requests appear here in the order they play.'
        else:
            body = ("Twitch chat isn't connected, so viewers can't request yet. You can add a song from the box "
                    'above.')
        if self.empty_body.text() != body:
            self.empty_body.setText(body)
        if self.ctx.current_track() is None:
            player = self.ctx.player_name() if hasattr(self.ctx, 'player_name') else 'Apple Music'
            line = (f"Spindle can't read what is playing right now. {music_problem}" if music_problem
                    else f'Play something in {player} and it appears here.')
            if self.hero.artist.full != line:
                self.hero.artist.setText(line, lines=0)
                self.hero.fit_text()

    def _changed(self, message=None):
        observer = self.observer
        if observer is None:
            return
        if message is not None:
            observer.observe(message)
        else:
            observer.refresh_soon()

    def _focus_command(self):
        self.command.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.command.selectAll()

    # ------------------------------------------------------------- updates from the window

    def set_song(self, track, attribution):
        if track is None:
            self.hero.title.setText('Nothing playing')
            player = self.ctx.player_name() if hasattr(self.ctx, 'player_name') else 'Apple Music'
            self.hero.artist.setText(f'Play something in {player} and it appears here.', lines=0)
            self.hero.set_album('')
            self.hero.attribution.setVisible(False)
            self.hero.progress.clear()
            self.hero.progress.setVisible(False)
            self.hero.fit_text()
            if self._context[1]:
                self.set_context(twitch=self._context[0], music_problem=self._context[1])
            self._changed()
            return
        self.hero.progress.setVisible(True)
        self.hero.title.setText(track.title)
        self.hero.artist.setText(track.artist or 'Unknown artist', lines=self.hero.ARTIST_LINES)
        self.hero.set_album(track.album or '')
        self.set_credit(attribution)
        self._changed()

    def set_credit(self, attribution):
        """Who asked for the playing song. Only a request says so; the streamer's own music needs no line.
        The words are placed again: the line's height is the title's when it is not there."""
        self.hero.attribution.setVisible(attribution.kind != 'none')
        self.hero.attribution.set(attribution.kind, attribution.who, attribution.detail)
        self.hero.fit_text()

    # Drawing that waits while Now is on no screen (another page, minimised, in the tray, or under a
    # full-screen Listen): what it shows is kept here and drawn once, by draw_unseen(), on return.
    _requests_unseen = None         # how many of the requests are held for another provider
    _activity_unseen = None         # the latest entries

    def draw_unseen(self) -> bool:
        """Draw what changed while Now could not be seen. True if anything had."""
        held, self._requests_unseen = self._requests_unseen, None
        entries, self._activity_unseen = self._activity_unseen, None
        if held is not None:
            self._draw_requests(held)
        if entries is not None:
            self._draw_activity(entries)
        return held is not None or entries is not None

    def set_requests(self, views, earlier, seen: bool = True):
        """The queue and Earlier tonight. The lists hold these requests at once, seen or not (so one
        that was deleted is gone from Now too); laying them out waits until Now can be seen."""
        # Requests held for a provider that is not active wait in Studio's Held tab; Now shows
        # only how many there are, so the thread stays about what plays here.
        held = sum(v.key == 'held' for v in views)
        views = [v for v in views if v.key != 'held']
        self.thread.set_views(views, seen)
        self._earlier_shown = list(earlier[:3])
        self.earlier.set_views(self._earlier_now(), seen)
        if seen:
            self._requests_unseen = None
            self._draw_requests(held)
        else:
            self._requests_unseen = held
        self._sync_intake()
        self._changed()

    def _draw_requests(self, held: int):
        self.thread.lay_out()
        views = self.thread.model_.views
        has = bool(views)
        self.thread.setVisible(has)
        self.empty.setVisible(not has)
        self.summary.setText(up_next_summary(views, held, self.ctx.player_name() if hasattr(self.ctx, 'player_name')
                                             else 'the player'))
        parts = bool(self.summary.text())
        # Nothing waiting: the empty state says so right under the heading, once.
        self.summary.setVisible(parts)
        self.summary_gap.changeSize(0, 10 if parts else 2, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.up_next_column.invalidate()
        self._show_earlier()

    def _earlier_now(self):
        # While the setup guide is open, Up next keeps the room: Earlier tonight waits until it closes.
        return [] if not self.guide_scroll.isHidden() else self._earlier_shown

    def _show_earlier(self):
        shown = self._earlier_now()
        self.earlier.set_views(shown)
        self.earlier.setFixedHeight(self.earlier.delegate.past_row_height() * len(shown))
        self.earlier_title.setVisible(bool(shown))

    ACTIVITY_LINES = 4

    def set_activity(self, entries, seen: bool = True, new: bool = True):
        """The latest entries. The setup guide and the notes hear of each one at once. ``new``: False when
        entries only went away, so an old one is not told to them again."""
        shown = list(entries[:self.ACTIVITY_LINES])
        if shown and new:
            self._changed(shown[0][1])
        if seen:
            self._activity_unseen = None
            self._draw_activity(shown)
        else:
            self._activity_unseen = shown

    def _draw_activity(self, shown):
        """Four lines made once and reused: nothing is rebuilt per event."""
        if not hasattr(self, '_activity_lines'):
            while self.activity_box.count():
                item = self.activity_box.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    discard(widget)
            self._activity_empty = text('What Spindle does tonight appears here.', 'small', 'muted')
            self.activity_box.addWidget(self._activity_empty)
            self._activity_lines = []
            for _ in range(self.ACTIVITY_LINES):
                line = ActivityLine(self.ctx.tokens, '', '', '')
                line.hide()
                self.activity_box.addWidget(line)
                self._activity_lines.append(line)
        self._activity_empty.setVisible(not shown)
        for n, line in enumerate(self._activity_lines):
            line.set_entry(*(shown[n] if n < len(shown) else ('', '', '')))     # hidden: keeps no words
            line.setVisible(n < len(shown))

    def set_numbers(self, confirmed, requesters, minutes, delivered_caption='songs delivered and confirmed'):
        values = (confirmed, requesters, minutes)
        for (n, c), value in zip(self.numbers, values):
            n.setText('—' if value is None else str(value))
        self.numbers[0][1].setText(delivered_caption)
        self.numbers[2][1].setText('minutes since chat connected' if minutes is not None else 'Twitch chat not connected')

    def fly_from_thread(self, view, image: QImage):
        """Promote the waiting request's cover into the hero (only for an exact match)."""
        model = self.thread.model_
        row = next((i for i, v in enumerate(model.views) if v.id == view.id), None)
        if row is None or image is None or MOTION.reduced or not self.isVisible():
            return
        rect = self.thread.visualRect(model.index(row))
        side = self.thread.delegate._thumb_side()
        start_local = QRectF(rect.left() + 34, rect.top() + 12, side, side)
        top = self.window()
        start = QRectF(self.thread.viewport().mapTo(top, start_local.topLeft().toPoint()), start_local.size())
        cover_rect = self.hero.cover._cover_rect()
        end = QRectF(self.hero.cover.mapTo(top, cover_rect.topLeft().toPoint()), cover_rect.size())
        Flight(top, image, start, end, cover_rect.width() * self.hero.cover.radius_ratio)
