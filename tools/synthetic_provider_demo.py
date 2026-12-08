"""Developer-only demonstration: the real request engine and delivery worker, driven end to end
against a synthetic, append-only provider with invented songs and invented chat.

    python tools/synthetic_provider_demo.py

* It never touches your Spindle profile: it points LOCALAPPDATA at a new temporary folder
  before Spindle is imported, and deletes that folder when it ends.
* It makes no network calls and has no connection to Twitch, OBS, any music service or any
  account. The "chat" below is typed by this script.
* It refuses to run from a packaged build. tools/ is not part of the app, and the synthetic
  provider module is excluded from packaged builds.

The same environment is used by tests/test_synthetic_engine.py.
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    """Moves only when told to, plus a millisecond per reading so that two snapshots taken one
    after the other are still in order, as they would be on a real clock."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        self.now += 0.001
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class SyntheticEnv:
    folder: Path
    store: object
    provider: object
    session: object
    engine: object
    worker: object
    clock: FakeClock
    statuses: list
    settings: object

    def chat(self, user: str, message: str, **kw) -> str | None:
        return self.engine.handle(user.lower(), user, message, **kw)

    def step(self, times: int = 1) -> None:
        for _ in range(times):
            self.worker.run_once()

    def labels(self):
        from spindle.gui.data import view_requests
        return view_requests(self.store.active(), native_enabled=True, background_line=False,
                             protect_foreground=False, active_provider=self.session.name)

    def restart(self) -> 'SyntheticEnv':
        """Close everything and open the same database again, as after quitting Spindle."""
        self.worker.stop()
        self.store.close()
        return build(self.folder, provider=self.provider, clock=self.clock)


def synthetic_profile():
    from spindle.providers.contracts import SYNTHETIC
    from spindle.providers.fake import ALL_CAPABILITIES
    from spindle.providers.session import ProviderProfile
    return ProviderProfile(SYNTHETIC, 'Synthetic test provider', ALL_CAPABILITIES, synthetic=True)


def build(folder: Path, *, provider=None, clock: FakeClock | None = None, queue_view_limit=None) -> SyntheticEnv:
    """The real QueueStore, CommandEngine and AutoQueueService, wired to a synthetic provider."""
    if getattr(sys, 'frozen', False):
        raise SystemExit('The synthetic provider is for development only.')
    from spindle.auto_queue import AutoQueueService
    from spindle.commands import CommandEngine
    from spindle.providers.fake import FakeProvider
    from spindle.providers.session import ProviderCatalog, ProviderSession
    from spindle.queue_store import QueueStore
    from spindle.settings import Settings

    clock = clock or FakeClock()
    provider = provider or FakeProvider(clock=clock, queue_view_limit=queue_view_limit)
    profile = synthetic_profile()
    session = ProviderSession.synthetic(profile, ProviderCatalog(provider, profile.display_name), provider,
                                        allow_synthetic=True)
    store = QueueStore(Path(folder) / 'requests.db', providers={'apple_music', 'synthetic'})
    settings = Settings(cooldown_seconds=0, max_per_viewer=5)
    statuses: list = []
    engine = CommandEngine(store, None, settings, provider_session=session, on_status=statuses.append)
    worker = AutoQueueService(store, None, lambda: True, on_status=statuses.append, provider_session=session,
                              clock=clock)
    engine.deferred_native_delivery = True
    engine.on_request_accepted = worker.wake
    return SyntheticEnv(Path(folder), store, provider, session, engine, worker, clock, statuses, settings)


# The narrated demonstration ------------------------------------------------------------------
def _show(env: SyntheticEnv, title: str) -> None:
    print(f'\n== {title}')
    for v in env.labels():
        print(f'   #{v.id} {v.title} — {v.artist}  [{v.short}] {v.label}')
    queue = ', '.join(t.title for t in env.provider.upcoming) or '(empty)'
    print(f'   provider queue: {queue}   submissions that reached the provider: {env.provider.submissions}')


def _say(env: SyntheticEnv, user: str, message: str) -> None:
    print(f'   <{user}> {message}')
    print(f'   <Spindle> {env.chat(user, message)}')


def _drain(env: SyntheticEnv, steps: int = 6, wait: float = 0.0) -> None:
    for _ in range(steps):
        env.step()
        env.clock.advance(wait)


def demo(folder: Path, opened: list) -> None:
    env = build(folder, queue_view_limit=3)
    opened.append(env)
    print('Synthetic provider demo. Invented songs and chat, a temporary profile, no network.')
    print(f'Profile folder (deleted at the end): {folder}')
    print(f'Playing at the start: {env.provider.current.title}')

    print('\n-- Viewers request songs; one pastes a link from another service')
    _say(env, 'ada', '!sr slow orbit')
    _say(env, 'bo', '!sr glass harbour mira')
    _say(env, 'cy', '!sr https://music.apple.com/us/song/example/1234567890')
    _say(env, 'hal', '!sr unreleased demo')
    _drain(env)
    _show(env, 'After the worker ran: accepted is not the same as confirmed')

    print('\n-- Someone else queues the same song first, outside Spindle')
    env.provider.external_add('syn0005')
    _say(env, 'dee', '!sr copper rain')
    _drain(env)
    print('   ' + env.statuses[-1])

    print('\n-- No active device: refused by the provider, nothing added, the request waits')
    env.provider.set_device_active(False)
    _say(env, 'eli', '!sr paper comets')
    _drain(env, steps=2)
    _show(env, 'Waiting for a device')
    env.provider.set_device_active(True)
    env.clock.advance(61)
    _drain(env, steps=2)
    _show(env, 'Device back')

    print('\n-- The answer to an add is lost after the provider took it')
    env.provider.fail_next('lost_after_write')
    _say(env, 'fay', '!sr static bloom')
    sent_before = env.provider.submissions
    _drain(env, steps=2)
    _say(env, 'gus', '!sr lighthouse radio')
    for _ in range(4):
        env.clock.advance(300)
        env.step()
    _show(env, f'Uncertain: checked read-only, never resent (submissions {sent_before} -> '
               f'{env.provider.submissions}); the line waits behind it')

    print('\n-- Spindle restarts with that request unresolved')
    env = env.restart()
    opened.append(env)
    _drain(env, steps=3, wait=300)
    _show(env, 'After restart: still only checked, still not resent')

    print('\n-- Retrying the uncertain request needs an explicit decision')
    stuck = env.store.verifying('synthetic')[0]
    try:
        env.store.retry_uncertain(stuck.id)
    except Exception as exc:
        print(f'   refused: {exc}')

    print('\n-- The streamer looks in the player, sees Static Bloom there and marks it played')
    env.store.owner_mark_played(stuck.id, expect=(stuck.status, stuck.delivery_phase))
    _drain(env, steps=3)
    _show(env, 'The line moves again')

    print('\n-- Songs play; the worker watches playback only while accepted requests wait')
    env.step()                          # first look at what is playing: nothing to attribute yet
    for _ in range(4):
        env.provider.advance()
        env.clock.advance(20)
        env.step()
        print(f'   now playing: {env.provider.current.title if env.provider.current else "(nothing)"}')
    _show(env, 'A matching track seen playing is noted as evidence, and the request leaves the list once playback moves on (matched by track, which does not prove this copy was the one played)')


def main() -> int:
    if getattr(sys, 'frozen', False):
        print('The synthetic provider demo is for development only.')
        return 2
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    with tempfile.TemporaryDirectory(prefix='spindle-synthetic-') as tmp:
        os.environ['LOCALAPPDATA'] = tmp       # before anything in spindle reads it
        sys.path.insert(0, str(ROOT))
        opened: list = []
        try:
            demo(Path(tmp), opened)
        finally:
            for env in opened:
                env.worker.stop()
                try:
                    env.store.close()
                except Exception:
                    pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
