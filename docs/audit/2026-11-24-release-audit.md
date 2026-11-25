# Spindle release audit and final polish — November 24, 2026

Candidate: Spindle 0.7.0rc1 ("Resonance"), branch `redesign/resonance`.
Build identifier, executable path and commit are listed in section 9.

## 1. Verdict

**Conditional.** The interface, animated-artwork pipeline and packaging pass every automated
check. Idle CPU on the dashboard, in Listen and minimized fell from 38–55 % of one core to about
2 %, and a 30-minute soak shows no thread or handle growth and the same slow memory rise as
the previous build. Three conditions stand between this candidate and a release:

1. **Your decision on the delivery-backend fixes in section 4.** Two of them are high-severity
   defects in code this audit was not authorised to change on its own (non-Latin titles can
   queue the wrong song; one undeliverable request blocks every request behind it). The
   patches are written and isolated, but not applied.
2. **The native checks in section 8** that need you, a visible window, Apple Music and Twitch:
   on-screen GPU composition, display scaling on your monitors, taskbar/tray/Alt+Tab icons,
   focus behaviour next to a game, and one real delivery round trip.
3. **Licensing (unchanged from before):** the motion code is an independent implementation of
   Tonearm's documented method, credited in `NOTICE.md`; Spindle itself still has no licence
   file, which is your call before any public release.

## 2. Scope and method

- **Code review:** three independent reviewers read the interface layer, the artwork/network
  pipeline and the delivery backend without seeing each other's conclusions. Every finding
  below was re-checked in the code, and most were reproduced with an offline test.
- **Dynamic testing:** offscreen rendering of every view (no window was ever shown on your
  desktop), a 30-minute soak per build, per-view CPU/timer/repaint profiling, failure-mode
  tests against a fake CDN and fake artwork service, an upgrade test on a copy of your real
  data, and a frozen-executable check.
- **Tools:** the existing test suite, Python's dev mode with resource warnings, the
  benchmark and recording tools added in `tools/` (`bench_ui.py`, `record_ui.py`,
  `render_ui.py`, `measure_ui.py`), ffmpeg for recordings. No new runtime dependency.
- **Not done, by your rules:** no live Apple Music queue changes, no live Twitch actions, no
  game, no synthetic input, nothing published or pushed, your installed build untouched.

## 3. Findings fixed in this candidate

Severity is the reviewer's rating after re-checking. "Test" names the regression test.

| # | Sev. | Area | Defect and consequence | Fix | Test |
|---|---|---|---|---|---|
| 1 | High | Command field | Choosing an action from the command list with Enter ran it twice; "Connect Twitch" started two chat sessions (every command answered twice) | One run per activation; Connect refuses while a client is starting or running | `test_picking_a_command_with_enter_runs_it_once`, `test_connect_twitch_never_starts_a_second_client` |
| 2 | High | Request covers | Painting the list triggered iTunes lookups; when rate-limited or offline this looped (1,314 requests in 3 s in the probe), and a 403 marked every cover missing for 6 hours | Lookups only when the queue changes, a 10-minute rest after any failure, misses recorded only after a valid answer | `test_row_covers_rest_after_a_rate_limit…` |
| 3 | High | Up next list | Entry animations for rows never painted never ended, so the list repainted at 60 fps forever, including while minimized (this dominated the baseline CPU figures in section 6) | Effects expire on time, are pruned with their request, and stop when minimized | `test_up_next_animations_end_even_for_rows_never_painted` |
| 4 | High | Studio inspector | When a request changed state the inspector kept the old one: a request already in Apple Music could still say "hasn't been sent there yet" | The inspector refreshes on every change | `test_the_inspector_follows_a_state_change…` |
| 5 | High | Motion cache | A download cut short by the server was saved as complete and replayed from the index | Length checks (Content-Length, every byte range), an MP4/TS structure check, and a cover that fails to play is discarded and fetched again | `test_a_download_cut_short_is_never_kept`, `test_byte_ranges_must_all_be_present` |
| 6 | High | Edition matching | A different recording shared a cover: "1989 (Taylor's Version)" matched "1989"; Live, Remix, Instrumental likewise | Only packaging words (Deluxe, Remastered, Anniversary…) may stand in for the base title | `test_a_different_recording_never_shares_a_cover` |
| 7 | Med-high | Covers | About 1 in 200 song changes showed the previous album's cover (cache keyed by a reused memory address) | Keyed by image identity, two entries | `test_cover_cache_never_confuses_two_images` |
| 8 | Med-high | Launcher | Two copies of Spindle could run: two chat sessions and two delivery workers on one database | A second launch brings the first forward and exits | `test_a_second_launch_defers…` |
| 9 | Medium | Settings page | No setting on the page ever saved (the edit signal failed silently), and leaving the page discarded changes | Changes save shortly after editing and when leaving or closing | `test_a_settings_change_survives…` and two more |
| 10 | Medium | Downloads | No overall deadline: a slow trickle kept a lookup alive indefinitely and stalled later songs | 90 s deadline, minimum speed, cancel checked on every read | `test_cancel_is_noticed_between_reads` |
| 11 | Medium | Artwork service trust | The third-party service could point at any Apple-hosted video | Only Apple motion-artwork playlists (`*.itunes.apple.com/….m3u8`) | `test_the_service_may_only_name_apple_motion_playlists` |
| 12 | Medium | Resolver | An unexpected error could stop animated covers for the session | The worker survives any error | `test_resolver_survives_an_unexpected_error` |
| 13 | Medium | Artwork session | A song that briefly disappeared never got its motion back; same-album loops restarted on featured-artist credits | Re-request on return; continuity by lead artist | covered by session tests |
| 14 | Medium | Previews | Listen/mini/micro could call a request that needs a look "next" | Only a request that will really play next | `test_previews_never_call_a_blocked_request_next` |
| 15 | Medium | Twitch connect | Clicking Connect right after typing a Client ID used the old one | The edit is saved first | `test_connect_saves_a_client_id_typed…` |
| 16 | Medium | Rendering | The dashboard cover kept decoding and repainting under a full-screen Listen window | Suppressed while covered | `test_a_covered_dashboard_cover_stops_drawing` |
| 17 | Medium | Lifetime | Deleted mini/micro windows left live connections (errors on every motion change) | Covers detach before deletion | `test_deleted_compact_windows_leave_no_listeners` |
| 18 | Medium | Stylesheet | Rebuilt on every album change even when hidden (about 0.1 s of UI stall each time) | Only when the look changes and a window is visible | — |
| 19 | Low-med | Memory | Whole downloads held twice in RAM; Listen's full-screen images kept after closing; 300 px request covers kept for 36–96 px rows | Streamed to disk; released on close; stored at display size | — |
| 20 | Low | Safety | Viewer names and chat could render as HTML | Plain text everywhere, escaping in rich text | — |
| 21 | Low | Housekeeping | Menus and dialogs never freed; mini/micro could reopen off screen after a monitor change; cache housekeeping could evict the playing video; budget only applied after a download | All fixed | `test_the_playing_cover_is_never_evicted` |
| 22 | Low | Privacy wording | The notice didn't mention the iTunes fallback or request covers | Notice and Settings text updated | — |
| 23 | Low | Video decoding | GPU decoding loaded the GPU driver for cover-sized video (about +70 MB, +22 threads) | Software decoding by default (an explicit setting still wins) | `test_covers_decode_in_software…` |
| 24 | Low | Mini and micro players | A long artist line was clipped mid-letter and pushed the requester's name out of view (found in the long-title screenshots) | Artist shortened with an ellipsis; the requester keeps up to 60 % of the line | `test_compact_bylines_fit_and_keep_the_requester_visible` |
| 25 | Low | Now playing | The cover-image read added for the redesign ran inside the song-detection loop with no time limit, so a stalled Windows call could have held up song changes | 3 s limit on that read only; song detection itself is unchanged | `test_a_stalled_cover_read_never_holds_up_song_detection` |
| 26 | Medium | Listen title | In a windowed Listen smaller than full HD, a two-line title overflowed its box and its first line was cut off (seen in a 1280 × 720 recording): the title only shrank to fit the width | The Listen title also fits its height; a title too long even at the smallest size ends in an ellipsis with the full title as a tooltip | `test_listen_titles_fit_their_box_in_smaller_windows` |
| 27 | Low-med | Listen layout | At 1280 × 720 the centered layout ran the progress line off the bottom edge; at the 900 × 560 minimum Up next covered the progress times and a long artist was clipped mid-letter | The centered column sizes the cover to fit and follows the title's real height; artist and album end in an ellipsis; Up next steps aside when there is no room for it | `test_listen_keeps_everything_inside_and_apart_at_every_size` |

## 4. Delivery-backend fixes held for your approval

The safety system stopped me editing the delivery files (`auto_queue.py`, `commands.py`,
`catalog.py`, `settings.py`, `apple_media.py`), in line with your rule to isolate delivery
changes. Each item was verified in the code. None changes ordering, Play Next, verification or
duplicate prevention for ordinary requests.

| # | Sev. | Defect (verified) | Proposed fix |
|---|---|---|---|
| B1 | High | `catalog.norm` keeps only `a–z0–9`, so a Japanese, Korean, Cyrillic or Greek title normalises to an empty string: `!sr 夜に駆ける YOASOBI` can queue a different song, and legacy verification never matches such titles | Keep letters of every script (`[^\W_]+`); ASCII output is byte-for-byte unchanged, to be proven by a test over the existing corpus |
| B2 | High | One request that can never be delivered (title + artist over 120 characters, or not in the US catalog) is retried forever and blocks every request behind it | After N failures with a permanent reason, set it aside as "needs a look" (like quarantine) and continue with the next; reject over-long requests at `!sr` time. **This changes delivery behaviour and needs your decision.** |
| B3 | High | `_reconcile` ignores Apple Music taking focus during a re-check, breaking the "pause background delivery if Apple Music takes focus" rule | One line: trip background delivery on interference, as attempts already do |
| B4 | Med-high | Played detection forgets the last song across a pause or a moment with no song, so A → paused → B never marks B played; such rows count against limits | Remember the last song that was playing |
| B5 | Medium | `!remove N` indexes a different list from the one `!queue` numbers | Use the same list |
| B6 | Medium | Twitch reconnects every 5 s forever, even when the login was revoked | Back off to 2 minutes; treat revocation and invalid tokens as "reconnect needed" |
| B7 | Medium | A catalog search runs before any limit check: one viewer can trigger many iTunes calls | Check limits first; short per-viewer attempt cooldown |
| B8 | Medium | Legacy bridge futures are never marked running (can misreport "may have reached Apple Music") | `set_running_or_notify_cancel()` and guarded results |
| B9 | Low-med | Settings saved from chat and the window can collide on one temp file | A lock and a temp file per writer (the window now retries once meanwhile) |
| B10 | Low | A hung Windows media call can freeze now-playing; the same error repeats every 2 s | 5 s timeout; report each distinct error once |
| B11 | Low | Legacy crash recovery quarantines unsent requests; duplicates keyed on track ID only; check records push out failure records; process can linger after closing | Described in the reviewer notes; low priority |

Clean areas confirmed: parameterised SQL, additive migrations, UTC timestamps, one guarded
SQLite connection in WAL mode, the UIA2 claim-token gate, bounded Twitch dedupe, tokens only in
the keyring.

## 5. Visual polish delivered

- **Living atmosphere.** Each album gives 4–6 perceptual (OKLab) colours, keeping distinct
  minority hues (Wicked's rose, 143's pinks and blues) and merging near-duplicates; grey covers
  keep their own tones. The colours drift as independent soft fields on 37–89 s periods.
  On a GPU the field is drawn on its own OpenGL layer, so nothing above it repaints; without
  one, every surface shows the field in its still form (section 6 explains why).
- **Modes:** Off, Static, Subtle, Cinematic (dashboard default) and Fluid (Listen default),
  separately for the dashboard and Listen. Reduced motion stops all motion. Compact players
  are always static. Saved "rich" upgrades to Cinematic; explicit choices are kept.
- **Readability:** grain replaced by invisible dithering; soft local scrims behind text sized
  to keep 4.5:1 for secondary text and 7:1 for primary text over the brightest field colour;
  a discreet glow behind the cover instead of a halo.
- **Listen:** the side-by-side layout is unchanged and default; a centered layout is
  available in Settings. Controls fade after 3 s and never while focused or hovered. Both
  layouts hold together from full screen down to the 900 × 560 minimum window.
- **Mini player:** symbol with the wordmark, title about 15 % larger, album line when
  known, next request on the same surface, status strip.
- **Micro player:** larger, higher-contrast secondary text, compact elapsed/total time, and a
  status strip with distinct shapes and tooltips for Twitch, delivery, requests waiting and
  requests needing a look. Playback buttons were not added: Spindle has no supported playback
  control path, and none was invented.

## 6. Performance: baseline against this candidate

**Environment.** Intel Core i9-14900F (32 logical cores), 32 GB RAM, NVIDIA GeForce RTX 4070 Ti
SUPER (driver 610.62), Windows 11 Home 10.0.26300, Python 3.12.10, PySide6 6.12.0. Apple Music,
OBS and games were not part of any measurement: background services were not started and the
benchmark measures Spindle's interface process alone.

**Method.** `tools/bench_ui.py` ran the same scenarios against an untouched copy of the
pre-audit source (the baseline) and against the candidate: same window size (1440 × 900, Listen
1920 × 1080), same covers, same real Apple motion videos played from a local cache, same queue
(10 waiting requests), 4 s warm-up then 20 s sampled once per second. CPU is the process's own CPU
time as a percentage of one core (100 % = one full core of 32). Rendering was offscreen
(software raster, no GPU), which is a proxy for a visible window, not a substitute. The baseline
was measured once. The candidate was measured twice: run 1 on `fb13276`, run 2 on the final
commit `38857d1`; nothing measured here changed between the two.

| Workload | CPU avg: baseline | CPU avg: candidate, run 1 / run 2 | CPU p95: baseline / run 2 | Private MB avg: baseline / run 2 | Threads | UI timer lateness max ms: baseline / run 2 |
|---|---|---|---|---|---|---|
| Dashboard, still cover | 55.4 | **1.4 / 2.2** | 67.1 / 3.1 | 78.6 / 85.8 | 18 / 18 | 27 / 30 |
| Settings page, idle | 2.8 | **0.7 / 1.8** | 6.3 / 4.7 | 78.6 / 86.1 | 18 / 18 | 29 / 29 |
| Listen 1920x1080, still cover | 50.4 | **2.0 / 2.4** | 66.1 / 4.7 | 101.1 / 114.6 | 15 / 15 | 32 / 30 |
| Dashboard, animated cover | 71.2 | **9.1 / 18.7** | 92.3 / 31.2 | 131.9 / 138.2 | 39 / 39 | 26 / 29 |
| Studio (cover hidden, decoder paused) | 2.9 | **2.3 / 1.6** | 4.7 / 4.7 | 132.4 / 138.4 | 34 / 34 | 29 / 30 |
| Dashboard, requests arriving every 2 s | 68.2 | **5.3 / 19.6** | 87.3 / 26.5 | 134.9 / 139.7 | 34 / 34 | 37 / 28 |
| Listen 1920x1080, animated cover | 81.6 | **22.9 / 24.6** | 104.4 / 32.8 | 166.2 / 178.7 | 35 / 35 | 29 / 28 |
| Mini player, animated cover | 18.0 | **21.4 / 12.0** | 20.4 / 28.2 | 168.8 / 166.7 | 34 / 34 | 31 / 28 |
| Micro player, animated cover | 18.4 | **16.6 / 13.3** | 26.5 / 21.9 | 169.4 / 165.1 | 32 / 32 | 28 / 29 |
| Main window minimized | 37.8 | **1.5 / 2.3** | 48.1 / 4.7 | 165.8 / 162.8 | 34 / 34 | 27 / 30 |
| Reduced motion (still cover) | 42.3 | **1.9 / 1.9** | 57.7 / 4.7 | 113.6 / 138.4 | 15 / 15 | 25 / 26 |

**Reading the table.**
- The baseline's high idle figures (55 % on the dashboard, 38 % minimized, 42 % with reduced
  motion) were finding 3: the Up next list repainted at 60 fps forever once some rows had never
  been painted. With that fixed, idle Spindle uses about 1–2.5 % of one core, even minimized.
- With an animated cover the remaining CPU is mostly the video decoder. These rows varied
  between the two identical candidate runs (dashboard 9 and 19 %, mini 21 and 12 %) although
  the cover played at a steady 24 fps in both. Idle rows agreed within about one point. The
  likely cause is this processor's mix of performance and efficiency cores: the same decoding
  costs more CPU time when Windows schedules it on efficiency cores. Taking the higher run, the
  dashboard and Listen with an animated cover fell from 68–82 % to 19–25 % of one core in this
  offscreen proxy; the mini and micro players cost about what they did before (12–21 % against
  18 %), since there the decoder was always most of the cost. Smart quality decodes the 360 px
  rendition for the micro and mini players and 1080 px for Listen.
- Private memory is 5–25 MB higher in the main window and Listen, from the atmosphere's cached
  overlay (one full-size image per visible window), and slightly lower in the mini and micro
  players and when minimized. It does not grow over time beyond what the soak below shows.
- UI responsiveness is unchanged: a 50 ms timer fires within 26–30 ms of its due time at worst in
  both candidate runs (25–37 ms in the baseline). Animated covers play at their native 24 fps in
  all three runs.

**The moving atmosphere on the GPU** (not measurable offscreen). Measured headlessly on this PC:
computing the drifting colour field costs 2.1 % of one core at 30 fps, independent of window size.
Computing plus drawing on the GPU plus reading every frame back to memory costs 9.1 % at
1920 × 1080 and 18 % at 2880 × 1620. The real on-screen path never reads frames back, so Fluid
in Listen should cost a few percent of one core, and Cinematic on the dashboard (15 fps) about
half that. This is an estimate until checked in Task Manager on your PC (section 8). Without a
GPU, every atmosphere is shown still, because software motion measured about half a core in a
1080p Listen window.

**Earlier measurement (same session):** software video decoding instead of GPU decoding saved
69 MB private memory and 22 threads with an animated cover playing, at the same CPU within noise.

**30-minute soak.** The same scripted session ran for 30 minutes against each build: a song
change every few seconds (about 660 songs, alternating covers and pauses), requests added and
removed every second song, a page switch every fifth, Listen opened every 30th and the mini and
micro players every 45th. Private memory, threads and handles were sampled once a minute. The
candidate soak ran on `fb13276`; fixes 24–27 only change layout and add one time limit, and
keep nothing between song changes, so they cannot change these figures.

| Soak minute | Baseline private MB / threads / handles | Candidate private MB / threads / handles |
|---|---|---|
| 0 | 117.3 / 39 / 575 | 123.1 / 39 / 568 |
| 5 | 144.6 / 34 / 593 | 160.6 / 34 / 656 |
| 10 | 154.5 / 34 / 585 | 165.6 / 35 / 638 |
| 15 | 160.9 / 34 / 591 | 171.5 / 33 / 630 |
| 20 | 164.0 / 34 / 587 | 174.5 / 32 / 627 |
| 25 | 167.3 / 32 / 587 | 176.4 / 32 / 624 |
| 30 | 169.4 / 32 / 584 | 180.1 / 32 / 621 |

- **Memory** rose fastest in the first five minutes in both builds (caches filling: covers,
  fonts, the atmosphere overlays), then more slowly: about 0.7 MB a minute from minute 10 to 20
  and 0.5 MB a minute in the last ten, while the script kept adding requests to the database.
  The slope is the same in both builds, which points to the growing request history rather than
  anything the redesign added. After the first few minutes the candidate sits about 10 MB
  higher, the overlay cache from the table above. A soak of several hours on your PC would show
  where the growth levels off.
- **Threads** stayed within 13–39 in both builds and ended at 32 in both. **Handles** moved
  between 561 and 656 without a trend (621 at the end, against 568 at the start).
- The candidate's full soak output (including error output) has no Python errors or warnings,
  only FFmpeg's stream summary each time a cover video opens. The baseline soak recorded only
  the samples.

## 7. Automated tests

- **Automated:** 498 passed, 0 failed, 0 skipped (`python -m pytest -q`, 124 s, on the
  candidate commit). The suite had 333 tests before the redesign; 165 are new, covering the interface, the artwork pipeline (fake
  CDN and fake artwork service, no network), atmosphere modes, the GPU layer (rendered headlessly
  on the real GPU in a separate process), upgrades of saved preferences, and every fix in
  section 3. No existing test was removed or weakened.
- **Frozen executable:** a console build with the same packaging options constructed the window
  offscreen, loaded the bundled wordmark font, and decoded an animated cover with software
  decoding (the NVIDIA driver was not loaded).
- **Upgrade:** the candidate code opened a copy of your real `%LOCALAPPDATA%\Spindle` data
  (55 history rows): the database rows and schema were byte-for-byte identical afterwards,
  `settings.json` was unchanged, and saved appearance "rich" became Cinematic with your other
  choices kept.
- **Clean install:** every benchmark, render and test run started from an empty data folder
  (first-launch notice, defaults). Uninstalling is deleting the folder; your data in
  `%LOCALAPPDATA%\Spindle` is not removed by that, by design.
- **Mocked, not native:** all Apple Music, Twitch and network behaviour in the automated tests
  is simulated. No real queue insertion was made in this audit.

**Validation matrix.**

| Area | How it was checked | Result |
|---|---|---|
| Every view (dashboard, Studio, Activity, Stats, Settings, Listen, mini, micro) | Offscreen renders with six real covers plus bright, low-contrast, neutral, empty and first-launch cases | Pass |
| Display scaling 100, 125, 150 and 200 % | Offscreen renders at each scale | Pass offscreen; on your monitors in section 8 |
| Listen from 900 × 560 to 1920 × 1080, both layouts | Automated test at five sizes, renders at three | Pass after fixes 26 and 27 |
| Long titles, artists and albums | Automated tests, renders of the mini, micro and Listen views | Pass after fixes 24, 26 and 27 |
| Atmosphere modes, reduced motion, hidden, minimized and covered windows | Automated tests | Pass |
| Moving atmosphere on the GPU | Rendered headlessly on your GPU in a separate process | Pass; on-screen composition in section 8 |
| No GPU available | Automated test | Still atmosphere, as designed |
| Animated artwork: lookup, quality tiers, cache, cut-short downloads, rate limits, offline | Fake CDN and fake artwork service | Pass |
| Upgrade from 0.6 data, clean install | Copy of your real data; empty data folder | Pass |
| Frozen executable | Console build with the same packaging | Pass |
| Single instance | Automated test | Pass; on your PC in section 8 |
| Focus and foreground | Code scan for activation and input APIs; mini and micro never take focus | Pass; next to a game in section 8 |
| Memory and handle growth | 30-minute soak per build | See section 6 |
| Live delivery round trip, live Twitch | Not run: needs your approval | Pending |

## 8. Manual checks on your PC (need you, a visible window, Apple Music or Twitch)

1. Close any running Spindle. Start `Spindle.exe` from the candidate folder.
2. **GPU layer:** open Listen with Fluid; the background drifts slowly and the cover and text
   stay crisp; Task Manager shows Spindle's CPU at a few percent and GPU 3D low.
3. **Scaling:** check 100, 125, 150 % (and 200 % if available) on your monitors: no clipped
   text in the dashboard, Studio, Settings, mini and micro.
4. **Focus:** with a game or another window in front, let a request arrive and a song change;
   Spindle and its mini/micro players must not come to the front. Pin the mini player and
   click into another app: it stays visible but never takes focus.
5. **Icons:** the Spindle mark appears in the taskbar, tray, Alt+Tab and File Explorer.
6. **Single instance:** start `Spindle.exe` a second time: the running window comes forward
   and no second copy starts.
7. **Delivery round trip (needs your approval to run):** one chat request with background
   delivery on, watched in Studio through "Placed with Play Next and confirmed" to "Played".
8. **Animated covers:** an album with motion (SOS, eternal sunshine, Daydream, Wicked, 143)
   fades in after its still cover; pausing freezes it; minimizing stops decoding.

## 9. Candidate build

- **Executable:** `C:\Users\carlo\Downloads\Spindle Workspace\releases\builds\Spindle-v0.7.0-rc1-candidate\Spindle.exe`
  (195 MB folder, PyInstaller 6.22.3, one-folder build). `READ ME FIRST.txt` is beside it.
- **Version:** 0.7.0rc1. **Commit:** `38857d1` on `redesign/resonance` (local only; not pushed,
  merged or tagged). It is `fb13276` plus fixes 24–27 from section 3; this report
  is committed separately on top.
- **Bundled media and GPU support verified:** Qt's FFmpeg multimedia plugin and codecs,
  `QtOpenGLWidgets` and `QtNetwork` (single-instance guard). The exe carries the Spindle mark as
  its icon (extracted and checked).
- **Screenshots and recordings:** `screenshots` and `recordings` beside the executable, and
  `docs/design/resonance/screens` and `recordings` in the repository (both git-ignored; they use
  real album covers for review only).

## 10. Deferred and remaining

- **Release blockers:** B1 and B2 above (backend, your decision), and the native checks in
  section 8.
- **Non-blocking:** B3–B11; region-specific catalogs (lookups use the US storefront);
  colour-managed video (Qt renders BT.709 video as sRGB, which matches Apple Music closely
  but is not a full colour-management pipeline); visible-window GPU and frame-pacing
  measurements, which need your PC; a soak of several hours to confirm where memory levels
  off as the request history grows.

## 11. Scope review of the final diff

Compared with the last build you approved (`997e7b8`, 0.6.0 alpha):

- **Delivery backend untouched.** `auto_queue.py`, `commands.py`, `catalog.py`,
  `settings.py`, `queue_store.py`, `native_queue.py`, `twitch.py`, `models.py` and
  `diagnostics.py` have no changes. Background delivery, Play Next one at a time, verification,
  retries, duplicate prevention, matching, moderation, limits, broadcaster privileges and the
  Twitch connection behave exactly as before, with the same defaults.
- **`apple_media.py`** gains an optional, presentation-only reader for playback position and
  the cover image (fix 25 bounds it in time). What the engine receives about the current song
  is unchanged, and an error in the new reader is swallowed so it cannot disturb song
  detection.
- **`ui.py` and `spindle/gui/`** carry the redesign. Every request action from the previous
  window is still present and calls the same handler. Tests drive each action from Up next, the
  Studio table and the inspector and check that it reaches the original handler; others check
  that the interface never writes to the request database, never uses window-activation or
  input APIs, and that the artwork code never imports the Twitch or delivery modules.
- **New code** is the artwork pipeline (`spindle/motion/`), tools in `tools/`, tests and
  fixtures, brand assets, and documentation. `requirements.txt` is unchanged: no new runtime
  dependency (the multimedia, OpenGL and network modules are part of PySide6).
- **Outbound data.** The artwork service receives artist and album names and Apple catalog
  album IDs only. Apple's iTunes Search API receives album and artist names, catalog album IDs
  and, for request covers, catalog song IDs. Neither receives a Twitch identity, requester name,
  history, credentials or Apple tokens. No analytics or telemetry were added.
- **Not added:** playback controls, monetization, licensing checks, accounts or payment code.
- **Repository hygiene.** Logs, real album covers, screenshots and recordings are git-ignored.
  `tonearm-0.2.bundle` in the working folder was left untracked and untouched.
