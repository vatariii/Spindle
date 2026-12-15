"""Where the harness keeps its one setting, the Client ID. Never in the repository.

The file lives in its own folder, apart from the released app's settings and history:
%LOCALAPPDATA%\\SpindleExperiments\\spotify_personal\\config.json
A Client ID is not a secret, but it is personal configuration. No client secret is ever asked for.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 43827
CALLBACK_PATH = '/callback'
ENV_CLIENT_ID = 'SPINDLE_SPOTIFY_CLIENT_ID'
_CLIENT_ID = re.compile(r'^[0-9a-f]{32}$')


def folder() -> Path:
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(base) / 'SpindleExperiments' / 'spotify_personal'


@dataclass(frozen=True)
class Config:
    client_id: str = ''
    port: int = DEFAULT_PORT

    @property
    def redirect_uri(self) -> str:
        return f'http://127.0.0.1:{self.port}{CALLBACK_PATH}'


def valid_client_id(value: str) -> bool:
    return bool(_CLIENT_ID.match(value.strip().lower()))


def load() -> Config:
    data = {}
    path = folder() / 'config.json'
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
    client_id = os.environ.get(ENV_CLIENT_ID) or str(data.get('client_id', ''))
    port = data.get('port', DEFAULT_PORT)
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        port = DEFAULT_PORT
    return Config(client_id.strip().lower() if valid_client_id(client_id) else '', port)


def save_client_id(client_id: str) -> Path:
    if not valid_client_id(client_id):
        raise ValueError('A Spotify Client ID is 32 hexadecimal characters, from your app\'s dashboard.')
    path = folder() / 'config.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load()
    path.write_text(json.dumps({'client_id': client_id.strip().lower(), 'port': current.port}, indent=2),
                    encoding='utf-8')
    return path
