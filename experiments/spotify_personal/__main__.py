"""python -m experiments.spotify_personal  -  a private, text-only Spotify test harness.

Mock mode (the default) uses a pretend Spotify with invented songs and never touches the
network. Live mode (--live) uses your own Spotify developer app for your own listening.

Nothing here runs in the background: Spotify is called only when you type a command.
"""
from __future__ import annotations

import argparse
import shlex
import sys
import threading
from typing import Callable, Optional

from .api import SpotifyClient
from .auth import Auth
from .callback import CallbackError, CallbackResult
from .errors import SpotifyError
from .mock import MockSpotify
from .provider import SpotifyProvider
from .session import ATTRIBUTION, Session, describe
from .unresolved import UnresolvedNote
from . import config

MOCK_CLIENT_ID = '0123456789abcdef0123456789abcdef'     # not a real app; the mock accepts any
LIVE_NOTICE = """\
Live mode uses the Spotify Web API with your own developer app, for your own listening.

  - Personal, non-commercial use only. Do not use it while streaming or recording, and do not
    connect it to Twitch, OBS, chat bots, overlays or viewer requests. Spotify music is not
    licensed for broadcast through this harness.
  - It only reads playback, devices and the queue, searches, and adds one song to the queue
    when you confirm it. It never starts playback, skips, pauses or switches devices.
  - Spotify requires the app owner to have Premium, and your account to be listed under
    Users Management in the app's dashboard.
"""
ACK_WORD = 'personal'
HELP = """\
Commands
  status            sign-in state, mode and call count
  login             sign in to Spotify in your browser (live mode)
  refresh           prove the saved sign-in still works (one token refresh; prints no token)
  unlink            forget the sign-in on this PC
  devices           your Spotify devices (never switches them)
  now               what is playing
  queue             the part of your queue Spotify shows
  find <text|link>  search, or look up a Spotify song link
  open <n>          print the Spotify link for result n
  add <n>           add result n to your queue, after you confirm
  check             look at the queue for the last unresolved add (observes only, never resends)
  forget, resolve   stop tracking it once you have looked in Spotify (sends nothing, undoes nothing)
  stats             calls made this session, by type, without their content
  report            a sanitized pass/fail summary to paste into notes (no songs, IDs, devices, tokens)
  quit
Mock mode only
  fault <kind>      make the next add fail: lost, timeout, connect, 503, 429, quota, no_device,
                    premium, 403
  next              pretend the current song finished
"""
_FAULTS = {'lost': 'timeout_after_write', 'timeout': 'timeout', 'connect': 'connect', '503': '503',
           '429': '429', 'quota': 'quota', 'no_device': 'no_device', 'premium': 'premium', '403': '403'}


class Harness:
    def __init__(self, mode: str, auth: Auth, client: SpotifyClient, mock: Optional[MockSpotify] = None,
                 port: int = config.DEFAULT_PORT, ask: Callable[[str], str] = input,
                 say: Callable[[str], None] = print, note: Optional[UnresolvedNote] = None):
        self.mode = mode
        self.auth = auth
        self.client = client
        self.mock = mock
        self.port = port
        self.ask = ask
        self.say = say
        self.session = Session(SpotifyProvider(client), mode, note=note or UnresolvedNote())

    # ------------------------------------------------------------------------------------------
    def run_command(self, line: str) -> bool:
        """Run one command. Returns False when the person asked to quit."""
        try:
            parts = shlex.split(line)
        except ValueError:
            parts = line.split()
        if not parts:
            return True
        cmd, rest = parts[0].lower(), ' '.join(parts[1:])
        if cmd in ('quit', 'exit', 'q'):
            return False
        handler = getattr(self, f'cmd_{cmd}', None)
        if handler is None:
            self.say(f'Unknown command "{cmd}". Type help.')
            return True
        try:
            for out in handler(rest) or []:
                self.say(out)
        except SpotifyError as exc:
            self.say(str(exc))
        except KeyboardInterrupt:
            self.say('Cancelled.')
        return True

    def cmd_help(self, _):
        return HELP.splitlines()

    def cmd_status(self, _):
        store = 'Windows Credential Manager' if self.auth.store.persistent else 'memory only (forgotten on exit)'
        paused = self.client.pause.remaining()
        if not self.auth.signed_in:
            state = 'no'
        elif self.auth.used_this_run:
            state = 'yes (used this run)'
        else:
            state = 'a saved sign-in was found but has not been used this run; run "refresh" to test it'
        lines = [f'Mode: {self.mode}{" (pretend Spotify, no network)" if self.mode == "mock" else ""}',
                 f'Signed in: {state}; sign-in kept in {store}',
                 f'Spotify calls this session: {sum(self.client.meter.calls.values())}']
        if self.auth.storage_warning:
            lines.append(self.auth.storage_warning)
        if paused > 0:
            why = ('the quota for this developer app is used up' if self.client.pause.quota
                   else 'Spotify asked the harness to slow down')
            lines.append(f'Waiting {paused:.0f} s more because {why}. Nothing is sent until then.')
        if self.session.pending:
            lines.append(f'Unconfirmed add: {self.session.pending.title} ({self.session.pending.result.outcome.name.lower()})')
        return lines

    def cmd_login(self, _):
        if self.mode == 'mock':
            self._mock_login()
            return ['Signed in to the pretend Spotify.']
        self.say(f'Opening Spotify in your browser. Waiting on {self.auth.redirect_uri} '
                 'for up to 3 minutes; press Ctrl+C to cancel.')
        cancel = threading.Event()
        try:
            self.auth.login(self.port, config.CALLBACK_PATH, 180.0, cancel)
        except KeyboardInterrupt:
            cancel.set()
            return ['Sign-in cancelled.']
        except CallbackError as exc:
            return [str(exc)]
        where = 'Windows Credential Manager' if self.auth.store.persistent else 'memory only'
        return [f'Signed in. The sign-in is kept in {where}.']

    def _mock_login(self):
        def wait(port, path, state, timeout, cancel, on_ready):
            on_ready()
            return CallbackResult(code='mock-code')
        self.auth.login(self.port, config.CALLBACK_PATH, wait=wait)

    def cmd_refresh(self, _):
        facts = self.auth.refresh_now()
        minutes = facts['expires_in'] // 60
        return [f'Refresh worked: Spotify issued a new access token (valid about {minutes} min). '
                + ('It also replaced the refresh token, and the new one was saved. ' if facts['rotated'] else
                   'The refresh token was kept. ')
                + f'The sign-in is kept in {facts["kept_in"]}.']

    def cmd_report(self, _):
        """Outcome categories and counts only: safe to copy into notes or a review."""
        s = self.client.meter.summary()
        calls = ', '.join(f'{k} {v}' for k, v in sorted(s['calls'].items())) or 'none'
        latency = ', '.join(f'{k} {v} ms' for k, v in sorted(s['mean_ms'].items())) or 'none'
        errors = ', '.join(f'{k} {v}' for k, v in sorted(s['errors'].items())) or 'none'
        outcomes = ', '.join(f'{k} {v}' for k, v in sorted(self.session.outcomes.items())) or 'none'
        scopes = ', '.join(self.auth.granted_scopes) or 'not signed in this run'
        pause = self.client.pause.remaining()
        return ['Sanitized report (no songs, IDs, device names, account details or tokens)',
                f'  mode: {self.mode}',
                f'  sign-in kept in: {"Windows Credential Manager" if self.auth.store.persistent else "memory only"}',
                f'  scopes granted: {scopes}',
                f'  refresh proven this run: {"yes" if self.auth.refresh_checked else "no"}'
                f' (refreshes {self.auth.refreshes}, refresh token replaced {self.auth.rotations}x)',
                f'  calls by type: {calls}',
                f'  mean time per call: {latency}',
                f'  errors by kind: {errors}',
                f'  add outcomes: {outcomes}',
                f'  unresolved add: {"yes" if self.session.blocked else "no"}',
                f'  waiting on a pause now: {"yes (" + ("quota" if self.client.pause.quota else "rate") + ")" if pause > 0 else "no"}']

    def cmd_unlink(self, _):
        return [self.auth.unlink().message]

    def cmd_devices(self, _):
        return self.session.devices()

    def cmd_now(self, _):
        return self.session.now()

    def cmd_queue(self, _):
        return self.session.queue()

    def cmd_find(self, text):
        return self.session.find(text)

    def cmd_open(self, pick):
        track = self.session.choose(pick)
        if track is None:
            return ['Pick a number from the last search.']
        return [f'{describe(track)}', f'  Listen on Spotify: {track.url}']

    def cmd_add(self, pick):
        track = self.session.choose(pick)
        if track is None:
            return ['Pick a number from the last search, e.g. add 1.']
        self.say(f'Add to your Spotify queue: {describe(track)}')
        self.say('Spotify places it after anything already queued. It cannot be removed from here.')
        answer = self.ask('Type yes to add it: ').strip().lower()
        return self.session.add(track, answer == 'yes')

    def cmd_check(self, _):
        return self.session.check()

    def cmd_forget(self, _):
        return self.session.forget()

    cmd_resolve = cmd_forget

    def exit_warning(self) -> list[str]:
        if not self.session.blocked:
            return []
        if self.mode == 'live':
            return [f'An add of {self.session.pending.title} is still unresolved. The next run will remember it for '
                    '24 hours and ask you to check before adding again.']
        return [f'An add of {self.session.pending.title} is still unresolved. Mock mode forgets it on exit.']

    def cmd_stats(self, _):
        s = self.client.meter.summary()
        calls = ', '.join(f'{k} {v}' for k, v in sorted(s['calls'].items())) or 'none'
        errors = ', '.join(f'{k} {v}' for k, v in sorted(s['errors'].items())) or 'none'
        return [f'Calls: {calls}', f'Errors: {errors}', f'Time waiting on Spotify: {s["seconds"]} s',
                f'Token refreshes: {self.auth.refreshes}']

    def cmd_fault(self, kind):
        if self.mock is None:
            return ['Faults are only for mock mode.']
        if kind not in _FAULTS:
            return ['Faults: ' + ', '.join(_FAULTS)]
        self.mock.fail_next('/v1/me/player/queue', _FAULTS[kind], 'POST')
        if kind != 'lost':
            return [f'The next add will fail with "{kind}".']
        return ['The next add will reach the pretend Spotify, but its answer will be lost.']

    def cmd_next(self, _):
        if self.mock is None:
            return ['Only in mock mode. The harness never skips your real playback.']
        self.mock.advance()
        return ['The pretend song finished.']


# ----------------------------------------------------------------------------------------------
def build_mock(ask=input, say=print) -> Harness:
    from . import limits
    mock = MockSpotify()
    pause = limits.Pause()          # one pause for sign-in and API calls alike
    auth = Auth(MOCK_CLIENT_ID, config.Config().redirect_uri, mock.transport, open_browser=lambda url: True,
                pause=pause)
    client = SpotifyClient(auth, mock.transport, sleep=lambda s: None, pause=pause)
    return Harness('mock', auth, client, mock, ask=ask, say=say)


def build_live(cfg: config.Config, ask=input, say=print) -> Harness:
    from . import limits
    from .tokens import open_store
    from .transport import RequestsTransport
    transport = RequestsTransport()
    # One pause shared by sign-in (token endpoint) and API calls: a 429 or QUOTA_EXCEEDED learned
    # by either stops both, so the harness never keeps calling while Spotify asked it to wait.
    pause = limits.Pause()
    auth = Auth(cfg.client_id, cfg.redirect_uri, transport, store=open_store(cfg.client_id), pause=pause)
    note = UnresolvedNote(config.folder() / 'unresolved.json')
    return Harness('live', auth, SpotifyClient(auth, transport, pause=pause), port=cfg.port, ask=ask, say=say,
                   note=note)


DEMO = ('status', 'login', 'devices', 'now', 'find lanterns', 'add 2', 'queue',
        'fault lost', 'find harbour', 'add 1', 'add 2', 'check', 'forget',
        'find region locked', 'add 1', 'fault quota', 'find static', 'add 1', 'status', 'stats')


def demo(say=print) -> Harness:
    """A scripted walk through mock mode, answering yes to each add."""
    h = build_mock(ask=lambda prompt: (say(prompt + 'yes') or 'yes'), say=say)
    for line in DEMO:
        say(f'\n> {line}')
        h.run_command(line)
    return h


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog='python -m experiments.spotify_personal',
                                description='Private Spotify test harness (developer use only).')
    p.add_argument('--live', action='store_true', help='use the real Spotify Web API with your own app')
    p.add_argument('--demo', action='store_true', help='run a scripted mock walkthrough and exit')
    p.add_argument('--set-client-id', metavar='ID', help='save your app\'s Client ID locally (not a secret)')
    args = p.parse_args(argv)

    if args.set_client_id:
        try:
            path = config.save_client_id(args.set_client_id)
        except ValueError as exc:
            print(exc)
            return 2
        print(f'Saved to {path}')
        return 0
    if args.demo:
        demo()
        return 0
    if args.live:
        cfg = config.load()
        if not cfg.client_id:
            print('No Client ID. Create an app at https://developer.spotify.com/dashboard, add the redirect URI\n'
                  f'  {cfg.redirect_uri}\nthen run with --set-client-id <ID> or set {config.ENV_CLIENT_ID}.')
            return 2
        print(LIVE_NOTICE)
        if input(f'Type "{ACK_WORD}" to confirm personal use: ').strip().lower() != ACK_WORD:
            print('Not confirmed. Mock mode is available without --live.')
            return 1
        harness = build_live(cfg)
    else:
        harness = build_mock()
        print('Mock mode: a pretend Spotify with invented songs. Nothing leaves this PC.')
    print(f'{ATTRIBUTION} Type help for commands.')
    while True:
        try:
            line = input(f'spotify-{harness.mode}> ')
        except (EOFError, KeyboardInterrupt):
            print()
            line = 'quit'
        if not harness.run_command(line):
            for out in harness.exit_warning():
                print(out)
            return 0


if __name__ == '__main__':
    sys.exit(main())
