"""New temporary files beside the file they will replace (support bundles and local export).

``tempfile.mkstemp`` is not used for folders the streamer chose: on Windows it takes a refused
creation for a name clash and tries again, two billion times, so a folder without write permission
would hold the caller for good. Here a refusal is an answer at once.
"""
from __future__ import annotations

import os
import secrets

_FLAGS = (os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOINHERIT', 0)
          | getattr(os, 'O_NOFOLLOW', 0))


def create_temp(folder, prefix: str, suffix: str) -> tuple[int, str]:
    """A new, empty file in ``folder`` that nothing else has: (open descriptor, path). Never opens a
    file that is already there. Raises PermissionError or another OSError as Windows gave it."""
    for _ in range(20):
        path = os.path.join(os.path.abspath(folder), prefix + secrets.token_hex(6) + suffix)
        try:
            return os.open(path, _FLAGS, 0o600), path
        except FileExistsError:
            continue
    raise FileExistsError('no free temporary file name')
