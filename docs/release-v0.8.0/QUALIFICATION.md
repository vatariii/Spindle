# Spindle v0.8.0 release qualification

Stage 5, 15 December 2026. Branch `feature/spotify-foundation`. Release scope: **Apple Music only**
("Foundation & Reliability"). The private Spotify experiment is not part of this release.

**Verdict: approved by the owner on 15 December 2026, merge as is.** The final build is
`0.8.0` from `a0dfac6` (see [Release record](#release-record)). The candidate is **rc2, `808f3b9`** (see
[rc2](#rc2-supersedes-rc1)); rc1 is stale. The engineering gates pass. The live Apple Music and
Twitch check ran on rc1, and the owner decided on 15 December 2026 that it stands for rc2, so
rc2's own changes were not checked live (see
[Owner decision](#owner-decision-rc1s-live-run-stands-for-rc2)). Still open (see
[Go/no-go](#gono-go)):

- **Pending, needs the owner:** approval to publish, and the merge decision in
  OWNER_CHECKLIST.md part C.
- **Pending, after approval:** the final `0.8.0` build. It is the same source as the candidate, with
  only the version string changed.
- **Deferred by owner decision:** the long simulated soak. It will run once Spotify is integrated.

Nothing has been merged, tagged or published.

## rc2 (supersedes rc1)

rc1 went to the owner for the real Apple Music smoke. What came back is answered in rc2,
**`808f3b97e40638504f37e15cac0571e4f3b4596e`**, version `0.8.0rc2`. rc1 (`d0dae89`) and an
interim rc2 build from `f6695eb` are stale; their folders are labelled `STALE` and are not to be
tested further. The rest of this report after this section describes rc1. Every check that rc2's
changes could affect was run again on rc2 and is recorded here.

### What the owner's rc1 smoke found

- **Upgrade and restore on a copy of the owner's real database: passed.** All 55 requests were
  kept, and the restore brought the original back exactly. The copy was made with the owner's
  go-ahead (the optional step in the checklist) into a separate working folder; the real profile
  was not opened or changed. The test deleted its copy when it finished.
- **Live chat requests reached Apple Music.** Three `!sr` requests from the owner's chat, through a
  separate test Twitch Client ID and a test profile, with background delivery on. All three were
  added to Playing Next, confirmed, and later played. Getting there took 12 attempts, each with
  its own record:
  - 3 added and confirmed, one per request. Nothing was added twice.
  - Apple Music came to the front during 5 of the 12, twice when the owner switched to it. In one
    of them the song had already been added and was confirmed.
  - 5 more stopped because another window came to the front partway through.
  - Every stopped attempt stopped before adding anything, and Spindle tried again.
- **Background delivery switched itself off.** In rc1 that was by design: when Apple Music came to
  the front, background delivery paused until someone ticked it again. The owner wants it on from
  the first launch and on until someone turns it off, and chose "never pause".
- **The Now view was hard to read.** The "from your own Apple Music / Not a viewer request" line
  showed for songs that were not requests. Up next, "Nothing waiting" and "No requests waiting"
  looked disconnected. Text on Now and Studio was too small and too faint; Activity and Stats were
  a little small.

### What changed

Only `spindle/` changed among the packaged files: 17 files, +483/−203 since `d0dae89`.

| Commit | Change |
| :-- | :-- |
| `21176c7` | Background delivery is on by default and never switches itself off |
| `f6695eb` | Now and dashboard readability |
| `808f3b9` | The larger type fits the smallest window; the Mini caption ends with "…" (F-UI-1) |

**Background delivery (`21176c7`):**

- A new profile starts with it on. A profile without the setting gets it on, unless that profile
  asked Spindle to bring Apple Music to the front. 0.7.0 saves every setting, so an upgrade keeps
  the saved choice; the packaged smoke below confirms a saved "off" survives.
- It never switches itself off. When Apple Music comes to the front during an attempt or a check,
  that step stops as before, the request stays as it was, and Spindle tries again after 30 s. If
  the add may already have gone through, Spindle only checks Playing Next and never adds it again.
  The automatic pause and its "tick it again" message are gone. Only the person can turn it off,
  in Settings ("Background delivery").

**Readability (`f6695eb`):**

- The attribution line shows only for requests; "Requested by …" stays.
- Up next and its empty state read as one block.
- Larger type in the main window: body 15 px (was 13), small 14 (was 12), section headings 20,
  large numbers 32. Mini and Micro keep rc1's sizes.
- Darker secondary text: muted and faint text are drawn at 76 % and 58 % opacity, faint text keeps
  at least 3.5:1 contrast and main text 7:1 against the album-coloured background.
- Studio, Activity and Stats size their rows from the font, not fixed pixels.

**Smallest window (`808f3b9`).** Rendering rc2's larger type at 1100×700 showed cut labels and
buttons. Instead of overlapping, details now give way:

- Healthy status lights drop their words first when the row is short; the words stay in the
  tooltip. A light that needs attention keeps its words longest.
- Studio's tab row, diagnostics buttons and inspector actions wrap instead of being cut. The search
  moves under the tabs when there is no room beside them.
- Below 820 px of height, Studio hides the request rules (they are in Settings) and the note under
  the list.
- Activity lines on Now show up to three whole lines and end with "…". The Activity page shows
  them in full.
- **F-UI-1 is fixed:** the Mini caption ends with "…" beside the attention pill. rc2 had to be
  rebuilt anyway, so the one-line fix went in with a test that fails without it.

### Checks on rc2

- **Tests.** Full offline suite, local, on the rc2 source: **1058 passed, 0 failed, 0 skipped, in
  126.35 s**. Since rc1, 30 tests were added and 6 removed. The 6 asserted the old behaviour (off
  by default, pausing on interference) and are replaced by tests of the new rules.
  - `tests/test_rc2_readability.py` (11): attribution, Up next, type sizes, contrast on bright
    covers.
  - `tests/test_rc2_small_window.py` (7): status lights, wrapping rows, whole activity lines, the
    Mini ellipsis, and a check that finds nothing cut on Now, Studio, Activity and Stats at
    1100×700, run with the Windows fonts in a separate process.
  - 12 more in existing files for the background-delivery rules.
- **CI** on `808f3b9`: **success**, 07:02:38Z–07:05:39Z, run
  [49484438888](https://github.com/vatariii/Spindle/actions/runs/49484438888).
- **Layout.** Offscreen renders with the Windows fonts at 1100×700, 1280×800, 1366×768, 1440×900
  and 2000×1250 were inspected; nothing overlaps or is cut. These are renders, not the physical
  display. The physical check is the owner's smoke. The screenshots in `evidence/` show rc1's
  type sizes.
- **Package.** Built from `git archive 808f3b9` with the documented script.

  | Artifact | Path | Size | SHA-256 |
  | :-- | :-- | --: | :-- |
  | Build folder | `releases\builds\Spindle-v0.8.0-rc2\` | 203,317,077 bytes, 288 files | — |
  | `Spindle.exe` | `releases\builds\Spindle-v0.8.0-rc2\Spindle.exe` | | `1063d4a4ccae353e294c4aa59426beeb7ff94d87c3154a514cef85fbbdd6396e` |
  | Zip | `releases\v0.8.0-rc2\Spindle-v0.8.0-rc2-Windows-x64.zip` | 78,753,970 bytes | `26c3601224f365afe766a150de46374ff40dbbb4f17a45ab890c0fee00d2f38b` |
  | Checksums | `releases\v0.8.0-rc2\SHA256SUMS.txt` | | |

  - `sha256sum -c` OK, the zip test passes, and all 288 extracted files are byte-identical to the
    build folder.
  - Isolation unchanged from rc1: 900 modules, 57 of them Spindle's, no Spotify code, synthetic
    provider, preview, experiments, tests or personal strings.
  - Not code-signed.
- **Packaged migration and restore smoke, with the real 0.7.0: passed**, all seven steps as in
  [Packaged smoke](#packaged-smoke). The test profile's saved choices (automatic requests off,
  background delivery off) were still off afterwards.
- **Startup and idle against the packaged v0.7.0**, same method as [Performance](#performance),
  three alternating runs each:

  | Build | Startup, s | Idle CPU, % of one logical processor | Private, MB (avg) | Working set, MB | Handles |
  | :-- | :-- | :-- | :-- | :-- | :-- |
  | v0.7.0 | 1.706 / 1.665 / 1.658, **median 1.665** | 2.187 / 4.946 / 2.655, **median 2.655** | 259.6 / 263.1 / 259.9 | 282.5 / 281.4 / 284.6 | 1724–1763 |
  | 0.8.0rc2 | 1.856 / 1.850 / 1.576, **median 1.850** | 3.436 / 8.486 / 3.384, **median 3.436** | 265.9 / 264.8 / 259.3 | 281.6 / 288.1 / 283.8 | 1727–1748 |

  Startup median 1.85 s versus 1.67 s; idle CPU median 3.4 % versus
  2.7 % of one logical processor (about 0.11 % versus 0.08 % of the whole CPU); private
  memory about 260 MB versus 260 MB.
  - rc2's idle median is above 0.7.0's in this session, while rc1's was below it. Single runs range
    from 2 % to 8.5 %, and the interim `f6695eb` build gave 5.4 % versus 4.5 %.
  - To separate rc2's changes from that noise, the rc1 and rc2 sources were compared directly:
    60 full redraws of the Now window each, offscreen with the Windows fonts, alternating twice.
    Median 7.7 and 6.8 ms for rc1, 6.9 and 7.1 ms for rc2: the same cost. rc2 changes no timer or
    animation rate.
  - Verdict: no material regression. GPU and the 300-request run were not repeated, because rc2
    changes text drawing and the delivery worker's reaction to interference, not the paint loop
    or request handling.
- **Live check on rc2: not run (owner decision).** rc2 was started in a new test profile and
  showed "Background delivery on" and "Apple Music ready", but no requests went through it and
  Twitch was not connected.

### Owner decision: rc1's live run stands for rc2

On 15 December 2026 the owner chose to release on rc1's live run instead of repeating the live
checks on rc2. What that leaves without a live check:

- the retry after Apple Music comes to the front, which replaces rc1's pause (covered by
  automated tests only);
- the new Now layout, the larger type and the smallest window on the physical display (covered
  by tests and offscreen renders only);
- the Mini caption ellipsis;
- the checklist items not reported from the rc1 run: clean and explicit versions, `!song` and
  `!queue`, duplicates, the Mini and Micro players, the recovery actions, persistence, quit and
  relaunch, and the window sizes.

Delivery code apart from the reaction to Apple Music coming to the front is the same as in rc1.

## Summary for review (rc1)

This section stands on its own, without the raw logs. It describes rc1; rc2 is above.

- **Commits.**
  - Review baseline: `2ffdd431` (Stage 4 plus the live Spotify qualification).
  - Release candidate: **`d0dae890fc5ae102f1f749abfca1bf1870bd53b5`**, version `0.8.0rc1`.
  - Later commits on the branch change documentation and developer tools only. The packaged source
    is identical: `git diff d0dae89 HEAD -- spindle app.py requirements.txt tools/build_candidate.py
    tools/spindle.manifest.xml NOTICE.md` is empty.
  - `main` is still `1d5ff18` (v0.7.0), unchanged.
- **The five review findings are fixed**, each with regression tests (58 new tests):
  1. Offline restore (high).
  2. Stale provider notifications (medium).
  3. Same-song restart versus a timed seek (medium).
  4. Studio Played counts (low).
  5. Diagnostics freshness (low).
- **Apple Music reliability pass.** An Apple Music add that got no answer is now settled straight
  away as "being checked" and is never sent again. Remove is compare-and-set. Marking a confirmed
  request played keeps its confirmation.
- **Tests.**
  - Full offline suite, local, on the candidate source: **1034 passed, 0 failed, 0 skipped, in
    106.82 s**.
  - GitHub Actions on the exact candidate SHA: **success** (run
    [49472323287](https://github.com/vatariii/Spindle/actions/runs/49472323287)).
- **Package.** Built from `git archive d0dae89` with the documented build script.
  - Folder: 203,307,717 bytes, 288 files. `Spindle.exe` SHA-256 `28b8ec87…68b6c`.
  - Zip: 78,744,560 bytes, SHA-256 `0caecb9f…b06042`. Checked after packaging and again after
    extraction.
  - Not code-signed.
  - No Spotify code, synthetic provider, preview, experiments, tests, databases or personal files
    inside.
- **Migration and restore on the packaged build: passed.**
  - A 0.7.0-shaped database upgrades to v2 with a verified backup.
  - The real 0.7.0 `Spindle.exe` still opens the upgraded database.
  - `Spindle.exe --restore-backup` refuses while Spindle runs, asks first with No as the default, and
    restores the backup row for row.
  - 0.7.0 opens the restored database, and the candidate upgrades it again.
- **Performance against the packaged v0.7.0, same PC.** No material regression.
  - Startup median 1.30 s versus 1.16 s.
  - Idle CPU median 3.9 % versus 4.4 % of one logical processor.
  - Private memory about 260 MB for both.
  - GPU 3D engine under 0.6 % for both.
  - 300 requests: per-message median 0.66 ms versus 0.68–0.71 ms.
- **Screenshots.** 11 captures of the physical display (not offscreen renders), from the developer
  preview run from the candidate source with a simulated Apple Music provider and invented data.
  - One low cosmetic finding: the Mini footer caption is clipped when the attention pill shows.
    It is not fixed in rc1.
- **Not done.**
  - Real Apple Music and Twitch smoke with the owner: ran on rc1 afterwards; see the rc2 section.
  - Long soak: deferred by owner decision.
  - High-DPI scaling: not tested; only 100 % was available.
  - Lower-end hardware: not tested.

## Baseline and candidate

| | Commit | Notes |
| :-- | :-- | :-- |
| Stage 4 engineering baseline | `01908421bb39de1e650a123c6f355fa8b2396cb2` | 975 offline tests at the time |
| Reviewed head (Stage 5 input) | `2ffdd431512df60d7ea1ff39b2f581d4f68c0eb1` | Stage 4 + live Spotify qualification report; verified as the remote head before work began |
| Stable `main` | `1d5ff18d06adf39d4a8e7570304fda1e14fb5773` | v0.7.0, unchanged; v0.7.0 release and its assets untouched |
| **Release candidate** | **`d0dae890fc5ae102f1f749abfca1bf1870bd53b5`** | "Stage 5: release qualification fixes for v0.8.0rc1", 24 files, +2003/−158; pushed fast-forward |
| Documentation commit | the commit that adds this file | docs, README, `tools/preview_sim.py`, `tools/stage5_evidence.py`; nothing that is packaged |

Environment for every local result below:

- **PC:** Windows 11 Home 10.0.26300, Intel Core i9-14900F (32 logical processors), NVIDIA RTX 4070
  Ti SUPER.
- **Display:** primary 2560×1440 at 100 % scaling.
- **Software:** Python 3.12.10, PySide6 6.12.0, PyInstaller 6.22.3.
- **Apple Music:** the Microsoft Store app was running during the packaged measurements.

## Review findings

All five are closed in `d0dae89`. The test files named here are new in Stage 5. They are regression
tests for the findings and do not duplicate earlier coverage.

| # | Severity | Finding | Status |
| :-- | :-- | :-- | :-- |
| 1 | High | Restore took a write lock only for a check, then replaced the database unguarded | **Fixed** |
| 2 | Medium | A listener already running for an older provider switch could finish after a newer one | **Fixed** |
| 3 | Medium | A same-track restart could also be a timed seek | **Fixed** |
| 4 | Low | Studio's Played tab counted rows that Stats does not | **Fixed** |
| 5 | Low | Diagnostics learned of a pause only at the next status or navigation event | **Fixed** (no user-visible effect in the Apple-only app) |

### 1. Offline restore (high)

**Source:**

- `spindle/restore.py` (new).
- `spindle/queue_store.py`: `restore_backup()` now delegates to the new module.
- `app.py` and `spindle/__main__.py`: `--restore-backup FILE`.
- `spindle/ui.py`: at startup, a database that cannot be opened is reported, never replaced.

**What changed:** the Stage 4 preflight lock is gone. Restore now runs only with every Spindle
closed:

1. It holds `spindle.lock`, the single-instance lock every Spindle since 0.7.0 takes.
2. It validates the backup: SQLite integrity, a known schema, required fields, known statuses,
   and that it is not the live database, a side file or one of its own files.
3. It checks disk space.
4. It stages the restored copy and checks it row by row before anything live changes.
5. It renames the live database and its `-wal`, `-shm` and `-journal` files aside. Windows refuses
   this while any program has them open, which covers programs that ignore `spindle.lock`, such as
   0.7.0 or a database viewer.
6. It keeps a verified copy of the current database, committed WAL content included, made with
   SQLite's backup API from a separate reader.
7. It swaps the staged copy in with a rename that fails if a new `requests.db` appeared.
8. It verifies again, then cleans up.

Every step is journaled in `requests.db.restore-in-progress`. The next 0.8 start finishes or undoes
an interrupted restore before opening anything, and it never falls back to an empty database. The
app window has no Restore button.

**Tests:** `tests/test_stage5_restore.py`, 29 cases with parametrization:

- restore to a database 0.7.0 opens;
- committed WAL kept;
- an unreadable current database kept byte for byte;
- a running Spindle blocks the restore;
- a program that opens the database after the checks stops it before any change;
- bad, truncated or wrong-schema backups refused;
- the database or its side files refused as a backup;
- too little disk space;
- failure at the keep, place and verify steps puts the original back;
- a crash at each step is finished or undone on the next start;
- 0.7.0 started after an interrupted restore cannot cause data loss;
- an unreadable restore record stops Spindle;
- v2 reopens without a new backup;
- a future version is refused;
- the command line asks first, with No as the default, and reports a refusal.

Existing migration coverage stays in place:

- `tests/test_store_migration.py`: the 0.7.0 upgrade, WAL-consistent backup, refusal of a newer
  database, disk space, 0.7.0 opening a v2 database.
- `tests/test_stage4_engine.py`: the Stage 3 v1 shape rolls back on failure, and 0.7.0 reads v2.

### 2. Provider notification coherence (medium)

**Source:** `spindle/providers/runtime.py` and `spindle/ui.py`.

**What changed:**

- `ProviderRuntime` delivers switch notifications one at a time, each tagged with its generation,
  outside the delivery and intake locks.
- A listener may rebind or switch from inside its call.
- Failures are isolated. A failure from an older generation cannot outlive a newer success.
- The window checks the generation where it applies an update. It drops queued switch updates,
  stale failure reports, and track or details results read from a replaced session (`_stale()`,
  `on_media(track, session)`, `on_media_details(details, session)`).

**Tests:** `tests/test_stage5_notifications.py`, 8 tests, using deterministic barriers:

- an older listener always finishes before a newer one starts;
- listeners know which switch they were told about;
- rebind or switch from inside a call;
- an older failure does not outlive a newer success;
- a queued update for an older generation is dropped where it is applied;
- a stale failure report does not ask for a refresh;
- results read before a same-provider reconnect never replace the new session's;
- the normal Apple window applies its monitor results unchanged.

### 3. Same track starting again (medium)

**Source:**

- `spindle/providers/occurrence.py`.
- `spindle/auto_queue.py`.
- `spindle/gui/data.py`, `spindle/gui/studio.py` and `spindle/gui/pages.py`.

**What changed:**

- A same-track progress reset is recorded as `restart_or_seek`. It is matching evidence of a
  possible new play, never verification or placement.
- A missing read between two observations makes the case ambiguous.
- History, journey labels ("Matching track seen playing"), tooltips and Stats never promote either
  case to confirmed.
- No polling was added.
- The verified native Apple Music Play Next path is unchanged.

**Tests:** `tests/test_stage5_history.py`:

- a seek timed like a restart is kept as matching evidence, never as played;
- a missing read makes the same song ambiguous.

### 4. Studio history categories (low)

**Source:** `spindle/gui/studio.py`, `spindle/gui/data.py` and `spindle/gui/pages.py`.

**What changed:**

- The Played and Removed tab numbers count exactly what Stats counts.
- A small history filter narrows the rows already loaded, without a new tab hierarchy:
  - **Played**: Spindle's own outcome;
  - **Marked by you**: the streamer's decision;
  - **Seen, not proof**: matching playback observed;
  - **Expired**: never confirmed, listed under Removed.
- Accessible names carry the counts and their meaning.

**Tests:** `tests/test_stage5_history.py`:

- the Studio tabs count like Stats and name seen and expired requests beside the number;
- an Apple-only history reads as before.

Screenshots 07 and 08 show Played 2 = Stats played 2.

### 5. Diagnostic freshness (low)

**Source:** `spindle/auto_queue.py` and `spindle/ui.py`.

**What changed:**

- The delivery worker reports pauses, problems and recoveries as they happen (`_health_changed`).
- The window redraws the provider panels once per pass of its event loop, on its own thread.
- The end of a wait is one timer at the deadline: no countdown rendering, no polling and no extra
  provider call.

**Scope note:** the provider panels exist only when a non-Apple session runs, which is the
developer preview. The normal Apple Music window has none and never redraws them. This fix has no
user-visible effect in the release.

**Tests:** `tests/test_stage5_diagnostics.py`, 5 tests:

- a pause raised from a read reaches the panel without a status line or navigation;
- a recovery reaches the panel the same way;
- the end of a wait shows through its single wake, with no provider call;
- events about an inactive session are dropped;
- a normal Apple window never redraws provider panels.

## Apple Music reliability pass

**Reviewed:**

- native UIA Play Next;
- the gated asynchronous delivery and its retries;
- attempt ownership and foreground-window protection;
- quit and tray behaviour;
- request limits and command replies;
- the recovery controls in Now, Studio, Mini, Micro and the tray.

**Changed in `d0dae89`:**

- **Uncertain add.** An uncertain foreground add, or one Spindle was stopped during, is settled at
  once as *sent, checking only* (`QueueStore.settle_uncertain_claim`). The request shows
  "Confirming". Spindle reads Playing Next and never sends it again on its own. **Check**, **Mark
  played** and **Mark resolved** are available straight away in Studio and in the Mini and Micro
  menus. A background claim without an add in flight is still released as before.
- **Remove.** Remove is compare-and-set (`QueueStore.owner_remove(id, expect)`). It acts only on a
  request still waiting or placed as shown, and refuses one the worker picked up since it was shown.
- **Mark played.** Marking a confirmed request played keeps its confirmation, so Stats still counts
  it as confirmed.
- **Quarantine message.** The quarantine guidance names the actions that exist (Mark played or Mark
  resolved) instead of symbols.

**Tests:** `tests/test_stage5_apple_path.py`, 11 tests.

**Released behaviour confirmed unchanged by the existing suite:**

- the broadcaster is exempt from numeric limits and the search cooldown, and moderators are not
  (`tests/test_broadcaster_unlimited.py`, `tests/test_rc2_b4_b5_b7.py`);
- duplicate protection and concurrent admission (`tests/test_rc2_b4_b5_b7.py`,
  `tests/test_rc2_b2_set_aside.py`);
- the viewer cooldown;
- clean and explicit policy (`tests/test_recording_policy.py`);
- a verified native add is never duplicated (`tests/test_native_queue.py`).

**Spotify search fix:**

- `experiments/spotify_personal/api.py` still sends no `market` on `/search` and asks for no extra
  scope: `test_search_sends_no_market_that_needs_a_scope_the_harness_does_not_ask_for`.
- `/tracks` and `/me/player` are unchanged.
- The experiment is not packaged.

## Tests: commands and results

| Where | Command | Result |
| :-- | :-- | :-- |
| Local, candidate source (the tree committed as `d0dae89`), 15 Dec 2026 00:06–00:08 EST | `.venv\Scripts\python -m pytest -q -p no:cacheprovider` from the repository root (`tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen`) | **1034 passed in 106.82 s**, 0 failed, 0 skipped |
| Local, same tree | `.venv\Scripts\python -m compileall -q spindle app.py` | OK |
| Local, after `d0dae89` (Seeder fix in `tools/preview_sim.py`) | `pytest -q -p no:cacheprovider tests/test_stage3_ui.py tests/test_stage4_ui.py tests/test_stage5_diagnostics.py` | 63 passed in 20.43 s |
| **CI**, GitHub Actions "Tests and Windows preview", push to `feature/spotify-foundation`, head `d0dae890…` | `python -m pip install -r requirements-dev.txt`, `python -m pytest -q`, `python -m compileall -q spindle app.py` on `windows-latest`, Python 3.12 | **success**, 05:36:16Z–05:40:14Z, run [49472323287](https://github.com/vatariii/Spindle/actions/runs/49472323287). `build-preview` skipped by design (main only). The CI test count was not read: job logs need a signed-in download. |

**How the count adds up:**

| Source | Tests |
| :-- | --: |
| Stage 4 full suite | 975 |
| Search regression test (`97961fa`) | 1 |
| New Stage 5 tests: restore 29, notifications 8, history 5, diagnostics 5, Apple path 11 | 58 |
| **Total** | **1034** |

The full suite includes the Spotify harness tests in `tests/test_spotify_harness.py`, which test
the experiment and are not shipped. They are counted once, not added again.

**CI change in `d0dae89`:**

- Pushes to `feature/spotify-foundation` now run the tests.
- `permissions: contents: read`.
- No secrets.
- Only `main` builds the downloadable preview.

**CI change after `d0dae89`:** the `main`-only preview build in `.github/workflows/ci.yml` now passes
`--exclude-module spindle.providers.fake`, as `tools/build_candidate.py` does. Before this change, merging
the branch into `main` would have put the test-only synthetic provider into that preview artifact.
This changes no packaged source.

## Real versus synthetic validation

| Check | Kind | What was real |
| :-- | :-- | :-- |
| Offline test suite (1034) | Synthetic | Fakes for Apple Music, Twitch and the catalog; offscreen Qt |
| CI | Synthetic | Same suite on a GitHub-hosted Windows runner |
| Packaged migration and restore smoke | **Real Windows, fictional data** | Packaged candidate and real v0.7.0 `Spindle.exe`, real file locks, real dialogs driven through UI Automation, throwaway profiles with 3 invented requests |
| Startup, idle CPU, memory, GPU | **Real Windows** | Packaged executables with visible windows on the physical display, throwaway profiles, Apple Music running |
| 300-request throughput | Synthetic | Real `CommandEngine`, `QueueStore` and `AutoQueueService` with an offline catalog and a stand-in Apple Music; no network time included |
| Screenshots | **Physical display**, simulated provider | Developer preview run from the candidate source; fictional catalog and viewer names; banner "Development preview — simulated provider" |
| Real Apple Music delivery and Twitch chat with the candidate | **PENDING** | Needs the owner. See `OWNER_CHECKLIST.md` |
| Long soak | **DEFERRED** (owner decision, 15 Dec 2026) | Will run once Spotify is integrated |

## Release candidate package

Paths are on the owner's PC, under the `Spindle Workspace` folder that holds `source\`. No binary
is committed to the repository.

| Artifact | Path | Size | SHA-256 |
| :-- | :-- | --: | :-- |
| Build folder | `releases\builds\Spindle-v0.8.0-rc1\` | 203,307,717 bytes, 288 files | — |
| `Spindle.exe` | `releases\builds\Spindle-v0.8.0-rc1\Spindle.exe` | | `28b8ec87bae02982819d2296a3358c079bcc00c4255d65adfeacb48356368b6c` |
| Zip | `releases\v0.8.0-rc1\Spindle-v0.8.0-rc1-Windows-x64.zip` | 78,744,560 bytes | `0caecb9f51f756066a0d2a6bc28024ca11d4922660351319bd8c4c0b8eb06042` |
| Checksums | `releases\v0.8.0-rc1\SHA256SUMS.txt` | | |

**How it was built:**

- `git archive d0dae89` into a clean folder, then `tools\build_candidate.py <out> --version
  0.8.0rc1 --work <dir>`.
- The build script embeds:
  - the icon;
  - Windows version information;
  - `tools/spindle.manifest.xml`, which asks Windows for the segment heap.
- It excludes `spindle.providers.fake`.
- The zip is deflate level 9 with the top folder `Spindle-v0.8.0-rc1/`, the same layout as the
  0.7.0 release.

**Version resource:**

- `FileVersion` `0.8.0rc1`.
- `ProductVersion` `0.8.0rc1 (release candidate, not published)`.
- `CompanyName` Vatari.
- About shows "Apple Music for Twitch · version 0.8.0rc1".
- **Authenticode: not signed**, as for 0.7.0. SmartScreen may warn on first launch.

**Checksum and extraction checks:**

- `sha256sum -c SHA256SUMS.txt`: OK.
- The zip test passes.
- After extraction, all 288 files are byte-identical to the build folder.
- The extracted `Spindle.exe` ran 12 s in a throwaway profile and created a v2 database with
  `integrity_check` ok.
- The zip holds the same file set as the published `Spindle-v0.7.0-Windows-x64.zip`. That archive
  also stored six empty folder entries.

**Isolation of the bundled module archive:**

- 900 modules, 57 of them `spindle.*`.
- Providers bundled: `apple`, `contracts`, `occurrence`, `reconcile`, `runtime` and `session`, all
  provider-neutral modules production uses.
- **Absent:** `spindle.providers.fake`, `experiments.*`, `tools.*`, tests, `pytest`, the 0.7.0
  test fixtures and any Spotify module.
- **No "spotify" string** in any bundled Spindle module.
- No build-machine path in any code object.
- No home-folder string.
- No `.db`, `.bak`, settings, `.env`, token or secret file.
- The only `.py` files are those of the third-party `uiautomation` package, as in 0.7.0.
- "Client ID" strings belong to Twitch only.
- The word "synthetic" appears only in documentation strings and in the refusing factory
  `ProviderSession.synthetic()`. That factory refuses in a packaged build:
  `test_a_packaged_build_refuses_the_synthetic_provider`,
  `test_the_synthetic_provider_is_excluded_from_packaged_builds`.

**Private-content scan:**

- The candidate diff, the evidence images, this folder and the README edits were scanned.
- No Spotify credentials, tokens, Client IDs, account identifiers, home-folder paths, image metadata
  (EXIF or PNG text chunks) or personal listening data were found.

## Migration and offline restore

### What 0.8.0 does to an existing profile

The first start of 0.8.0 on a 0.7.0 profile works like this:

1. It saves a consistent, verified copy of the request database (committed WAL included) as
   `requests.db.pre-v0-<time>.bak` in `%LOCALAPPDATA%\Spindle`.
2. It upgrades the database in place to schema version 2, inside one transaction.
3. If the upgrade cannot finish, the database is left as it was. Spindle says why and closes.

Other cases:

- A v2 database reopens without a new backup.
- A database from a newer Spindle is refused untouched.
- A database that cannot be opened is reported, never reset.

### Downgrade

| Running | On a v2 database | Supported |
| :-- | :-- | :-- |
| Spindle 0.7.0 | Opens and reads it, packaged test below | Yes |
| Stage 2 and Stage 3 development builds | Cannot open it | Use the backup |
| A later 0.8 | Reopens it | Yes |

### Restoring a backup

The restore runs offline, with every copy of Spindle closed:

```powershell
Spindle.exe --restore-backup "%LOCALAPPDATA%\Spindle\requests.db.pre-v0-<date>.bak"
```

From a development checkout, use `python -m spindle.restore "<backup>" [--db PATH]`.

1. Spindle shows the backup and database paths and asks first. **No** is the default.
2. If the restore succeeds:
   - the backup is in place;
   - the replaced database is kept as `requests.db.before-restore-<time>.bak`;
   - the next 0.8 start upgrades it again, with a new backup.
3. If any step fails, nothing changes and the message says why.

**Manual fallback,** only with every Spindle closed: rename `requests.db` and any `-wal` or `-shm`
aside, then copy the backup to `requests.db`.

**What is protected:**

- a running Spindle, of any version since 0.7.0;
- any program holding the files open;
- a bad, truncated or wrong-schema backup;
- low disk space;
- a failure or crash at any step.

**What is not protected:**

- A program that ignores both `spindle.lock` and Windows file sharing.
- A damaged backup cannot be made whole.
- If 0.7.0 is started after an *interrupted* restore, it may create an empty database. The next 0.8
  start moves that aside and puts the original back.

**Backups hold viewer names and requested songs.** Keep them private.

### Packaged smoke

The packaged candidate and the real v0.7.0 executable were tested together, in throwaway
`LOCALAPPDATA` folders. The test profile was v0.7.0-shaped with three fictional requests: one
played, two pending. All steps passed.

| Step | Result |
| :-- | :-- |
| 0. Legacy profile | Schema 0, `integrity_check` ok |
| 1. Candidate opens it | Schema 2, rows unchanged, integrity ok, `requests.db.pre-v0-…bak` created |
| 2. v0.7.0 opens the v2 profile | Rows unchanged |
| 3. Restore while the candidate runs, Yes pressed | Dialog "Restore a backup", focus on **No**. Refused: "Spindle is running. Quit it from the tray icon (and any other copy), then try again. Nothing was changed." Exit 1, still v2 |
| 4. Restore, **No** | Exit 0, unchanged |
| 5. Restore, **Yes**, Spindle closed | "The backup is back in place: 3 requests, schema version 0…" Exit 0, rows match the legacy profile, integrity ok, `before-restore` copy kept |
| 6. v0.7.0 opens the restored profile | Schema 0, rows match |
| 7. Candidate starts again | Upgraded to v2 with a new pre-v0 backup |

No Spindle process was left running afterwards.

## Performance

**Method:**

- Packaged executables on the same PC, each run in its own throwaway profile.
- The builds alternate, run by run.
- The window is visible on the physical display.
- Animation at the default setting.
- Apple Music is running, so its now-playing feeds both builds equally. This adds run-to-run
  variation.
- Spindle is one process; it starts no helpers.

**Measurements:**

- **CPU:** `GetProcessTimes` over the idle window, as a percentage of **one logical processor**.
  Divide by 32 for the share of the whole CPU.
- **Memory:** private bytes sampled every second, averaged over the idle window. Working set at
  the end.
- **Startup:** from process launch to the first visible titled window.

### Startup and idle

Three alternating runs per build: 10 s settle, then 30 s idle.

| Build | Startup, s | Idle CPU, % of one logical processor | Private, MB (avg) | Working set, MB | Handles |
| :-- | :-- | :-- | :-- | :-- | :-- |
| v0.7.0 | 1.467 / 1.148 / 1.155, **median 1.155** | 5.155 / 4.425 / 2.812, **median 4.425** | 260.5 / 259.9 / 261.1 | 287.8 / 281.3 / 281.2 | 1723–1752 |
| 0.8.0rc1 | 1.299 / 1.253 / 2.018, **median 1.299** | 3.905 / 3.801 / 4.061, **median 3.905** | 259.3 / 262.5 / 331.0 | 285.9 / 283.8 / 306.4 | 1727–1767 |

**Reading:**

- The candidate's idle CPU is in the same range as v0.7.0. As a share of the whole CPU, that is
  about 0.12 % versus 0.14 %.
- Startup is within run-to-run noise. A dry run on the pre-commit tree gave medians of 1.381 s for
  v0.7.0 and 1.347 s for the candidate.
- The occasional private-memory reading near 330 MB is environmental: v0.7.0 showed 320 MB in the
  dry run. It follows artwork loading for the song Apple Music is playing.
- These are short windows. A low reading is not proof of zero cost.

### GPU

Two alternating runs per build: the Windows `GPU Engine(pid_*)\Utilization Percentage` counter,
1 s samples × 30, after a 10 s settle.

| Build | 3D engine mean, % | 3D engine peak, % | Other engines |
| :-- | :-- | :-- | :-- |
| v0.7.0 | 0.238 / 0.493 | 0.94 / 7.67 | 0 |
| 0.8.0rc1 | 0.414 / 0.543 | 3.94 / 3.52 | 0 |

Both builds are below 1 % on average. GPU memory was not measured.

### 300 Apple Music requests

Each request goes from chat message to store to delivery worker:

- the real `CommandEngine`, `QueueStore` and `AutoQueueService`;
- an offline catalog;
- a stand-in Apple Music that verifies every add.

The figures are internal latency only. **No network or Apple Music time is included.**

Every run made 300 adds with no duplicates.

| Run | Build | Total, s | Chat median / p95, ms | Delivery step median / p95, ms |
| :-- | :-- | :-- | :-- | :-- |
| 1 | v0.7.0 | 0.852 | 0.708 / 1.017 | 1.321 / 1.767 |
| 1 | 0.8.0rc1 | 0.788 | 0.659 / 0.867 | 1.307 / 1.612 |
| 2 | v0.7.0 | 0.765 | 0.693 / 0.804 | 1.265 / 1.441 |
| 2 | 0.8.0rc1 | 0.798 | 0.661 / 0.885 | 1.325 / 1.570 |
| 3 | v0.7.0 | 0.756 | 0.676 / 0.842 | 1.242 / 1.547 |
| 3 | 0.8.0rc1 | 0.792 | 0.659 / 0.912 | 1.317 / 1.581 |

### Context only

These earlier figures were not re-measured and are not pass criteria:

- **Stage 4:** 300 requests in 0.77 / 0.85 s.
- **RC3 8-hour simulated soak of 0.7.0:**
  - 6,469 requests sent, 4,191 accepted, 1,295 song changes;
  - 32/32 deferred requests recovered;
  - no unexpected errors;
  - private peak 235.3 MB;
  - about 1.5 MB/h of growth (11.6 MB in total, over the internal 10 MB target);
  - 7.11 % / 0.41 % CPU of one logical processor, active / idle.

### Soak

**Deferred by owner decision on 15 December 2026. The soak will run once Spotify is integrated.**

- A candidate run started at 00:36 was stopped at 00:51 at the owner's request, through the soak
  runner's stop file.
- The v0.7.0 comparison run did not start.
- The partial data is not used as evidence.
- The 0.8.0 release therefore has no long-run memory or stability measurement of its own. The RC3
  figures above are history for 0.7.0, not for this candidate.

## Interface review and screenshots

The images are in [`evidence/`](evidence/). They were made by `tools/stage5_evidence.py`.

**How they were captured:**

- The developer preview ran **from the candidate source**, not the packaged exe, with a simulated
  Apple Music provider, a fictional catalog and invented viewer names.
- Captures are of the **physical primary display** (2560×1440, 100 %) through `QScreen.grabWindow`,
  not offscreen renders.
- Each window was made topmost over a plain full-screen backdrop, so nothing else on the desktop is
  in the images. Before each capture, Windows was asked which window is at the centre
  (`WindowFromPoint`), and a capture was refused unless it was Spindle.
- The tool refuses to run offscreen.
- Every image shows the "Development preview — simulated provider" banner, so they are evidence,
  not product media.

| File | Shows |
| :-- | :-- |
| `01-now-apple-music.jpg` | Now view, Apple Music scenario, 2 confirmed and 2 waiting |
| `02-studio-apple-request-being-checked.jpg` | Studio with a request after an unanswered add: "Confirming", with Check, Mark played and Mark resolved |
| `03-mini-apple-recovery-menu.png` | Mini player menu with the recovery submenu: Check Playing Next, Mark played, Mark resolved (stop tracking), Open in Studio |
| `04-micro-apple-recovery-menu.png` | Micro player, same submenu |
| `05-settings-apple-diagnostics.jpg` | Settings, Apple Music delivery diagnostics |
| `06-activity-apple.jpg` | Activity |
| `07-studio-played-apple.jpg` | Studio Played tab after Mark played: Played 2 |
| `08-stats-apple-footnote.jpg` | Stats: 6 received, 2 confirmed, 2 played, 1 removed, 4 viewers; Apple wording in the footnote |
| `09-now-minimum-1100x700.jpg` | Now view at the 1100×700 minimum size |
| `10-listen-apple.jpg` | Listen view, full screen |
| `11-about-version.png` | About: "Apple Music for Twitch · version 0.8.0rc1" |

**Findings from the review:**

- **F-UI-1, low, cosmetic, not fixed in rc1.**
  - In the Mini player, the footer caption "In Apple Music Up Next" is clipped mid-word with no
    ellipsis while the attention pill is shown (screenshot 03).
  - The cause is `NextLine.paintEvent` in `spindle/gui/modes.py`, which draws the label without
    eliding it. v0.7.0 has the same drawing code; 0.8.0 reserves more width for the pill.
  - The proposed fix is a one-line elide. It was left out so the candidate would not go stale.
- **Known since Stage 4:** at 1100×700, the last Activity line sits at the panel's edge. The panel
  scrolls, so nothing is unreachable. Not changed, per the brief.
- **Preview artifact, fixed in `tools/preview_sim.py`:** Stats listed one invented name twice
  because the preview gave each row a new viewer ID. The product groups by viewer ID as 0.7.0 does
  (`spindle/gui/data.py`).
- **Looked right:**
  - Played count = Stats;
  - Apple-only wording;
  - About version;
  - Mini and Micro menus;
  - Listen.
- The thin teal frame is the Windows accent border.

**Not covered here** (owner checklist):

- the packaged exe's UI at the ordinary and minimum sizes;
- tray, orderly quit and relaunch;
- focus protection over a game;
- long metadata and real artwork.

**Not testable here:** high-DPI scaling, because only 100 % was available. Spindle has one
album-derived theme, so there is no light theme to test.

## Compatibility

- **Requirements:** Windows 10 (recent build) or Windows 11, 64-bit, with the Apple Music app from
  the Microsoft Store, the same as 0.7.0.
- **Upgrade:** replace the program folder; the profile is upgraded with a backup. See [Migration and
  offline restore](#migration-and-offline-restore).
- **Twitch login:** it lives in Windows Credential Manager under "Spindle Twitch" and the Client
  ID, not in the profile folder. 0.7.0 and 0.8.0 share it when they use the same Client ID.
- **Settings:** the settings file format is unchanged.

## Known limitations

- rc2's retry after Apple Music comes to the front, and its new layout on a physical display, were
  not checked live (owner decision; see [rc2](#owner-decision-rc1s-live-run-stands-for-rc2)).

- Apple Music has no public queue API on Windows. Delivery uses the app's accessibility interface,
  which an Apple Music update can change.
- The check counter of a request being confirmed resets on restart, as in 0.7.0.
- Requests wait in order behind a request being confirmed, as in 0.7.0. Mark played or Mark
  resolved settles it at once.
- Remove and Mark played compare against the request as the window last drew it, which can be newer
  than what was on screen when a menu was opened.
- If 0.7.0 is started after an interrupted restore, it may create an empty database. The next 0.8
  start repairs this.
- Restore cannot stop a program that ignores both `spindle.lock` and Windows file sharing.
- In a small window some details give way instead of overlapping: below 820 px of height Studio
  hides the request rules and the note under the list, healthy status lights drop their words,
  and long activity lines on Now end with "…" (see [rc2](#rc2-supersedes-rc1)).
- The executable is not code-signed.
- **No long soak was run for 0.8.0** (owner decision). GPU memory was not measured.
- Results are from one PC: no lower-end hardware, no high-DPI scaling.
- The repository has no LICENSE file. No licence was added. All rights reserved unless the owner
  decides otherwise.
- **Spotify:**
  - the experiment stays in `experiments/` and is not shipped;
  - `docs/spotify-stage4/INQUIRY_DRAFT.md` stays unsent, and its `[OWNER: …]` placeholders are
    for the owner alone: entity and country, commercial model, number of streamers and
    distribution, Client ID ownership, display or broadcast use, contact;
  - nothing in this release depends on Spotify's answer.

## Decisions made without the owner

1. **Restore form.** Restore is a command-line maintenance step (`--restore-backup`) with a
   confirmation dialog, not a window button. The brief warns against a casual Restore button.
2. **The candidate is `0.8.0rc2`.** The final `0.8.0` build is made only after approval (see
   [Release commands](#release-commands-after-approval-only)), so no artifact named 0.8.0 exists
   before the owner signs off.
3. **F-UI-1 is fixed in rc2.** It was left out of rc1 so that candidate would not go stale. rc2 had
   to be rebuilt after the owner's rc1 smoke anyway, so the fix went in with its own test.
4. **README media stay as the 0.7.0 captures.** New product captures from the packaged app would
   show the owner's real Apple Music now-playing. The Stage 5 images carry the preview banner and
   are kept as evidence only.
5. **The feature-branch README describes 0.8.0.** On `main` it changes only when the release is
   published, after the release asset exists, so `main` never points to a missing file. The
   download badge links to `releases/latest`, which is always valid.
6. **CI runs on the development branch,** with read-only permissions. Only `main` builds the
   preview artifact.
7. **The soak was stopped** at the owner's request and deferred until Spotify is integrated.
8. **The owner's real profile was never opened.** Every packaged run used a throwaway
   `LOCALAPPDATA`. The one exception to "no copy" is the optional checklist step the owner chose
   in the rc1 smoke: a copy of the request database in a separate test folder, deleted afterwards.
9. **Existing profiles keep their background delivery choice.** The owner asked for it on from the
   first launch. A new profile gets that; an upgraded 0.7.0 profile keeps what it saved, so an
   update never turns on something the streamer had turned off.
10. **Small windows hide the request rules below 820 px of height** rather than squeezing them
    until they overlap. The rules are always in Settings.

## Go/no-go

| Gate | Status | Evidence |
| :-- | :-- | :-- |
| Release-critical review findings closed | **PASSED** | [Review findings](#review-findings) |
| Apple Music reliability pass | **PASSED** (automated) | [Apple Music reliability pass](#apple-music-reliability-pass) |
| Owner findings from the rc1 smoke fixed in rc2 | **PASSED** | [rc2](#rc2-supersedes-rc1) |
| Full local regression suite on the candidate (rc2) | **PASSED** | 1058 passed, 0 failed, 0 skipped |
| CI on the exact candidate SHA (rc2) | **PASSED** | Run 49484438888, success |
| Packaging and isolation (rc2) | **PASSED** | [rc2](#checks-on-rc2) |
| Checksums after packaging and extraction (rc2) | **PASSED** | Same section |
| Legacy migration and offline restore, packaged, with real 0.7.0 (rc2) | **PASSED** | Same section |
| Startup and idle against v0.7.0 (rc2); GPU and throughput (rc1) | **PASSED**, no material regression | [rc2](#checks-on-rc2), [Performance](#performance) |
| UI review on a physical display (rc1 source, simulated provider) | **PASSED**; its one finding, F-UI-1, is fixed in rc2 | [Interface review](#interface-review-and-screenshots) |
| rc2 layout at 1100×700 and four larger sizes | **PASSED** (offscreen renders, Windows fonts) | [rc2](#checks-on-rc2) |
| Packaged UI, tray, quit and relaunch | **NOT RUN** live, by owner decision | [Owner decision](#owner-decision-rc1s-live-run-stands-for-rc2) |
| **Real Apple Music and Twitch check with the owner** | **PASSED on rc1**: 3 live requests added and confirmed, nothing added twice. It stands for rc2 by owner decision | [rc2](#what-the-owners-rc1-smoke-found) |
| Long simulated soak against v0.7.0 | **DEFERRED** (owner decision) | [Soak](#soak) |
| Spotify excluded from the product and its claims | **PASSED** | Isolation and README review |
| Product page and release notes match shipped behaviour | **PASSED** (feature branch), with the live-check line | `README.md`, `RELEASE_NOTES.md` |
| Final `0.8.0` build, checks and checksums | **PENDING** (after approval) | [Release commands](#release-commands-after-approval-only) |
| No failed gate | **PASSED** | Nothing failed |

**Decision:** ready for the owner's approval. After approval, the remaining work is the release
commands below.

## Release record

Approved by the owner on 15 December 2026 ("Approve, merge as is").

- **Version commit:** `a0dfac60e41644d4fcbcecb45ed60923e20075c5`, "Release 0.8.0". It changes only
  the version string (`0.8.0rc2` to `0.8.0`) and its test.
- **Tests:** 1058 passed locally in 116.09 s. CI **success**, run
  [49490102275](https://github.com/vatariii/Spindle/actions/runs/49490102275), 07:40:35Z–07:44:21Z.
- **Package,** built from `git archive a0dfac6`:

  | Artifact | Path | Size | SHA-256 |
  | :-- | :-- | --: | :-- |
  | Build folder | `releases\builds\Spindle-v0.8.0\` | 203,317,074 bytes, 288 files | — |
  | `Spindle.exe` | `releases\builds\Spindle-v0.8.0\Spindle.exe` | | `8b4b11c86ea3cd57488ac549ff25103becd95a7c3f7205d7d4f22cd8033e7cd8` |
  | Zip | `releases\v0.8.0\Spindle-v0.8.0-Windows-x64.zip` | 78,748,454 bytes | `d34f6d707e1a5e1ccfc475cd281911703ae74b355b0c57d399e4bd302c9eb0a1` |

  - `FileVersion` and `ProductVersion` `0.8.0`, company Vatari. Not code-signed.
  - Isolation as in rc2: 900 modules, 57 of them Spindle's, no Spotify code, synthetic provider,
    preview, experiments, tests or personal strings.
  - `sha256sum -c` OK, the zip test passes, and all 288 extracted files are byte-identical to the
    build folder.
- **Packaged migration and restore smoke with the real 0.7.0:** passed, all seven steps.
- **12-second launch** in a new throwaway profile: window after 2.5 s, still running after 12 s,
  "Background delivery on" and "Apple Music ready".
- The release notes carry the zip's checksum and are copied to `docs/releases/v0.8.0.md`.

## Release commands (after approval only)

Run these in PowerShell, from the `Spindle Workspace` folder. Each step stops on a failure: if
anything differs from what is expected, stop and report. Do not overwrite or delete earlier
releases.

**1. Confirm the inputs.**

```powershell
cd source\Spindle-spotify
git fetch origin
git status --short
git rev-parse origin/feature/spotify-foundation origin/main
git diff 808f3b97e40638504f37e15cac0571e4f3b4596e origin/feature/spotify-foundation -- spindle app.py requirements.txt tools/build_candidate.py tools/spindle.manifest.xml NOTICE.md
```

Expected:

- `git status --short` prints nothing;
- `origin/main` is `1d5ff18…`;
- the diff is empty.

**2. Make the final version commit on the feature branch.**

- Set `__version__ = '0.8.0'` in `spindle/__init__.py`.
- Update the version assertion in `tests/test_brand_leadin.py`.
- Copy the notes to `docs/releases/v0.8.0.md`, as for 0.7.0.

Then:

```powershell
..\Spindle-src\.venv\Scripts\python -m pytest -q -p no:cacheprovider
git -c user.name="Carlos K" -c user.email="<owner email>" commit -am "Release 0.8.0"
git push origin feature/spotify-foundation
```

Wait for CI to pass on this commit.

**3. Build the final package from that exact commit.**

```powershell
$sha = git rev-parse HEAD
git archive $sha -o ..\..\releases\spindle-0.8.0-src.zip
Expand-Archive ..\..\releases\spindle-0.8.0-src.zip ..\..\releases\spindle-0.8.0-src
..\Spindle-src\.venv\Scripts\python ..\..\releases\spindle-0.8.0-src\tools\build_candidate.py ..\..\releases\builds\Spindle-v0.8.0 --version 0.8.0
```

Then repeat the isolation check, the packaged migration and restore smoke and a 12-second launch
on the new build.

**4. Package and checksum.**

- Zip `releases\builds\Spindle-v0.8.0` with the top folder `Spindle-v0.8.0/` into
  `releases\v0.8.0\Spindle-v0.8.0-Windows-x64.zip`.
- Write `releases\v0.8.0\SHA256SUMS.txt`.
- Extract it again and compare every file.
- Put the new SHA-256 into the release notes.

**5. Merge, tag and publish.**

The merge brings the whole branch to `main`, including the unshipped `experiments/` harness and the
Spotify research documents. They are labelled as research and never packaged. The owner decides
before this step whether they belong on `main` (see OWNER_CHECKLIST.md, part C).

```powershell
git checkout main
git pull --ff-only origin main
git merge --no-ff feature/spotify-foundation -m "Spindle 0.8.0"
git tag -a v0.8.0 -m "Spindle 0.8.0"
git push origin v0.8.0
```

Then create the GitHub release `v0.8.0`, titled "Spindle 0.8.0", from tag `v0.8.0`:

- the body is `docs/release-v0.8.0/RELEASE_NOTES.md`;
- the assets are `Spindle-v0.8.0-Windows-x64.zip` and `SHA256SUMS.txt`;
- it is not a prerelease.

The repository has no `gh` CLI, so use the GitHub web page. Then:

```powershell
git push origin main
```

**6. Check the public result.**

- `releases/latest` shows 0.8.0.
- Download both assets and compare them with `SHA256SUMS.txt`.
- On `main`, the README badge, links and images render in light and dark mode.
- The v0.7.0 release and its assets are unchanged.

The tag is pushed before `main` and the release exists before `main` moves, so the `main` README
never points to an asset that does not exist.

## Repository About and topics (proposal only)

These are not applied; they need the owner's approval.

- **Description:** "Twitch song requests played next in the Apple Music app on Windows. Request
  rules, a careful delivery path and album-coloured players." No Spotify mention.
- **Topics:** `twitch`, `apple-music`, `song-requests`, `windows`, `pyside6`, `streaming-tools`.
- **Website:** leave as is.
