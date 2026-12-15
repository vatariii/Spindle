# Spindle v0.8.0: owner checklist

Release candidate `0.8.0rc2`, commit `808f3b9`. The details are in
[QUALIFICATION.md](QUALIFICATION.md).
rc2 replaces rc1 after your rc1 smoke test: background delivery is on by default and never switches
itself off, the main window is easier to read, and the mini caption ends with "…" (F-UI-1).
The rc1 package is stale; don't test it further.

Part B is settled: on 15 December 2026 you chose to release on rc1's live run (three requests
added and confirmed), without repeating it on rc2. QUALIFICATION.md lists what that leaves without
a live check. What stands between this candidate and a release:

- the merge decision (part C);
- your approval (part D).

Everything else that can be done without you has been done. The long soak is deferred by your
decision until Spotify is integrated.

## A. Review

- [ ] Read the summary at the top of QUALIFICATION.md and the go/no-go table.
- [ ] Skim what changed since rc1: `git diff --stat d0dae89 808f3b9 -- spindle`.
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
& ".\releases\builds\Spindle-v0.8.0-rc2\Spindle.exe"
```

The changed `LOCALAPPDATA` applies only to programs started from that PowerShell window.

If `C:\SpindleTest` already holds the rc1 test profile, use `C:\SpindleTest\rc2` in both lines
instead, so rc2 starts with a new profile. To skip reconnecting Twitch, a `settings.json` holding
only the test Client ID can be placed in `C:\SpindleTest\rc2\Spindle` first; the login is found in
Credential Manager under that Client ID.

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

- [ ] **Start.** About shows "version 0.8.0rc2". The tray icon appears, and the song playing in
      Apple Music shows within a few seconds.
- [ ] **Background delivery is on** at the first launch of a new profile: the top of Now says
      "Background delivery on", and Settings has it ticked.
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

- [ ] **Background delivery.** Put another window in front, such as Notepad or a game, and send a
      request. Don't click into Apple Music while it adds.
  - The request goes into Playing Next while the other window stays in front.
  - Apple Music does not come forward and nothing is typed.
- [ ] **It stays on.** If Apple Music does come to the front during an add, Spindle stops that
      attempt and tries again about 30 seconds later. Background delivery stays ticked in Settings.
- [ ] **Turning it off.** Untick it in Settings and send a request with another window in front.
      Spindle waits ("Waiting for Apple Music to be in front"); switch to Apple Music and it goes in.
      Tick it again. After a relaunch it is still ticked.
- [ ] **Mini and micro players.** Open both. Click into another app: the players stay on top and
      don't take focus. With a request in Needs a look, the Mini caption beside the pill ends with
      "…" instead of being cut mid-word.
- [ ] **Recovery actions.**
  - In Studio, use **Mark played** on one request and **Mark resolved** on another. Do the same
    from the mini player's menu.
  - **Remove** a waiting request. `!unrequest` from chat cancels your latest waiting request.
  - "Confirming" appears only if Apple Music doesn't answer an add, so don't try to force it.

**Persistence and exit**

- [ ] **Persistence.** Quit from the tray while a request is still waiting, then start again with
      the same three PowerShell lines. The request is still there and is not added twice.
- [ ] **Orderly exit and relaunch.** Choose tray, then **Quit**. No `Spindle.exe` remains in Task
      Manager. Relaunch and click **Connect Twitch**: it connects without asking for a new code,
      as in 0.7.0. Spindle does not connect to Twitch until you click.
- [ ] **Now page.** A song you play yourself has no "from your own Apple Music" line; a request
      still shows who asked. With nothing waiting, Up next shows one message. Text under Activity,
      Tonight and Earlier tonight is easy to read, even on a bright album cover.
- [ ] **Window sizes.** At the smallest size (1100×700) and at your usual size, Now, Studio,
      Activity, Stats, Settings and Listen look right. At the smallest size nothing overlaps: Studio's
      search sits under the tabs, and healthy status lights may show only their dot.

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
