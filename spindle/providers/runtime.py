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
   labels).

Nothing is moved, converted or deleted. Requests of the other provider stay in the database and
are shown as held; switching back picks them up where they were. Real playback is never stopped,
paused or moved to another device.

Apple Music is the only provider in a normal run. Only the developer preview and tests ever
build a runtime with a second (synthetic) session; ``ensure_usable`` refuses that in a packaged
build.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .session import ProviderSession, ProviderSwitchBlocked, display_name, ensure_usable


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

    @property
    def blocked(self) -> bool:
        return self.in_flight or bool(self.unresolved)

    def sentence(self) -> str:
        cur, tgt = display_name(self.current), display_name(self.target)
        if self.in_flight:
            return f'A request is being sent to {cur} right now. Wait a moment, then switch.'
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

    @property
    def name(self) -> str:
        return self.session.name

    def summary(self, target: ProviderSession) -> SwitchSummary:
        current = self.session.name
        live = self.store.active()
        mine = [r for r in live if r.provider == current]
        in_flight = self.worker._attempt_lock.locked()
        return SwitchSummary(
            current, target.name, in_flight,
            tuple((r.id, r.title) for r in mine if r.status == 'verifying'),
            sum(r.status == 'pending' for r in mine), sum(r.status == 'queued' for r in mine),
            sum(r.provider == target.name for r in live),
            {p: n for p, n in self.store.held_counts(target.name).items() if p != current})

    def switch(self, target: ProviderSession) -> SwitchSummary:
        """Switch intake, delivery and presentation to ``target`` together, or raise
        :class:`ProviderSwitchBlocked` and change nothing."""
        ensure_usable(target)
        if target is self.session:
            return self.summary(target)
        with self.engine.intake_lock:
            if not self.worker._attempt_lock.acquire(timeout=0.5):
                raise ProviderSwitchBlocked(self.summary(target).sentence())
            try:
                summary = self.summary(target)
                summary = SwitchSummary(summary.current, summary.target, False, summary.unresolved, summary.pending,
                                        summary.accepted, summary.returning, summary.held_elsewhere)
                if summary.blocked:
                    raise ProviderSwitchBlocked(summary.sentence())
                self.engine.use_session(target)
                self.worker._install(target)
                self.session = target
                self.generation += 1
            finally:
                self.worker._attempt_lock.release()
        self.worker.wake()
        for listener in list(self.listeners):
            listener(target)
        return summary
