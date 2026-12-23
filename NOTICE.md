# Notices

## Animated album artwork method — Tonearm

Spindle's animated album artwork follows the retrieval method documented by
[Tonearm](https://github.com/m8tec/tonearm) (Copyright m8tec, licensed
GPL-2.0-or-later): looking up an album's official motion artwork through the
independent artwork service at `artwork.m8tec.top`, strict normalized release
matching, verification of soundtrack performers through Apple's public iTunes
catalog, Apple-CDN-only HTTPS video, finite unencrypted HLS retrieval into a
complete local cache, and a persistent album index.

Spindle's implementation (`spindle/motion/`) is an independent Python
implementation written from that method. It contains no Tonearm source code.
Tonearm is not bundled with Spindle and does not need to be installed.

## Spindle wordmark — Crimson Text, SIL Open Font License 1.1

The Spindle wordmark is outlined artwork. Its letters were customised from
Crimson Text by Sebastian Kosch, licensed under the SIL Open Font License 1.1,
and converted to vector paths. No font files are included with Spindle.

## Spindle name and logo

The Spindle name and the Lead-in logo identify this project, a Vatari project
created by Carlos. No trademark search or registration has been made.

## Apple Music artwork

Album covers and animated covers belong to their rights holders. Spindle only
displays the artwork of the song already playing in the streamer's own Apple
Music app, the same way the Windows media controls do, and keeps cached copies
on the streamer's own computer.

## Spotify

Spotify is a trademark of Spotify AB. Spindle is not made, approved,
sponsored or endorsed by Spotify. Spindle's Spotify support uses Spotify's
public Web API through a developer app that each streamer creates and owns;
Spindle has no Spotify app of its own. Song information and covers shown
from Spotify belong to Spotify or its licensors and are shown with
attribution, kept in memory only. See
[docs/SPOTIFY_PRIVACY_AND_TERMS.md](docs/SPOTIFY_PRIVACY_AND_TERMS.md).

Spindle's Spotify integration is independent code. It took architectural
ideas (a user-owned developer app with PKCE sign-in) from reviewing
Songify, which is GPL-licensed; no Songify source code was copied or
translated.

## Software bundled with the Windows package

The Windows zip and installer include the open-source software below, unchanged.
The licence texts are in the package's `licenses` folder, one folder for each
library. The exact versions are in the build manifest published with a release
and in `packaging/build-lock.txt` in the source.

| Software | Licence |
| :-- | :-- |
| Python and its standard library (which includes SQLite, OpenSSL, libffi and others) | Python Software Foundation License and those listed in its text |
| Qt, and Qt for Python (PySide6, shiboken6) | LGPL-3.0 (`LGPL-3.0.txt`, which adds to `GPL-3.0.txt`) |
| FFmpeg, as built and shipped by the Qt Project | LGPL-2.1 or later (`LGPL-2.1.txt`) |
| certifi | MPL-2.0 |
| comtypes, winsdk (Python projection), keyring, jaraco.classes, jaraco.context, jaraco.functools, more-itertools, charset-normalizer, urllib3 | MIT |
| requests, uiautomation | Apache-2.0 |
| packaging | Apache-2.0 or BSD-2-Clause |
| setuptools | MIT, and those of the libraries inside it (`licenses/setuptools`) |
| websockets, idna, pywin32-ctypes | BSD-3-Clause |
| PyInstaller's program loader | GPL-2.0 or later, with its exception for bundled programs |

Qt, Qt for Python and FFmpeg are separate DLL files in the package
(`_internal/PySide6`), so they can be replaced with other builds of the same
version. Their source code is available from <https://download.qt.io> and
<https://ffmpeg.org>.
