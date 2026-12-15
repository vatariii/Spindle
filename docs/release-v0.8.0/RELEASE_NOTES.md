# Spindle 0.8.0

Foundation & Reliability. 0.8.0 keeps the look and the workflow of 0.7.0. It makes the request database safer to upgrade and restore, makes recovery quicker when Apple Music doesn't answer, and makes the history tell you exactly what happened to each request.

**Download:** `Spindle-v0.8.0-Windows-x64.zip`. Extract it and run `Spindle.exe`. Checksums are in `SHA256SUMS.txt`. The build is not code-signed, so SmartScreen may ask you to confirm the first launch.

<!-- Before publishing: replace every [FILL AT PUBLICATION] line and remove this comment. -->

## What's new

- **A safer upgrade.** The first time 0.8.0 starts, it saves a checked copy of your request database. Then it updates the database in place, in a single step. If the update can't finish, Spindle leaves your database as it was, says why and closes. Spindle 0.7.0 can still open the updated database.
- **A way back.** `Spindle.exe --restore-backup <file>` puts a saved copy back:
  - it runs only while every copy of Spindle is closed, and asks before it changes anything;
  - it checks the backup first and keeps the database it replaces;
  - if any step fails, it changes nothing;
  - if it is interrupted, the next start of Spindle finishes or undoes it.
- **Quicker recovery when Apple Music doesn't answer.** Sometimes Apple Music takes a song without confirming it. Spindle then shows **Confirming** and checks Playing Next for the song. It never sends it a second time. You don't have to wait: **Mark played** or **Mark resolved** settles it at once, from Studio or the mini and micro players' menus.
- **Safer actions on requests.** **Remove** leaves alone a request Spindle started sending after you last saw it. It only removes requests that are waiting or already placed. Marking a confirmed request as played keeps its confirmation, and Stats still counts it as confirmed.
- **History you can trust.** Studio's Played and Removed numbers now count exactly what Stats counts. A small filter separates four kinds of history:
  - **Played**: Spindle confirmed it played;
  - **Marked by you**: you marked it;
  - **Seen, not proof**: Spindle saw a matching song playing;
  - **Expired**: the request was never confirmed.
- **Clearer guidance.** A request set aside as **Needs a look** now names the two actions you can take.

Your request rules, duplicate protection, clean and explicit handling, Play Next delivery, game-safe mode and the broadcaster's exemption from limits work as in 0.7.0.

## Upgrading

1. Quit Spindle from its tray icon.
2. Replace the program folder with the new one and start the new `Spindle.exe`.

Settings, request history and your Twitch login carry over.

On first start, 0.8.0 saves `requests.db.pre-v0-<date>.bak` in `%LOCALAPPDATA%\Spindle` before it updates the database. To go back to 0.7.0, run the old program folder: 0.7.0 opens the updated database.

To restore the saved copy instead:

1. Quit every copy of Spindle.
2. Run this from the 0.8.0 folder:

   ```powershell
   Spindle.exe --restore-backup "%LOCALAPPDATA%\Spindle\requests.db.pre-v0-<date>.bak"
   ```

3. Spindle asks first, with **No** as the default.
4. The database it replaces is kept as `requests.db.before-restore-<date>.bak`.

Backups contain viewer names and requested songs, so keep them private.

If a pinned taskbar shortcut still shows the old icon, unpin it and pin the new `Spindle.exe`. Windows caches icons.

## Requirements

- Windows 10 (recent build) or Windows 11, 64-bit.
- The Apple Music app from the Microsoft Store, signed in with a subscription.
- For Twitch: your own Twitch developer application, registered as a Public Client. Spindle needs only its Client ID, never a secret.

## How this release was checked

- **Automated tests.** 1034 tests pass on Windows, on the release candidate source. GitHub Actions passed on the same commit. 58 of the tests are new in this release; they cover restoring, recovery and history.
- **Upgrade and restore with the real programs.** The packaged release candidate upgraded a 0.7.0-style database, and Spindle 0.7.0 then opened it. The restore refused to run while Spindle was open and changed nothing when the answer was No. With Yes, it brought the 0.7.0 database back exactly, and 0.7.0 opened it again. These checks used invented sample requests, not a real profile.
- **Compared with 0.7.0 on the same PC.** Intel Core i9-14900F, RTX 4070 Ti SUPER, Windows 11, both packaged and idle with Apple Music running.

  | | 0.8.0 | 0.7.0 |
  | :-- | :-- | :-- |
  | Typical start | 1.3 s | 1.2 s |
  | Idle CPU, one logical processor | about 4 % | about 4 % |
  | Private memory | about 260 MB | about 260 MB |
  | GPU 3D engine, average | under 1 % | under 1 % |

  In a simulated run of 300 requests, Spindle took about 0.7 ms (median) to handle each chat request in both versions. That figure leaves out Apple Music and network time.
- [FILL AT PUBLICATION: live check. One sentence on the owner's real Twitch and Apple Music check with the release build: what was requested, that it reached Playing Next, and whether Apple Music came to the front.]
- **Not repeated for 0.8.0:**
  - the long simulated session;
  - GPU memory;
  - lower-end hardware and display scaling above 100 %.

  Results may differ on other PCs, Windows builds and Apple Music versions.

## Known limitations

- Spindle works through Apple Music's Windows accessibility interface, which Apple does not document for this use. An Apple Music update can change how well delivery works.
- While a request shows **Confirming**, later requests wait behind it, as in 0.7.0. Mark played or Mark resolved settles it at once.
- In the mini player, the "In Apple Music Up Next" caption can be cut off while the attention badge is shown.
- At the smallest window size, the last line of the Activity panel sits at the edge. Scroll to see it.
- The restore can't stop a program that ignores Spindle's lock and Windows file sharing.
- If Spindle 0.7.0 is started while a restore is interrupted, it may create an empty database. The next start of 0.8.0 puts the original back.
- Background delivery is still experimental and makes no claim of compatibility with any game or anti-cheat system.

## Checksums

```text
[FILL AT PUBLICATION: the line for Spindle-v0.8.0-Windows-x64.zip from SHA256SUMS.txt]
```

Created by Carlos · A Vatari project
