# Spindle 0.8.0

Foundation & Reliability. 0.8.0 keeps the workflow of 0.7.0. It makes the request database safer to upgrade and restore, makes recovery quicker when Apple Music doesn't answer, and makes the history tell you exactly what happened to each request. Background delivery is now on from the first launch, and the main window is easier to read.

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
- **Background delivery on from the start.** On a new install, requests go into Apple Music while your game stays in front, through Apple Music's accessibility controls, with no keystrokes or clicks. It stays on until you turn it off in Settings. If Apple Music comes to the front during an add, Spindle stops that attempt safely and tries again about 30 seconds later. Before, it turned background delivery off.
- **Easier to read.**
  - Larger text on Now, Studio, Activity and Stats. Listen and the mini and micro players keep their sizes.
  - Secondary text is more solid.
  - On a bright album cover, the background behind lists, activity and numbers stays dark enough to read.
  - A song you play yourself no longer carries a line saying it isn't a request. Requests still show who asked.
  - With nothing waiting, Up next shows one short message.

Your request rules, duplicate protection, clean and explicit handling, Play Next delivery and the broadcaster's exemption from limits work as in 0.7.0.

## Upgrading

1. Quit Spindle from its tray icon.
2. Replace the program folder with the new one and start the new `Spindle.exe`.

Settings, request history and your Twitch login carry over. That includes your background delivery choice: if it was off in 0.7.0, it stays off until you turn it on in Settings.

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

- **Automated tests.** 1058 tests pass on Windows, on the release candidate source. GitHub Actions passed on the same commit. 88 of the tests were written during release qualification; they cover restoring, recovery, history, background delivery staying on, readability on bright covers and the smallest window size.
- **Upgrade and restore with the real programs.** The packaged release candidate upgraded a 0.7.0-style database, and Spindle 0.7.0 then opened it. The restore refused to run while Spindle was open and changed nothing when the answer was No. With Yes, it brought the 0.7.0 database back exactly, and 0.7.0 opened it again. These checks used invented sample requests, not a real profile.
- **Compared with 0.7.0 on the same PC.** Intel Core i9-14900F, RTX 4070 Ti SUPER, Windows 11, both packaged and idle with Apple Music running.

  | | 0.8.0 | 0.7.0 |
  | :-- | :-- | :-- |
  | Typical start | 1.9 s | 1.7 s |
  | Idle CPU, one logical processor | about 3 % | about 3 % |
  | Private memory | about 260 MB | about 260 MB |
  | GPU 3D engine, average | under 1 % | under 1 % |

  The figures are medians of three runs. Idle CPU varies from run to run, between about 2 % and 8 %.

  In a simulated run of 300 requests, Spindle took about 0.7 ms (median) to handle each chat request in both versions. That figure leaves out Apple Music and network time.
- **Live check:** on the owner's PC, in a test profile with a separate test Twitch app, three chat requests went into Apple Music's Playing Next with background delivery on, were confirmed and were later played. Apple Music came to the front during some attempts, partly when the owner switched to it; those attempts stopped before adding anything and Spindle tried again, and nothing was added twice. This ran on the first release candidate. The retry that replaced its automatic pause, and the readability changes, were checked by automated tests only.
- **Not repeated for 0.8.0:**
  - the long simulated session;
  - GPU memory;
  - lower-end hardware and display scaling above 100 %.

  Results may differ on other PCs, Windows builds and Apple Music versions.

## Known limitations

- Spindle works through Apple Music's Windows accessibility interface, which Apple does not document for this use. An Apple Music update can change how well delivery works.
- While a request shows **Confirming**, later requests wait behind it, as in 0.7.0. Mark played or Mark resolved settles it at once.
- In a small window, some details give way instead of overlapping. Below about 820 pixels of height, Studio hides the request rules (they are in Settings) and the note under the list. Studio's search moves under the tabs. Healthy status lights drop their words (the words stay in the tooltip), and long activity lines on Now end with "…". The Activity page shows them in full.
- The restore can't stop a program that ignores Spindle's lock and Windows file sharing.
- If Spindle 0.7.0 is started while a restore is interrupted, it may create an empty database. The next start of 0.8.0 puts the original back.
- Background delivery makes no claim of compatibility with any game or anti-cheat system. It waits about 30 seconds after Apple Music comes to the front, and while more than one Apple Music window is open.

## Checksums

```text
[FILL AT PUBLICATION: the line for Spindle-v0.8.0-Windows-x64.zip from SHA256SUMS.txt]
```

Created by Carlos · A Vatari project
