<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/spindle-lockup-dark.svg">
    <img src="docs/media/spindle-lockup-light.svg" alt="Spindle" width="300">
  </picture>
</p>

<p align="center"><b>Your music. Their requests. One place to manage both.</b></p>

<p align="center">
  <a href="https://github.com/vatariii/Spindle/releases/latest"><b>Download Spindle 0.7.0 for Windows</b></a><br>
  <sub>Windows 10 or 11 · the official Apple Music app · unsigned build</sub>
</p>

Spindle is a Windows companion for Twitch streamers who listen in the official **Apple Music app from the Microsoft Store**. Viewers request songs in chat with `!sr`, and Spindle keeps them in a durable queue, adds them to Apple Music's **Playing Next** one at a time, and only reports a request as added after it has checked Apple Music's own list. The window takes its colours from the album that is playing.

![Spindle's Now view with sample requests](docs/media/spindle-now.png)

<sub>Sample data. Album artwork belongs to its rights holders; Spindle only shows the cover of the song playing in your own Apple Music.</sub>

## What it does

- **Song requests from chat.** `!sr` looks up the song in Apple's public catalog, checks your request limits and adds it to Spindle's line. Requests play in the order they arrived.
- **Careful delivery.** Each request goes into Playing Next with Apple Music's own Play Next action. Spindle records the attempt before acting, never adds the same request twice automatically, and asks you to check Playing Next when it cannot confirm a result.
- **Game-safe by default.** Spindle does not take focus from your game. In the default mode, requests wait while another app is in front and go in when Apple Music is in front again. An opt-in background mode (below) can deliver while a game stays in front.
- **A window that follows the music.** The Now view, Studio, Activity and Stats pages, a full-window Listen view for a second monitor, and mini and micro players that never take focus. The album's official animated cover plays when Apple has one.
- **Private by default.** Requests, history and settings stay on your PC in `%LOCALAPPDATA%\Spindle`. Your Twitch login is kept in Windows Credential Manager.

## Requirements

- Windows 10 (recent build) or Windows 11, 64-bit.
- The official Apple Music app from the Microsoft Store, signed in, with a subscription.
- A Twitch account and your own Twitch developer application registered as a **Public Client** (you only need its Client ID, never a secret).

## Install

1. Download `Spindle-v0.7.0-Windows-x64.zip` from the [latest release](https://github.com/vatariii/Spindle/releases/latest). The release page lists its SHA-256 checksum in `SHA256SUMS.txt` if you want to verify it (`Get-FileHash .\Spindle-v0.7.0-Windows-x64.zip -Algorithm SHA256` in PowerShell).
2. Extract the whole folder somewhere permanent, such as `Documents\Spindle`, and run `Spindle.exe`.
3. The build is not code-signed, so Windows SmartScreen may warn you the first time. Choose **More info**, then **Run anyway**.

There is no installer. To remove Spindle, delete the folder. Your settings and history live in `%LOCALAPPDATA%\Spindle`; delete that folder too if you want to remove them.

## Set up

1. Play a song in Apple Music. Spindle's Now view should show the title and artist.
2. Create a Public Client application in the [Twitch Developer Console](https://dev.twitch.tv/console/apps) and paste its **Client ID** into Spindle's Settings.
3. Choose **Connect Twitch**, open the link, enter the code Spindle shows and approve. Spindle replies in chat as your own account.
4. Do not set up a `!sr` command in Nightbot or StreamElements as well, or viewers will see two replies.
5. Try a request yourself with `!sr` while Apple Music is in front, and check that it appears in Apple Music's Playing Next.

## Chat commands

| Command | Who | What it does |
|---|---|---|
| `!sr song artist` | everyone | Request a song. An Apple Music song link also works. Add `(clean)` to ask for the clean version. |
| `!song`, `!np` | everyone | Show what is playing now. |
| `!queue` | everyone | Show the next requests and how many are already in Apple Music. |
| `!unrequest` | everyone | Cancel your most recent request that has not been sent to Apple Music yet. |
| `!sr on`, `!sr off` | moderators | Turn requests on or off. |
| `!remove 2` | moderators | Remove the request at that place in the moderator's last `!queue`, if it has not been sent yet. |

Viewers and moderators follow your queue size, per-viewer, cooldown and length limits. As the broadcaster, your own requests have no limits apart from duplicate protection.

## Delivery modes

- **Game-safe (default).** Spindle never brings Apple Music forward and never sends keyboard or mouse input. While another app is in front, requests wait in Spindle's line and go in once Apple Music is in front again.
- **Background delivery (opt-in, experimental).** Settings can turn on delivery while another app stays in front, using Apple Music's accessibility controls with focus changes turned off. Apple Music must be open (it can be minimized) with its queue panel on Playing Next. If Spindle sees Apple Music take focus during a request, it stops and turns background delivery off until you turn it on again. This is not a statement of compatibility with any game or anti-cheat system. Details and limits are in [docs/BACKGROUND_DELIVERY_ALPHA.md](docs/BACKGROUND_DELIVERY_ALPHA.md).

Apple Music for Windows has no public queue API, so Spindle works through the app's accessibility interface. A future Apple Music update can change how well this works.

## Upgrading

Close Spindle, replace the old program folder with the new one and start the new `Spindle.exe`. Your settings, request history and Twitch login in `%LOCALAPPDATA%\Spindle` carry over, and the database updates in place. If Windows still shows the old icon on a pinned taskbar shortcut, unpin it and pin the new `Spindle.exe`; Windows keeps old icons in its icon cache.

## Troubleshooting

- **Nothing shows as playing.** Spindle reads what Apple Music publishes to Windows' media controls. Start playback in the Apple Music app (not the web player) and give it a few seconds.
- **Requests wait instead of going in.** In game-safe mode this is expected while another app is in front. Bring Apple Music forward, or turn on background delivery.
- **A request says "Needs a look".** Apple Music's search had no exact match, or Spindle could not confirm the result. Check Playing Next and mark the request played or remove it. Later requests continue in order.
- **Duplicate replies in chat.** Another bot also answers `!sr`. Turn that command off there.
- **Something else.** The Activity page explains each step. Diagnostics are saved only when you ask for them, under `%LOCALAPPDATA%\Spindle\diagnostics`, and are never uploaded.

## Known limitations

- Delivery depends on Apple Music's Windows interface, which Apple does not document or support for this use.
- The 0.7.0 release was qualified with automated tests and long simulated workloads on one PC. In an 8-hour simulated session, memory grew slowly (about 1.5 MB an hour on average, levelling off after about four hours) and slightly exceeded the internal 10 MB growth target. GPU memory was not measured. One brief stall coincided with a monitor being disconnected and has not been reproduced.
- Results on other hardware, Windows builds and Apple Music versions may differ.

## Privacy

Catalog lookups go to Apple's public search. Twitch sign-in and chat go to Twitch. If you turn on animated covers (Spindle asks the first time), the playing song's artist and album name are sent to artwork.m8tec.top, an independent artwork service not run by Apple or Spindle, and the videos come from Apple's servers into a size-limited cache you can clear in Settings. Your Twitch account, viewers' names, Apple ID, queue and listening history are never sent. Spindle does not download music or rebroadcast audio. Music subscriptions do not grant broadcasting rights; you remain responsible for music licensing and platform rules.

## Build from source

Requires Python 3.12 on Windows.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt pyinstaller
.venv\Scripts\python -m pytest -q
.venv\Scripts\python tools\build_candidate.py ..\Spindle-0.7.0 --version 0.7.0
```

`run_windows.bat` runs Spindle from source without building.

## Credits and notices

- Animated album artwork follows the retrieval method documented by [Tonearm](https://github.com/m8tec/tonearm) (GPL-2.0-or-later); Spindle's implementation is independent. See [NOTICE.md](NOTICE.md).
- The native queue bridge is independent code informed by [Apple Music Remote for Windows](https://github.com/ahmetberber/windows-apple-music-remote) (MIT) and uses [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows).
- The Spindle wordmark is outlined lettering customised from Crimson Text (SIL Open Font License 1.1). No font files are included.
- Spindle is not affiliated with or endorsed by Apple or Twitch.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/by-vatari-dark.png">
    <img src="docs/media/by-vatari-light.png" alt="by vatari" height="26">
  </picture>
</p>

<p align="center"><sub>Created by <a href="https://carlosk.me">Carlos</a> · A Vatari project</sub></p>
