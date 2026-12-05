# Spindle 0.7.0rc3: remediation and soak — November 25 to December 5, 2026

The RC2 soak (`2026-11-25-rc2-soak.md`) failed on two counts: memory grew while animated covers played,
and the interface stalled 100–200 ms (up to 1.5 s) on every song change. This report covers the
remediation, the soak attempts that followed, the final uninterrupted soak on commit `5ee5988`, and an
8-hour run of workload A on the same commit (section 4).

## 1. Result

**Responsiveness: passed in the final soak; one unexplained stall in the 8-hour run.** The final soak
ran its full length on a quiet machine with no minute over the 60 ms limit in either workload: worst
50 ms in workload A, 54 ms in B. RC2's worst was 1.5 s. The 8-hour run stayed within the limit for 478
of 480 minutes. The other two minutes held a 1.3-second episode (worst 434 ms) at the moment Windows
logged a monitor disconnecting, with no Spindle work measured (section 4). It is counted as a miss.

**Workload B: passed on every criterion.**

**Workload A memory: much improved, but not a clean pass on the strict limit.** Growth fell from
46 MB/h in RC2 to about 2 MB/h. Against the limit (2 MB/h and 10 MB rise after warm-up), the result
depends on the statistic used, so all four are given below and none is chosen to flatter the result.
Over 8 hours the rate roughly halved in the second four hours and the slope limit is met on all four
statistics, but the 10 MB rise limit is exceeded (11.6 MB fitted on minute means). The memory
criterion is not passed.

Everything else (threads, handles, cache, errors, set-aside recovery, idle CPU) passed. No delivery
code changed; B1–B10, Play Next, durable claims and background delivery protections are intact.

## 2. The final soak

Commit `5ee5988`, Spindle's segment-heap interpreter copy, offscreen, offline, pinned to the
performance cores (logical processors 0–15). It started at 06:48 on December 4 after the machine had
been quiet for 10 minutes and finished at 13:34 without disturbance. A system monitor recorded the
load from other processes every 5 seconds throughout: at most 1.8 cores, mostly under 1.

| | Workload A, fixed | Workload B, growing | Tracing run |
|---|---|---|---|
| Length | 240 min (15 warm-up) | 120 min (10 warm-up) | 45 min (configuration A) |
| History | held at about 300 rows (2,058 rows deleted as resolved) | 425 → 1,637 rows (1,212 added after warm-up) | held |
| Requests | 3,221 sent, 2,061 accepted, 1,305 marked played, 399 removed | 1,602 sent, 1,337 accepted, 907 played, 265 removed | |
| Song changes | 645 (a pause every 7th, a gap with no song every 11th) | 321 | |
| Window events | Listen 8, mini and micro 12, minimize and restore 15 | 4, 6, 7 | |
| Idle periods | 8 × 3 min | 4 × 3 min | |
| Set aside, retried, delivered | 16 of 16 | 8 of 8 | |

Charts: `soak-rc3/compare-A.png` and `compare-B.png` (RC3 over RC2 on the same axes),
`soak-rc3/soak-A.png`, `soak-B.png`, `soak-T.png`.

## 3. Acceptance (limits unchanged from RC1 and RC2)

| Measure | Limit | Workload A | Workload B |
|---|---|---|---|
| Private memory after warm-up | A: ≤ 2 MB/h and ≤ 10 MB rise. B: ≤ 35 KB per added request | **See below.** 2.25 MB/h on minute means (fitted rise 8.4 MB); 4.0 MB/h and +14 MB on single samples; 1.96 MB/h on minute lows; 1.57 MB/h across idle periods | **Pass.** 4.6 KB per request (9.5 KB on minute means) |
| Motion cache | B ≤ 128 MB | 54.4 MB throughout | **Pass.** highest 127.2 MB |
| Handles | no trend; within ±60 of the warm-up average | **Pass.** within 35 (528–579); slope 2 an hour | **Pass.** within 39 |
| Threads | ≤ 40 | **Pass.** at most 27 (28 with the harness's metrics thread) | **Pass.** 28 |
| UI lateness, 95th percentile | ≤ 35 ms | **Pass.** typically 14 ms, worst 23 | **Pass.** typically 15, worst 24 |
| UI lateness, maximum | ≤ 60 ms | **Pass.** worst 50 ms; no minute over 60 | **Pass.** worst 54 ms |
| CPU, one core | idle ≤ 3 %; animated ≤ 25 % | idle 0.53 %; active average 7.6 %, 95th percentile 27 %, highest minute 34 % | idle 0.46 %; average 6.8 %, 95th percentile 17 % |
| Errors | none | **Pass.** 0 exceptions, 0 unexpected Qt warnings, 0 player errors, 0 network attempts | **Pass**, the same |

**Workload A memory in detail.** With the segment heap, memory is returned whenever a cover video
stops, so a single sample a minute swings by 100 MB or more depending on whether a video is decoding at
that instant. The harness therefore also samples every 5 seconds and keeps each minute's mean, low and
high. On those:

- minute means: 2.25 MB/h, fitted rise over 3¾ hours 8.4 MB; first 30 minutes after warm-up averaged
  149.2 MB, the last 30 minutes 158.6 MB;
- minute lows (the level with no video decoding): 1.96 MB/h;
- the eight idle periods (song paused, nothing happening): 132.9, 135.3, 136.2, 149.7, 138.7, 138.6,
  139.3, 140.4 MB, a slope of 1.57 MB/h;
- single samples, as RC2 measured: 4.0 MB/h and +14 MB (138 → 152 MB, start and end are each one
  noisy sample).

The tracing run's Python object count was flat (55,570 at minute 10, 55,711 at minute 45), and RC2's
tracer had already shown Python allocations flat. What remains is a slow native rise of roughly
1.5–2 MB an hour, likely caches that keep filling (font and glyph caches, image caches, FFmpeg and Qt
internals) rather than a leak, but this soak cannot prove that it levels off. Strictly, the slope limit
is met on two statistics and missed on two; the rise limit is met on the means and missed on single
samples. **I am not calling workload A's memory criterion passed.** Section 4 reports the 8-hour run
that followed.

**CPU.** The 95th percentile and highest minutes exceed 25 % in workload A. Those minutes are when two
of its five test covers play: they are 1080 px renditions, which the soak's artwork stand-in serves
whatever size the app asks for (the real app requests a 486 px rendition for the dashboard cover).
Converting and scaling a 1080 px frame costs about five times as much. The averages are well within
the limit.

## 4. The 8-hour run of workload A (December 5)

Section 3 left one question open: whether workload A's slow memory rise levels off. To answer it,
workload A ran for 8 hours on the same code (`5ee5988`; the only later commit is this report), with the
same harness, interpreter, limits and offline stand-ins as the 4-hour run. It started at 02:12 on
December 5 after 10 quiet minutes and finished at 10:12. There was no restart, no feature was turned
off, and the stop-on-disturbance rule never triggered.

**Media.** The scratch folder holding the test media had been cleared since December 4, so the covers
and cover videos were fetched again through Apple's public artwork service, as before. Four of the five
animated covers are byte-for-byte the same renditions as in the 4-hour run. The fifth (a 3.4 MB video)
is no longer returned, so a small cover video of the same kind (3.0 MB) took its place. The run used the
fake Apple Music bridge, not the real app, so it stays comparable with the 4-hour run and leaves the
real queue alone.

| | 8-hour run | 4-hour run (section 2) |
|---|---|---|
| Requests | 6,469 sent, 4,191 accepted, 2,640 marked played, 822 removed | 3,221, 2,061, 1,305, 399 |
| Song changes | 1,295 | 645 |
| Window events | Listen 16, mini and micro 24, minimize and restore 31 | 8, 12, 15 |
| Idle periods | 16 × 3 min | 8 × 3 min |
| Set aside, retried, delivered | 32 of 32 | 16 of 16 |
| History | held at about 300 rows (4,187 deleted as resolved) | held |

Charts: `soak-rc3/level-A-8h.png` (half-hour memory levels, with the 4-hour run's lows for comparison),
`soak-rc3/soak-A-8h.png`, and `soak-rc3/compare-A-8h.png` (8-hour run over the 4-hour run).

### Memory: slowing, not yet flat

| After warm-up | Hours 0¼–4 | Hours 4–8 | Whole run | Limit |
|---|---|---|---|---|
| Minute means | 1.93 MB/h | 0.79 MB/h | 1.50 MB/h; fitted rise 11.6 MB | ≤ 2 MB/h, ≤ 10 MB |
| Minute lows (no video decoding) | 1.72 MB/h | 1.03 MB/h | 1.64 MB/h | |
| Idle periods (16) | 1.56 MB/h | 0.79 MB/h | 1.56 MB/h | |
| Single samples, as RC2 measured | | | 1.49 MB/h; 138.3 → 182.7 MB (+44.4) | |
| Windows heaps, committed | 3.1 MB/h | no rise (−1.3 MB/h) | 1.07 MB/h | |
| Private memory outside the heaps | 0.43 MB/h | 0.36 MB/h | 0.42 MB/h | |

- The 8-hour run repeats the 4-hour run closely: half-hour averages of the minute lows match within
  2.2 MB (mostly under 1 MB) over the four hours the runs share.
- The Windows heaps (where Python, Qt and FFmpeg allocate) rose about 9 MB in the first four hours, then
  stopped: their hourly averages were 108.0, 109.4, 110.9, 104.3 and 108.1 MB from hour 4 to hour 8.
- The private memory outside the heaps (direct allocations such as Python's object arenas, thread
  stacks and image buffers) rose steadily by about 0.4 MB an hour across the whole run, about 3 MB in
  all. It shows no sign of levelling off, and this run cannot say what it is.
- Hourly averages of the minute lows: 139.4, 142.6, 143.0, 145.4, 147.1, 150.3, 149.3, 151.5 MB.
- Two of the sixteen idle periods read 11–14 MB above their neighbours (hours 1¾ and 5¾). Without
  them the idle slope is 1.65 MB/h overall, 1.88 MB/h in the first half and 1.09 MB/h in the second.

**Verdict on memory.** The slope limit (2 MB/h) is now met on all four statistics over 8 hours. The
rise limit (10 MB) is not: the fitted rise on minute means is 11.6 MB, and the average of the last 30
minutes is 14.7 MB above the first 30. On single samples the rise is +44.4 MB, because the last sample
fell while a cover video was decoding. The limit is a fixed amount, not a rate, so a longer run is
harder to pass. It is applied unchanged, and **workload A's memory criterion is still not passed**. The
growth rate roughly halved in the second four hours and the heaps stopped growing, but a smaller rise
continues.

### Responsiveness: one stall when a monitor disconnected

The worst minute's 95th-percentile lateness was 24 ms (limit 35), and 478 of 480 minutes stayed under
the 60 ms maximum. The other two minutes (136 and 137) held five late ticks within 1.3 seconds, at
04:28:07–08: 384, 275, 53, 434 and 128 ms.

- **What Windows logged.** At 04:28:07.420 the kernel's device manager recorded a display as
  "surprise removed", followed by its audio endpoint at 04:28:07.637 and a run of audio-device state
  changes until 04:28:09. This is the pattern of a monitor turning off or going to sleep. At the same
  moment the system monitor recorded the run's only burst of outside activity: Explorer and several
  background apps woke at once. Outside load peaked at 1.9 cores and the performance cores were 17 %
  busy, against 2–4 % the rest of the night.
- **What Spindle was doing.** Nothing that the harness measures. No interface call over 12 ms, no frame
  handler over 12 ms, no song change and no window event happened in the window. Spindle's CPU was
  0.01 cores. Cover videos are decoded in software, so the display going away should not affect the
  decoder directly.
- **Classification.** In the earlier runs (section 7), late ticks with no Spindle work and under 4 cores
  of outside load were counted as unexplained. By the same rule, this episode is **unexplained**. It was not called external, and the
  responsiveness limit is **missed in this run** (2 minutes over 60 ms). The likely cause is Windows
  reconfiguring its displays, but that is not proven. If Qt receives display or device-change messages
  even in the offscreen setup, the time may have gone to Qt's own handling of them on the interface
  thread, which the harness does not time.
- **Why it matters.** A streamer's monitor going to sleep, being switched or being unplugged is a
  normal event. A short, deliberate test would settle it: run the offscreen app and turn a monitor
  off and on a few times. Only you can do that, because it needs the physical monitor.

### The other measures

| Measure | Limit | 8-hour run |
|---|---|---|
| Motion cache | — | 54.0 MB throughout, 5 entries |
| Handles | within ±60 of warm-up, no trend | within 39 (535–587); slope 0.5 an hour |
| Threads | ≤ 40 | at most 28 (29 with the harness's metrics thread) |
| CPU, one core | idle ≤ 3 %; animated ≤ 25 % | idle 0.41 %; active average 7.1 %, 95th percentile 21 %, highest minute 37 % |
| Errors | none | 0 exceptions, 0 unexpected Qt warnings, 0 player errors, 0 network attempts |

Handles, threads, cache and errors pass. CPU reads as in section 3: the average and the 95th percentile
are within the limit, and the minutes above 25 % are when the 1080 px test covers play.

## 5. What caused the RC2 failures, and what changed

### Memory: heap retention and fragmentation, not a leak

Measured with `HeapSummary` (allocated against committed) while songs changed every few seconds:

| Heap | Allocated | Committed | Private memory |
|---|---|---|---|
| Default heap, as RC2 shipped | flat (about 66 MB playing, 41 MB between videos) | 74 → 85 MB in 8 minutes | rising |
| Default heap with `HeapCompact` every minute | flat | still rising | rising |
| A new media player for every cover | flat | still rising | rising |
| Segment heap (RC3) | flat | follows allocated | flat |

Every displayed video frame becomes an image of a varying size, allocated and freed at video rate; the
default heap kept that memory committed and fragmented. `Spindle.exe` now asks for the segment heap in
its manifest (`tools/spindle.manifest.xml`, applied by `tools/build_candidate.py`).

Cover videos also decode on 4 FFmpeg threads instead of 16 (`av_cpu_force_count` in Qt's bundled
libavutil, before the first player is made): same frame rate and time to first frame, peak threads
41 → 28, and 20–30 MB less while a cover plays.

### Stalls: work on the interface thread, and the Python lock

Each cause was found with the harness's diagnostics, fixed, and covered by a test.

| Cause | Before | After |
|---|---|---|
| The whole application stylesheet rebuilt for each album | 95 ms per song change | only what is on screen is restyled, one page or window per pass of the event loop; Settings in parts (navigation, groups, rows) |
| Colour transitions repainted at the animation's full rate | up to 60 a second | 30 a second, final frame always drawn |
| History re-read with a new connection on every refresh | ~20 stall samples in 9 minutes | one read-only connection; answers reused until SQLite reports a change |
| Palette extraction (about 45 ms of Python on a worker) held the interpreter while the interface needed it; on Windows a waiting thread's timed wait can stretch to the 15.6 ms timer tick | 62 ms worst lateness while extracting | switch interval 0.5 ms (25 ms worst); extraction starts 300 ms after the cover arrives, so it never overlaps the song change's own work; pixels read in bulk (13 → 0.4 ms) and faster clustering (16 → 12 ms), both giving exactly the old result |
| The Settings cache label walked the cache folder on the interface thread | 12–19 ms, twice per status change | measured on the artwork worker |
| Queue changes from chat and delivery, marking requests, status lines, and Listen and compact refreshes each redrew in full | 5 redraws in a row; 151 ms for five requests marked together | one redraw per pass |
| The interface read the queue through the store's lock, which writers hold while SQLite waits for the disk (`synchronous=FULL`, kept for durable claims) | 152 ms when a disk flush was slow | the queue shown on screen is read through the read-only connection, which in WAL mode never waits for a writer; same rows, order and conversion; the store and its writes are unchanged |
| Coming back from a compact player rebuilt the dashboard's colour field during the show | 44 ms, 68 ms with a song change | the dashboard field stays current while hidden; the page is chosen in the next pass |
| Marking the playing cover as used wrote a file on the interface thread | median 3.2 ms per load | written on the artwork worker |

Animated covers stay on by default. The atmosphere, transitions and every page and window following the
album look as they did in RC2.

### Handle excursions

While a cover decodes, FFmpeg's decoder threads hold handles; when a cover pauses (idle periods) they
exit and handles drop by about 50. RC2's "75 from the warm-up average" was video starting and stopping.
RC3 judges the band on active minutes against the active warm-up and reports idle minutes beside it;
across all minutes the largest deviation in the final run was still 36.

## 6. How the soak got here

Five extended attempts before the final run. Each failing attempt was stopped once workload A had a
minute over 60 ms (continuing would only have measured a build about to change), the cause was found
from the harness's own records and fixed with a test, and the full suite rerun.

| Attempt | Commit | Stopped at | Worst | Cause | Fix |
|---|---|---|---|---|---|
| 1 | `3d09279` | A min 47 | 70 ms | queue redraw sharing the interpreter with palette extraction | extraction starts after the song change settles (`e053a5e`) |
| 2 | `e053a5e` | A min 18 | 75 ms | Settings restyled in one 25–35 ms block during a song change | restyling in parts, one per pass (`6389717`) |
| 3 | `6389717` | A min 45 | 151 ms | five requests marked played, each redrawing the queue | coalesced redraws (`00d93cf`) |
| 4 | `00d93cf` | A min 41 | 139 ms | a queue read waiting on a slow disk flush under the store's lock | read-only queue reads (`5b76fb2`) |
| 5 | `5b76fb2` | B min 74 | 116 ms | another session's headless-browser render at up to 28 cores (see section 7); one genuine stall returning from the mini player | `5ee5988` |
| Disturbed | `5ee5988` | A min 31 | 175 ms | the same render, 20–29 cores | stopped by the supervisor |
| **Final** | **`5ee5988`** | **complete** | **50 ms** | | |

Attempt 5 still yielded a complete four-hour workload A: memory 1.4 MB/h on single samples, 2.5 MB/h on
minute means, 16 of 16 set-asides delivered, no errors.

## 7. External load during testing

From 14:44 on November 25, another Claude Code session on this PC ran a Playwright script rendering
pages in headless Chrome with software WebGL, using up to 28 of the 32 logical processors in bursts.
On December 4, another session's Tonearm soak harness (`gamesim.exe`, about 2.5 cores) delayed the start
by two hours. Neither was touched, as you asked.

From then on, a system monitor recorded every 5 seconds the load on the performance and efficiency
cores, Spindle's own CPU and the busiest other processes, on the same clock as the soak's late ticks.
Each tick over 60 ms was classified by stated rules, not case by case:

- **Spindle work** — an interface call over 12 ms in the 400 ms before the tick, under 4 cores of
  outside load;
- **Spindle work under external load** — the same, with 4 or more cores of outside load (the calls ran
  2–6 times slower than usual);
- **external scheduling delay** — no Spindle work in the window, outside load present;
- **unexplained** — neither.

In attempt 5 and the disturbed run together there were 38 ticks over 60 ms after warm-up:

- 23 Spindle work under external load;
- 5 external scheduling delays;
- 5 Spindle work: two queue redraws and the compact-player return, all three addressed since, and two
  with no monitor sample (minute 31 of attempt 5 at 14:49, during the render by the hand-collected
  evidence, and one in the disturbed run);
- 5 unexplained: three in the render's first minutes before the monitor started, two under 4 cores of
  outside load.

None of these runs counts toward acceptance; the final run had no ticks over 60 ms at all.

The final run waited for 10 quiet minutes (other processes under 4 cores together and none above 1.5)
and would have stopped itself if heavy load returned for 2 minutes. It did not return.

## 8. Changes to the soak harness

| Change | Why |
|---|---|
| Qt's real event loop; song changes and chat handled on background threads, as in the app | RC2 did both on the interface thread, counting them as interface stalls |
| Metrics on a separate thread; memory tracing only in the separate tracing run | measurement no longer stalls the thread being measured |
| Memory sampled every 5 seconds, with minute means, lows and highs | single samples swing by 100 MB with the segment heap |
| Idle periods (3 minutes every 30) | the idle CPU criterion had nothing to measure in RC2 |
| Set-aside watcher treats a request mid-attempt as in progress | RC2's watcher missed 7 of 16 set-aside cycles |
| Offline catalog matches the longest title beginning the query | "Soak Song 1" matched "Soak Song 12" |
| Superseded media opens and real player errors counted separately | Qt logs "Immediate exit requested" when a newer cover replaces one still opening; it is not an error (0 player errors in every run) |
| App threads recorded apart from the harness's measuring threads; thread names recorded at 38 or more | the metrics thread is not the app's |
| The harness's own polling and counting use read-only connections | it must not add lock waits the app does not have |
| Light attribution in acceptance runs: harness actions, interface calls over 12 ms, full garbage collections and late ticks, with timestamps | a failing minute explains itself; each record is a list append |
| Diagnostics for short runs only: `--stalls`, `--dispatch`, `--timing` | used to find the causes in section 5 |
| `soak_report.py --compare` | RC2-against-RC3 charts |

Known small distortion: the once-a-minute `HeapSummary` call briefly locks the heap (about 2 ms on
150 MB).

## 9. Regression tests

The full suite passes on `5ee5988`: **629 passed**, up from 599 at RC2. The 30 new tests are in
`tests/test_rc3_artwork_ui.py`, each written to fail first. They cover:

- album colours and transitions;
- the history connection and read-only queue reads;
- interpreter sharing and extraction timing;
- exact pixel and cluster equivalence;
- the cache label;
- coalesced redraws;
- compact-player returns;
- FFmpeg's core count;
- the segment-heap manifest.

One existing shell test now lets the event loop run once before checking the queue view, because
redraws happen in the next pass. The B1–B10, Play Next, durable-claim, set-aside, focus-protection
and background-delivery tests pass unchanged.

## 10. The release candidate

- **Executable:** `releases\builds\Spindle-v0.7.0-rc3-candidate\Spindle.exe` (196 MB folder),
  built from `5ee5988` with `tools/build_candidate.py`. `READ ME FIRST.txt` and `NOTICE.md` are
  beside it.
- **Version resource:** FileVersion `0.7.0rc3`, ProductVersion `0.7.0rc3 (release candidate, not
  published)`.
- **Manifest:** the segment heap (`<heapType>SegmentHeap</heapType>`).
- **Frozen check:** a console build with the same packaging and manifest:
  - built the window offscreen;
  - loaded the wordmark font;
  - decoded an animated cover in software;
  - ran on the segment heap with a 0.5 ms switch interval and FFmpeg planning for 4 cores;
  - reported version 0.7.0rc3.

  A first run of the check crashed; the cause was the check script's own heap read, a missing
  return type, not Spindle.
- **Not touched:** RC1, RC2, the installed `releases\builds\Spindle`, and your data. Spindle.exe
  itself was not launched, because it would start live Twitch and Apple Music services.

## 11. Remaining limitations

1. **Workload A memory** rises about 1.5–2 MB an hour over the first four hours and about 1 MB an hour
   over the next four (sections 3 and 4). The heaps level off after about four hours. A rise of about
   0.4 MB an hour outside the heaps continues and is unidentified. The 10 MB rise limit is exceeded over
   8 hours.
2. **A stall when a monitor disconnects.** One 1.3-second episode (worst 434 ms) in the 8-hour run
   coincided with Windows logging a display as removed, with no Spindle work measured (section 4). It
   has not been reproduced; a monitor off-and-on test would settle whether Spindle is affected.
3. **Frame conversion on the interface thread.** Each displayed cover frame is converted and scaled on
   the interface thread; for 1080 px videos this is the largest remaining interface load and the main
   source of high-CPU minutes. Moving it off the thread needs care: Qt's media threads calling into
   Python deadlocked in one diagnostic.
4. **The soak's artwork stand-in** ignores the rendition size the app asks for (1080 px covers where the
   app would fetch 486 px), so its CPU figures overstate production. RC2 used the same stand-in.
5. **Offscreen software rendering** stands in for the GPU path; GPU memory was not measured. Windows'
   media session and UI Automation delivery are faked.
6. **Tooltips** keep the neutral colours set at start-up; the rest of the interface follows the album.
7. **The tracing run** was too short for its 30-minute snapshot comparison; it gave object counts
   only (flat).
8. **One stray network request from a diagnostic.** While profiling, one of my probes let the thumbnail
   lookup reach Apple's public catalog with made-up track IDs (nothing personal). Probes since block
   the network; the soak always did.
9. **Results are from this PC**: Intel Core i9-14900F, RTX 4070 Ti SUPER, Windows 11, PySide6 6.12.0.

## 12. Files

- Code and tests: commits `f35f762` through `5ee5988` on `redesign/resonance` (local; nothing pushed,
  merged or tagged).
- Tools: `tools/soak_run.py`, `soak_ui.py`, `soak_report.py`, `build_candidate.py`,
  `segment_heap_python.py`, `spindle.manifest.xml`.
- Raw samples, summaries and the system-load log for every attempt are kept outside the repository with
  the session's scratch files; test data folders were deleted after each workload.
- 8-hour run charts: `soak-rc3/level-A-8h.png`, `soak-A-8h.png`, `compare-A-8h.png`.
