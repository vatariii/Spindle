# Stage 4: integration, practical validation and optimization

Development branch only (`feature/spotify-foundation`). Nothing here is released, tagged or merged.

* The app does not support Spotify. Normal source launches and packaged builds use Apple Music
  only, with the same windows and commands as 0.7.0.
* Everything that shows another provider runs in the developer-only preview, with a disposable
  profile, a simulated provider, invented songs and scripted chat.
* Real Spotify transport stays in `experiments/spotify_personal/`, outside the app and outside the
  packaging. It is not connected to Twitch, chat, OBS, overlays, recording or audio capture.
* **Live Spotify qualification: PASSED on 13 December 2026, after one harness fix**
  ([LIVE_QUALIFICATION.md](LIVE_QUALIFICATION.md)). It was a private personal test in the separate
  harness only. It does not authorize Spotify in Spindle (section 16).

Baseline: Stage 3 at `e1edbd5`. Retrieval date for every policy source: **7 December 2026**.

> **Stage 5 update (15 December 2026).** This report describes Stage 4 as it stood. Stage 5 (the
> v0.8.0rc1 release candidate, commit `d0dae89`) fixed five review findings, replaced the restore
> procedure in section 4, changed how an uncertain Apple Music add is handled (section 5) and ran
> the release gates in section 16. Current status:
> [`docs/release-v0.8.0/QUALIFICATION.md`](../release-v0.8.0/QUALIFICATION.md).

Contents:

1. Summary
2. Review findings, with evidence
3. Additional risk checks
4. Schema v2: migration, restore and downgrade
5. Apple Music behaviour changes
6. The developer preview
7. Screenshots
8. Tests
9. Performance, efficiency and security
10. Packaging isolation
11. Private Spotify checklist (passed, see LIVE_QUALIFICATION.md)
12. Policy recheck and inquiry draft
13. What was tested, simulated, reported, pending or unauthorized
14. Choices made without explicit direction
15. Known limitations
16. Release gates and proposed decision
17. Reproduction commands

## 1. Summary

Stage 4 closes the six Stage 3 review findings and the four additional risk checks in one pass:

| # | Finding | Result |
| --- | --- | --- |
| 1 | `user_version` left at 1 after Stage 3 added columns | Explicit schema **v2**. Upgrades 0.7.0, both historical v1 layouts and v2 in place, with a verified backup, and refuses newer versions |
| 2 | Expiry ignored persisted playback evidence | The expiry sweep reads stored evidence, runs for every provider and never needs a fresh read |
| 3 | Repeated plays of the same track were indistinguishable | Two-read occurrence model using progress, elapsed time, duration and repeat mode. It records "ambiguous" instead of guessing |
| 4 | A failing presentation listener could leave a switch half-done | Listeners are isolated and reported. Failures before the commit roll back. Stale notifications stop. `rebind()` recovers |
| 5 | Apple-only diagnostics shown for other providers | Provider-aware diagnostics (section 6) |
| 6 | No accessible way back from Mini and Micro | Keyboard and screen-reader recovery (section 6) |
| R1 | Attempt-token ABA between manual check and retry | A check result is stored only against the attempt that asked for it |
| R2 | Concurrent admissions across processes | Admission and insert happen in one `BEGIN IMMEDIATE` transaction |
| R3 | Pause propagation from reads and the token endpoint | 429 on any read pauses the provider session; in the harness, one pause object serves sign-in and API calls |
| R4 | Same-provider session replacement | A reconnect is never blocked and keeps any pause the provider asked for |

Performance matches Stage 3 when both run back to back on the same machine (section 9). The
offline suite passed (section 8). A scratch Windows candidate was built and checked for
exclusions (section 10). CI was **not run** for this commit (section 8).

## 2. Review findings, with evidence

Tests for findings 1 to 4 and the risk checks are in `tests/test_stage4_engine.py`. UI tests for
findings 5 and 6 are in `tests/test_stage4_ui.py`.

### Finding 1. Schema v2

`spindle/queue_store.py` now has `SCHEMA_VERSION = 2`. The store recognises four starting points:

| Starting point | How it is recognised | What happens |
| --- | --- | --- |
| 0.7.0 (`user_version` 0) | No provider columns | v0 → v1 → v2, with a `pre-v0` backup first |
| Stage 2 v1 | `user_version` 1, no `checks` / `claim_owner` columns | Missing columns added, then v2, with a `pre-v1` backup |
| Stage 3 v1 | `user_version` 1, with `checks` and `claim_owner` | Already has the columns. Stamped v2 after verification, with a `pre-v1` backup |
| v2 | `user_version` 2 | Nothing to do: no backup, no write |
| v3 or later | `user_version` > 2 | Refused, unchanged: "made by a newer Spindle" |

Each upgrade:

* runs inside one `BEGIN IMMEDIATE` transaction, so no other connection can write between the
  backup and the change;
* makes the backup through a separate read-only connection and SQLite's backup API, then checks
  the backup's integrity and row count before changing anything;
* checks the row count again after the statements and rolls back if it changed;
* is idempotent: opening an upgraded file again makes no backup and no write.

Evidence (all in `tests/test_stage4_engine.py`): `test_every_historical_layout_upgrades_to_v2_with_every_value_kept[0.7.0|stage2-v1|stage3-v1]`,
which builds a real database with the exact store code of each earlier version
(`tests/legacy_dev08/`) and compares every column of every row after the upgrade.
Also `test_the_stage3_claim_and_check_state_still_works_after_the_upgrade`, `test_upgrading_twice_is_a_no_op_with_one_backup`,
`test_a_failed_v2_upgrade_from_stage3_rolls_back_to_v1_untouched`, `test_an_upgrade_that_would_lose_a_row_is_rolled_back` and
`test_a_future_v3_database_is_refused`.

### Finding 2. Expiry uses persisted evidence

Before, the six-hour expiry for accepted requests depended on the worker's in-memory record of what
it had seen playing. A restart, a paused provider, a failed read or a provider that was never read
lost that record. The request was then reported as "never seen playing" even when matching playback
had been stored.

Now `AutoQueueWorker._sweep_accepted()`:

* runs at most once a minute, for **every** provider, before the provider-specific branch;
* reads `store.accepted()`, meaning all rows that are queued, accepted and unresolved, whatever
  their provider;
* decides from the evidence stored on each row:

| Stored evidence | Status after 6 h | History reason |
| --- | --- | --- |
| `matching_track_playing` | `observed_retired` | A matching track was seen playing, but Spindle stopped tracking it before playback moved on. It cannot tell whether it was this copy |
| `same_track_ambiguous` | `expired_unobserved` | Spindle could not tell a new play from a seek or replay |
| none | `expired_unobserved` | Accepted by the provider but never seen playing |

The six-hour default is kept. It covers a long stream with a deep queue. A shorter window would
retire requests that are still waiting their turn, and a longer one would keep the live list
cluttered after a crash. The trade-off is documented next to the constant in `auto_queue.py`.

Evidence: `test_persisted_matching_evidence_survives_a_restart_whatever_the_provider_is_doing[paused|unreachable|signed_out|never_read]`,
`test_an_accepted_request_of_a_held_provider_still_expires_with_its_evidence`, `test_unseen_requests_still_expire_as_unobserved`,
`test_the_six_hour_default_is_kept`.

### Finding 3. Repeated plays of the same track

`spindle/providers/occurrence.py` compares two playback reads of the same track. It uses only the
reads the worker already makes, and adds no provider calls. With a tolerance of 3 s:

| Reads | Result |
| --- | --- |
| Paused at both reads, same position | continuing |
| The gap is as long as the track (or longer) | **ambiguous**: any position fits more than one story |
| Progress moved with the time that passed | continuing |
| Progress jumped further than time allows | seek |
| Position went back, the earlier read was near the end, and the new position fits the time since | **restarted** (a new occurrence), or **ambiguous** if repeat-one is on |
| Position went back otherwise | seek |
| Progress or duration missing | unknown |

How the worker uses it:

* A track that is already playing when a request for it is accepted never counts as that request's
  playback. The acceptance evidence stores `playing_same: true`, and evidence needs a restart or a
  change of track.
* `restarted` records matching evidence with `occurrence: restart`.
* `ambiguous` records `same_track_ambiguous` once, and expiry then says so (finding 2).
* `seek`, `continuing` and `unknown` record nothing.

The worker never invents an occurrence and never promises exact attribution: "matching track
observed playing" remains the strongest claim.

Evidence: `test_occurrence_classification`, `test_a_new_play_of_a_track_already_playing_is_matching_evidence`, `test_a_seek_back_in_the_same_play_is_not_an_occurrence`,
`test_a_replay_under_repeat_one_is_recorded_as_ambiguous_and_expires_as_unobserved`, `test_the_same_track_without_progress_is_never_attributed`,
`test_a_track_that_started_after_acceptance_counts_on_the_first_read_after_a_restart`,
`test_a_track_already_playing_at_acceptance_does_not_count_on_the_first_read`, `test_watching_playback_makes_no_extra_calls`.

### Finding 4. Coherent provider switches

`spindle/providers/runtime.py`:

* **Order.** One transition lock. Then the engine's intake lock, then the delivery attempt lock
  (0.5 s; refused as "busy" if a delivery is in flight). Then the summary is recomputed and
  checked. Then the engine and the worker are switched. If the worker fails, the engine is
  switched back and the error is raised. Nothing is visible to listeners until both have switched.
* **Listeners.** Each listener is called separately. A listener that raises is logged by name and
  exception type only (never its message, which could contain a song or account), and listed in
  `SwitchSummary.listener_failures`. The UI shows that some parts of the window may be out of date,
  and offers `rebind()`, which notifies every listener again.
* **Stale notifications.** Each switch increments a generation. A notification loop stops as soon
  as a newer switch has happened, so an old switch cannot repaint over a new one.

Evidence: `test_a_listener_that_fails_after_the_commit_is_isolated_and_reported`,
`test_a_failure_before_the_commit_changes_nothing`, `test_a_worker_that_cannot_take_the_session_puts_the_engine_back`,
`test_a_stale_notification_stops_when_a_newer_switch_commits`, `test_two_switches_from_two_threads_never_interleave`.

### Finding 5. Provider-aware diagnostics

New module: `spindle/gui/provider_health.py`. Wiring: `SpindleWindow._apply_provider_diagnostics()`.

* **Apple Music active (every normal run):** nothing changes. The Inspect Apple Music buttons in
  Studio, Activity and Settings, the palette command and Save diagnostics work exactly as before.
  The provider panels are never built.
* **Another provider active (preview only):**
  * the Inspect Apple Music buttons and the palette command are hidden, and a settings search
    does not bring them back;
  * Save diagnostics refuses with a log line that points to the new panel;
  * a diagnostics panel takes their place, showing connection, whether Spindle can deliver now
    (and why not), placement ("Accepted" is not proof), when each kind of call last worked, device
    state, any wait, the last problem as a plain phrase, and one remedy line;
  * the panel is built only from `AutoQueueWorker.health()`, which uses calls Spindle already
    made. It never polls the provider and never shows device, song or account names.
* **Wording that assumed Apple Music** now follows the active provider. Activity's "Tonight so far"
  and the Stats page no longer say "confirmed in Apple Music" for another provider's requests. Only
  Apple Music can confirm a placement, so the number is labelled as earlier Apple Music
  confirmations.
* Switching back to Apple Music restores everything.

Evidence: `test_apple_diagnostics_give_way_to_provider_diagnostics_and_come_back`,
`test_provider_diagnostics_say_what_to_do[...]` (six states),
`test_tonight_and_stats_wording_follow_the_active_provider`,
`test_a_normal_window_shows_no_preview_or_other_provider`. Images 03 and 04.

### Finding 6. Recovery from Mini and Micro

* **Attention pill.** Mini and Micro show a small count pill only while a request needs the owner
  (needs a look, or being checked). It has a tooltip and a spoken name such as "2 requests need you
  (1 needs a look, 1 being checked). Open the recovery menu". Held requests are not counted: they
  only wait for their provider. Otherwise the players keep their minimal layout.
* **Recovery menu.** Clicking the pill, or right-clicking either player, opens a standard menu:
  * a heading line;
  * one submenu per request, holding the same actions as Now and the Studio, with the same wording
    and the same handler: Check queue, Mark played, Retry anyway, Mark resolved;
  * "Open in Studio", which selects that request;
  * the player's own controls (keep on top, open the dashboard, switch player).

  Arrow keys move, Enter chooses and Esc closes.
* **Safety.** Check is enabled only where it can run: Apple Music's own Playing Next check, or a
  queue read by the active provider. "Retry anyway" appears only for a quarantined request and goes
  through the existing confirmation, where Cancel is the default.
* **Keyboard.** The compact players still never take keyboard focus, so a game keeps it. The same
  menu is in the tray icon's menu as "Requests that need you" (Win+B, then the menu key).

Evidence: `test_compact_menu_lists_only_unresolved_requests[mini|micro]`,
`test_compact_actions_call_the_same_handlers`, `test_compact_retry_goes_through_the_confirmation[...]`,
`test_check_is_offered_only_where_it_can_run`, `test_compact_menu_keyboard_and_open_in_studio`,
`test_compact_players_still_never_take_focus`, `test_the_tray_menu_reaches_the_same_recovery_menu`.
Images 01 and 02.

## 3. Additional risk checks

* **R1. Attempt-token ABA (reproduced, fixed).** A manual check reads the provider, a retry
  starts a new attempt, and the old check's result arrives. Before, it was written over the new
  attempt. Now `record_check(..., token=...)` adds `AND attempt_token = ?`, so the stale result is
  dropped. Test: `test_a_check_of_an_earlier_attempt_is_not_recorded_against_a_retry`.
* **R2. Concurrent admissions (reproduced, fixed).** Two connections could both pass the
  duplicate and `max_queue` checks before either inserted. Now `QueueStore.add()` runs admission
  and insert inside one `BEGIN IMMEDIATE`. A second writer waits for the busy timeout, then gets
  "Spindle is busy saving another request. Try again in a moment." Tests:
  `test_two_connections_cannot_both_admit_the_same_song` and
  `test_parallel_admissions_from_many_threads_respect_the_queue_limit` (8 threads over 4 connections, limit 5: exactly 5 admitted).
* **R3. Pause propagation (reproduced, fixed).** A 429 on a queue or playback read was counted as
  a generic failure and did not pause deliveries. Now any `RateLimited` from a read pauses the
  provider session with the provider's `Retry-After`. In the harness, the token endpoint and the
  API client share one `limits.Pause`. A 429 while refreshing now stops API calls too. Tests:
  `test_a_rate_limit_on_a_check_read_pauses_and_is_not_counted`,
  `test_a_rate_limit_on_a_playback_read_pauses_deliveries` and
  `test_a_rate_limited_token_endpoint_stops_api_calls_too`.
* **R4. Same-provider reconnect (fixed).** Signing in again to the same provider creates a new
  session. Before, it was treated like a switch, and blocked by that provider's own accepted
  requests. Now a reconnect is never blocked, its summary says every request stays where it is, and
  the new session inherits any longer pause. Test: `test_reconnecting_the_same_provider_is_not_blocked_and_keeps_its_pause`.

## 4. Schema v2: migration, restore and downgrade

### Where the files are

The request database is `%LOCALAPPDATA%\Spindle\requests.db`. Upgrade backups sit beside it:

```
requests.db.pre-v0-<UTC time>.bak    made when a 0.7.0 database is first opened by this branch
requests.db.pre-v1-<UTC time>.bak    made when a Stage 2 or Stage 3 database is upgraded to v2
```

Backups are never deleted automatically.

### Restoring a backup

> **Superseded in Stage 5 (v0.8.0rc1, commit d0dae89).** The Stage 4 procedure that stood here
> called `restore_backup()` from a development checkout and copied the backup into the live
> database while only a write lock guarded it. It has been replaced by an offline restore that
> refuses while any Spindle runs, stages and checks the restored copy before anything live
> changes, keeps the current database as `requests.db.before-restore-<time>.bak`, and recovers an
> interrupted restore on the next start. Use it instead:
>
> - packaged build: quit every copy of Spindle, then `Spindle.exe --restore-backup "<backup file>"`
>   (asks first, No is the default);
> - development checkout: `python -m spindle.restore "<backup file>" [--db PATH]`.
>
> The steps, the checks and the packaged test of this procedure are in
> [`docs/release-v0.8.0/QUALIFICATION.md`](../release-v0.8.0/QUALIFICATION.md) (section
> "Migration and offline restore") and in the docstring of `spindle/restore.py`.

Manual fallback, only with every Spindle closed: rename `requests.db` (and any `requests.db-wal` /
`requests.db-shm`) aside, then copy the backup to `requests.db`.

### Downgrade behaviour

| Running | On a v2 database | Supported? |
| --- | --- | --- |
| 0.7.0 (stable) | Opens and works. 0.7.0 ignores the extra columns. Owner decisions made in v2 are kept | Yes for Apple Music rows. Rows of other providers exist only in development profiles and are not supported by 0.7.0 |
| Stage 2 or Stage 3 development build | Refuses: "made by a newer Spindle" | No. Restore the `pre-v1` backup |
| This branch | Opens normally | Yes |

Evidence: `test_spindle_070_reads_a_v2_database_with_apple_requests_and_owner_decisions`,
`test_a_stage3_build_refuses_a_v2_database_and_its_backup_opens`.

## 5. Apple Music behaviour changes

The Apple Music path keeps its 0.7.0 commands, wording and Play Next behaviour. Three internal
changes reach it:

1. **The expiry sweep runs for Apple Music too.** It touches only rows that are accepted and
   unresolved. Apple Music deliveries are confirmed by Play Next and are not normally left in that
   state. No Apple Music provider call is added.
2. **Admission takes a write lock.** `add()` now uses `BEGIN IMMEDIATE`. With one Spindle running,
   nothing changes. If a second program holds the database, the chat command answers "busy, try
   again" instead of risking a duplicate.
3. **The schema version is 2.** 0.7.0 still opens it (section 4).

Visible in a normal Apple Music run:

4. **Mini and Micro** show the attention pill and the recovery menu (finding 6). Right-clicking a
   compact player opens that menu, which also holds the player's existing controls.
5. **The tray menu** gains "Requests that need you".
6. **Studio history** (Played and Removed tabs) gains filters: All, Confirmed & owner actions,
   Seen, not attributed, and Expired / unobserved. They narrow the rows already loaded and query
   nothing new. Seen and expired rows are labelled "not proof" and are never counted as played.

Nothing else in the Apple Music windows changed. No Apple Music provider call was added or removed.

> **Changed in Stage 5.** An Apple Music add that got no answer is now settled at once as "being
> checked" (Spindle reads Playing Next and never sends it again), with Mark played and Mark
> resolved available straight away; the quarantine message names those two actions instead of
> ✓/×; Remove only acts on requests that are still waiting or placed; and marking a confirmed
> request played keeps its confirmation in Stats. See QUALIFICATION.md, "Apple Music reliability pass".

## 6. The developer preview

The preview is unchanged in nature: a disposable profile, a simulated provider, invented songs and
scripted chat. It refuses to run from a packaged build (`refuse_if_frozen`). Launch it with:

```powershell
python tools/provider_preview.py --list
python tools/provider_preview.py --scenario signed_out
```

**Onboarding and connection.** The panel's "Provider and connection" section shows, in order:

* the provider selector, which asks before switching and shows the switch summary;
* the connection state: connected, waiting for approval, signed out, denied or expired;
* "Can deliver now: yes / no (why)";
* one recovery line, with Connect, Approve or Reconnect as the state needs;
* device choice;
* buttons to make the next add or read answer "wait";
* Refresh.

Reconnect makes a new session for the same provider through the runtime: requests stay where they
are, and any pause carries over.

**New scenarios:** `signed_out`, `connection_pending`, `consent_denied`, `restricted_device`,
`quota_read` and `uncertain`. `reconnect` was updated. There are 17 scenarios in all.

**History filters:** see section 5, item 6. Image 07.

**Brief preview check (desktop and minimum size).** Offscreen renders at 1280×800 (images 03, 04,
07) and at the 1100×700 minimum (image 08, with long titles and missing artwork) were inspected
for clipping, overlap and private data. At the minimum size the last Activity line on Now is cut
at the panel's edge. The list scrolls, and this was the same in Stage 3.

## 7. Screenshots

Key images only, rendered offscreen from the preview by `python tools/stage4_evidence.py` (invented
data; the profile path is shortened). Each was opened and inspected.

| Image | Shows |
| --- | --- |
| [01-mini-recovery-menu.png](evidence/01-mini-recovery-menu.png) | Mini with its attention pill, the recovery menu and one request's actions |
| [02-micro-recovery-entry.png](evidence/02-micro-recovery-entry.png) | Micro with the pill and the same menu |
| [03-activity-provider-diagnostics-no-device.jpg](evidence/03-activity-provider-diagnostics-no-device.jpg) | Activity with provider diagnostics: connected, cannot deliver, no active device, remedy; "Tonight so far" without Apple wording |
| [04-settings-provider-diagnostics-quota-pause.jpg](evidence/04-settings-provider-diagnostics-quota-pause.jpg) | Settings → Diagnostics: a 30 s wait after "too many requests", nothing sent meanwhile |
| [05-preview-signed-out-recovery.png](evidence/05-preview-signed-out-recovery.png) | Preview panel: signed out, cannot deliver, Connect |
| [06-preview-expired-reconnect.png](evidence/06-preview-expired-reconnect.png) | Preview panel: access expired, Reconnect |
| [07-studio-history-filter-seen.jpg](evidence/07-studio-history-filter-seen.jpg) | Studio history filtered to "Seen, not attributed", row marked not proof |
| [08-main-1100x700-long-title-missing-art.jpg](evidence/08-main-1100x700-long-title-missing-art.jpg) | Now at the 1100×700 minimum: long titles elided, placeholder cover |

These are offscreen renders, not captures of a physical display.

## 8. Tests

**Full offline suite, run once after integration on this PC:** `975 passed in 107.04s`
(Windows 11, Python 3.12, PySide6, `QT_QPA_PLATFORM=offscreen`). Stage 3 reported 888.
After the live-qualification search fix (13 December 2026): `976 passed in 122.72s`, which adds one
regression test.

New test files:

* `tests/test_stage4_engine.py`: 38 tests, 55 cases. Migration, restore, admission, expiry,
  occurrence, switching and the risk checks.
* `tests/test_stage4_ui.py`: compact recovery, diagnostics, switching in the window, preview,
  filters, normal-window isolation and keyboard order.
* `tests/test_spotify_stage4_harness.py`: shared pause, honest relaunch status, proven refresh,
  revoked sign-in, sanitized report.
* `tests/legacy_dev08/`: copies of the Stage 2 (`ed0c016`) and Stage 3 (`e1edbd5`) store code with
  only the imports changed, used to build real legacy databases.

One more defect was found and fixed during integration: if the queue read just before a send was
rate limited, the send still went ahead. It now stops and puts the request back to waiting
(`test_a_rate_limit_on_the_read_before_a_send_sends_nothing`; it fails without the fix).

**CI: not run.** No CI run exists for this commit, and the local results above are not
independent CI.

## 9. Performance, efficiency and security

Measured with the same script as Stage 3 (synthetic provider, temporary profile, offscreen Qt, this
PC). Each line is one run. 300 requests are each pushed through chat → store → worker → provider;
medians and p95 are over those 300.

| Measure | Stage 3 reported | Stage 4, three runs | Stage 3 code rerun today (A/B) | Stage 4 rerun today (A/B) |
| --- | --- | --- | --- | --- |
| 300 requests end to end | 0.74 s | 0.87 / 0.84 / 0.83 s | 0.91 / 0.86 s | 0.77 / 0.85 s |
| Chat median (p95) | 0.73 ms (0.93) | 0.86 / 0.84 / 0.80 ms | 0.93 / 0.87 ms | 0.76 / 0.80 ms |
| Delivery step median (p95) | 1.70 ms (2.04) | 1.98 / 1.91 / 1.87 ms | 2.05 / 1.95 ms | 1.77 / 1.87 ms |
| Admission, 2,000 held rows, median | 0.26 ms | 0.28 / 0.39 / 0.45 ms | 0.30 / 0.46 ms | 0.31 / 0.44 ms |
| Idle worker, 5 s: provider calls | 0 | 0 (4 loop passes) | — | — |
| Quarantined request, 5 s: automatic reads | 0 | 0 | — | — |

The first Stage 4 runs were 10–15% slower than the Stage 3 report. Running the Stage 3 code
(`git archive e1edbd5`) and the Stage 4 code back to back under the same load showed the same
spread, with Stage 4 equal or faster. The difference is machine load (another process was building
the preview at the time), not a regression. The new `BEGIN IMMEDIATE` and the once-a-minute sweep
do not show up at this scale.

**Idle preview CPU** (same script as Stage 3: offscreen, 15 s window after a 4 s settle):

| Scenario | CPU over 15 s |
| --- | --- |
| connected | 0.000 s = 0.00% of one core |
| quota_read (a wait in progress) | 0.016 s = 0.10% |
| uncertain (two requests need a look) | 0.031 s = 0.21% |
| apple (simulated Apple Music) | 0.031 s = 0.21% |

Windows' process timer ticks every 15.6 ms, so these are 0 to 2 ticks: the same order as Stage 3's
0.10%. The provider panel adds one single-shot timer when a wait ends and never polls.

**Security review of the diff:**

* No new dependency or framework.
* No provider message, song, account or device name reaches logs. Listener failures log the
  listener's name and the exception type only. `health()` exposes only fixed words and numbers.
* The harness report prints categories and counts only. A test asserts that track names, device
  names, tokens, URIs and the Client ID are absent.
* Restore refuses unverified backups and never deletes a file.
* The staged diff was scanned for credentials and private data before commit (section 17).

## 10. Packaging isolation

A scratch candidate was built with the project's own script, using a prerelease version and a
scratch output folder:

```powershell
python tools/build_candidate.py <scratch>\out --version 0.8.0rc0 --work <scratch>\work
```

Results:

* The build succeeded (one-folder PyInstaller build, 195 MB).
* Checked in the build's module table (`PYZ-00.toc`), with **0 matches** each:
  * `spindle.providers.fake`, `tools.*`, `experiments.*`, `spotify_personal`;
  * `preview_sim`, `preview_panel`, `provider_preview`, `stage4_evidence`;
  * `tests.*`, `legacy_dev08`, `pytest`.
* Packaged provider modules: `apple`, `contracts`, `occurrence`, `reconcile`, `runtime`,
  `session`. `spindle.gui.provider_health` is packaged but built only when a second provider is
  supplied, which never happens in a normal run.
* No `.db`, `.bak`, `config.json`, token or `.env` file is in the output. No Python source under
  `spindle/` mentions Spotify.
* **Smoke launch:** `Spindle.exe` ran for 12 s with `LOCALAPPDATA` pointed at a scratch folder (no
  Twitch settings, so no chat connection). It created an empty v2 `requests.db` there, and was
  then stopped. The installed app and its profile were not touched.
* The scratch output was deleted. Nothing was published, signed or installed.

## 11. Private Spotify checklist

**Status: PASSED on 13 December 2026, after one fix.** Results are in
[LIVE_QUALIFICATION.md](LIVE_QUALIFICATION.md). Search at `0190842` was refused with 403
"Insufficient client scope" because it sent `market=from_token`. The harness no longer sends it,
and a regression test covers it. The owner then removed the test app at Spotify's account page.

The owner chooses the track, confirms each add and starts playback by hand. Keep the test completely separate from Twitch, OBS, recording, broadcasting, public
listening and the installed Spindle profile. Record only pass/fail and the sanitized `report`
output: no track names, IDs, device names, tokens or screenshots.

One-time setup (the owner, in a browser, by hand): see
[../spotify-stage1/README.md](../spotify-stage1/README.md#owner-setup-for-live-mode-once).
Use a Spotify app made only for this harness, with redirect URI `http://127.0.0.1:43827/callback`.
No client secret is needed. Never paste the Client ID into chat or commit it.

From the development checkout (`feature/spotify-foundation`), in PowerShell:

```powershell
python -m experiments.spotify_personal --set-client-id <your-client-id>
python -m experiments.spotify_personal --live
```

Type `personal` when asked. Then, at the harness prompt:

| Step | Command | Pass when |
| --- | --- | --- |
| 1 | `login` | The consent page lists three permissions. After approval: "Signed in. The sign-in is kept in Windows Credential Manager." |
| 2 | `status`, `report` | `status` shows the store as Windows Credential Manager. `report` lists the three scopes by name (`status` does not show scopes) |
| 3 | `devices`, `now` | Match what the Spotify app shows. Start playback yourself first |
| 4 | `find <a song you choose>` | Up to 10 results |
| 5 | `add <n>`, then `yes` | "Accepted" (not proof of placement). The song appears in Spotify's queue |
| 6 | `queue`, `check` | The queue read matches, or it says honestly that it cannot tell |
| 7 | Quit, start `--live` again, `status` | "a saved sign-in was found but has not been used this run" |
| 8 | `refresh` | "Refresh worked…", with no browser step. `status` then says "yes (used this run)" |
| 9 | `report` | Mode, store, scopes, refresh proven: yes, call counts, mean ms, errors, add outcomes: categories and counts only |
| 10 | `unlink`, then remove the app at <https://www.spotify.com/account/apps/> | The Credential Manager entry is gone |

Do not do any of these: automated search loops, repeated adds, load tests, device wake or
transfer, start/pause/skip, or deliberate failures against the live service. If anything is
ambiguous (a timeout, a 5xx after sending), treat the add as unknown and do not resend it.

What is already verified offline: the whole sequence against the mock Spotify
(`tests/test_spotify_harness.py`, `tests/test_spotify_stage4_harness.py`), and Windows Credential
Manager on this PC with a dummy entry (save, read back, delete, delete again, no residue).

## 12. Policy recheck and inquiry draft

All official pages were loaded again on **7 December 2026**. Nothing was sent to Spotify. The
updated memo is [../spotify-stage1/POLICY.md](../spotify-stage1/POLICY.md#stage-4-recheck-retrieved-7-december-2026).

**July/February discrepancy, resolved.** The February 2026 migration guide limited new apps to one
Client ID. The 23 July 2026 update raised it to 25 per developer account, and the Apps page and an
added note in the February guide confirm this. The quota stays shared across the account, so extra
Client IDs are not extra capacity, and Spindle must never use them that way.

**Unchanged conclusions:**

* The Developer Policy prohibits non-interactive webcasting (§III.4), products integrated with
  streams or content from another service (§III.5), synchronising with visual media (§III.6) and
  non-personal or commercial use (§III.10). A playback controller is a streaming app (Compliance
  Tips), and streaming apps may not be commercial (§IV.2). None of these clauses states an approval
  route. Terms §IX.1 allows a separate signed agreement.
* Development mode allows five users per app. Extended quota is limited to organisations with at
  least 250k MAU.
* Add to Queue returns 204 for "command received" only. Get Queue's completeness is not documented.

**Inquiry draft:** [INQUIRY_DRAFT.md](INQUIRY_DRAFT.md). It is **NOT SENT**. It discloses the commercial
model through a placeholder the owner must fill in truthfully. It asks for written confirmation of
the functionality, the display rules, quota and eligibility, and distribution. It also lists the
documented contact routes and their limits.

Sources (all retrieved 7 December 2026):

* <https://developer.spotify.com/blog/2026-07-23-web-api-quota-updates>
* <https://developer.spotify.com/documentation/web-api/concepts/apps>
* <https://developer.spotify.com/documentation/web-api/concepts/quota-modes>
* <https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide>
* <https://developer.spotify.com/documentation/web-api/reference/add-to-queue>
* <https://developer.spotify.com/documentation/web-api/reference/get-queue> (long page, only partly read)
* <https://developer.spotify.com/documentation/web-api/concepts/rate-limits>
* <https://developer.spotify.com/documentation/web-api/concepts/scopes>
* <https://developer.spotify.com/policy> (effective 15 May 2025)
* <https://developer.spotify.com/terms> (version 10, effective 15 May 2025)
* <https://developer.spotify.com/compliance-tips>
* <https://developer.spotify.com/documentation/web-api/concepts/redirect_uri>

The pages were read through a fetch tool that returns summaries. Check exact wording on the live
pages before quoting them in correspondence.

## 13. What was tested, simulated, reported, pending or unauthorized

| Category | Items |
| --- | --- |
| **Tested here** (run on this PC in Stage 4) | Offline test suite; migrations from real legacy store code; restore; cross-connection admission; occurrence model; switch coherence; benchmarks; scratch packaging build and its exclusion list; Windows Credential Manager round trip with a dummy entry; preview at desktop and minimum size (offscreen) |
| **Simulated** | Every provider other than Apple Music (synthetic provider); Spotify (mock transport); chat (scripted); rate limits, sign-out, restricted devices, read failures (fault injection) |
| **Reported, not re-verified** | Stage 3's figures (888 tests, 0.74 s / 300, 0.10% idle CPU); Spotify's documentation |
| **Tested live** (13 December 2026, private) | Spotify sign-in, scopes, device and playback reads, search, link lookup, one confirmed add, queue check, relaunch from the saved sign-in, refresh, report, unlink ([LIVE_QUALIFICATION.md](LIVE_QUALIFICATION.md)) |
| **Pending** | CI; independent review of screenshots |
| **Not authorized** | Any connection of real Spotify to Spindle, Twitch, chat, channel points, OBS, overlays, audio capture or stream visuals; any Spotify-enabled build, flag or support claim; sending the inquiry |

## 14. Choices made without explicit direction

* **Six-hour expiry kept** (finding 2). Reasons are in section 2.
* **3 s tolerance** for the occurrence model. Provider progress values are rounded, and reads are a
  few seconds apart. A smaller value would turn ordinary jitter into seeks.
* **Repeat-one is always ambiguous.** A replay of the same item cannot be told from a second copy.
* **Reconnect inherits the longer pause.** A new sign-in does not cancel a `Retry-After`.
* **Listener failures are reported, not retried automatically.** An automatic retry could loop on a
  broken listener. The UI offers the retry instead.
* **Admission waits for the busy timeout, then refuses.** It never queues the request blindly.
* **Restore is a function, not a new UI.** It is a rare, developer-led recovery. A button would add
  a dangerous control to the stable app.
* **Compact players stay unfocusable.** Keyboard recovery goes through the tray menu instead of
  making Mini or Micro take focus from a game.
* **History filters work on rows already loaded.** No new query and no new index.
* **Provider diagnostics refresh on events** (status lines, navigation, queue changes, one timer
  when a wait ends). There is no ticking timer.

## 15. Known limitations

* The occurrence model needs two reads of the same track. A track that ends and restarts entirely
  between two reads (a gap longer than the track) is ambiguous by design.
* Spotify's queue read may be incomplete (undocumented), so "not seen" never means "not queued".
* `BEGIN IMMEDIATE` protects admissions across processes on one PC. It does nothing for two PCs
  sharing a database over a network drive, which is unsupported.
* Stage 2 and Stage 3 development builds cannot open a v2 database. Use the backup.
* The fetch tool read part of the Get Queue page only.
* Screenshots are offscreen renders, not captures of a physical display. (Stage 5 adds captures of
  the Apple Music windows taken on a physical display: `docs/release-v0.8.0/evidence/`.)
* The provider panel learns of a wait from the next status line or navigation, because the
  worker's pause emits no signal of its own. Until a call has been made, the device shows "Not
  known yet".
* At the 1100×700 minimum, the last line of Now's Activity list is cut at the panel edge (it scrolls).
* As in Stage 3, the Studio's Played tab still lists "matching track seen" rows (labelled not proof)
  and counts them in its tab number. The new filters separate them, and Stats never counts them as
  played. Moving them to their own tab would change 0.7.0's layout, so it was left for the owner to decide.
  (Stage 5: fixed. The tab numbers now count what Stats counts, and the filters are Played, Marked by
  you, Seen, not proof and Expired; see QUALIFICATION.md, finding 4.)

## 16. Release gates and proposed decision

Gates before any Apple Music release from this branch (their Stage 5 status is in the go/no-go
table of [`docs/release-v0.8.0/QUALIFICATION.md`](../release-v0.8.0/QUALIFICATION.md)):

1. The owner reviews this report and the diff.
2. CI runs green on the branch (not run for this commit).
3. A packaged candidate is installed side by side with 0.7.0, using a copy of a real profile. The
   upgrade is checked, then the `pre-v0` backup is restored into 0.7.0.
4. A short live Apple Music session (not a broadcast) passes the 0.7.0 smoke checklist.

Gates before any Spotify work goes beyond the personal harness:

1. Live qualification (section 11) passes. **Met on 13 December 2026**, after one harness fix
   ([LIVE_QUALIFICATION.md](LIVE_QUALIFICATION.md)).
2. **Written authorization from Spotify** (still outstanding) covering the actual functionality, the commercial model
   and distribution. A successful private test does not authorize shipping Spotify.

**Proposed decision.** Promote the engine and Apple Music improvements toward an Apple Music
release once gates 1–4 pass. They are provider-neutral and make Apple Music safer: schema v2 with
backups, cross-process admission, persisted expiry, coherent switching, accessible compact modes.
Keep Spotify **held, pending written permission**: it stays in the separate personal experiment, the
preview stays synthetic, and no Spotify-enabled build is produced.

## 17. Reproduction commands

From the development checkout, with the repository's virtual environment:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -q -p no:cacheprovider tests
```

Single areas:

```powershell
python -m pytest -q -p no:cacheprovider tests/test_stage4_engine.py tests/test_stage4_ui.py tests/test_spotify_stage4_harness.py
python tools/provider_preview.py --list
python tools/provider_preview.py --scenario quota_read
python tools/stage4_evidence.py
python tools/build_candidate.py <new scratch folder>\out --version 0.8.0rc0 --work <new scratch folder>\work
```

The benchmark and idle-CPU scripts are the Stage 3 scripts, rerun unchanged against this tree. They
live outside the repository, like Stage 3's. Their method is in section 9.

The staged diff was scanned before commit for:

* token, secret and Client ID patterns;
* `spotify:track` and Spotify URLs other than documentation links;
* e-mail addresses;
* profile paths;
* databases, `.bak` files, packages and caches.

Nothing private was found (section 9).
