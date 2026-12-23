# Spindle's local files: support bundles and local export

Spindle 1.0.0 development builds (Stage 2) can write two kinds of file that are meant to leave
Spindle's own folder: a **support bundle** you may choose to share, and **local export** files for
OBS and other apps on the same PC. This note says what each holds and what never goes in.

> **Draft for the owner's review.** Written from the code in this branch. It is not legal advice
> and has not been reviewed against any platform's terms.

Neither feature sends anything over the network. There is no telemetry, no upload, no server, and
no port. A file leaves your PC only if you move it yourself.

## Support bundle

Settings → **Support** → **Save a support bundle…** builds a small zip. Before it is saved you see
every value it holds, choose where it goes, and may add a comment. Spindle never uploads it.

**What it holds.** Only values from a fixed, typed list (`spindle/support_bundle.py`,
`PAYLOAD_SPEC`):

- Spindle's version and build identifier (the build reads `unknown` in development builds);
- Windows, Python and Qt versions, the number of screens and their scale factors;
- appearance choices from an explicit list (switches and fixed words such as the theme);
- which music service is active and whether each one is connected (yes/no words, never accounts);
- chosen settings from an explicit list (on/off switches, limits, numbers), never Client IDs,
  reward titles, folder paths or window positions with screen names;
- four local export switches, each only on or off: whether export is on, whether you confirmed your
  rights, and whether progress and viewer names are on. Never the folder or anything in the files.
  If one of them is not a real on/off value, all four are left out;
- counts of requests and Channel Points redemptions grouped by state word (for example "sent: 12");
- short error codes: the kind of error, the Spindle function and the line, never the message text;
- the comment you type, as `comment.txt`, exactly as you typed it, so leave out anything private.

**What never goes in.** Song titles, artists, links or covers; viewer names or IDs; Twitch or
Spotify IDs, Client IDs, sign-ins or tokens; the request database or its backups; logs, exception
messages or tracebacks; Inspect Apple Music reports; environment variables; file paths; PC, user,
network or device names.

**How it is checked.** Every section is checked against the list before it is kept. A value that
does not fit is treated as a bug and that whole section is left out and marked unavailable. The
zip carries `manifest.json` (files, sizes, SHA-256) and `schema.json` (the JSON Schema of
`support.json`), is capped at 512 KB, and is never written inside Spindle's own data folder.

**How it is saved.** A temporary file is written beside the destination and swapped in. If another
program holds the file for a moment, such as a virus scan, Spindle tries up to five times in about a
second and a half, away from the window, and you can cancel. If it does not work, a file already
there is unchanged and Spindle removes only its own temporary file. If Windows still holds that one,
it stays behind as `.spindle-support-….partial` and can be deleted.

**Crashes.** If Spindle hits an unexpected error, a dialog offers the same bundle. Nothing is saved
or sent unless you choose to.

## Local export

Settings → **Local integrations** → **Write song information to files**, off by default. The full
contract is in [LOCAL_EXPORT.md](LOCAL_EXPORT.md). In short:

- **Apple Music only.** While Spotify is active the files are blank and `state.json` says
  `"suspended"`. No Spotify title, artist, cover, link or ID is ever written.
- **Real song data needs your confirmation** that you may show it on stream. Until then only a blank
  picture, or invented sample songs from **Write sample**, are written.
- **Minimal data:** title and artist; optionally album, length and position; the waiting requests'
  titles, artists and states; viewers' display names only with their own separate switch (off by
  default). Never IDs, links, tokens, paths, logs or covers.
- **Your folder, one child folder.** Spindle writes only into `Spindle export` inside the folder you
  choose, refuses network folders, links and folders Windows shows as cloud-synced, and removes only
  files it made. Choose a folder that no sync program covers: what a sync program sees, it uploads.

Files written by local export can be read by any program on your PC that can read that folder, and
whatever OBS shows from them is broadcast to your viewers. Writing them gives nobody the right to
broadcast music or show song details.

## Deleting

- A support bundle is an ordinary file: delete it where you saved it.
- Turning local export off removes the files Spindle made, then the `Spindle export` folder if it is
  empty. Your chosen folder is never removed.
- **Disconnect and delete** for Spotify (see [SPOTIFY_PRIVACY_AND_TERMS.md](SPOTIFY_PRIVACY_AND_TERMS.md))
  does not need to touch either feature: neither one ever holds Spotify data.
