"""One place that switches the whole app from one provider to another.

Request intake (the command engine), delivery (the worker) and what the window shows must change
provider together, never as separate flags. :class:`ProviderRuntime` does it in one step:

1. It takes the engine's intake lock (no request is half-way between lookup and save) and the
   worker's attempt lock (no write is being sent).
2. It refuses while the current provider has an unresolved request (being sent, being checked or
   needing a look): those must be resolved first, because only the current provider can be
   checked.
3. It installs the new session in both, moves the generation on (late results from the previous
   provider are ignored) and tells listeners (the window rebinds its media source, artwork and
   labels). A listener that fails is isolated and reported; the switch stands, and ``rebind()``
   tells the listeners again.

Notifications are delivered one at a time, never two at once. A notification stops before its next
listener as soon as a newer switch commits, and the newer one waits for the listener still running,
so every listener's last call is always for the newest switch. None of the engine's, the worker's
or the transition lock is held while a listener runs. A listener may switch or rebind from inside
its call (the newer notification is delivered there and then, and the outer one stops); it must
not wait for another thread that could itself be switching. While a listener runs,
``delivering`` is the generation it is being told about: anything it hands to another thread
(the window's queued updates) carries that number and is dropped where it is applied if a newer
switch has committed meanwhile.

Nothing is moved, converted or deleted. Requests of the other provider stay in the database and
are shown as held; switching back picks them up where they were. Real playback is never stopped,
paused or moved to another device.

Apple Music is the only provider in a normal run. Only the developer preview and tests ever
build a runtime with a second (synthetic) session; ``ensure_usable`` refuses that in a packaged
build.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from .session import ProviderSession, ProviderSwitchBlocked, display_name, ensure_usable

log = logging.getLogger('spindle.providers')

# The longest the interface thread waits for a request that is being taken or sent. A send can take many
# seconds (a slow answer, a retry), and the window is frozen for as long as its thread waits.
INTERFACE_WAIT = 0.05


@contextmanager
def requests_held(engine, worker, wait: float):
    """No request is taken (the engine's intake lock) or sent (the worker's attempt lock) inside this block.
    Yields False, holding neither, when both could not be had within ``wait`` seconds in all."""
    ends = time.monotonic() + wait
    held = engine.intake_lock.acquire(timeout=wait)
    if held and not worker._attempt_lock.acquire(timeout=max(0.0, ends - time.monotonic())):
        engine.intake_lock.release()
        held = False
    try:
        yield held
    finally:
        if held:
            worker._attempt_lock.release()
            engine.intake_lock.release()


@dataclass(frozen=True)
class ListenerFailure:
    """A listener that raised after a switch was committed. Only its name and the exception's
    type are kept: never the message, which could carry song or account details."""
    listener: str
    error: str


@dataclass(frozen=True)
class SwitchSummary:
    """What a switch would do, shown to the streamer before they confirm."""
    current: str
    target: str
    in_flight: bool                 # a write is being sent right now: the switch must wait
    unresolved: tuple = ()          # (id, title) of current-provider requests that need resolving first
    pending: int = 0                # current-provider requests that will be held (wait, not lost)
    accepted: int = 0               # current-provider requests already accepted (kept as they are)
    returning: int = 0              # target-provider requests that will resume
    held_elsewhere: dict = field(default_factory=dict)
    set_aside: int = 0              # waiting target-provider requests that stay set aside (not sent on their own)
    # Filled in after a committed switch: listeners that failed. The switch itself stands (intake
    # and delivery use the target); call ProviderRuntime.rebind() to tell the listeners again.
    listener_failures: tuple = ()
    reconnect: bool = False         # a new session for the same provider (sign-in renewed, for example)
    generation: int = 0             # the switch this summary reports (compare with ProviderRuntime.generation)

    @property
    def blocked(self) -> bool:
        return self.in_flight or bool(self.unresolved)

    def sentence(self) -> str:
        cur, tgt = display_name(self.current), display_name(self.target)
        if self.in_flight:
            return f'A request is being sent to {cur} right now. Wait a moment, then switch.'
        if self.reconnect:
            return (f'Reconnect {cur}. Every request stays where it is, and anything {cur} asked Spindle to wait for '
                    'still applies.')
        if self.unresolved:
            titles = ', '.join(f'#{i} {t}' for i, t in self.unresolved[:3])
            return (f'{len(self.unresolved)} request{"s" if len(self.unresolved) != 1 else ""} sent to {cur} '
                    f'{"is" if len(self.unresolved) == 1 else "are"} unresolved ({titles}). Check, mark played or '
                    f'mark resolved first; only {cur} can be checked.')
        parts = []
        if self.pending:
            parts.append(f'{self.pending} waiting {cur} request{"s" if self.pending != 1 else ""} will be held '
                         f'until you switch back')
        if self.accepted:
            parts.append(f'{self.accepted} accepted by {cur} stay{"s" if self.accepted == 1 else ""} as '
                         f'{"it is" if self.accepted == 1 else "they are"}')
        if self.returning:
            parts.append(f'{self.returning} held {tgt} request{"s" if self.returning != 1 else ""} resume')
        if self.set_aside:
            parts.append(f'{self.set_aside} {tgt} request{"s" if self.set_aside != 1 else ""} set aside or taken '
                         f'with a different {tgt} sign-in stay{"s" if self.set_aside == 1 else ""} set aside until '
                         'you choose')
        detail = ('; '.join(parts) + '.') if parts else 'No requests are affected.'
        return f'Switch from {cur} to {tgt}. {detail[0].upper() + detail[1:]} Nothing is moved or converted.'


class ProviderRuntime:
    def __init__(self, store, engine, worker, session: ProviderSession):
        self.store = store
        self.engine = engine
        self.worker = worker
        self.session = ensure_usable(session)
        self.generation = 0
        self.listeners = []         # called with the new session after every switch, on the caller's thread
        self.listener_failures = ()     # from the most recent notification
        # Transitions are serialized: two switches never interleave their commits or notifications'
        # generation checks. It is never held while a listener runs.
        self._transition = threading.Lock()
        # Notifications are serialized too (re-entrant, so a listener can switch or rebind). Only this
        # lock is held while listeners run.
        self._dispatch = threading.RLock()
        self._local = threading.local()

    @property
    def delivering(self):
        """The generation the listener running on this thread is being told about (None outside a
        listener call)."""
        return getattr(self._local, 'generation', None)

    def is_current(self, generation) -> bool:
        return generation == self.generation

    @property
    def name(self) -> str:
        return self.session.name

    def summary(self, target: ProviderSession) -> SwitchSummary:
        current = self.session.name
        live = self.store.active()
        mine = [r for r in live if r.provider == current]
        in_flight = self.worker._attempt_lock.locked()
        reconnect = target.name == current and target is not self.session
        sign_in = target.sign_in_id() if hasattr(target, 'sign_in_id') else ''

        def stays_aside(r) -> bool:
            # A waiting request that will not go on its own: set aside, or (Spotify) taken with another sign-in.
            return r.status == 'pending' and (r.delivery_phase == 'set_aside' or
                                              bool(sign_in) and getattr(r, 'delivery_backend', '') != sign_in)
        theirs = [r for r in live if r.provider == target.name]
        return SwitchSummary(
            current, target.name, in_flight,
            # The same provider can check its own unresolved requests, so a reconnect is not blocked.
            () if reconnect else tuple((r.id, r.title) for r in mine if r.status == 'verifying'),
            0 if reconnect else sum(r.status == 'pending' for r in mine),
            sum(r.status == 'queued' for r in mine),
            0 if reconnect else sum(not stays_aside(r) for r in theirs),
            {p: n for p, n in self.store.held_counts(target.name).items() if p != current},
            reconnect=reconnect,
            set_aside=0 if reconnect else sum(stays_aside(r) for r in theirs))

    def switch(self, target: ProviderSession) -> SwitchSummary:
        """Switch intake, delivery and presentation to ``target`` together, or raise
        :class:`ProviderSwitchBlocked` (or the error that stopped it) and change nothing.

        Commit: everything that can refuse is checked first; the engine and the worker then take
        the target together, and if the worker cannot, the engine is put back. After the commit,
        each listener is called on its own: one that raises is recorded in the summary's
        ``listener_failures`` (and logged by name and exception type only), the others are still
        told, and the switch is not reported as undone, because it was not. ``rebind()`` tells
        every listener again.

        A new session for the provider already active (a renewed sign-in, for example) replaces it
        without being blocked by that provider's unresolved requests, which it can still check,
        and keeps any pause the provider asked for.

        It is called on the interface thread: while a request is being taken or sent it waits
        INTERFACE_WAIT at most, then refuses."""
        ensure_usable(target)
        with self._transition:
            if target is self.session:
                return replace(self.summary(target), generation=self.generation)
            with requests_held(self.engine, self.worker, INTERFACE_WAIT) as held:
                if not held:            # said as it was, also when that request has just finished
                    raise ProviderSwitchBlocked(replace(self.summary(target), in_flight=True).sentence())
                summary = replace(self.summary(target), in_flight=False)
                if summary.blocked:
                    raise ProviderSwitchBlocked(summary.sentence())
                previous = self.session
                if summary.reconnect:
                    target.inherit_pause(previous)
                self.engine.use_session(target)
                try:
                    self.worker._install(target)
                except BaseException:
                    self.engine.use_session(previous)       # nothing changed after all
                    raise
                self.session = target
                self.generation += 1
                generation = self.generation
        self.worker.wake()
        return replace(summary, listener_failures=self._notify(target, generation), generation=generation)

    def exclusive(self, action, *, fallback: ProviderSession | None = None, wait: float = 5.0):
        """Run ``action()`` as one step with intake and delivery: no request can be taken (the engine's
        intake lock) or sent (the worker's attempt lock) while it runs, and no switch can start.
        With ``fallback``, the app also switches to it in the same step, after ``action`` (which is
        expected to have resolved anything that would block the switch).

        If a request is being taken or sent for longer than ``wait`` seconds, ProviderSwitchBlocked is
        raised and nothing runs. The caller is blocked meanwhile: on the interface thread pass
        INTERFACE_WAIT and try again later (spindle.music_service does). If ``action`` raises, nothing is
        switched. Listeners hear about a switch afterwards, as with :meth:`switch`. Returns (what
        ``action`` returned, the switch's summary or None)."""
        if fallback is not None:
            ensure_usable(fallback)
        switched = None
        with self._transition:
            with requests_held(self.engine, self.worker, wait) as held:
                if not held:
                    raise ProviderSwitchBlocked(f'A request is being sent to {display_name(self.session.name)} '
                                                'right now. Nothing was changed. Try again in a moment.')
                result = action()
                if fallback is not None and fallback is not self.session:
                    summary = replace(self.summary(fallback), in_flight=False)
                    if summary.blocked:
                        raise ProviderSwitchBlocked(summary.sentence())
                    previous = self.session
                    self.engine.use_session(fallback)
                    try:
                        self.worker._install(fallback)
                    except BaseException:
                        self.engine.use_session(previous)
                        raise
                    self.session = fallback
                    self.generation += 1
                    switched = (summary, self.generation)
        self.worker.wake()
        if switched is None:
            return result, None
        summary, generation = switched
        return result, replace(summary, listener_failures=self._notify(fallback, generation), generation=generation)

    def rebind(self) -> tuple:
        """Tell every listener the current session again, for example after one failed. Returns
        the listeners that failed this time (empty when all of them are in step)."""
        with self._transition:
            session, generation = self.session, self.generation
        return self._notify(session, generation)

    def _notify(self, session: ProviderSession, generation: int) -> tuple:
        failures = []
        with self._dispatch:            # one notification at a time; a newer one waits for this listener
            for listener in list(self.listeners):
                if generation != self.generation:
                    break           # a newer switch has committed and notifies for itself
                outer = self.delivering
                self._local.generation = generation
                try:
                    listener(session)
                except Exception as exc:
                    name = getattr(listener, '__qualname__', None) or type(listener).__name__
                    failures.append(ListenerFailure(str(name)[:80], type(exc).__name__))
                    log.warning('A provider listener (%s) failed after switching to %s: %s', name, session.name,
                                type(exc).__name__)
                finally:
                    self._local.generation = outer
            if generation == self.generation:
                self.listener_failures = tuple(failures)
        return tuple(failures)
