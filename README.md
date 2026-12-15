<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/spindle-hero-dark.webp">
    <img src="docs/media/spindle-hero-light.webp" alt="Spindle: the mini player beside the main window, both coloured by the album that is playing" width="900">
  </picture>
</p>

<h3 align="center">Song requests from your Twitch chat, played next in Apple Music.</h3>

<p align="center">
  Viewers type <code>!sr</code> and a song. Spindle finds it in Apple's catalog, keeps it in line,<br>
  and slips it into Apple Music's <b>Playing Next</b> right after the song that is on.
</p>

<p align="center">
  <a href="https://github.com/vatariii/Spindle/releases/latest"><img src="docs/media/spindle-download.png" alt="Download Spindle for Windows" width="268"></a>
</p>

<p align="center"><sub>Spindle 0.8.0 for Windows 10 and 11 (64-bit). Works with the Apple Music app from the Microsoft Store.</sub></p>

<br>

## A window that follows the music

Spindle takes its colours from the cover that is playing. When the song changes, the whole window settles into the new album, from the background to every page.

<p align="center">
  <img src="docs/media/spindle-song-change.webp" alt="Spindle's Now view changing colour from a green album cover to a purple one as the song changes" width="900">
</p>

## Listen

A full-window view for a second monitor, with the album's official **animated cover** when Apple has one. Animated covers are optional; Spindle asks the first time.

<p align="center">
  <img src="docs/media/spindle-listen.webp" alt="The Listen view playing an animated album cover" width="900">
</p>

## Mini and micro players

Small players that stay on top and never take focus, so they can sit over a game. Each one shows what's playing and the next request in line.

<p align="center">
  <img src="docs/media/spindle-players.webp" alt="Two mini players with different albums and a micro player" width="760">
</p>

## From chat to Playing Next

`!sr` checks your request rules before anything is searched: queue size, per-viewer limit, cooldown and song length. Studio shows each request's journey, from chat to Spindle's line to Apple Music.

<p align="center">
  <img src="docs/media/spindle-journey.webp" alt="Studio's request journey for one song: received in Twitch chat, matched in Apple's catalog, added to Up Next and confirmed" width="512">
</p>

Requests go into Playing Next one at a time with Apple Music's own **Play Next**, so each one plays right after the current song, even in the middle of an album. Spindle records every attempt before it acts. It never adds the same request twice by itself, even after a crash. A request only counts as added once Spindle has found it in Apple Music's own list. If Apple Music takes a song but doesn't answer, Spindle checks Playing Next for it instead of adding it again, and you can settle it yourself straight away with **Mark played** or **Mark resolved**. If Apple Music can't take a song after three tries, Spindle sets it aside as **Needs a look** and the rest keep moving.

## Game-safe by default

Spindle never brings Apple Music to the front and never sends keystrokes or clicks. In the default mode, requests wait while your game is in front and go in when you switch back to Apple Music.

An experimental **background delivery** mode can add requests while a game stays in front, using Apple Music's accessibility controls with focus changes turned off. If Spindle ever sees Apple Music take focus, it stops and turns the mode off. This is not a claim of compatibility with any game or anti-cheat system. See [how background delivery works](docs/BACKGROUND_DELIVERY_ALPHA.md).

<sub>Screenshots and recordings are from the packaged Spindle 0.7.0 on Windows 11, with sample requests and invented viewer names. The sample profile has Twitch disconnected and automatic requests turned off, so nothing was sent to Apple Music while capturing; automatic requests are on by default. Album covers belong to their rights holders; Spindle shows the cover of the song playing in your own Apple Music.</sub>

<br>

## New in 0.8.0

- **Safer upgrades.** Before 0.8.0 updates your request database, it saves a checked copy. `Spindle.exe --restore-backup` puts that copy back; see *Restoring a backup* under Troubleshooting.
- **Quicker recovery.** Sometimes Apple Music takes a song without answering. Spindle then shows **Confirming** and checks Playing Next instead of sending the song again. **Mark played** or **Mark resolved** settles it at once, from Studio or the mini and micro players.
- **History you can trust.** Studio's Played and Removed numbers match Stats. A filter separates what Spindle confirmed, what you marked, what was only seen playing and what expired.

The full list is in the [0.8.0 release notes](docs/release-v0.8.0/RELEASE_NOTES.md).

## Get started

**You'll need:** Windows 10 (recent build) or Windows 11, 64-bit, and the Apple Music app from the Microsoft Store, signed in with a subscription. For Twitch you'll also need your own Twitch developer application, registered as a **Public Client**. You only need its Client ID, never a secret.

1. **Download** `Spindle-v0.8.0-Windows-x64.zip` from the [latest release](https://github.com/vatariii/Spindle/releases/latest). To check the download, compare `Get-FileHash .\Spindle-v0.8.0-Windows-x64.zip -Algorithm SHA256` in PowerShell with `SHA256SUMS.txt` on the release page.
2. **Extract** the whole folder somewhere permanent, such as `Documents\Spindle`, and run `Spindle.exe`. The build isn't code-signed, so SmartScreen may warn you the first time. Choose **More info**, then **Run anyway**.
3. **Play a song** in Apple Music. Spindle's Now view shows it within a few seconds.
4. **Connect Twitch.** Create a Public Client in the [Twitch Developer Console](https://dev.twitch.tv/console/apps), paste its Client ID into Spindle's Settings, choose **Connect Twitch** and approve the code. Spindle replies in chat as your own account.
5. **Try it.** Type `!sr` and a song in your chat and watch it land in Playing Next. If Nightbot or StreamElements also answers `!sr`, turn that command off there so viewers don't get two replies.

There is no installer. To remove Spindle, delete its folder. Settings and history live in `%LOCALAPPDATA%\Spindle`; delete that folder as well to remove them.

**Upgrading from an earlier version:** quit Spindle from its tray icon, replace the program folder with the new one, and start the new `Spindle.exe`. Your settings, request history and Twitch login carry over. The first time 0.8.0 starts, it saves a checked copy of your request database beside it (`requests.db.pre-v0-<date>.bak` in `%LOCALAPPDATA%\Spindle`) and then updates the database in place. If the update can't finish, Spindle leaves the database as it was, says why and closes. Spindle 0.7.0 can still open the updated database, so going back only takes the old program folder. To put the saved copy back, see *Restoring a backup* under Troubleshooting. If a pinned taskbar shortcut still shows the old icon, unpin it and pin the new `Spindle.exe`; Windows caches icons.

## Chat commands

| Command | What it does |
| :-- | :-- |
| `!sr song artist` | Request a song. An Apple Music song link works too. Add `(clean)` for the clean version. |
| `!song` or `!np` | Show what's playing. |
| `!queue` | Show the next requests and how many are already in Apple Music. |
| `!unrequest` | Cancel your latest request that hasn't gone to Apple Music yet. |
| `!sr on` / `!sr off` | Moderators: open or close requests. |
| `!remove 2` | Moderators: remove the request at that place in their last `!queue`, if it hasn't been sent. |

Viewers and moderators follow your limits. Your own requests as the broadcaster have no limits apart from duplicate protection.

## How 0.8.0 was tested

**1034 automated tests** pass on Windows, and GitHub Actions passed on the same code. 58 of them are new in 0.8.0; they cover restoring a backup, recovery when Apple Music doesn't answer, and request history.

The packaged release candidate was also checked on one PC (Intel Core i9-14900F, RTX 4070 Ti SUPER, Windows 11):

- It upgraded a 0.7.0 database with a checked backup, and Spindle 0.7.0 still opened the result.
- The restore refused to run while Spindle was open, and brought the 0.7.0 database back exactly. These checks used invented sample requests.
- Side by side with 0.7.0, idle with Apple Music running:

  | | 0.8.0 | 0.7.0 |
  | :-- | :-- | :-- |
  | Typical start | 1.3 s | 1.2 s |
  | Idle CPU, one processor thread | about 4 % | about 4 % |
  | Private memory | about 260 MB | about 260 MB |
  | GPU 3D engine | under 1 % | under 1 % |

- In a simulated run of 300 requests, handling a chat request took about 0.7 ms (median) in both versions. That figure leaves out Apple Music and network time.

0.7.0's 8-hour simulated session was not repeated for 0.8.0, and GPU memory was not measured. Spindle has not been tested on lower-end hardware or with display scaling above 100 %. Results may differ on other PCs, Windows builds and Apple Music versions.

## Good to know

- **Apple Music has no public queue API on Windows.** Spindle works through the app's accessibility interface, which Apple does not document for this use, so an Apple Music update can change how well delivery works.
- **Private by default.** Requests, history and settings stay on your PC. Your Twitch login is kept in Windows Credential Manager.
- **Not affiliated** with or endorsed by Apple or Twitch. Music subscriptions do not grant broadcasting rights; you remain responsible for music licensing and platform rules.

<details>
<summary><b>Privacy in detail</b></summary>
<br>

Catalog lookups go to Apple's public search. Twitch sign-in and chat go to Twitch. If you turn on animated covers, the playing song's artist and album name are sent to artwork.m8tec.top, an independent artwork service not run by Apple or Spindle. The videos come from Apple's servers into a size-limited cache you can clear in Settings. Your Twitch account, viewers' names, Apple ID, queue and listening history are never sent. Spindle does not download music or rebroadcast audio.

</details>

<details>
<summary><b>Troubleshooting</b></summary>
<br>

- **Nothing shows as playing.** Spindle reads what Apple Music publishes to Windows' media controls. Start playback in the Apple Music app (not the web player) and give it a few seconds.
- **Requests wait instead of going in.** In game-safe mode this is expected while another app is in front. Bring Apple Music forward, or turn on background delivery.
- **A request says "Needs a look".** Apple Music's search had no exact match, or Spindle could not confirm the result. Check Playing Next, then choose **Mark played** if the song is there or **Mark resolved** to stop tracking it. Spindle never adds it again by itself. Later requests continue in order.
- **A request says "Confirming".** Apple Music took the song but didn't answer, so Spindle is reading Playing Next instead of adding it again. Requests after it wait until it's confirmed, usually within seconds. You don't have to wait: **Mark played** or **Mark resolved** settles it at once, from Studio or the mini player's menu.
- **Restoring a backup.** Quit every copy of Spindle (tray icon, then **Quit**). Then run `Spindle.exe --restore-backup "%LOCALAPPDATA%\Spindle\requests.db.pre-v0-<date>.bak"` from the program folder, using the file name you see there. Spindle asks before it replaces anything, keeps the current database as a checked copy beside it (`requests.db.before-restore-<date>.bak`), and changes nothing if any step fails. 0.8.0 updates the restored database again, with a new backup, the next time it starts.
- **Duplicate replies in chat.** Another bot also answers `!sr`. Turn that command off there.
- **Something else.** The Activity page explains each step. Diagnostics are saved only when you ask for them, under `%LOCALAPPDATA%\Spindle\diagnostics`, and are never uploaded.

</details>

<details>
<summary><b>Build from source</b></summary>
<br>

Requires Python 3.12 on Windows.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt pyinstaller
.venv\Scripts\python -m pytest -q
.venv\Scripts\python tools\build_candidate.py ..\Spindle-0.8.0 --version 0.8.0
```

`run_windows.bat` runs Spindle from source without building.

</details>

<details>
<summary><b>Credits and notices</b></summary>
<br>

- Animated album artwork follows the retrieval method documented by [Tonearm](https://github.com/m8tec/tonearm) (GPL-2.0-or-later). Spindle's implementation is independent. See [NOTICE.md](NOTICE.md).
- The native queue bridge is independent code informed by [Apple Music Remote for Windows](https://github.com/ahmetberber/windows-apple-music-remote) (MIT) and uses [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows).
- The Spindle wordmark is outlined lettering customised from Crimson Text (SIL Open Font License 1.1). No font files are included.

</details>

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/by-vatari-dark.png">
    <img src="docs/media/by-vatari-light.png" alt="by vatari" height="26">
  </picture>
</p>

<p align="center"><sub>Created by <a href="https://carlosk.me">Carlos</a>. A Vatari project.</sub></p>
