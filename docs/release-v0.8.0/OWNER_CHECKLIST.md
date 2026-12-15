# Spindle v0.8.0: owner checklist

Release candidate `0.8.0rc1`, commit `d0dae89`. The details are in
[QUALIFICATION.md](QUALIFICATION.md).

Two things stand between this candidate and a release:

- your real Apple Music smoke (part B);
- your approval (part D).

Everything else that can be done without you has been done. The long soak is deferred by your
decision until Spotify is integrated.

## A. Review

- [ ] Read the summary at the top of QUALIFICATION.md and the go/no-go table.
- [ ] Skim the candidate diff: `git show --stat d0dae89`.
- [ ] Look at the screenshots in `evidence/`. They come from the developer preview with invented
      data; the banner says so.

## B. Real Apple Music smoke (required)

Allow about 30 minutes. Claude can handle the commands; you choose the songs and confirm anything
that touches your Apple Music or Twitch.

### Safety first

- **Don't stream.** Use your own channel's chat while you are offline, from your own account. A
  second account you control is optional, for the viewer-limit check. No viewers take part.
- **Only one Spindle at a time.**
  1. Quit Spindle 0.7.0 from its tray icon (right-click, **Quit**).
  2. Check Task Manager for any `Spindle.exe` still running.
- **Use a separate Twitch Client ID for the test.** Spindle saves the Twitch login in Windows
  Credential Manager under the Client ID, not in the profile folder. If you connect the candidate
  with your usual Client ID, it replaces the login 0.7.0 uses, even in a separate profile.
  1. Create a second **Public Client** in the
     [Twitch Developer Console](https://dev.twitch.tv/console/apps) for this test.
  2. Never press **Disconnect** in the test profile while it uses your usual Client ID.
- **Use a separate profile folder.** The candidate must never open your real
  `%LOCALAPPDATA%\Spindle`.

### Start the candidate in a test profile

In a new PowerShell window, from the `Spindle Workspace` folder:

```powershell
New-Item -ItemType Directory -Force C:\SpindleTest | Out-Null
$env:LOCALAPPDATA = "C:\SpindleTest"
& ".\releases\builds\Spindle-v0.8.0-rc1\Spindle.exe"
```

The changed `LOCALAPPDATA` applies only to programs started from that PowerShell window.

**Optional:** test the upgrade on a copy of your real history. Do this only with 0.7.0 closed, and
only if you want to. The copy holds viewer names, so delete it afterwards.

```powershell
New-Item -ItemType Directory -Force C:\SpindleTest\Spindle | Out-Null
Copy-Item "$env:USERPROFILE\AppData\Local\Spindle\requests.db" C:\SpindleTest\Spindle\
```

Run it before the launch commands above. Copy only the request database, not `settings.json`:
your settings hold your usual Client ID, and the candidate would then sign in with 0.7.0's saved
login. If a `requests.db-wal` file exists beside `requests.db`,
0.7.0 did not close cleanly: start and quit 0.7.0 once first, then copy.

### Checks

Tick each check, or write down what happened.

**Starting up**

- [ ] **Start.** About shows "version 0.8.0rc1". The tray icon appears, and the song playing in
      Apple Music shows within a few seconds.
- [ ] **Upgrade** (only if you copied your profile). Your history is there.
      `C:\SpindleTest\Spindle\requests.db.pre-v0-*.bak` exists.
- [ ] **Connect Twitch** with the test Client ID. Spindle replies in chat as you.

**Requests from chat**

- [ ] **`!sr song artist`.** The reply arrives in chat. The song goes into Playing Next, right after
      the current song. Studio shows the request as confirmed.
- [ ] **`!sr` with an Apple Music song link** works the same way.
- [ ] **`!sr song artist (clean)`** picks the clean version, and the same request without
      `(clean)` picks the explicit one.
- [ ] **`!song`** (or `!np`) and **`!queue`** answer correctly.
- [ ] **Order.** Send three requests quickly. They reach Playing Next in that order, one at a time.
- [ ] **Duplicates.** Request a song already waiting. It is refused as a duplicate and not added
      twice.

**Focus and recovery**

- [ ] **Game-safe default.** Put another window in front, such as Notepad or a game, and send a
      request.
  - Spindle waits ("Waiting for Apple Music to be in front").
  - Apple Music does not come forward and nothing is typed.
  - When you switch to Apple Music, the request goes in.
- [ ] **Mini and micro players.** Open both. Click into another app: the players stay on top and
      don't take focus. Note whether the Mini caption looks clipped (known issue F-UI-1).
- [ ] **Recovery actions.**
  - In Studio, use **Mark played** on one request and **Mark resolved** on another. Do the same
    from the mini player's menu.
  - **Remove** a waiting request. `!unrequest` from chat cancels your latest waiting request.
  - "Confirming" appears only if Apple Music doesn't answer an add, so don't try to force it.

**Persistence and exit**

- [ ] **Persistence.** Quit from the tray while a request is still waiting, then start again with
      the same three PowerShell lines. The request is still there and is not added twice.
- [ ] **Orderly exit and relaunch.** Choose tray, then **Quit**. No `Spindle.exe` remains in Task
      Manager. Relaunch: Twitch reconnects by itself.
- [ ] **Window sizes.** At the smallest size (1100×700) and at your usual size, Now, Studio,
      Activity, Stats, Settings and Listen look right.

**Optional**

- [ ] **Viewer limits,** with your second account. Cooldown and per-viewer limits apply to it,
      while your own requests have no limits apart from duplicate protection.

### Afterwards

1. Quit the candidate from its tray icon. Close that PowerShell window.
2. Start 0.7.0 as usual. Check that it is still connected to Twitch and its history is intact.
3. Delete `C:\SpindleTest`. If you no longer need the test Twitch application, delete it too.
4. Tell Claude the result: "Apple smoke passed", or what failed. The live-check sentence then goes
   into `RELEASE_NOTES.md` and the README.

## C. Decisions only you can make

- [ ] **F-UI-1, the Mini caption clipping.**
  - Option 1: ship as is. It is listed as a known limitation.
  - Option 2: include the one-line fix in the final 0.8.0 build. The affected UI tests are re-run.
- [ ] **What merging brings to `main`.** Merging `feature/spotify-foundation` brings its whole
      history to `main`. That includes the unshipped `experiments/spotify_personal` harness and the
      Spotify research documents under `docs/spotify-stage*`. They are labelled as research and are
      never packaged, but they become part of `main`'s source.
  - Merge as is (simplest; history kept).
  - Or decide before release to keep them on the development branch only.
- [ ] **Repository About and topics.** A proposal is at the end of QUALIFICATION.md. Nothing has
      been changed on GitHub.
- [ ] **License.** The repository has no LICENSE file. Nothing was added. Whether to add one is your
      call.
- [ ] **Spotify inquiry.** It is separate from this release. `docs/spotify-stage4/INQUIRY_DRAFT.md`
      stays unsent, and its `[OWNER: …]` placeholders are yours to fill truthfully if you ever send
      it:
  - entity and country;
  - commercial model;
  - number of streamers and how Spindle is distributed;
  - who registers the Client ID;
  - display or broadcast use;
  - contact details.

## D. Approve publication

When part B has passed and you approve, say so explicitly. Claude then runs the release commands in
QUALIFICATION.md:

1. the final `0.8.0` version commit and its CI run;
2. the build from that exact commit;
3. the isolation, migration and restore checks again;
4. the zip, `SHA256SUMS.txt` and an extraction check;
5. the merge, the tag `v0.8.0` and the GitHub release with both assets;
6. the push of `main` last.

If any step fails, Claude stops and reports. Earlier releases are never changed.

Creating the GitHub release needs your signed-in GitHub session. You can do it in the browser, or
let Claude do it in your browser once you approve.
