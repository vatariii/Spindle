"""Plain preferences in JSON; tokens are stored in Windows Credential Manager by keyring."""
import json
import os
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .temp_files import create_temp

# One writer at a time within Spindle (chat commands and the interface save from
# different threads). Each save writes its own temporary file, then replaces
# settings.json in one step, so a reader never sees a half-written file.
_SAVE_LOCK = threading.Lock()
_REPLACE_TRIES = 5


def write_atomically(path: Path, text: str | Iterable[str]) -> None:
    """Write a small file so that it is either the old version or the new one, never half of
    either: a temporary file beside it, flushed to disk, then swapped in. Windows may hold the
    target for a moment (a virus scanner, a backup tool): the swap is tried a few times. ``text`` may
    come in pieces, so that a long one is never in memory whole."""
    path = Path(path)
    with _SAVE_LOCK:
        fd, tmp = create_temp(path.parent, path.stem + '.', '.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.writelines((text,) if isinstance(text, str) else text)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(_REPLACE_TRIES):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == _REPLACE_TRIES - 1:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def data_dir() -> Path:
    root = os.environ.get('LOCALAPPDATA')
    path = Path(root) / 'Spindle' if root else Path.home() / '.spindle'
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Settings:
    twitch_client_id: str = ''
    requests_enabled: bool = True
    max_queue: int = 30
    max_per_viewer: int = 2
    cooldown_seconds: int = 90
    max_duration_minutes: int = 12
    allow_explicit: bool = True
    native_queue_enabled: bool = True  # Automatic song requests, switchable in Settings.
    allow_focus_handoff: bool = False  # Legacy compatibility preference.
    protect_foreground: bool = True  # Game-safe: never request focus handoff.
    # Background delivery: deliver while another app is in front, using UI
    # Automation with focus changes suppressed. On by default, and only the
    # streamer turns it off (Settings); Spindle never switches it off by itself.
    # A saved profile keeps its own choice. Never enables focus handoff.
    background_delivery_alpha: bool = True
    strict_focus_guard_v054_initialized: bool = True
    auto_queue_v2_initialized: bool = True
    # Where requests go: 'apple_music' (the default) or 'spotify' (the streamer's own Spotify app,
    # set up in Settings). The Client ID is not a secret; the Spotify sign-in itself is kept in
    # Windows Credential Manager, never here.
    music_service: str = 'apple_music'
    spotify_client_id: str = ''
    # Client IDs whose saved Spotify sign-in could not be deleted from Credential Manager. Spindle
    # never uses such a sign-in and tries to delete it again at every start (not secrets: IDs only).
    spotify_undeleted_sign_ins: list = field(default_factory=list)
    # A deletion's database clean-up (VACUUM, WAL truncate) that has not finished yet; retried at start.
    compaction_pending: bool = False
    # Twitch logins saved for a previous Client ID that Credential Manager would not delete; retried at start.
    twitch_undeleted_logins: list = field(default_factory=list)
    # Limits for subscribers and VIPs, from the badges Twitch sends with each message (never from what
    # a viewer types). -1 means "the same as everyone". Precedence: broadcaster (no limits), then VIP,
    # then subscriber, then everyone; a VIP value left at -1 falls back to the subscriber value (for a
    # subscribed VIP), then to everyone's. Moderators follow everyone's limits, as before.
    subscriber_max_per_viewer: int = -1
    subscriber_cooldown_seconds: int = -1
    vip_max_per_viewer: int = -1
    vip_cooldown_seconds: int = -1
    # Take viewers' requests only while Twitch says the stream is live. Off by default.
    live_only: bool = False
    # Explicit songs: 'allow', 'no_explicit' or 'clean_only' (spindle.matching). Empty means "decided
    # by allow_explicit", which older versions also read; Settings keeps the two in step when changed.
    explicit_policy: str = ''

    # Channel Points song requests (spindle.channel_points). Off unless the streamer turns them on;
    # only then does Spindle ask Twitch for the extra permission. The reward is the one viewers
    # redeem; "managed" means Spindle's own Twitch app created it, so Spindle may complete or refund
    # its redemptions. Any other reward is read only: Spindle takes the request, never the points.
    channel_points_enabled: bool = False
    # With Channel Points on: viewers can only request that way, not with !sr (spindle.request_mode).
    # An earlier version ignores this and takes both.
    channel_points_only: bool = False
    channel_points_reward_id: str = ''
    channel_points_reward_title: str = ''
    channel_points_reward_managed: bool = False
    # Return the points automatically when Spindle provably did not place the song (refused, or
    # removed before it was sent). Off: those redemptions wait for the streamer's decision.
    channel_points_auto_refund: bool = True

    # The update check (spindle.updates): on unless the streamer turns it off, but nothing is ever asked
    # before the notice beside its switch (Settings, Support) has been on screen in this profile. A new,
    # upgraded or damaged profile has not seen it.
    update_check_enabled: bool = True
    update_notice_seen: bool = False

    def limits_for(self, roles=()) -> tuple[int, int]:
        """(requests per viewer, cooldown seconds) for a viewer with these Twitch roles."""
        per_viewer, cooldown = self.max_per_viewer, self.cooldown_seconds
        for role, n, wait in (('subscriber', self.subscriber_max_per_viewer, self.subscriber_cooldown_seconds),
                              ('vip', self.vip_max_per_viewer, self.vip_cooldown_seconds)):   # later wins
            if role in roles:
                if isinstance(n, int) and not isinstance(n, bool) and n >= 1:
                    per_viewer = n
                if isinstance(wait, int) and not isinstance(wait, bool) and wait >= 0:
                    cooldown = wait
        return per_viewer, cooldown

    @property
    def effective_focus_handoff(self) -> bool:
        """A legacy compatibility opt-in must never override game protection."""
        return bool(self.allow_focus_handoff and not self.protect_foreground
                    and not self.background_delivery_alpha)

    @property
    def effective_background_alpha(self) -> bool:
        return bool(self.background_delivery_alpha and self.native_queue_enabled)

    @classmethod
    def load(cls, directory: Path | None = None) -> 'Settings':
        path = (directory or data_dir()) / 'settings.json'
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            filtered = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            if 'background_delivery_alpha' not in raw:
                # A profile from before background delivery existed never chose: it gets the
                # default (on), unless it chose compatibility mode, which background delivery
                # would override. Every later profile saves its own choice, which is kept.
                filtered['background_delivery_alpha'] = not bool(raw.get('allow_focus_handoff', False))
            # One-time upgrade for the new unattended-request workflow.
            # The previous version initialized native queue sync as off
            # by default. This release's primary feature is automatic
            # delivery; after migration the user's Settings choice persists.
            if 'auto_queue_v2_initialized' not in raw:
                filtered['native_queue_enabled'] = True
                filtered['auto_queue_v2_initialized'] = True
                settings = cls(**filtered)
                settings.save(directory)
                return settings
            if not raw.get('strict_focus_guard_v054_initialized', False):
                # Earlier "background-only" releases could still activate
                # Apple Music through UIA Invoke. Upgrade existing installs
                # to strict foreground protection once, while preserving the
                # explicit compatibility option for subsequent user changes.
                filtered['protect_foreground'] = True
                filtered['strict_focus_guard_v054_initialized'] = True
                settings = cls(**filtered)
                settings.save(directory)
                return settings
            return cls(**filtered)
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self, directory: Path | None = None):
        path = (directory or data_dir()) / 'settings.json'
        write_atomically(path, json.dumps(asdict(self), indent=2))
