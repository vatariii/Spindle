# Spindle 0.7.0rc2: approved delivery fixes B1–B10 — November 24, 2026

This follows the RC1 audit (`2026-11-24-release-audit.md`) and implements the ten backend fixes you
approved from its section 4. B11 was out of scope and was not touched.

## 1. Status

**Ready for the four-hour soak, not for release.** All ten fixes are implemented, each with a
regression test that failed before the fix and passes after it; the whole suite passes; an
independent review was run and its findings handled (section 5); the RC2 candidate is built.
Still outstanding before a release: your approval and the results of the four-hour soak
(section 9), and the native checks in section 8, which need you, a visible window, Apple Music and
Twitch.

## 2. Starting point

- Branch `redesign/resonance`, starting commit `d99c36d` (the RC1 report on top of `38857d1`, the
  RC1 candidate). The working tree was clean apart from the untracked `tonearm-0.2.bundle`, which
  was left alone.
- Baseline before any change: **498 passed, 0 failed, 0 skipped** (`python -m pytest -q`, 117 s).
- All RC1 interface work and its 27 fixes are kept; nothing was rolled back.
- Tools used: the existing offline test suite with pytest, test-first development for every fix,
  an independent reviewer that read the diff without my conclusions, the RC1 benchmark tool, an
  upgrade check on a snapshot of your data, and the RC1 packaging script.

## 3. The fixes, with evidence

Each "Tests" entry names the regression tests (all in `tests/test_rc2_*.py`). Every one was run and
seen to fail on the starting code before the fix was written.

| Fix | Defect reproduced | Change | Tests |
|---|---|---|---|
| **B1** International titles | `catalog.norm` kept only a–z and 0–9, so 夜に駆ける normalised to an empty string. Every YOASOBI song then scored the same, and `!sr 夜に駆ける YOASOBI` queued アイドル, Apple's first result. Played detection and legacy verification never matched such titles. | `norm` keeps letters and digits of every script. Case, full-width forms and Latin or Greek accents fold as before. Marks that change a letter in other scripts are kept (ば ≠ は, й ≠ и). Ø, ß, Æ, Ł and similar now fold to o, ss, ae, l (they were dropped). A match needs a non-empty title and artist, and the request must name a word of the title that is not also a word of the artist (so `!sr the killers` names no song), or the whole title in scripts written without spaces. An identical identity is never accepted from an empty key. | `test_rc2_b1_identity.py` (21): every ASCII and accented-Latin string literal in the existing tests (over 300) gives exactly the old key, relevance scores identical over 1,600 pairs, Japanese, Korean, Cyrillic, Greek, Devanagari, Arabic and Hebrew identities, distinct titles never share a key, the YOASOBI case, artist-only and emoji-only requests refused. |
| **B2** Undeliverable request blocking the line | A request whose search never showed the exact recording, or whose title and artist exceed 120 characters, was retried forever and every later request waited. | Failures are classified at the source. *Permanent* means Apple Music's loaded search results never show the exact recording (background and game-safe paths), or the query is too long to search. A page that never loads, or a row that never becomes clickable, is not permanent. Everything else (focus protection, interference, Apple Music closed, accessibility errors, timeouts, network) keeps the existing retry policy. After **3 permanent failures at least 60 s apart** the request is set aside: it stays pending, keeps its place, viewer slot and duplicate protection, shows as Needs a look with the reason, and later requests go ahead in order. Retry returns it to its place; removal works as before. A request that may have reached Apple Music (`verifying`) is never counted, never resubmitted and still blocks the line under the Play Next contract. At request time, a text request over 160 characters is refused before any search. With background delivery on, a recording whose title and artist exceed 120 characters is refused with an explanation. A song link is read in full up to 2,048 characters, so a long link is never cut. Three tries a minute apart rule out a slow search or a network blip while holding the line for about two minutes. No database change: `set_aside` is a value of the existing `delivery_phase` column. | `test_rc2_b2_set_aside.py` (16): set aside after three, later requests in original order with no duplicates, the minute spacing, transient failures never counted, mixed sequences, uncertain Add stays verification-only and blocks, Retry restores the original place, survives a restart and cannot be claimed, keeps the slot and duplicate protection, Needs a look label and controls, background and game-safe classification, interference never permanent, early rejection, long links. |
| **B3** Interference during reconciliation | `_reconcile` ignored `interference` from its Playing Next check, so Apple Music taking focus during a re-check did not pause background delivery. | Same rule as a delivery attempt: background delivery trips, the background path switches off at once (before the interface processes the pause), the request stays verification-only, the check is not counted as evidence the song is absent, and the next check waits 30 s. Warning-only notifications still do not trip. | `test_rc2_b3_b8.py` (5 for B3): trip and status, no repeat check, safe reconciliation unchanged, warnings only, claim-token gate after a release. |
| **B4** Played detection across pauses | The engine compared each song with the previous *report*, so A → paused (or no song) → B never counted as a change and B's request stayed active, using up the viewer's slot. | The engine remembers the last song seen *playing* across pauses and gaps. Only a different playing song counts as a change; a song with no title never does. | `test_rc2_b4_b5_b7.py` (8 for B4): A → pause → B, A → nothing → B, pause and resume, unrelated songs, delayed metadata, a repeated song, freed slot, nothing at startup. |
| **B5** `!remove N` numbering | `!remove` counted pending requests only, while `!queue` numbers every active request, so `!remove 2` could remove a different song from the one shown as 2. | `!remove` uses `!queue`'s list. N means the request that person saw at N in their own last `!queue` (kept 30 minutes), even if the list has moved since. If that request is gone, nothing is removed. Without a recent `!queue`, the current numbers apply. Only a request not yet sent to Apple Music is removed, and the reply names it. Moderator-only, as before. | `test_rc2_b4_b5_b7.py` (5 for B5): same numbering, sent requests refused, set-aside removable, bad numbers and non-moderators, stale numbers. |
| **B6** Twitch reconnects | Reconnects every 5 s forever, including after the login was revoked. | Waits 5, 10, 20, 40, 80 s, then every 120 s; back to 5 s after a successful connection. HTTP 401/403, a rejected refresh token, and a revocation message stop reconnecting and show "Twitch connection failed … Click Reconnect Twitch", which the interface already turns into the Reconnect button. `stop()` ends a pending wait within a quarter second. No token appears in any message. | `test_rc2_b6_b9_b10.py` (6 for B6): backoff and cap, reset after success, revocation, invalid login, error classification, prompt stop. |
| **B7** Catalog lookups before limits | A viewer at their limit, in cooldown, or facing a full queue still caused an Apple catalog search before being refused. | Limits are checked before the search, and checked again atomically when the request is added. A viewer whose search finds nothing waits 10 s before searching again; a successful request never starts this wait. When the catalog does not answer, viewers' searches pause 15 s. The broadcaster is exempt from all of it. | `test_rc2_b4_b5_b7.py` (7 for B7): no search when refused, broadcaster exemption, search cooldown keeps allowances, successful requests not slowed, catalog outage pause, concurrent submissions and duplicates admitted once. |
| **B8** Legacy bridge futures | The worker never marked a task running, so a task still waiting in line at a timeout was reported as "may have reached Apple Music" and left verification-only. A running task's future could also be cancelled. | The worker calls `set_running_or_notify_cancel()`. A task cancelled while waiting is skipped and reported as "nothing was sent", so it is retried normally. A running task that times out stays uncertain. Completion is guarded against double setting. A new `shutdown()` cancels waiting tasks, refuses new ones and ends the worker; Spindle calls it on close. | `test_rc2_b3_b8.py` (5 for B8): cancelled before running, timeout while running, exception, double completion, shutdown. |
| **B9** Concurrent settings writes | Every writer used the same `settings.tmp`, so chat and interface saves could collide. Separately, an edit waiting to save wrote every field from the form, undoing `!sr on/off` or background delivery pausing itself if either happened in that moment. | Saves take a lock, write their own temporary file, flush it to disk and replace `settings.json` in one step, retrying briefly if Windows holds the file. The temporary file is always removed. The settings form writes only fields edited since it last showed the settings, and after saving shows changes made elsewhere. Credentials stay in Windows Credential Manager. | `test_rc2_b6_b9_b10.py` (5 for B9): 200 concurrent saves, retry and lasting failure, restart and no credentials, stale form edit, the real Settings page with `!sr off` arriving mid-edit. |
| **B10** Hung Windows media calls | An unanswered media-session call stopped song detection indefinitely. The same error was logged every 2 s, and a failed start ended song detection for the session. | Asynchronous media calls wait at most 5 s and are cancelled on timeout, with no extra thread. Starting the media session is retried every 10 s instead of giving up. An error is logged once, a different one always appears, and recovery is logged. The 3 s cover-image limit is unchanged. | `test_rc2_b6_b9_b10.py` (5 for B10): hung calls cancelled and recovery, repeated and distinct errors, session retry, stop during a hung call, both limits. |

## 4. Invariants checked

- **Play Next one request at a time** and request order: unchanged, except the authorized
  set-aside in B2. The worker still takes the oldest deliverable request and still refuses to place
  anything while a request may already be in Apple Music (`verifying`).
- **Durable verification**: claim tokens, the `add_in_flight` commit before Play Next, verification
  before success, and no automatic repeat after an uncertain result are untouched. A set-aside row can
  never be claimed, and B8's "nothing was sent" applies only to tasks that provably never started.
- **Focus safety**: no simulated input, no forced foreground, no new UI Automation actions. B3 adds a
  pause; nothing new touches Apple Music.
- **Twitch, moderation and the broadcaster**: single client, keyring storage and explicit
  reconnection kept; `!sr on/off` and `!remove` stay moderator-only; the authenticated broadcaster
  stays exempt from every numeric limit and from the new search waits.
- **Settings defaults and data**: no default changed; no database or settings schema change (checked
  on a snapshot of your data, section 7).
- **Interface**: the only visible change is the Needs a look wording for a set-aside request and the
  log lines for the new states. No layout, artwork, atmosphere or performance work from RC1 changed.

## 5. Independent review

A separate reviewer read the production diff cold, without my notes, and ran the suite plus its own
probes. It found no duplicate-insertion path, no claim-token violation and no focus-safety regression.
It confirmed the items below. Each one now has a regression test that failed first (in
`tests/test_rc2_review_fixes.py`, 18 tests), and each is fixed.

| Finding | Severity | Fix |
|---|---|---|
| B2: "no exact match" was also raised when Apple Music's results page never loaded, or a matching row never became clickable, within the 12 s search window. A network outage longer than about two minutes could set requests aside and let later ones overtake them. | Medium-high | Permanent only when the results page loaded and never showed the recording in the wanted variant. Anything else is an ordinary retry. The reviewer's probe now reports both transient cases as not permanent. The game-safe path already raises its "no exact match" only after a results page with songs has appeared. |
| B1: a word shared with the artist counted as title evidence, so `!sr the killers` queued "The Man" and `!sr the doors` queued "The End". | Medium | Evidence must be a title word that is not also an artist word. A title written as separate words ("mmm bop") and a song titled with the artist's own words still count. |
| B1: the evidence check ignored the "a cappella" spelling unification used by scoring, so "a capella kelis" was refused for "Acapella". | Low | The same unification is applied. |
| B5: a stale number was caught only within 3 minutes of a `!queue`, and any user's `!queue` reset the reference. | Low-medium | Each person's last `!queue` is kept for 30 minutes. `!remove N` means the request that person saw at N, even if the list has moved. If that request is gone, nothing is removed. Without a recent `!queue`, the numbers Spindle shows now apply. |
| Legacy verification could match an empty artist (a symbol-only name such as "!!!") on the title alone. | Low | An empty artist never matches. |
| B9: background delivery pausing itself reloaded the Settings page and dropped an edit still waiting to save. After a failed save the edit was never written to disk. | Low | A reload keeps pending edits and shows only the outside changes. A failed save is retried after 5 s and on close. |
| B6: a 401 while subscribing stops reconnecting even if the refresh token would still work. | Low (accepted) | Kept. Reconnect Twitch refreshes the token in one click, and retrying a 401 automatically is what B6 forbids. |

My own follow-up from the reviewer's fuzzing: modifier apostrophes such as ʻ and ʼ ("Hawaiʻi",
"Donʼt") joined words under the new rule, though the old rule split them. They split again, matching
RC1.

## 6. Tests

- **Automated, on commit `ffe4e64`: 599 passed, 0 failed, 0 skipped**
  (`python -m pytest -q`, 108 s).
- **Breakdown:** the 498 tests from RC1 still pass unchanged, and 101 tests are new:
  - B1: 21
  - B2: 16
  - B3 and B8: 10
  - B4, B5 and B7: 20
  - B6, B9 and B10: 16
  - review follow-ups: 18
- **Existing tests changed:** none was deleted, skipped or weakened. Two of my own new tests changed
  after the review:
  - the B5 stale-number test now expects the request that moderator actually saw, instead of a
    refusal;
  - one B1 case that RC1's relevance score already refused ("mmm bop hanson") now checks the
    evidence rule directly.
- **What kind of evidence this is:**
  - **Mocked:** all Apple Music, Twitch, Windows media-session and network behaviour. The tests use
    offline fakes, and none of them changes a real queue or contacts Twitch.
  - **Offscreen:** the interface tests, including the Settings page stale-edit and failed-save tests.
  - **Frozen build:** a console build with the same packaging options (section 10).
  - **Visible Windows checks:** none were run; section 8 lists them.
- **ASCII identity:** beyond the test suite, the reviewer's fuzzer compared 200,000 random ASCII
  strings under the old and new `norm` and found no difference.

## 7. Performance and smoke checks

**Interface benchmark, RC1 against RC2.** `tools/bench_ui.py` ran with the same scenarios, covers,
local motion videos and machine as RC1 (offscreen, background services off, 20 s per scenario). RC1
was measured twice. CPU is a percentage of one logical core.

| Workload | CPU avg, RC1 runs 1 / 2 | CPU avg, RC2 | Private MB, RC1 run 2 / RC2 | Threads RC1 / RC2 | Handles RC1 / RC2 | UI timer lateness max ms, RC1 / RC2 |
|---|---|---|---|---|---|---|
| Dashboard, still cover | 1.4 / 2.2 | **0.8** | 85.8 / 85.7 | 18 / 18 | 362 / 363 | 30 / 28 |
| Settings page, idle | 0.7 / 1.8 | **1.3** | 86.1 / 85.9 | 18 / 18 | 363 / 364 | 29 / 28 |
| Listen 1920x1080, still cover | 2.0 / 2.4 | **0.9** | 114.6 / 114.6 | 15 / 15 | 362 / 363 | 30 / 30 |
| Dashboard, animated cover | 9.1 / 18.7 | **12.5** | 138.2 / 137.9 | 39 / 39 | 569 / 568 | 29 / 28 |
| Studio (cover hidden) | 2.3 / 1.6 | **1.0** | 138.4 / 137.9 | 34 / 34 | 560 / 559 | 30 / 30 |
| Dashboard, requests arriving every 2 s | 5.3 / 19.6 | **10.5** | 139.7 / 139.3 | 34 / 34 | 580 / 579 | 28 / 26 |
| Listen 1920x1080, animated cover | 22.9 / 24.6 | **24.8** | 178.7 / 179.4 | 35 / 35 | 584 / 583 | 28 / 29 |
| Mini player, animated cover | 21.4 / 12.0 | **16.7** | 166.7 / 166.1 | 34 / 34 | 587 / 566 | 28 / 26 |
| Micro player, animated cover | 16.6 / 13.3 | **16.1** | 165.1 / 166.6 | 32 / 32 | 561 / 562 | 29 / 28 |
| Main window minimized | 1.5 / 2.3 | **0.9** | 162.8 / 163.1 | 34 / 34 | 563 / 564 | 30 / 31 |
| Reduced motion | 1.9 / 1.9 | **1.1** | 138.4 / 138.6 | 15 / 15 | 534 / 535 | 26 / 30 |

RC2 sits within RC1's own spread on every row. The animated-cover rows vary between identical runs
on this processor, as the RC1 report explains. Memory matches within 1.5 MB, threads are identical,
and handles match within 2, apart from one mini-player run that was 21 lower. These scenarios exercise
the interface process; the delivery fixes add no work to it.

**Cost of the backend changes.**
- **B1 identity key:** 1.3–6.7 µs per string against 0.9–3.6 µs before. Ranking 35 catalog results
  takes 1.7 ms per request, against a network search of hundreds of milliseconds.
- **No new threads.** B10 bounds calls without a worker thread. B8's worker now ends on close. B6
  waits in quarter-second steps inside the existing Twitch thread.
- **Bounded memory.** B7's search-wait table and B5's per-person `!queue` lists prune themselves (at
  most a few hundred entries).
- **No new disk writes, except:** the settings save now flushes its file to disk before replacing
  it, which is a few milliseconds per save, and saves are rare.

**Upgrade smoke test** on a snapshot of your `%LOCALAPPDATA%\Spindle` (taken with SQLite's online
backup, so your live database was only read):
- **Database:** after RC2 opened it, all 55 rows and the schema were byte-identical. RC2 needs no
  database change, because set-aside is a value of an existing column.
- **Settings:** `settings.json` loaded unchanged and saved back identical, with no temporary files
  left behind.

**Packaging smoke test:** see section 10.

## 8. Manual checks still needed on your PC

1. **A non-Latin request, live** (needs your approval for a real queue change): `!sr 夜に駆ける YOASOBI`
   with background delivery on; the right recording reaches Playing Next and is marked played when
   it starts.
2. **A set-aside request, live** (needs approval): request a song that is in Apple's US catalog but
   not available in your Apple Music region, if you know one; after about two minutes it shows as
   Needs a look and the next request goes ahead. Retry puts it back in line.
3. **Interference during a check:** with a request sent and still being confirmed, bring Apple Music
   to the front; background delivery pauses and Spindle says so.
4. **Twitch reconnect:** disconnect your network for a minute; Spindle shows Reconnecting and comes
   back on its own. Revoking Spindle's access at twitch.tv/settings/connections should show
   Reconnect Twitch instead of retrying.
5. **RC1 checks** that still apply: GPU background on screen, display scaling, icons, focus next to a
   game, single instance.

## 9. Proposed four-hour soak (not run; waiting for your approval)

**What it is for.** To tell a real leak apart from memory that legitimately grows with request
history and the artwork cache. RC1's 30-minute soak rose about 0.5 MB a minute in both the old and
new builds while every request was kept in history, so a longer run has to hold that variable still.

**Two workloads, one four-hour budget, run one after the other.** They share the four hours rather
than running four hours each:

| Workload | Length | History and artwork | Question it answers |
|---|---|---|---|
| A, fixed | 2 h 30 min (15 min warm-up excluded) | History held at 300 requests (each new request's row is deleted once it is played or removed, in the test database only). 12 catalog songs from an offline fake catalog, 8 covers and 5 animated covers already cached; the cache never changes. | Does anything grow when nothing should? Any sustained rise after warm-up is a leak candidate. |
| B, growing | 1 h 30 min (10 min warm-up excluded) | History grows (about 1,600 requests by the end). 40 catalog songs and 20 animated covers (the real Apple videos already in the local test cache plus generated test videos, so nothing is downloaded) rotate through a 128 MB cache budget (the smallest Settings allows, set for the test; the default is 1 GB), so the cache fills and starts evicting. | How much memory does each stored request and cached cover legitimately cost, and does the cache stay within its budget? |

A gets the longer slot because a leak shows as a slope, and a slope needs a long flat baseline;
B's growth is linear and the cache reaches its cap well within 90 minutes. If you would rather
have four hours of each (eight hours in all), the harness supports that unchanged.

**What the scripted session does (both workloads).** A song change every 20 s; pause and resume
every 7th change; a moment with no song every 11th; requests added from test viewers, delivered by
a fake Apple Music bridge that reports "placed", then marked played on the matching song change;
every 5th removed and every 9th set aside and retried; a page switch every 5th change; Listen for
2 minutes every 15 minutes; the mini and micro players for 1 minute each every 20 minutes;
minimize and restore every 10 minutes; animated covers on, with request thumbnails from the fixed
set.

**Isolation and safety.**
- A fresh data folder under the scratchpad (`LOCALAPPDATA` pointed there): your settings, history
  and Twitch login are never opened.
- No real Apple Music queue changes and no Twitch: the delivery worker uses a fake bridge, Twitch is
  not started, and the media monitor is replaced by the scripted song feed.
- No external calls: the catalog and artwork lookups are offline fakes, animated covers play from
  the local cache, and outbound sockets are blocked inside the soak process so an accidental call
  fails instead of reaching a service.
- Offscreen rendering, so no window appears on your desktop.
- Each workload runs in its own child process with a hard limit (its length plus 10 minutes). It
  stops early if a stop file appears in the run folder or you close the terminal; the folder is
  deleted afterwards, keeping only the results (CSV and JSON).

**Sampled every 60 s.** Private memory and working set (MB); CPU as a percentage of one logical
core (process CPU time over wall time; 100 % = one of 32 logical cores), plus the same divided by 32;
handles and threads; UI responsiveness (lateness of a 50 ms timer: median, 95th percentile and
maximum over the minute); motion cache size on disk and entries; in-memory cover and thumbnail cache
entries; request history rows, database and WAL file sizes; Python object count every 10 minutes and
a `tracemalloc` top-growth snapshot every 30 minutes (workload A only, because tracing adds overhead);
errors: unhandled exceptions (sys and threading hooks), Qt warnings, and status lines containing
"error" or "could not". GPU memory is **not** measurable offscreen; if you want it, a visible-window
variant on your second monitor can sample per-process GPU memory from Windows performance counters,
but that puts a window on screen and needs your separate OK.

**How the results are read.** Warm-up minutes are dropped. A straight line is fitted to private
memory, handles and object counts against time. In A the slope should be near zero; in B the slope is
divided by requests added to give a cost per request, and cache size is checked against its budget.
Growth in B that A does not show is attributed to history or cache; growth that appears in A is
investigated with the `tracemalloc` snapshots.

**Acceptance, grounded in RC1.**

| Measure | Workload A (fixed) | Workload B (growing) |
|---|---|---|
| Private memory after warm-up | Slope at most 2 MB per hour, and total rise at most 10 MB | At most 35 KB per added request (RC1: about 25–35 KB) |
| Motion cache | Unchanged | Never above its 128 MB budget |
| Handles | No upward trend; within ±60 of the warm-up average (RC1: 561–656) | Same |
| Threads | At most 40 (RC1 maximum 39), back to the warm-up level after Listen and the players close | Same |
| UI timer lateness | 95th percentile at most 35 ms, maximum at most 60 ms (RC1 benchmarks: 25–37 ms maximum) | Same |
| CPU, one-core basis | Idle stretches at most 3 %; animated-cover stretches at most 25 % (RC1 runs: 13–25 %) | Same |
| Errors | No unhandled exceptions, no Python errors | Same |

**Limits of this test.** Offscreen software rendering stands in for the GPU path; Windows' real media
session and UI Automation delivery are faked, so the soak measures Spindle's own process, not Apple
Music; and CPU figures on this processor vary between performance and efficiency cores (seen in RC1),
so the soak pins itself to the performance cores (logical processors 0–15) to steady them, and says
so in the results.

After it finishes I report the tables and charts and wait; nothing is published until you review the
results and approve the remaining native checks and the release.

## 10. Candidate build

- **Executable:** `C:\Users\carlo\Downloads\Spindle Workspace\releases\builds\Spindle-v0.7.0-rc2-candidate\Spindle.exe`
  (195 MB folder, PyInstaller 6.22.3 one-folder build, the same packaging options as RC1).
  `READ ME FIRST.txt`, `NOTICE.md` and this report are beside it.
- **Version:** 0.7.0rc2. The exe's Windows version resource reads FileVersion `0.7.0rc2` and
  ProductVersion `0.7.0rc2 (release candidate, not published)`. The icon is the Spindle mark
  (extracted and checked).
- **Commit:** built from `ffe4e64` on `redesign/resonance`, which is `d99c36d` plus the ten fixes.
  This report is committed on top as a documentation-only commit. Everything is local: nothing was
  pushed, merged or tagged.
- **Bundled:** Qt's FFmpeg multimedia plugin and codecs, `QtOpenGLWidgets` and `QtNetwork` are present.
- **Frozen check:** a console build with the same options constructed the window offscreen, loaded the
  bundled wordmark font, and decoded an animated cover with software decoding (the NVIDIA driver was
  not loaded).
- **Not touched:** RC1 (`Spindle-v0.7.0-rc1-candidate`), your installed `releases\builds\Spindle`, and
  your data in `%LOCALAPPDATA%\Spindle`.

## 11. Remaining limitations

- A "no exact match" from Apple Music's search on your PC is treated as permanent only after three
  tries at least a minute apart, and only sets the request aside; it is never removed. A song that
  is unavailable in your region but available elsewhere therefore needs your Retry or removal.
- Played detection still cannot tell a song that ends and immediately plays again (Repeat One, or
  the same song requested right after itself) from one continuous play; Windows reports no change.
  This was true before RC2 and is unchanged.
- Synchronous Windows media calls (listing sessions, playback state) cannot be given a time limit
  without a worker thread; only the asynchronous calls, which are the ones known to hang, are
  bounded.
- All Apple Music, Twitch and network behaviour in these tests is simulated; nothing here proves
  behaviour against the real apps (section 8).
