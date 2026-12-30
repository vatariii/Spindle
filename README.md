<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/spindle-lockup-dark.svg">
    <img src="docs/media/spindle-lockup-light.svg" alt="Spindle" width="260">
  </picture>
</p>

<h3 align="center">Song requests while you stay in the game.</h3>

<p align="center">
  Viewers type <code>!sr</code> in Twitch chat. You decide what gets through.<br>
  Follow each request from chat to your music queue on Windows.
</p>

<p align="center">
  <img src="docs/media/v1.0.0/spindle-now.webp" width="1440" alt="Spindle's Now page. Paper Comets by Juniper Vale is playing, with the words requested by @lofi_luna. Later requests wait beside it.">
</p>

<p align="center"><sub>Pictures show Spindle's real windows with invented songs, artists, viewers and times. Twitch, Apple Music and Spotify were simulated.</sub></p>

**[Download Spindle 1.0.0](https://github.com/vatariii/Spindle/releases/tag/v1.0.0)** for Windows, as an installer or a portable zip. It is free.

## One request, from chat to playing

A viewer types `!sr paper comets juniper vale`. Spindle checks your limits, finds the song and keeps it in line. Then it places the song with Apple Music's own **Play Next** and looks for it in **Playing Next**. Only when it is there does Studio say so:

<p align="center">
  <img src="docs/media/v1.0.0/spindle-journey-row.webp" width="932" alt="The request in Studio: Paper Comets, Juniper Vale, @lofi_luna, 3:18. Next in Apple Music, confirmed.">
</p>

When the song starts, Now names the viewer who asked, and the request moves to **Played**.

## Apple Music and Spotify answer differently

Apple Music is the default. Spotify is a choice in Settings, Music service. You use one at a time, and requests never move from one to the other.

<p align="center">
  <img src="docs/media/v1.0.0/spindle-journey-inspector.webp" width="336" alt="Request journey with Apple Music: received in Twitch chat, matched in Apple's catalog, placed with Play Next and confirmed in Playing Next.">
  <img src="docs/media/v1.0.0/spindle-journey-spotify.webp" width="336" alt="Request journey with Spotify: received in Twitch chat, matched in Spotify, accepted by Spotify. Not proof it is in the queue or plays next.">
</p>

| | Apple Music: Play Next | Spotify: Add to Queue |
| :-- | :-- | :-- |
| Where a request goes | Right after the current song, one at a time, with background delivery on (the default) | The end of your Spotify queue. Songs already queued there play first |
| After sending | Spindle reads Playing Next. If the song is there: **Next in Apple Music, confirmed** | **Accepted by Spotify**. That is not proof the song is in the queue or plays next |
| When it plays | **Played**: Spindle placed it, then saw it playing | **Matching track seen**: the same song is playing. That is not proof it is this copy |
| If no answer comes | Spindle checks Playing Next. It does not add the song again by itself. If it still cannot tell, it asks you to look | Spindle checks the queue, then holds the request for you. It does not send it again by itself |

Spindle never starts, pauses or skips your music.

## You decide what gets through

- **Limits.** How many requests can wait, how many each viewer may have, the time between them, and the longest song. A new profile starts with 30 in line, 2 per viewer, 90 seconds and 12 minutes. Subscribers and VIPs can have limits of their own.
- **Blocklist.** Artists, songs and viewers. Moderators can add to it from chat. If a block would stop requests that are already waiting, Spindle asks the moderator to confirm first.
- **Songs marked explicit.** Three choices: **Allow**, **Refuse marked explicit** and **Only marked clean**. Spindle reads the music service's label and does not check lyrics. With Apple Music, **Refuse marked explicit** also refuses songs that carry no label. Spotify marks only explicit songs, so with Spotify **Only marked clean** refuses every request. If you change the choice, waiting requests that no longer fit are set aside, not sent.
- **Only while live.** Off until you turn it on. While it is on, requests are refused when you are offline, and also when Spindle cannot tell.

Studio has two separate switches. Neither stops the song that is playing.

| In Studio | What it does |
| :-- | :-- |
| **Taking requests**, with **Pause requests** | New requests are turned away, in chat and with Channel Points. Requests already waiting still go out. The state reads **Requests paused** until you choose **Open requests** |
| **Sending on**, with **Pause sending** | Waiting requests stay in Spindle's line. New ones are still taken. The state reads **Sending paused** until you choose **Resume sending** |

## Small players

**Listen** fills the window with the song and its cover. **Mini** and **Micro** stay on top of other windows without taking the keyboard, and show the next request. You can turn staying on top off.

<p align="center">
  <img src="docs/media/v1.0.0/spindle-listen.webp" width="720" alt="Listen: a large cover and the title Paper Comets across the whole window.">
</p>
<p align="center">
  <img src="docs/media/v1.0.0/spindle-mini.webp" width="240" alt="Mini: a small upright player with the cover, the song, who asked for it and the next request.">
  <img src="docs/media/v1.0.0/spindle-micro.webp" width="380" alt="Micro: a thin strip with the cover, the song and the next request.">
</p>

With **background delivery** on, which is the default, requests go in through Apple Music's accessibility controls while your game stays in front. Spindle does not bring Apple Music to the front for this, and sends no keystrokes or clicks. If Apple Music comes to the front during an add, Spindle stops that attempt. If nothing was sent yet, it tries again about 30 seconds later. If the song may already be in, it only checks Playing Next. With background delivery off, **Protect active apps (game-safe mode)** makes requests wait until you switch to Apple Music. It is on by default. **Compatibility mode**, which is off by default, works differently: it can bring Apple Music to the front for a moment and press keys there, which can interrupt a game. It takes effect only when background delivery and game-safe mode are both off. This is not a claim of compatibility with any game or anti-cheat system. See [how background delivery works](docs/BACKGROUND_DELIVERY_ALPHA.md).

## Get started

**You need** 64-bit Windows 11, or Windows 10 version 1809 or later, and your own free Twitch developer app. For music you need either the Apple Music app from the Microsoft Store, signed in with a subscription, or Spotify Premium with a Spotify developer app of your own.

1. **Choose a package.** Both hold the same app and use the same profile.
   - `Spindle-v1.0.0-Setup-x64.exe` installs for your Windows account only, without administrator rights. It adds a Start Menu shortcut.
   - `Spindle-v1.0.0-Windows-x64.zip` needs no setup. Extract the whole folder somewhere permanent and run `Spindle.exe`.
2. **Check the file.** In PowerShell, run `Get-FileHash -Algorithm SHA256 .\Spindle-v1.0.0-Setup-x64.exe` (or the zip's name) and compare the result with `SHA256SUMS.txt` on the release page.
3. **Start Spindle.** The packages are not code-signed, so SmartScreen may warn you. If the checksum matches and you want to go on, choose **More info**, then **Run anyway**.
4. **Follow the setup guide on the Now page.** It has three steps:
   - **Connect Twitch.** Create an app in the [Twitch developer console](https://dev.twitch.tv/console/apps), register it as a **Public Client**, paste its Client ID into Spindle and approve the code. Spindle never needs a client secret. It replies in chat as your own account.
   - **Start music.** Play a song in the Apple Music app.
   - **Test a request.** **Show a simulated request** shows one arriving, and nothing is sent. Then type `!sr` and a song in your own chat.
5. **If another bot answers `!sr`,** turn that command off there.
6. **For Spotify,** follow the steps in Settings, Music service: create an app in the [Spotify developer dashboard](https://developer.spotify.com/dashboard), add the redirect address Spindle shows and tick Web API, paste the Client ID and sign in. Then choose Spotify under **Requests go to**. Keep Spotify playing on a device.

## Chat commands

| Command | What it does |
| :-- | :-- |
| `!sr song artist` | Request a song (unless you take requests with Channel Points only). A song link for the service in use works too. Add `(clean)` for the clean version. `!request` does the same. |
| `!song` or `!np` | Show what is playing, also when you chose the song yourself. |
| `!queue` | Show the next requests and how many are confirmed in Apple Music or sent to Spotify. |
| `!unrequest` | Cancel your latest request that has not been sent yet. |
| `!sr on` and `!sr off` | Moderators: open or close requests. |
| `!remove 2` | Moderators: remove the request at that place in their last `!queue`, if it has not been sent. |
| `!block` and `!unblock` | Moderators: change the blocklist. `!block artist NAME`, `!block song` (the one playing), `!block song 2` (its place in the queue right now, so run `!queue` first), `!block user @name`. If waiting requests would be stopped, Spindle asks for the same command with `confirm` at the end. |

As the broadcaster you skip the queue limits and the waiting time. The longest song, the blocklist's artists and songs, the explicit rule and duplicate protection still apply to you. **Only while live** does not.

## Optional extras

- **Channel Points.** Off by default. In Settings, Channel Points, choose how viewers request songs: chat only, Channel Points only, or both. It works with Apple Music and Spotify. Your channel must be a Twitch Affiliate or Partner. Spindle can return or complete points only for a reward it created. For any other reward it takes the request and leaves the points to you. The [release notes](https://github.com/vatariii/Spindle/releases/tag/v1.0.0) say whether it was tried on a live channel. See [Channel Points](docs/CHANNEL_POINTS.md).
- **Song details in OBS.** Off by default, and Apple Music only. Settings, Local integrations writes small text files that OBS can read. **Write sample** fills them with invented songs so you can arrange your scene. Real songs are written only after you confirm that you may show them on your stream. Viewers' names have a switch of their own, also off by default. See [local export](docs/LOCAL_EXPORT.md).
- **Animated covers.** Apple Music only. Spindle asks the first time. If you turn them on, the artist and album of the playing song are sent to artwork.m8tec.top, an independent service, and to Apple's iTunes catalog if that service has no matching cover or a soundtrack needs checking. You can change this in Settings, Appearance, **Animated artwork**.

## Privacy

- Settings, requests and history stay on your PC, in `%LOCALAPPDATA%\Spindle`. Twitch and Spotify logins are kept in Windows Credential Manager. There is no usage tracking.
- Spindle talks to Twitch, to Apple for its public catalog search and cover pictures, to Spotify if you choose it, and to artwork.m8tec.top if you turn animated covers on. Its chat replies name songs in public. `!song` names whatever is playing, not only requests.
- **Leaving Spotify.** **Disconnect and delete Spotify data** in Settings, Music service signs out and deletes the saved sign-in, every Spotify request, waiting or finished, from the request list and its backups, and the Spotify covers and titles Spindle was showing. It leaves the songs you or your moderators blocked while Spotify was in use (title, artist and Spotify track ID), your Client ID, messages already in Twitch chat, and songs already in your Spotify queue. Records of Channel Points redemptions stay, without the words viewers typed, until 5 days after their points are settled; while the points are open, they name the viewer. Remove blocked songs in Settings, Blocklist. Remove the app's access on Spotify's own Apps page.
- **Update check.** On by default, but nothing is sent until its explanation in Settings, Support has been on screen, and even then the first check waits for the next start. After that, a packaged Spindle asks GitHub's releases address for the newest release at most once a day. It is one plain request. GitHub sees your IP address and Spindle's version. Nothing is downloaded or installed, and the switch beside the explanation turns it off. A copy run from source never checks.

More: [local files, support bundle and update check](docs/PRIVACY_LOCAL_FILES.md), and [privacy and terms for Spotify](docs/SPOTIFY_PRIVACY_AND_TERMS.md).

## Good to know

- **Apple Music has no public queue interface on Windows.** Spindle uses the app's accessibility controls, which Apple does not document for this use. An Apple Music update can break delivery until Spindle is changed.
- **Spotify adds only to the end of the queue** and needs an active device. Finished Spotify requests are deleted after 5 days.
- **Spindle is not made, approved or endorsed by Apple, Spotify or Twitch.** Spotify's developer terms may limit use on public streams, and a Spotify app in development mode works only for the accounts you add to it.
- **A music subscription does not give you the right to broadcast music, and neither does Spindle.** Check the rules that apply to you.
- **Contrast themes, display scaling and screen readers.** The [release notes](https://github.com/vatariii/Spindle/releases/tag/v1.0.0) say what was checked on real screens and what was not.

## Upgrade, uninstall and go back

**Before you upgrade from 0.8.0 or 0.9.0,** quit Spindle from its tray icon and copy the profile. These versions use the same database version as 1.0.0, so Spindle makes no backup of its own.

```powershell
Copy-Item "$env:LOCALAPPDATA\Spindle" "$env:LOCALAPPDATA\Spindle-before-1.0.0" -Recurse
```

Then run the installer, or start `Spindle.exe` from the new folder. Settings, history and logins carry over. The installer does not look for your old portable folder. Delete it yourself once 1.0.0 works.

**From 0.7.0,** Spindle saves a checked copy of the request database (`requests.db.pre-v0-<date>.bak`, in the profile) on its first start, then updates the database. Copy the profile by hand as well: the saved copy holds requests, not settings.

**To uninstall,** use Windows Settings, Apps. Settings, history, backups, exported files and saved logins stay. For the portable version, delete its folder. To remove your data too, first use **Disconnect and delete Spotify data** and **Disconnect Twitch** in Settings, then delete `%LOCALAPPDATA%\Spindle` and any copy you made of it, such as `Spindle-before-1.0.0`. Deleting that folder also removes the blocklist.

**To go back to 0.9.0 or 0.8.0,** quit Spindle, uninstall 1.0.0 or delete its folder, rename `%LOCALAPPDATA%\Spindle`, put your copy in its place and run the older version. Without the copy the older version still opens the history, but it drops settings it does not know. Do not run two versions in turns on one profile.

The steps for each version are in the [1.0.0 release notes](https://github.com/vatariii/Spindle/releases/tag/v1.0.0).

<details>
<summary><b>Troubleshooting</b></summary>
<br>

- **Nothing shows as playing.** Start playback in the Apple Music app, not the web player, and give it a few seconds.
- **Requests wait.** Look at the two switches in Studio first. With background delivery off and game-safe mode on, requests wait while another app is in front. With it on, a request waits about 30 seconds after Apple Music comes to the front, and while more than one Apple Music window is open.
- **"Confirming".** Apple Music took the song but did not answer, so Spindle is reading Playing Next instead of adding it again. **Mark played** or **Mark resolved (stop tracking)** settles it at once.
- **"Needs a look".** Spindle could not place the song or could not confirm it. Studio's Inspector says why. Check Playing Next, then use the choices under **What you can do**, such as **Mark played** or **Remove from Spindle**. Later requests carry on.
- **Spotify requests wait.** Start playing something in Spotify. Check that the account has Premium and is added to your app in Spotify's dashboard. The Spotify panel says what is blocking.
- **A Spotify request is held after no answer.** Look in Spotify's queue, then choose **Mark played** or **Mark resolved (stop tracking)**. **Retry anyway** sends it again and can add it twice, so Spindle asks first.
- **Put a request database backup back.** Quit Spindle, then open PowerShell in the program folder and run `.\Spindle.exe --restore-backup "<backup file>"`. Spindle asks first and keeps the current database beside it.

</details>

## Get help

Open Settings, Support and choose **Save a support bundle…**. Spindle shows you every value before it saves the file, and never uploads it. The bundle holds no songs, viewers, accounts, logins or file paths. If you add a comment, leave private details out of it.

To report a problem, [open an issue on GitHub](https://github.com/vatariii/Spindle/issues). You need a free GitHub account. Anyone can read what you post there, including the bundle and your comment.

Send only that bundle with your report. Please do not send your Spindle folder, request database, logs, or screenshots that show logins.

<details>
<summary><b>How 1.0.0 was tested</b></summary>
<br>

The results for the published files, with their commit and checksums, are in the [1.0.0 release notes](https://github.com/vatariii/Spindle/releases/tag/v1.0.0). They also say what was checked by hand with real accounts and what was not.

- **Automated tests** run on Windows, on a development PC and on GitHub, with stand-ins for Twitch, Apple Music and Spotify.
- **The package** is compared file by file with its build manifest and started with a new profile.
- **An installer built on GitHub's own machine** is tried there: install, repair, upgrade and uninstall.
- **Upgrades** from 0.7.0, 0.8.0 and 0.9.0 are tried from the source, with invented profiles.
- **A four-hour session** ran on 24 December 2026 from the source of `957819c`, with invented data and stand-ins for the services. Since then the only change to the program itself is the credit line in About. There was no error and no song was added twice. One of eight limits was missed: at rest with Spotify shown, the app used 2.01 % of one processor core in two of four stretches, and the limit is 2 %. A song changed during both.

</details>

<details>
<summary><b>Earlier versions</b></summary>
<br>

- **0.9.0** added Spotify, through a developer app each streamer owns. [Release notes](docs/release-v0.9.0/RELEASE_NOTES.md), [how it was tested](docs/release-v0.9.0/QUALIFICATION.md).
- **0.8.0** made database upgrades safer, made recovery quicker when Apple Music does not answer an add, and turned background delivery on for new profiles. [Release notes](docs/release-v0.8.0/RELEASE_NOTES.md), [how it was tested](docs/release-v0.8.0/QUALIFICATION.md).
- **0.7.0** was the first packaged release, with the Now and Studio pages, Listen, mini and micro, animated covers and the Lead-in mark. [Release notes](docs/releases/v0.7.0.md).

</details>

<details>
<summary><b>Build from source</b></summary>
<br>

Requires 64-bit Python 3.12 on Windows.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

`run_windows.bat` runs Spindle from source. To build the packages, use the exact versions they are made with:

```powershell
.venv\Scripts\python -m pip install -r packaging\build-lock.txt
.venv\Scripts\python tools\build_candidate.py ..\Spindle-1.0.0 --version 1.0.0
```

This makes the zip, and the installer too when Inno Setup is found. See [building, checking and rolling back](docs/v1.0.0/stage3/BUILD_AND_ROLLBACK.md).

</details>

<details>
<summary><b>Credits and notices</b></summary>
<br>

- Animated album artwork follows the retrieval method documented by [Tonearm](https://github.com/m8tec/tonearm) (GPL-2.0-or-later). Spindle's implementation is independent.
- The native queue bridge is independent code informed by [Apple Music Remote for Windows](https://github.com/ahmetberber/windows-apple-music-remote) (MIT) and uses [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows).
- The Spindle wordmark is outlined lettering customised from Crimson Text (SIL Open Font License 1.1). No font files are included.
- The packages include Python, Qt and other open-source software. Their licences are listed in [NOTICE.md](NOTICE.md) and included in the package.
- Spindle is free to use and all rights are reserved. See [LICENSE](LICENSE).

</details>

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/by-vatari-dark.png">
    <img src="docs/media/by-vatari-light.png" alt="by vatari" height="26">
  </picture>
</p>

<p align="center"><sub>Made by Vatari.</sub></p>
