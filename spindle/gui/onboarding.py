"""The setup guide on Now (F-13), and the notes Now keeps while something needs the owner.

Three steps: connect Twitch, start music, test a request. Every step's state is read from what
the app actually knows (the Twitch connection, what the player reports, a request that really
reached Spindle), never from a setting alone: a saved Client ID is not a connection. The guide
never sends anything on its own. Its simulated request is a picture of the path, labelled as one,
and touches neither the request database nor delivery; a real test request is one the owner
types and sends, and it follows the normal rules.

Kept in ui.json (UiPrefs.setup_guide and setup_progress): whether the guide is open, hidden or
finished, whether the owner chose to go without Twitch, and whether a real request was seen.
Nothing about a connection is remembered as done.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from ..request_mode import BOTH, CHAT, POINTS, request_mode
from . import fonts, icons, theme
from .atmosphere import qcolor
from .widgets import Badge, IconButton, Panel, button, discard, flow_row, hbox, plain_tip, text, tone_color, vbox

TWITCH_CONSOLE_URL = 'https://dev.twitch.tv/console/apps'
TWITCH_CONSOLE_TEXT = 'dev.twitch.tv/console/apps'

STATE_WORDS = {'done': 'Done', 'working': 'In progress', 'blocked': 'Needs you', 'unknown': 'Not known yet',
               'todo': 'To do', 'skipped': 'Skipped', 'off': 'Not available'}
STATE_TONE = {'done': 'ok', 'working': 'wait', 'blocked': 'bad', 'unknown': 'wait', 'todo': 'muted',
              'skipped': 'faint', 'off': 'faint'}

WHY_CLIENT_ID = ('Twitch only lets an app read chat with a Client ID. Spindle has no shared one, so the connection '
                 'stays under your own Twitch account and its limits. Register an app at Twitch and choose Public '
                 'as the client type. Spindle needs only its Client ID, never a secret, and never creates an '
                 'account for you.')


# ------------------------------------------------------------------------------------- states

@dataclass(frozen=True)
class Signals:
    """What the app knows right now, as the guide reads it."""
    twitch: str = 'offline'          # connected | connecting | reconnecting | offline
    twitch_problem: str = ''         # the latest connection problem while not connected
    client_id_saved: bool = False
    twitch_available: bool = True    # False only in a window that runs without Twitch (tests, previews)
    player: str = 'Apple Music'
    music: str = 'idle'              # playing | paused | idle | unknown
    music_problem: str = ''
    request_seen: bool = False       # a real request reached Spindle's database


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    kind: str = 'ghost'
    tip: str = ''


@dataclass(frozen=True)
class Step:
    key: str
    number: int
    title: str
    state: str          # done | working | blocked | unknown | todo | skipped | off
    status: str         # a few words, beside the title
    detail: str
    actions: tuple = ()
    why: str = ''       # a longer explanation, shown on request
    copy: str = ''      # a value worth copying for this step, or ''


def build_steps(sig: Signals, progress: dict) -> list[Step]:
    """The three steps for what the app knows now. ``progress`` is UiPrefs.setup_progress."""
    return [_twitch_step(sig, progress), _music_step(sig), _test_step(sig, progress)]


def _twitch_step(sig, progress) -> Step:
    title = 'Connect Twitch'
    connect = Action('connect', 'Connect Twitch', 'primary', 'Sign in with a code in your browser')
    skip = Action('skip', 'Skip for now', tip='Use Spindle with Apple Music alone; connect Twitch any time')
    if not sig.twitch_available:
        return Step('twitch', 1, title, 'off', 'Not in this window',
                    'This window runs without Twitch (a test or preview). Nothing connects from here.')
    if sig.twitch == 'connected':
        return Step('twitch', 1, title, 'done', 'Connected', 'Spindle reads your chat and replies as your account.')
    if sig.twitch in ('connecting', 'reconnecting'):
        return Step('twitch', 1, title, 'working', 'Reconnecting' if sig.twitch == 'reconnecting' else 'Connecting',
                    'If Twitch shows a code, approve it in your browser. Spindle waits for Twitch to answer.')
    if sig.twitch_problem:
        return Step('twitch', 1, title, 'blocked', 'Could not connect',
                    f'{sig.twitch_problem} Try again, or check the Client ID in Settings.',
                    (Action('connect', 'Try again', 'primary'), Action('settings_twitch', 'Twitch settings')))
    if progress.get('twitch_skipped'):
        return Step('twitch', 1, title, 'skipped', 'Skipped',
                    'Spindle works with Apple Music on its own: add songs from the request box. '
                    'Connect Twitch whenever you want viewers to request.', (connect,))
    if sig.client_id_saved:
        return Step('twitch', 1, title, 'todo', 'Not connected',
                    'Your Client ID is saved, but Spindle is not connected yet. Connect to sign in with a code in '
                    'your browser.', (connect, skip), why=WHY_CLIENT_ID)
    return Step('twitch', 1, title, 'todo', 'No Client ID yet',
                'Spindle reads chat through a Twitch app you register yourself. Paste its Client ID in Settings, '
                'then connect.',
                (Action('settings_twitch', 'Paste Client ID in Settings', 'primary'),
                 Action('console', 'Twitch developer console', tip='Opens dev.twitch.tv in your browser'), skip),
                why=WHY_CLIENT_ID, copy=TWITCH_CONSOLE_TEXT)


def _music_step(sig) -> Step:
    title = 'Start music'
    player = sig.player
    settings = Action('settings_music', 'Music service settings')
    if sig.music == 'playing':
        return Step('music', 2, title, 'done', 'Playing', f'Spindle sees what {player} is playing.')
    if sig.music == 'paused':
        return Step('music', 2, title, 'done', 'Paused',
                    f'Spindle reads {player} (paused now). It never plays, pauses or skips music itself.')
    if sig.music == 'unknown':
        reason = sig.music_problem or 'Windows has not reported a player yet.'
        return Step('music', 2, title, 'unknown', 'Not known',
                    f"Spindle can't read what is playing right now. {reason}", (settings,))
    return Step('music', 2, title, 'todo', 'Not playing',
                f'Open {player} and play any song. Spindle reads it from Windows and never starts, skips or '
                'pauses music.', (settings,))


def _test_step(sig, progress) -> Step:
    title = 'Test a request'
    if sig.request_seen or progress.get('test_request_seen'):
        return Step('test', 3, title, 'done', 'Done', 'A real request reached Spindle and followed your rules.')
    chat = ' Or type !sr and a song in your Twitch chat.' if sig.twitch == 'connected' else ''
    return Step('test', 3, title, 'todo', 'Not yet',
                f'Add one song from the request box: Spindle searches {sig.player}, puts it in line and sends it '
                f'like any request. It is real and follows your rules.{chat}',
                (Action('request', 'Request a song', 'primary', 'Put the cursor in the request box'),
                 Action('simulate', 'Show a simulated request', tip='A picture of the path. Nothing is sent')))


def complete(steps) -> bool:
    by = {s.key: s for s in steps}
    return (by['twitch'].state in ('done', 'skipped') and by['music'].state == 'done'
            and by['test'].state == 'done')


def current_step(steps) -> str:
    """The step to open: the first one that still needs something."""
    for step in steps:
        if step.state not in ('done', 'skipped', 'off'):
            return step.key
    return steps[-1].key


def prior_use(*, settings_saved: bool, prefs_saved: bool, client_id: str, has_requests: bool) -> bool:
    """Whether this profile was used before the guide existed: such a streamer keeps their setup
    and is not shown the guide unasked (they can open it)."""
    return bool(settings_saved or prefs_saved or (client_id or '').strip() or has_requests)


ASKS = {
    CHAT: 'A viewer types “!sr Paper Comets Juniper Vale” in chat.',
    POINTS: 'A viewer redeems your Channel Points reward and types “Paper Comets Juniper Vale”.',
    BOTH: 'A viewer types “!sr Paper Comets Juniper Vale” in chat, or redeems your reward and types the song.',
}


def simulated_lines(player: str, mode: str = CHAT) -> tuple:
    """The path of one request, for the way viewers request songs now (spindle.request_mode)."""
    if player == 'Apple Music':
        return (ASKS[mode],
                'Spindle checks your rules and looks for that exact song in Apple Music.',
                'It joins Up next and goes in with Play Next when its turn comes.',
                'It shows as confirmed only once Spindle reads it back in Playing Next.')
    return (ASKS[mode],
            f'Spindle checks your rules and looks for that exact song in {player}.',
            f'It joins Up next and is added to the {player} queue when its turn comes.',
            f'{player} accepting it is not proof of where it lands, so it never shows as confirmed.')


# ------------------------------------------------------------------------------------- notes

@dataclass(frozen=True)
class Note:
    key: str
    tone: str           # bad | wait | muted
    text: str
    action: str = ''    # an action key the controller knows, or ''
    label: str = ''


def build_notes(*, twitch: str, twitch_problem: str, guide_shows_twitch: bool, live_only: bool,
                stream_live, player: str, provider_wait: float, apple: bool, couldnt_add: int, uncertain: int,
                wanted_provider: str, active_provider: str, switch_problem: str) -> list[Note]:
    """What Now says while something needs the owner. Each note follows a state, so it stays until
    that state changes and goes when it does."""
    notes = []
    if twitch != 'connected' and not guide_shows_twitch:
        if twitch == 'reconnecting':
            notes.append(Note('twitch', 'wait', 'Twitch chat dropped. Spindle is reconnecting on its own.'))
        elif twitch_problem:
            notes.append(Note('twitch', 'bad', f"Twitch chat isn't connected. {twitch_problem}", 'connect',
                              'Reconnect'))
    if live_only and twitch == 'connected' and stream_live is not True:
        if stream_live is False:
            notes.append(Note('live', 'wait', "You're offline on Twitch. With Only while live on, viewers' requests "
                                              'are turned away until you go live.', 'settings_rules', 'Request rules'))
        else:
            notes.append(Note('live', 'wait', "Twitch hasn't said whether you're live. With Only while live on, "
                                              "viewers' requests are turned away until it does.", 'settings_rules',
                              'Request rules'))
    if provider_wait > 0 and not apple:
        notes.append(Note('wait', 'wait', f'{player} asked Spindle to wait before sending more. Waiting requests '
                                          'go out on their own afterwards.'))
    if couldnt_add or uncertain:
        parts = []
        if uncertain:
            where = 'Playing Next' if apple else f"{player}'s queue"
            parts.append(f'{uncertain} may have reached {player}: check {where} before anything else')
        if couldnt_add:
            parts.append(f"{couldnt_add} couldn't be added (nothing was sent)")
        notes.append(Note('look', 'bad', '; '.join(parts) + '.', 'look', 'Open in Studio'))
    if wanted_provider and active_provider and wanted_provider != active_provider:
        from ..providers.session import display_name
        reason = f' {switch_problem}' if switch_problem else ''
        notes.append(Note('switch', 'wait', f'Requests go to {display_name(active_provider)}, not '
                                            f'{display_name(wanted_provider)}: the switch did not happen.{reason}',
                          'settings_music', 'Music service'))
    return notes


# ------------------------------------------------------------------------------------- widgets

class StepMark(QWidget):
    """A step's mark: its number while to do, a check when done; never colour alone."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.number, self.state = 1, 'todo'
        self.setFixedSize(22, 22)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set(self, number, state):
        if (number, state) != (self.number, self.state):
            self.number, self.state = number, state
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tk = self.tokens()
        r = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)
        color = tone_color(tk, STATE_TONE.get(self.state, 'muted'))
        if self.state == 'done':
            p.setPen(QPen(qcolor(tk.text), 1.4) if tk.high_contrast else Qt.PenStyle.NoPen)
            p.setBrush(Qt.BrushStyle.NoBrush if tk.high_contrast else qcolor(tk.ok, 0.22))
            p.drawEllipse(r)
            icons.paint(p, 'check', r.adjusted(4, 4, -4, -4), qcolor(tk.ok), 1.8)
        elif self.state in ('blocked', 'unknown'):
            p.setPen(QPen(color, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            p.setPen(color)
            p.setFont(fonts.font('body_strong', 12))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, '!' if self.state == 'blocked' else '?')
        elif self.state == 'working':
            p.setPen(QPen(color, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(r.center(), 3, 3)
        elif self.state in ('skipped', 'off'):
            p.setPen(QPen(color, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            c = r.center()
            p.drawLine(QPointF(c.x() - 4, c.y()), QPointF(c.x() + 4, c.y()))
        else:
            p.setPen(QPen(qcolor(theme.ink(0.45, tk)), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            p.setPen(qcolor(theme.ink(0.86, tk)))
            p.setFont(fonts.font('number_small'))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, str(self.number))
        p.end()


class StepHeader(QPushButton):
    """One step's row: mark, title and its state in words. Activating it opens the step."""

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.setProperty('kind', 'quiet')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = hbox(self, (6, 6, 8, 6), 10)
        self.mark = StepMark(tokens)
        self.title = text('', 'body_strong')
        self.status = text('', 'small', 'muted')
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for w in (self.title, self.status):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.mark)
        row.addWidget(self.title)
        row.addWidget(self.status, 1)
        self.step = None

    def set_step(self, step: Step, opened: bool):
        self.step = step
        self.mark.set(step.number, step.state)
        self.title.setText(step.title)
        self.status.setText(step.status)
        self.status.setToolTip(step.status)
        tone = STATE_TONE.get(step.state, 'muted')
        tone = 'muted' if tone in ('muted', 'faint') else tone
        if self.status.property('tone') != tone:
            self.status.setProperty('tone', tone)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        word = STATE_WORDS.get(step.state, step.state)
        self.setAccessibleName(f'Step {step.number}, {step.title}: {word}. {step.status}')
        self.setAccessibleDescription(step.detail)
        self.setToolTip('' if opened else plain_tip(step.detail))     # it can quote Twitch's answer

    def sizeHint(self):
        fm_h = max(self.title.sizeHint().height(), 22)
        return QSize(200, fm_h + 14)

    def minimumSizeHint(self):
        return QSize(self.mark.width() + self.title.sizeHint().width() + 30, self.sizeHint().height())


class GuideCard(Panel):
    """The setup guide: three steps, the open one with its explanation and actions."""

    act = Signal(str)

    def __init__(self, tokens, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.setAccessibleName('Set up Spindle')
        # Exactly as tall as its text needs at the column's width: never squeezed, never cut.
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        col = self.col = vbox(self, (14, 12, 14, 14), 4)
        head = hbox(spacing=8)
        self.heading = text('Set up Spindle', 'body_strong')
        self.progress = text('', 'small', 'muted')
        head.addWidget(self.heading)
        head.addWidget(self.progress)
        head.addStretch(1)
        self.close_button = IconButton('close', 'Hide the setup guide', 26)
        self.close_button.clicked.connect(lambda: self.act.emit('dismiss'))
        head.addWidget(self.close_button)
        col.addLayout(head)
        self.headers = {}
        self.bodies = {}
        self.opened = None
        self.steps = []
        self.why_open = False
        self.simulated_open = False
        for key in ('twitch', 'music', 'test'):
            header = StepHeader(tokens)
            header.clicked.connect(lambda _=False, k=key: self.open_step(k))
            col.addWidget(header)
            self.headers[key] = header
            body = QWidget()
            body.setVisible(False)
            col.addWidget(body)
            self.bodies[key] = body
        self.finished = QWidget()
        fin = vbox(self.finished, (6, 6, 0, 0), 8)
        fin.addWidget(text('Spindle is set up. You can open this guide again from Ctrl K or About Spindle.',
                           'small', 'muted', wrap=True))
        fin_row = hbox(spacing=8)
        self.finish_button = button('Close the guide', 'primary')
        self.finish_button.clicked.connect(lambda: self.act.emit('finish'))
        fin_row.addWidget(self.finish_button)
        fin_row.addStretch(1)
        fin.addLayout(fin_row)
        self.finished.setVisible(False)
        col.addWidget(self.finished)
        self._shown = None     # what the bodies were built for, so an unchanged refresh rebuilds nothing

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.layout().totalHeightForWidth(width)

    def sizeHint(self):
        hint = super().sizeHint()
        width = self.width() if self.width() > 50 else hint.width()
        return QSize(hint.width(), self.heightForWidth(width))

    def open_step(self, key):
        if key != self.opened:
            self.opened = key
            self.why_open = False
            self.simulated_open = False
            self._shown = None
            self.set_steps(self.steps, keep_open=True)

    def set_steps(self, steps, *, keep_open=True, finished=False):
        self.steps = list(steps)
        keys = [s.key for s in steps]
        if not keep_open or self.opened not in keys:
            self.opened = current_step(steps)
        done = sum(s.state in ('done', 'skipped') for s in steps)
        self.progress.setText(f'{done} of {len(steps)} done')
        for step in steps:
            self.headers[step.key].set_step(step, step.key == self.opened)
        self.finished.setVisible(finished)
        shown = (tuple(steps), self.opened, self.why_open, self.simulated_open, finished,
                 getattr(self, 'request_mode', CHAT))
        if shown == self._shown:
            return
        self._shown = shown
        held = self._held_focus()
        for step in steps:
            opened = step.key == self.opened and not finished
            if opened:
                self._fill(step.key, step)
            self.bodies[step.key].setVisible(opened)
        self._order_tabs()
        if held is not None:
            self._return_focus(*held)

    def _controls(self, key):
        """A step's own buttons, in the order they are read."""
        return self.bodies[key].findChildren(QPushButton)

    def _held_focus(self):
        """(step, which button) while the keyboard is in a step's body, which is about to be rebuilt."""
        now = self.window().focusWidget()
        for key in self.bodies:
            if now in self._controls(key):
                return key, now.property('guide_key')
        return None

    def _return_focus(self, key, guide_key):
        """Focus goes to the same button in the rebuilt body, or to the step's own row if it is gone."""
        match = next((b for b in self._controls(key) if b.property('guide_key') == guide_key), None)
        (match if match is not None and not self.bodies[key].isHidden() else self.headers[key]).setFocus(
            Qt.FocusReason.OtherFocusReason)

    def _order_tabs(self):
        """Tab follows the page: each step, then what is open under it (a rebuilt body would otherwise
        come after every step)."""
        order = [self.close_button]
        for key, header in self.headers.items():
            order += [header, *self._controls(key)]
        order.append(self.finish_button)
        for first, second in zip(order, order[1:]):
            QWidget.setTabOrder(first, second)

    def _fill(self, key, step: Step):
        """A new body for the open step, in place of the old one (built only when what it shows changed)."""
        old = self.bodies[key]
        body = QWidget()
        index = self.col.indexOf(old)
        self.col.insertWidget(index, body)
        discard(old)
        self.bodies[key] = body
        col = vbox(body, (38, 0, 0, 8), 8)
        detail = text(step.detail, 'small', 'muted', wrap=True)
        detail.setAccessibleName(step.detail)
        col.addWidget(detail)
        if step.why:
            why = button('Why my own Client ID?' if not self.why_open else 'Hide why')
            why.setProperty('kind', 'quiet')
            why.setStyleSheet('QPushButton { padding: 3px 0px; text-align: left; }')
            why.setAccessibleName('Why Spindle needs your own Twitch Client ID')
            why.setProperty('guide_key', 'why')
            why.clicked.connect(self._toggle_why)
            row = hbox(spacing=0)
            row.addWidget(why)
            row.addStretch(1)
            col.addLayout(row)
            if self.why_open:
                col.addWidget(text(step.why, 'small', 'muted', wrap=True))
        if step.copy:
            holder, row = flow_row(spacing=8)      # the Copy button goes under the address if short of room
            value = text(step.copy, 'small', selectable=True)
            value.setAccessibleName(f'Address: {step.copy}')
            copy = button('Copy', icon='copy', tip=f'Copy {step.copy}')
            copy.setAccessibleName(f'Copy the address {step.copy}')
            copy.setProperty('guide_key', 'copy')
            copy.clicked.connect(lambda _=False, v=step.copy, b=copy: self._copy(v, b))
            row.addWidget(value)
            row.addWidget(copy)
            col.addWidget(holder)
        if step.key == 'test' and self.simulated_open:
            col.addWidget(self._simulated())
        if step.actions:
            holder, flow = flow_row(spacing=8)
            for action in step.actions:
                label = action.label
                if action.key == 'simulate' and self.simulated_open:
                    label = 'Hide the simulated request'
                b = button(label, action.kind, icon='open' if action.key == 'console' else None, tip=action.tip)
                if action.key == 'console':
                    b.setAccessibleName('Open the Twitch developer console in your browser')
                b.setProperty('guide_key', action.key)
                b.clicked.connect(lambda _=False, k=action.key: self._clicked(k))
                flow.addWidget(b)
            col.addWidget(holder)

    def _simulated(self):
        box = QWidget()
        box.setAccessibleName('Simulated request. Nothing is sent')
        col = vbox(box, (0, 2, 0, 2), 6)
        badge = Badge(self.tokens, 'Simulated — nothing is sent')
        row = hbox(spacing=0)
        row.addWidget(badge)
        row.addStretch(1)
        col.addLayout(row)
        player = getattr(self, 'player', 'Apple Music')
        for n, line in enumerate(simulated_lines(player, getattr(self, 'request_mode', CHAT)), 1):
            col.addWidget(text(f'{n}. {line}', 'small', 'muted', wrap=True))
        col.addWidget(text('This is only a picture of the path: no request was made and nothing was sent.',
                           'small', 'muted', wrap=True))
        return box

    def _toggle_why(self):
        self.why_open = not self.why_open
        self._shown = None
        self.set_steps(self.steps)

    def _clicked(self, key):
        if key == 'simulate':
            self.simulated_open = not self.simulated_open
            self._shown = None
            self.set_steps(self.steps)
            self.act.emit('simulate' if self.simulated_open else 'simulate_closed')
            return
        self.act.emit(key)

    def _copy(self, value, b):
        QGuiApplication.clipboard().setText(value)
        b.setText(' Copied')



# ------------------------------------------------------------------------------------- controller

class SetupGuide(QObject):
    """Keeps the guide and Now's notes in step with the window's own state. Built once by the window;
    everything it shows is read from the window, never assumed."""

    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.page = window.now_page
        self.prefs = window.prefs
        self.twitch_problem = ''
        self.music_problem = ''
        self.switch_problem = ''
        self.simulations = 0            # how many times the simulated request was shown (tests read it)
        self.finished_now = False       # finished in this run: the closing line stays until closed
        self._timer = QTimer(self, singleShot=True, interval=0)
        self._timer.timeout.connect(self.refresh)
        self._wait_timer = QTimer(self, singleShot=True)
        self._wait_timer.timeout.connect(self.refresh)
        self.card = self.page.guide
        self.card.act.connect(self.act)
        self.page.observer = self
        self._decide()

    # ---------------------------------------------------------------- first start

    def _decide(self):
        if self.prefs.setup_guide:
            return
        w = self.window
        from ..settings import data_dir
        folder = data_dir()
        try:
            has_requests = bool(w._active_requests()) or bool(w.history.recent(limit=1))
        except Exception:
            has_requests = False
        used = prior_use(settings_saved=(folder / 'settings.json').exists(),
                         prefs_saved=((w.prefs_dir or folder) / 'ui.json').exists(),
                         client_id=w.settings.twitch_client_id, has_requests=has_requests)
        if not used:
            self.prefs.setup_guide = 'open'
            w.save_prefs()

    @property
    def shown(self) -> bool:
        return self.prefs.setup_guide == 'open' or self.finished_now

    # ---------------------------------------------------------------- what the page tells it

    def observe(self, message: str):
        """A line the window logged: remember the problems the guide and notes speak about."""
        lower = message.lower()
        if message.startswith('Connected to Twitch chat'):
            self.twitch_problem = ''
        elif message.startswith(('Twitch connection failed', 'Stored Twitch login expired', 'Twitch disconnected')):
            self.twitch_problem = message
        elif message.startswith(('Windows media session unavailable', 'Windows media dependency unavailable')):
            self.music_problem = message
        elif 'playback reading recovered' in lower or message.startswith('Watching Apple Music playback'):
            self.music_problem = ''
        elif message.startswith('Requests stay with Apple Music for now:'):
            self.switch_problem = message.split(':', 1)[1].strip()
        self.refresh_soon()

    def refresh_soon(self):
        self._timer.start()

    # ---------------------------------------------------------------- reading the window

    def signals(self) -> Signals:
        w = self.window
        services = getattr(w, '_services', None)
        available = services is None or getattr(services, 'twitch', True) is not False
        track = w.track
        if track is not None:
            music = 'playing' if getattr(track, 'playing', False) else 'paused'
        elif self.music_problem:
            music = 'unknown'
        else:
            music = 'idle'
        seen = bool(w._views) or bool(w._past)
        return Signals(twitch=w.twitch_state, twitch_problem=self.twitch_problem if w.twitch_state != 'connected' else '',
                       client_id_saved=bool((w.settings.twitch_client_id or '').strip()), twitch_available=available,
                       player=w.player_name(), music=music, music_problem=self.music_problem, request_seen=seen)

    def steps(self):
        return build_steps(self.signals(), self.prefs.setup_progress)

    def notes(self, sig=None):
        w = self.window
        sig = sig or self.signals()
        session = w.provider_session
        wait = 0.0
        if not session.is_apple:
            try:
                wait = session.paused_for(w.auto_queue.clock)
            except Exception:
                wait = 0.0
        couldnt = sum(v.key == 'look' and v.status == 'pending' for v in w._views)
        uncertain = sum(v.key == 'look' and v.status != 'pending' for v in w._views)
        wanted = getattr(w.settings, 'music_service', '') if w.music is not None else ''
        steps_shown = self.shown and self.prefs.setup_guide != 'finished'
        notes = build_notes(twitch=w.twitch_state, twitch_problem=sig.twitch_problem,
                            guide_shows_twitch=steps_shown and sig.twitch_available,
                            live_only=bool(w.settings.live_only), stream_live=getattr(w.engine, 'stream_live', None),
                            player=w.player_name(), provider_wait=wait, apple=session.is_apple,
                            couldnt_add=couldnt, uncertain=uncertain, wanted_provider=wanted or '',
                            active_provider=session.name, switch_problem=self.switch_problem)
        if wait > 0:
            self._wait_timer.start(int(wait * 1000) + 250)     # one update when the wait ends; nothing ticks
        return notes

    # ---------------------------------------------------------------- showing

    def refresh(self):
        self._timer.stop()
        sig = self.signals()
        progress = self.prefs.setup_progress
        if sig.request_seen and not progress.get('test_request_seen') and self.prefs.setup_guide == 'open':
            progress['test_request_seen'] = True
            self.window.save_prefs()
        steps = build_steps(sig, progress)
        if self.prefs.setup_guide == 'open' and complete(steps):
            self.prefs.setup_guide = 'finished'
            self.finished_now = True
            self.window.save_prefs()
        self.card.player, self.card.request_mode = sig.player, request_mode(self.window.settings)
        if self.shown:
            self.card.set_steps(steps, finished=self.prefs.setup_guide == 'finished')
        self.page.show_guide(self.shown)
        self.page.set_notes(self.notes(sig))
        self.page.set_context(twitch=self.window.twitch_state, music_problem=self.music_problem
                              if self.window.track is None else '')
        self.changed.emit()

    def reopen(self):
        """Open the guide again (from Ctrl K, About or Settings); progress already made is kept."""
        self.prefs.setup_guide = 'open'
        self.finished_now = False
        self.window.save_prefs()
        self.card.opened = None
        self.refresh()
        self.window.show_page('now')

    def dismiss(self):
        self.prefs.setup_guide = 'dismissed'
        self.finished_now = False
        self.window.save_prefs()
        self.refresh()
        self.window._show_local_feedback('The setup guide is hidden. Open it again from Ctrl K (Setup guide) or '
                                         'About Spindle.')

    # ---------------------------------------------------------------- actions

    def act(self, key: str):
        w = self.window
        if key == 'dismiss':
            self.dismiss()
        elif key == 'finish':
            self.finished_now = False
            if self.prefs.setup_guide == 'open':
                self.prefs.setup_guide = 'finished'
            w.save_prefs()
            self.refresh()
        elif key == 'connect':
            w.connect_twitch()
            self.refresh_soon()
        elif key == 'settings_twitch':
            w.open_twitch_settings()
        elif key == 'settings_music':
            w.open_settings_section('music')
        elif key == 'settings_rules':
            w.open_settings_section('rules')
        elif key == 'look':
            w.show_studio_tab('look')
        elif key == 'console':
            QDesktopServices.openUrl(QUrl(TWITCH_CONSOLE_URL))      # only ever on the owner's click
        elif key == 'skip':
            self.prefs.setup_progress['twitch_skipped'] = True
            w.save_prefs()
            self.refresh()
        elif key == 'request':
            w.show_page('now')
            self.page.command.setFocus(Qt.FocusReason.OtherFocusReason)
            w._show_local_feedback('Type a song title and artist, then press Enter. It is a real request and follows '
                                   'your rules.')
        elif key == 'simulate':
            self.simulations += 1       # a picture only: no store, no engine, no delivery
