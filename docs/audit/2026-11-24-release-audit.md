# Spindle release audit and final polish — November 24, 2026

Candidate: Spindle 0.7.0rc1 ("Resonance"), branch `redesign/resonance`.
Build identifier, executable path and commit are listed in section 9.

## 1. Verdict

**Conditional.** The interface, animated-artwork pipeline and packaging pass every automated
check and the measurements show no unbounded growth and a large CPU reduction. Three
conditions stand between this candidate and a release:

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
  one, the dashboard shows the static form and Listen animates at 12 fps.
- **Modes:** Off, Static, Subtle, Cinematic (dashboard default) and Fluid (Listen default),
  separately for the dashboard and Listen. Reduced motion stops all motion. Compact players
  are always static. Saved "rich" upgrades to Cinematic; explicit choices are kept.
- **Readability:** grain replaced by invisible dithering; soft local scrims behind text sized
  to keep 4.5:1 for secondary text and 7:1 for primary text over the brightest field colour;
  a discreet glow behind the cover instead of a halo.
- **Listen:** the side-by-side layout is unchanged and default; a centered layout is
  available in Settings. Controls fade after 3 s and never while focused or hovered.
- **Mini player:** symbol with the wordmark, title about 15 % larger, album line when
  known, next request on the same surface, status strip.
- **Micro player:** larger, higher-contrast secondary text, compact elapsed/total time, and a
  status strip with distinct shapes and tooltips for Twitch, delivery, requests waiting and
  requests needing a look. Playback buttons were not added: Spindle has no supported playback
  control path, and none was invented.

## 6. Performance: baseline against this candidate

PERF_TABLES

## 7. Automated tests

TEST_RESULTS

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

BUILD_INFO

## 10. Deferred and remaining

- **Release blockers:** B1 and B2 above (backend, your decision), and the native checks in
  section 8.
- **Non-blocking:** B3–B11; region-specific catalogs (lookups use the US storefront);
  colour-managed video (Qt renders BT.709 video as sRGB, which matches Apple Music closely
  but is not a full colour-management pipeline); visible-window GPU and frame-pacing
  measurements, which need your PC.
