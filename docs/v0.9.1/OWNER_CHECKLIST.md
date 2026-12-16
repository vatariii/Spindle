# Spindle 0.9.1: owner checklist (Spotify cover privacy fix)

This candidate changes one thing: Spotify covers are removed from every cache and view on disconnect, on a switch to Apple Music, on a new Spotify sign-in and on a Client ID change. Nothing is published until you approve it.

Use a test Windows profile or a copy of Spindle's data folder, not your only real profile. The steps that need Spotify use your own Spotify developer app and account; nothing here was run against them for you.

## Before you start

- [ ] The candidate's checksum matches `SHA256SUMS.txt` (see [REPORT.md](REPORT.md) for the expected value).
- [ ] Spindle starts and shows **version 0.9.1** in Settings.

## Apple Music still works as in 0.9.0

- [ ] Play a song in Apple Music: its cover and atmosphere colours appear as before.
- [ ] A test `!sr` request shows its cover in the request row and is delivered as before.

## Spotify covers go away

With Spotify set up and in use, play a song in Spotify so its cover shows on the Now page. Open Listen and the mini player once, then close them.

- [ ] **Switch to Apple Music.** The Now page, Studio and the request rows show no Spotify cover. Open Listen, then the mini player, then the micro player: none of them shows the Spotify cover.
- [ ] **Switch back to Spotify.** The cover of the song playing now comes back after a moment (it is downloaded again). Spotify requests that were already waiting show a plain placeholder.
- [ ] **Disconnect and delete.** The message says you are signed out and how many Spotify requests were deleted. No Spotify cover is visible anywhere, including after opening Listen, mini and micro.
- [ ] **Sign in again** (the same or another Spotify account): the covers shown are fetched fresh for the new sign-in; nothing from before the sign-in reappears.

## Afterwards

- [ ] Nothing new appears in Spindle's data folder for covers (Spotify covers are never written to disk).
- [ ] Approve, or list what to change. Publishing, tagging and merging wait for your word.
