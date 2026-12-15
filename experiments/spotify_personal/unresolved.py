"""The one thing the harness remembers across runs: an add whose outcome is unknown.

If the harness exits while an add is uncertain, the next run must not let you add again as if
nothing happened. So it keeps a minimal note in its own experimental folder: the track ID, the
outcome and when it happened. No title, artwork, queue contents or account data. The note
expires after 24 hours and is deleted when you run "check" and then "forget", so nothing
from Spotify is cached indefinitely. Mock mode keeps the note in memory only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

MAX_AGE_SECONDS = 24 * 3600


class UnresolvedNote:
    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self._memory: Optional[dict] = None

    def save(self, native_id: str, outcome: str) -> None:
        note = {'track_id': native_id, 'outcome': outcome, 'at': self.clock()}
        if self.path is None:
            self._memory = note
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(note), encoding='utf-8')
        os.replace(tmp, self.path)

    def load(self) -> Optional[dict]:
        note = self._memory
        if self.path is not None:
            try:
                note = json.loads(self.path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                note = None
        if not isinstance(note, dict) or not isinstance(note.get('track_id'), str):
            return None
        at = note.get('at')
        if not isinstance(at, (int, float)) or self.clock() - at > MAX_AGE_SECONDS:
            self.clear()
            return None
        return note

    def clear(self) -> None:
        self._memory = None
        if self.path is not None:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
