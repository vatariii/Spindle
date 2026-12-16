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
