"""Appearance and window preferences, stored in ui.json beside settings.json.

Kept separate from the core Settings so the redesign never changes request,
delivery or moderation settings or their defaults. Missing keys take the
defaults below; explicit choices, once saved, are never reset on upgrade.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..settings import data_dir, write_atomically

CHOICES = {
    'motion_quality': ('smart', 'balanced', 'maximum'),
    'motion_when_paused': ('freeze', 'loop'),
    'atmosphere': ('off', 'static', 'subtle', 'cinematic', 'fluid'),
    'listen_atmosphere': ('off', 'static', 'subtle', 'cinematic', 'fluid'),
    'listen_layout': ('editorial', 'centered'),
    'reduce_motion': ('system', 'on', 'off'),
    # The setup guide on Now: '' not decided yet (decided once, at the first start that has no
    # answer), 'open' shown, 'dismissed' hidden by the owner, 'finished' every step was done.
    'setup_guide': ('', 'open', 'dismissed', 'finished'),
}
# What the setup guide remembers between starts. Only facts Spindle saw happen, or the owner's own
# choice to skip: a step that depends on a live connection is never remembered as done.
SETUP_PROGRESS_KEYS = ('test_request_seen', 'twitch_skipped')


@dataclass
class UiPrefs:
    animated_artwork: bool = True
    motion_quality: str = 'smart'
    motion_when_paused: str = 'freeze'
    atmosphere: str = 'cinematic'          # dashboard and other pages
    listen_atmosphere: str = 'fluid'       # the full-window Listen view
    listen_layout: str = 'editorial'
    reduce_motion: str = 'system'
    compact_animation: bool = True
    artwork_notice_seen: bool = False
    motion_cache_mb: int = 1024
    mini_on_top: bool = True
    micro_on_top: bool = True
    setup_guide: str = ''
    setup_progress: dict = field(default_factory=dict)
    geometry: dict = field(default_factory=dict)   # window name -> [x, y, w, h, screen name]
    # Local export for OBS text sources and other local apps (spindle.local_export). Off by default;
    # real song data only after the streamer confirms their rights; viewers' names a separate opt-in.
    export_enabled: bool = False
    export_folder: str = ''
    export_rights_confirmed: bool = False
    export_now_playing: bool = True
    export_album: bool = False
    export_progress: bool = False
    export_queue: bool = True
    export_queue_lines: int = 5
    export_requesters: bool = False

    @classmethod
    def load(cls, directory: Path | None = None) -> 'UiPrefs':
        path = (directory or data_dir()) / 'ui.json'
        prefs = cls()
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return prefs
        if not isinstance(raw, dict):
            return prefs
        if raw.get('atmosphere') == 'rich':
            raw['atmosphere'] = 'cinematic'   # 0.7.0-alpha.1 called the default look "rich"
        for name, default in asdict(prefs).items():
            if name not in raw:
                continue
            value = raw[name]
            if name in CHOICES and value not in CHOICES[name]:
                continue
            if isinstance(default, bool) and not isinstance(value, bool):
                continue
            if isinstance(default, int) and not isinstance(default, bool) and not isinstance(value, int):
                continue
            if isinstance(default, dict) and not isinstance(value, dict):
                continue
            if isinstance(default, str) and not isinstance(value, str):
                continue
            setattr(prefs, name, value)
        prefs.motion_cache_mb = max(128, min(int(prefs.motion_cache_mb), 8192))
        prefs.setup_progress = {k: v for k, v in prefs.setup_progress.items()
                                if k in SETUP_PROGRESS_KEYS and isinstance(v, bool)}
        prefs.export_queue_lines = max(1, min(int(prefs.export_queue_lines), 25))
        return prefs

    def save(self, directory: Path | None = None):
        # Atomic, as settings.json: a crash or a held file never leaves half a ui.json behind.
        write_atomically((directory or data_dir()) / 'ui.json', json.dumps(asdict(self), indent=2))
