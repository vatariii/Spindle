# Spindle's local files: support bundles and local export

Spindle 1.0.0 can write two kinds of file that are meant to leave
Spindle's own folder: a **support bundle** you may choose to share, and **local export** files for
OBS and other apps on the same PC. This note says what each holds and what never goes in.

Neither feature sends anything over the network. There is no telemetry, no upload, no server, and
no port. A file leaves your PC only if you move it yourself. The one request Spindle makes to its own
project's page, the [update check](#update-check), is separate from both.

## Support bundle

Settings → **Support** → **Save a support bundle…** builds a small zip. Before it is saved you see
every value it holds, choose where it goes, and may add a comment. Spindle never uploads it.

**What it holds.** Only values from a fixed, typed list (`spindle/support_bundle.py`,
`PAYLOAD_SPEC`):

- Spindle's version and build identifier (the build reads `development` when Spindle runs from source);
- Windows, Python, Qt and PySide versions, the processor type, the number of screens and their scale
  factors;
- appearance choices from an explicit list (switches and fixed words such as the theme);
- which music service is active; whether Spotify and Twitch are set up, signed in and connected; and
  how sending requests is going (fixed state words, never accounts);
- chosen settings from an explicit list (on/off switches, limits, numbers), never Client IDs
  (only whether one is set), reward titles, folder paths or window positions with screen names;
- four local export switches, each only on or off: whether export is on, whether you confirmed your
  rights, and whether progress and viewer names are on. Never the folder or anything in the files.
  If one of them is not a real on/off value, all four are left out;
- counts of requests and Channel Points redemptions grouped by state word (for example "sent: 12");
- short error codes: the kind of error, the Spindle function and the line, with when each first and
  last happened and how often, never the message text;
- diagnostic numbers: how long Spindle took to start and has been running, how long the last Apple
  Music inspection took and how much it read, and how many report files are kept, never the reports;
- when the bundle was made;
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

## Update check

Settings → **Support** → **Check for updates**, on by default, with its switch beside the
explanation. When Spindle starts, at most once in 24 hours, it asks GitHub whether there is a newer
release, and shows a line in the same place if there is.

- **Nothing is asked before you have seen it.** A new or upgraded profile sends nothing until the
  explanation and its switch have been on screen, and even then the first request waits for the next
  start. Turn the switch off before that and no request is ever made.
- **What is sent:** one request to `https://api.github.com/repos/vatariii/Spindle/releases/latest`
  with `Spindle/<version>` as the program name. As with any web request, GitHub sees your IP address
  and when you asked, and handles them under its own privacy statement. No account, cookie, ID,
  setting, song, viewer or usage information is sent, and redirects are not followed.
- **What is kept:** `updates.json` in Spindle's own folder: the time of the last attempt and the last
  release number found. A failed attempt counts for the day too. Your choice is in `settings.json`.
- **Nothing is downloaded or installed.** **Open release page** opens the release on GitHub in your
  browser, only when you click it.
- If GitHub cannot be reached or gives an odd answer, Spindle says nothing and carries on. The check
  has five seconds in all and never holds up starting or closing Spindle.
- A copy run from source never checks.

## Deleting

- Turning the update check off stops it at once; `updates.json` and `updates.lock` can be deleted
  while Spindle is closed (it may then check at the next start, if the switch is on).
- A support bundle is an ordinary file: delete it where you saved it.
- Turning local export off, or choosing another folder while it is on, removes the files Spindle
  made, then the `Spindle export` folder if it is empty. With export off, use **Remove files** to
  remove a sample before you choose another folder. Your chosen folder is never removed. A file
  another program keeps open stays, with what it says: Settings names it and its folder until
  **Remove files** has removed it. Spindle forgets such a folder when it closes; delete the files there by hand after that.
- **Disconnect and delete** for Spotify (see [SPOTIFY_PRIVACY_AND_TERMS.md](SPOTIFY_PRIVACY_AND_TERMS.md))
  does not need to touch either feature: neither one ever holds Spotify song data,
  IDs or sign-ins.
