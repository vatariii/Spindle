# Stage 3: owner checklist

What only the owner can do or decide before Spindle 1.0.0 is released. The steps are in order. Each
one says where to do it, what to have ready, what to do, what should happen, and what to record.

Nothing here has been done on the owner's behalf. Everything Stage 3 checked was read in the source,
drawn offscreen, run with stand-ins for the services, or started as a package with an invented
profile. No real account, physical display check, real contrast theme or Narrator session is
included. [REPORT.md](REPORT.md) lists what is still open.

## The short path

| Step | What | Where | Needed for a decision |
| :-- | :-- | :-- | :-- |
| 1 | Decisions | anywhere | yes, before the final build |
| 2 | Check the files you were given | any PC | yes |
| 3 | Q1: install, upgrade, remove | separate Windows account or VM | yes |
| 4 | Q3: Twitch and Apple Music, live | Alienware | yes |
| 5 | Q5: screens, keyboard, Narrator, contrast | Alienware and ASUS | yes |
| 6 | Q4: Spotify | Alienware | yes, or leave it pending on purpose |
| 7 | Film footage | Alienware | only for the film |
| 8 | Gemini review | browser | yes |
| 9 | Final approval | anywhere | yes |

If a step fails, stop there, record it, and send it back. A changed build is a new build: steps 2
and 3 start again, and so does every live check the change touches.

## Rules for every step

- **Never test on your only real profile.** Use a separate Windows account. It has its own Spindle
  profile and its own saved sign-ins. If you must use your normal Windows account, quit Spindle and
  copy the profile first:

  ```powershell
  Copy-Item "$env:LOCALAPPDATA\Spindle" "$env:LOCALAPPDATA\Spindle-before-1.0.0" -Recurse
  ```

- **A second profile is not a second sign-in.** Pointing Spindle at another folder in one Windows
  account gives it other requests and settings, but the saved Twitch and Spotify sign-ins are
  shared. Disconnecting in the test profile can delete the real one. A separate Windows account
  avoids this.
- Steps marked **[REAL ACCOUNT]** can change something on Twitch, Apple Music, Spotify, GitHub or
  another service. Read the step to the end before you begin it.
- Keep tokens, codes, viewer names and pictures of private windows out of everything you record.

**Where to record.** Use a copy of `05_QUALIFICATION_TRACKER.csv` in the evidence folder, one row
for each ID. Fill in the candidate commit, the SHA-256 of the file you tested, the machine and
Windows version, the test mode (`owner live`), what you expected, what you saw, and where the
picture or note is. Use `PASS`, `FAIL` or `PENDING`. A check you did not do stays `PENDING`.

## 1. Decisions

The owner made these decisions from 25 to 26 December 2026. The exact words are in
`OWNER_DECISIONS.txt` in the evidence folder. Two confirmations are still open.

- [x] **Licence and name (LIC).** All rights reserved, under the name Vatari, with the wording in
      `LICENSE`. The build puts it in the package as `LICENSE.txt`. No lawyer has checked it.
- [x] **Support address (LIC).** The GitHub page, as About already says.
- [x] **Name check (LIC).** The risk is accepted. No search for other products or trademarks was made.
- [x] **Signed or unsigned (SIGN).** 1.0.0 is released unsigned. The release page says so, says that
      Windows may warn, and gives the SHA-256.
- [x] **Spotify (SCOPE).** It stays as an option that is off until someone chooses it. The owner
      accepts that Spotify's policy may not allow this use. The text of
      `docs/SPOTIFY_PRIVACY_AND_TERMS.md` is approved. No lawyer has checked it.
- [ ] **Provider terms (SCOPE).** Confirm that you have read the current terms of Spotify, Twitch and
      Apple for what Spindle does with them. Spotify's updated terms apply from 7 January 2027.
      Engineering cannot settle this.
- [ ] **AI tools (SCOPE).** Confirm that the plan and settings of the AI tools used, the one in step 8
      included, meet the three conditions in `docs/v0.9.0/APPROVAL.md`, section 2. Until then, do not
      upload review files that hold Spotify-specific code.
- [x] **Export rights (SCOPE).** Export of real Apple Music song details stays as built: blank until
      the streamer confirms that they may show them.
- [x] **Channel Points (SCOPE).** They stay, off by default and with Apple Music only. Step 4 must
      include the reward checks.
- [x] **0.9.1 hotfix (SCOPE).** It is not released. Its privacy fix comes with 1.0.0, so people on
      0.9.0 do not have it until then.

**Record:** the open lines, with the date, in row `SCOPE`.

## 2. Check the files you were given (PACK)

**Where:** any PC. **Ready:** the zip, the installer, the manifest and `SHA256SUMS.txt` of the final
build, all from one folder.

- [ ] Compare every hash with `SHA256SUMS.txt`:

  ```powershell
  Set-Location "<folder with the build>"
  Get-FileHash -Algorithm SHA256 Spindle-v1.0.0-Windows-x64.zip, Spindle-v1.0.0-Setup-x64.exe, Spindle-v1.0.0-build-manifest.json | Format-List Path, Hash
  Get-Content SHA256SUMS.txt
  ```

- [ ] Open the evidence package. The commit in the manifest must be the commit of the CI run, the
      full test run and the migration run. The four-hour run and the pictures may name `957819c`: that is
      allowed only if nothing but texts, documents and pictures changed since, and your final approval
      must say that you accept it. If the manifest, the CI run, the full test run or the migration run
      names another commit, stop. Comparisons with older versions name their own commits.

**Expected:** three equal hashes, and one commit for those four. Capital letters make no difference.
**Record:** row `PACK`, with the commit and the hashes.

## 3. Install, upgrade and remove (Q1)

**Where:** a VM, or a new standard Windows account that has never run Spindle. Not your daily
account. **Ready:** the build folder, the published 0.9.0 zip, and no Python in that account.

To make an account: Windows Settings, Accounts, Other users, Add account. You can delete it later.

- [ ] **Portable first.** Unpack the 1.0.0 zip into a folder with a space in its name, such as
      `Spindle test`. Start `Spindle.exe`. *Expected:* it opens without Python. If Windows warns,
      compare the hash again before going on.
- [ ] **Which build.** Open About. Save a bundle with Settings, Support, **Save a support bundle…**.
      *Expected:* both show 1.0.0 and the same full commit as the manifest.
- [ ] **One Spindle.** Start it a second time. *Expected:* the open window comes forward and no
      second one appears.
- [ ] **Clean the account.** Quit from the tray with **Quit Spindle**, then put this test profile
      aside:

  ```powershell
  Rename-Item "$env:LOCALAPPDATA\Spindle" "Spindle-portable-test"
  ```

- [ ] **An old profile.** Unpack and start 0.9.0. In Settings, Delivery, turn off **Automatically add
      Twitch requests to Apple Music Up Next** (0.9.0 has no Pause sending button).
      Change a few settings and add a few requests. Quit it. Copy the profile, because this upgrade
      makes no backup by itself:

  ```powershell
  Copy-Item "$env:LOCALAPPDATA\Spindle" "$env:LOCALAPPDATA\Spindle-before-1.0.0" -Recurse
  ```

- [ ] **Install.** Run `Spindle-v1.0.0-Setup-x64.exe`. *Expected:* no request for administrator
      rights. An unsigned installer says so before it installs. Start Spindle from the Start menu.
      The requests and settings from 0.9.0 are there. Pin it to the taskbar: one icon, not two.
- [ ] **Check the installed files.** This needs Python and a checkout of the source. If the account
      has neither, leave this row for engineering.

  ```powershell
  python tools\package_check.py "$env:LOCALAPPDATA\Programs\Spindle" --manifest "<folder with the build>\Spindle-v1.0.0-build-manifest.json"
  ```

- [ ] **Spindle is open.** Run Setup again while Spindle runs. *Expected:* it asks you to quit
      Spindle and waits. It never closes it for you.
- [ ] **Repair.** Quit Spindle and run Setup again. *Expected:* it finishes, and nothing in the
      profile changed.
- [ ] **Interrupted.** Run Setup and cancel while it copies files, then run it again. *Expected:*
      the second run repairs it. If it is too fast to cancel, record that.
- [ ] **Both formats, one profile.** Quit the installed copy and start the portable 1.0.0.
      *Expected:* the same requests and settings.
- [ ] **Update check.** Open Settings, Support and read **Check for updates**. Quit and start again.
      *Expected:* nothing is asked in the first run. In the second, Spindle asks GitHub once for the
      newest version number, and offers nothing while no newer version is published. Turn the switch
      off and on, and check that the choice is kept after a restart. This has never been tried with
      the real service.
- [ ] **Remove.** Put a text file of your own in the profile folder. Quit Spindle and uninstall it
      in Windows Settings, Apps. *Expected:* the program and its Start menu entry are gone. The
      profile and your file are still there. Install once more: the requests come back.
- [ ] **Way back.** Follow "Rollback" in [BUILD_AND_ROLLBACK.md](BUILD_AND_ROLLBACK.md) with the
      copy you made. *Expected:* 0.9.0 opens with the old requests.

*Optional, on another clean account or VM with 64-bit Python 3.12 and a checkout.* First run
`python -m pip install -r packaging\build-lock.txt` in the checkout: without these libraries the check
stops half way and leaves Spindle installed. This runs the same checks as
CI. Run it before Spindle has ever been started there. It refuses a machine that has a Spindle profile.

```powershell
python tools\check_installer.py "<folder with the build>\Spindle-v1.0.0-Setup-x64.exe" --manifest "<folder with the build>\Spindle-v1.0.0-build-manifest.json" --disposable-machine
```

**Record:** row `Q1`, with one line for each box and the hash of both files. If a second installer
version was not tried, say so.

## 4. Twitch and Apple Music, live (Q3)

**Where:** the Alienware, in a separate Windows account, with the installed final build. **Ready:**
a test Twitch account and channel, a second Twitch account that plays the viewer, the Apple Music
app from the Microsoft Store, a game, OBS, and a Twitch application made for this test with its own
Client ID.

Before you connect: press **Pause requests** and **Pause sending** in Studio. Both must say paused.
In Settings, set **Per viewer** to 15 and **Request cooldown** to 0. With the usual 2 songs and 90
seconds, one viewer account is refused halfway through these checks. Put both back afterwards.

- [ ] **Connect Twitch. [REAL ACCOUNT]** Use the test channel only. *Expected:* the setup guide
      marks Twitch as done only once the connection is up.
- [ ] **Chat commands. [REAL ACCOUNT]** Spindle answers in the test channel's chat. Open requests,
      keep sending paused. From the viewer account send `!sr <song> - <artist>`, `!song` and
      `!queue`. *Expected:* each gets one answer, the song waits in Up next, and nothing reaches
      Apple Music.
- [ ] **Explicit songs.** Try each setting for explicit songs with a song that has a clean edition.
      *Expected:* what the setting says, and the clean edition where one is asked for.
- [ ] **Blocking. [REAL ACCOUNT]** From the channel's account send `!block artist <name>`, request
      that artist as the viewer, then `!unblock artist <name>`. *Expected:* refused, then accepted.
      The limits do not apply to the broadcaster.
- [ ] **Only while live.** Turn it on while the test channel is offline and request a song as the
      viewer. *Expected:* refused, with the reason. If you go live on the test channel, requests are
      taken.
- [ ] **Five deliveries with the game in front. [REAL ACCOUNT]** This adds songs to Playing Next in
      the signed-in Apple Music app. Press **Resume sending**, bring the game to the front, and let
      at least five different requests go out. *Expected:* each appears once in Playing Next, the
      game keeps the focus, and no key press reaches Apple Music.
- [ ] **Interference.** While a request is going out, play, type and switch windows for 30 seconds.
      *Expected:* no stolen focus, no stray input, no song added twice. An attempt that cannot be
      confirmed is shown as unconfirmed and is not sent again by itself.
- [ ] **Small players.** Use the tray menu, Mini and Micro during this. Close Spindle once with
      Listen open. *Expected:* it closes without an error and starts again normally.
- [ ] **OBS, sample first.** Settings, Local integrations: choose a plain folder, press **Write
      sample**. In OBS add Text (GDI+), tick Read from file, and choose `<export folder>\Spindle
      export\now_playing.txt`. *Expected:* the invented song appears.
- [ ] **OBS, real song.** Only if you may show it on your stream. Tick the confirmation
      and turn on **Write song information to files**. *Expected:* the line follows the music and
      goes blank when export stops. OBS never blocks it for long.
- [ ] **Cloud folder.** Choose a folder inside OneDrive. *Expected:* Spindle names it as a cloud
      folder and suggests a plain one. Go back to the plain folder.
- [ ] **Clean up.** Turn export off, remove the OBS source, and pause requests and sending.
      *Expected:* the export files are gone from the folder. If one is held open, Settings names the
      folder and **Remove files** takes it away later.

**Channel Points. [REAL ACCOUNT]** This creates a reward on the test
channel and spends and returns the test viewer's points. The channel must be allowed to use Channel
Points.

- [ ] Turn on **Take song requests from Channel Points**, press **Allow on Twitch…**, then **Create
      a reward…**. *Expected:* each asks before it changes Twitch.
- [ ] Redeem it with a good song. *Expected:* the song is placed, then the redemption is completed
      on Twitch once.
- [ ] Stay connected and choose another reward of the channel, then redeem that one. *Expected:*
      Settings say that Spindle is setting it up, then that it takes requests from it. The new
      reward's request arrives without a reconnect. Choose the first reward again and redeem it once
      more. This has only been tried with stand-ins.
- [ ] Redeem it with text that starts with `!sr`. *Expected:* the prefix is not part of the song.
- [ ] Redeem it with a song that is refused. *Expected:* the points come back once, if **Return
      points automatically** is on.
- [ ] Disconnect Twitch with a redemption waiting. *Expected:* **Refund** and **Complete** are no
      longer offered. Connect again: the redemption is read from Twitch before anything is sent.
- [ ] Use a reward made on Twitch, not by Spindle, and refuse its request. Press **Dismiss here**.
      *Expected:* it leaves the list in Spindle and stays unchanged on Twitch. There is no undo.
- [ ] Remove the test reward on Twitch when you are done.

**Record:** row `Q3`. For the deliveries, a small table: request number, expected song, seen once or
not, focus kept or not. No viewer names.

## 5. Screens, keyboard, Narrator and contrast (Q5)

**Where:** both PCs, with the same final build. **Ready:** the test account from step 3 or 4 with a
few invented requests, a long title, and one song without a cover. Sending stays paused.

**Display scale.** Do this on each PC, for each scale Windows offers.

- [ ] Write down the screen's own resolution. In Windows Settings, System, Display, set 100, 125,
      150 and 200 %. *Expected at each:* Now, Studio, Activity, Stats, Settings, Listen, Mini and
      Micro are sharp and nothing is cut off. If a scale is not offered, write "not available".
- [ ] Change the scale while Spindle runs. With two screens of different scale, drag the window from
      one to the other. *Expected:* it stays readable and usable without a restart.
- [ ] Make the window as small as it goes, about 1100x700, then large. *Expected:* Status stays
      readable in Studio. At the small size its progress bar is hidden on purpose.

**Keyboard only.** Put the mouse away.

- [ ] Go through the five pages with Ctrl+1 to Ctrl+5. Use Tab, Shift+Tab, Enter, Space and Esc.
      Press Ctrl+K, which goes to the request box on Now, and type `se` to open its list. Close it,
      then press F1 and close that too.
      *Expected:* you always see where you are, and focus goes back to where it was when a dialog
      closes.
- [ ] Finish the setup guide with the keyboard. *Expected:* it scrolls and the last step can be
      opened.
- [ ] Reach the tray menu with Win+B, the arrow keys and Enter. *Expected:* every line can be
      chosen.

**Narrator.** Turn it on with Win+Ctrl+Enter.

- [ ] Visit the five pages, a request's menu and the filter in Activity. *Expected:* each control
      has a name that makes sense, and paused, waiting and refused are spoken.
- [ ] Open Listen with Ctrl+Shift+L over the dashboard, move around, and leave with Esc. *Expected:*
      Narrator reads Listen while it is open, and the dashboard's current song after it closes. This
      is a place to look closely: a page that is out of sight does not update its summary until it
      is shown again.

**Contrast themes.** Windows Settings, Accessibility, Contrast themes. Try one dark and one light
theme.

- [ ] Turn a theme on while Spindle runs, visit every page, then turn it off. *Expected:* all text
      and the focus ring can be seen, the title bar follows, and the normal look comes back whole.
      The window may stop for about half a second.
- [ ] With the theme on, open Listen. Then open Mini and Micro. *Expected:* they are drawn in the
      theme's colours, and nothing keeps the old ones.
- [ ] With Listen open, change the theme. *Expected:* Listen and the dashboard behind it both
      follow.
- [ ] Open the tray menu, a request's menu and the Ctrl+K list (type `se`) with the theme on. *Expected:*
      readable, and the chosen line can be told apart.
- [ ] Type half a value in Settings, then change the theme. *Expected:* what you typed is still
      there.

**Reduced motion and other programs.**

- [ ] Turn off Animation effects in Windows Settings, Accessibility, Visual effects. *Expected:*
      covers and backgrounds stop moving.
- [ ] Run Spindle, OBS and a game together for 30 minutes on each PC. *Expected:* no stutter you can
      put down to Spindle, and no error. Note its memory in Task Manager at the start and the end.
      Half an hour does not prove how it behaves over a long stream.

**Record:** row `Q5`, one line for each PC and scale: resolution, scale, pass or fail, picture. A
simulated scale never closes this row.

## 6. Spotify (Q4)

**Where:** the Alienware, separate Windows account, in private and not on a stream. **Ready:** your
own Spotify developer app, your own account, and the Spotify app open. If this check is not possible,
leave this row `PENDING` and say why.

- [ ] **Sign in. [REAL ACCOUNT]** Settings, enter the Client ID, **Sign in to Spotify**. Restart
      Spindle. *Expected:* the browser asks, and the sign-in is kept after the restart.
      Then choose **Spotify** under **Requests go to** and confirm.
- [ ] **Search.** With sending paused, request a Spotify song link, a name with a small typing
      error, and a nonsense name. *Expected:* the exact song, a sensible match or a refusal, and a
      refusal.
- [ ] **One song. [REAL ACCOUNT]** Resume sending with one request. This adds a song to your Spotify
      queue. *Expected:* it is there once. Spindle says that Spotify took it, not that it is
      confirmed.
- [ ] **No player.** Close Spotify everywhere and send one request. *Expected:* it waits and says
      why. Open Spotify and play something: it goes out once.
- [ ] **How often it asks.** If your Spotify app's page shows a count of requests, look at it for a
      quiet minute and for a minute with music. *Expected:* about one read every 15 seconds when
      idle and one every 4 seconds while playing. If it shows no such count, leave this open.
- [ ] **Change service.** Switch back to Apple Music. Have export and a song running, then change to
      Spotify. *Expected:* the export files go blank, Channel Points requests stop, and no Apple cover
      stays. Change back: the Apple Music cover returns.
- [ ] **Sign in again.** With Spotify in use and sending paused, leave a request waiting. Switch to
      Apple Music, empty the Client ID field and press **Save Client ID**. Enter the same Client ID,
      save it, sign in and choose Spotify again. Do not use **Disconnect and delete Spotify data**
      here: it deletes the request. *Expected:* it is set aside for you to decide, not sent by itself.
      The earlier song and cover are gone.
- [ ] **Delete. [REAL ACCOUNT]** Only on this test profile, and only if you choose to. Press
      **Disconnect and delete Spotify data**. *Expected:* the Spotify requests and covers are gone
      from every page and from Listen, Mini and Micro, and "Spindle Spotify" is gone from Windows
      Credential Manager. This cannot be undone. It is a normal deletion, not a secure wipe of the
      disk.

**Record:** row `Q4`, with yes or no and counts only. No song lists, codes, IDs or account names.

## 7. Film footage (FILM)

**Where:** the Alienware, with an invented profile. **Ready:** the launch draft folder that came
with the evidence. It is outside the source. Its `film/CAPTURE_CHECKLIST.md` lists every take. Most
need no account.

- [ ] Make the invented profile in a new folder with `seed_demo_profile.py`, as the capture
      checklist describes. Never film your real profile.
- [ ] Turn on Do not disturb, close private windows, and record at 3840x2160 and 60 frames a second.
      Do not enlarge smaller footage and call it 4K.
- [ ] Use only music, covers and game pictures you have the right to show. A silent cut is fine.
      Leave Spotify out unless it is cleared separately.
- [ ] Watch each take to the end for names, messages and notifications.

**Record:** row `FILM`, with the takes, the size and frame rate of each file, and the rights for
sound and pictures. The film can follow the release.

## 8. The last independent review (AUDIT)

**Where:** a browser. **Ready:** the review folder, at most 10 files with the prompt.

- [ ] Look through every file first. It must hold no token, no account, no viewer, no real song
      history and no private picture. Add your own results from steps 3 to 6 only in the redacted
      table.
- [ ] **Upload the files by hand. [REAL ACCOUNT]** Nothing sends them for you. Send them as one
      batch, and check that the last page of each PDF was read.
- [ ] Give the answer back to engineering unchanged. Every finding gets an answer: fixed, not so, or
      accepted by you.

**Record:** row `AUDIT`, with the commit that was reviewed. If a finding changes the code, go back
to step 2.

## 9. Final approval (RELEASE)

- [ ] Rows Q1 to Q6, CI, PACK, WEB, AUDIT, LIC, SIGN and SCOPE are `PASS`, or you accept in writing
      what is still open and the release page says so.
- [ ] The README, the release text and the website describe 1.0.0 and claim nothing that was not
      tested.
- [ ] The hashes on the release page are the ones from step 2.
- [ ] **Approve in words. [REAL ACCOUNT]** Approval to merge, to tag and to publish are three
      things. Say each one, with the commit: "I approve merging, tagging and publishing 1.0.0 from
      commit `<full commit>`, with the files whose hashes are in SHA256SUMS.txt." Until then nothing
      is merged, tagged or published.
- [ ] After publishing, download both files from the release page on another PC and compare the
      hashes again. Then upgrade your daily Spindle: quit it, copy the profile as in the rules
      above, and only then install.

**Record:** row `RELEASE`, with your words, the date and the commit.
