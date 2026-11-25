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

## Inter Display — SIL Open Font License 1.1

`spindle/assets/fonts/InterDisplay-SemiBold.otf` is Inter Display by Rasmus
Andersson and the Inter project authors, used under the SIL Open Font License
1.1. The license text is in `spindle/assets/fonts/OFL-1.1.txt`. It is used for
the Spindle wordmark.

## Apple Music artwork

Album covers and animated covers belong to their rights holders. Spindle only
displays the artwork of the song already playing in the streamer's own Apple
Music app, the same way the Windows media controls do, and keeps cached copies
on the streamer's own computer.
