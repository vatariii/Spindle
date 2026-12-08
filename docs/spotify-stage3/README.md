# Stage 3: unified Spindle experience

Development branch only (`feature/spotify-foundation`). Nothing here is released.

* The app does not support Spotify.
* Normal source launches and packaged builds still use Apple Music only, with the same Lead-in
  branding, windows and commands as 0.7.0.
* Everything that shows another provider runs in a developer-only preview: a disposable profile,
  a simulated provider, invented songs and scripted chat.
* Real Spotify transport stays in `experiments/spotify_personal/`, outside the app and the
  packaging. It is not connected to Twitch, chat, OBS, overlays, recording or audio capture.

Stage 3 covers four things:

1. It fixes the Stage 2 review findings A to F, each with regression tests (section 1).
2. It builds the provider experience in the real Qt windows, through a developer-only preview
   (sections 2 and 3).
3. It prepares the private Spotify check, which is **pending the owner** (section 6).
4. It validates the work: tests, packaging isolation and performance (sections 7 and 8).

Contents:

1. Stage 2 review findings
2. The developer preview
3. Behaviour in the real windows
4. Screenshots
5. Apple Music compatibility, migration and restore
6. Private Spotify check (pending the owner)
7. Tests
8. Packaging isolation and performance
9. Known limitations
10. Authorization boundary
11. Proposed Stage 4
12. Design choices made without explicit direction
13. Changed files

## 1. Stage 2 review findings

Every finding was checked against the code before it was changed. The tests live in
`tests/test_stage3_findings.py` and are named after the finding they cover (`test_a_…` to
`test_f_…`, then the switching tests).

### A. An exception after the write was treated as "not sent"

Before, `submit()` ran the contract checks and the provider call inside one `try`, and a
`ValueError` meant "not sent". A provider that added the song and then raised `ValueError` could
be set aside or sent again.

Now a delivery has two separate halves:

* **Before the write intent.** `preflight(provider, ref, capability)` in
  `providers/contracts.py` checks four things:
  * the reference type;
  * that the reference belongs to this provider;
  * that the capability is one that places a song (Play Next or Add to Queue);
  * that the provider says it can do it.

  A refusal here sets the request aside as "Not sent: …". It happens before the row is claimed
  or marked `add_in_flight`, so nothing has been sent and nothing is recorded as sent.
* **After the write intent.** The worker claims the row with its own owner ID and marks it
  `add_in_flight` (committed with `synchronous=FULL`). Only then does it call
  `provider.submit` directly.
  * Only the typed `NotSubmitted` exception means "definitely not sent". The request goes back in
    line and is sent once later.
  * Any other exception, including `ValueError`, is **uncertain**. So is an answer that is not a
    `SubmitResult`. An uncertain request is never resent automatically.
  * Arbitrary provider errors are never read as "unavailable".

Every finish is a compare-and-set on the attempt token. Suppose the streamer marks or resolves the
row while the worker is still waiting on the provider. The streamer's change wins, the worker's
late result is dropped, and the status line reports that the row changed meanwhile.

Claims now record an owner (`claim_owner`) and use a lease (`CLAIM_LEASE_SECONDS`, 120 s).
* A row claimed by this worker, left over from an earlier run, is released at once.
* A row claimed by another worker is released only after the lease expires. A live second Spindle
  writing to the same profile is never cut off mid-send.

Tests: `test_a_provider_that_adds_then_raises_valueerror_is_uncertain_and_never_resent`,
`…refusal_by_the_contract_happens_before_anything_is_saved_as_sent`,
`…typed_not_submitted_goes_back_in_line_and_is_sent_once_later`,
`…provider_answer_that_is_not_a_result_is_uncertain`,
`…streamer_change_during_the_send_is_kept_and_reported`,
`…claim_of_this_worker_that_is_not_running_is_released_at_once`, and
`test_synthetic_engine.py::test_stopped_after_the_claim_goes_back_in_line_and_is_sent_once` (another owner's claim waits for the lease).

### B. The backup and the migration were not one locked step

Before, the version, schema and row count were read, and the backup made, before
`BEGIN IMMEDIATE`. Another process could change the data between the backup and the upgrade.

Now `QueueStore._migrate()` runs in this order:

1. A quick read-only look. If the layout is already current, nothing is locked or written.
2. `BEGIN IMMEDIATE` on the main connection. This takes SQLite's write reservation: other writers
   wait (or fail with "another program is using it"), but readers can still read.
3. Under that reservation, it reads again: the future-version refusal, the layout, and the row
   count. A second Spindle that upgraded in the meantime makes this one a no-op.
4. When there are rows, it makes the backup through a **separate read-only connection**
   (`file:…?mode=ro`) with SQLite's backup API.
   * The source connection is not the one holding the write transaction, so there is no
     self-deadlock.
   * Because no other writer can commit while the reservation is held, the copy is exactly the
     committed pre-upgrade data.
   * The copy is switched to `journal_mode=DELETE`, then verified (`integrity_check` and the row
     count). A copy that fails verification is deleted and the upgrade does not start.
5. The upgrade statements run, and the transaction commits. Any error rolls back the whole
   transaction, and `StoreMigrationError` names the backup.

The persistent pragmas no longer run first:
* `PRAGMA user_version` is read before anything is written. A database from a newer Spindle is
  refused with its journal mode untouched.
* `journal_mode=WAL` and `synchronous=FULL` are set only after a successful check or migration.
  These are the same settings 0.7.0 uses.
* Lock errors, integrity failures, low disk space and future schemas all fail closed. Data is
  never reset.

Tests: `test_b_a_writer_holding_the_database_is_waited_for_and_its_row_is_in_the_backup` (a real
second connection holds a write transaction, the migrator waits, and the backup contains the
writer's row), `…other_writers_wait_while_the_upgrade_runs_and_none_is_lost`,
`…two_upgrades_at_once_make_one_backup_and_both_open`,
`…a_newer_database_is_refused_before_anything_is_written`, and
`…a_normal_profile_can_never_hold_another_providers_requests`.

**Downgrade and mixed databases.**
* `QueueStore` takes `providers=APPLE_ONLY` by default. `add()` refuses any other provider with
  "Spindle only takes Apple Music requests."
* Asking for more providers raises an error in a frozen (packaged) build. Only tests and the
  developer preview can ask for more.
* So a normal profile can only ever hold Apple Music rows, and Spindle 0.7.0 opens it unchanged.
  This is tested against the vendored 0.7.0 code in `tests/legacy_v070/`.
* A database with another provider's rows can only exist in a preview or test profile. Those are
  temporary folders, deleted on exit unless `--keep` is given.
* **Do not open a preview database with 0.7.0.** If one were copied into a real profile, restore
  the `.pre-v0` backup (section 5) rather than opening it with 0.7.0, which would misread
  non-Apple rows as Apple Music requests.

### C. Quarantined requests were still read automatically

Before, a quarantined request kept being reconciled, and the check count lived only in memory.

Now:
* Every automatic check increments a persisted `checks` column (`record_check`). A request that
  reaches three automatic checks without evidence is quarantined. The count survives a restart.
* While a quarantined request exists for the active provider, the worker makes **no** automatic
  queue reads for it. It waits, and later writes for that provider stay blocked behind it.
* Owner checks (**Check queue**, `request_check`) are separate:
  * one bounded read, reported as "Checked … Nothing was sent.";
  * they never count toward the automatic bound and never change the outcome.
* Automatic checks are at least `MIN_CHECK_GAP_SECONDS` (5 s) apart, however often the worker is
  woken.
* A pause stops every provider read: checks, playback and snapshots. An owner check during a
  pause says so instead of reading.
* Playback watching of accepted requests is separate from checking an uncertain write (finding E).

Tests: `test_c_a_quarantined_request_is_never_read_automatically`,
`…the_check_count_survives_a_restart`, `…repeated_wakes_read_at_most_once_per_gap`,
`…an_owner_check_reads_once_reports_and_changes_nothing`, and
`…a_pause_stops_every_read_and_an_owner_check_says_so`.

### D. Limits counted every live request, including held ones

The chosen model (`QueueStore._admit`, used both by the check before a catalog search and by the
save, so the two always agree):

| Rule | Scope |
| --- | --- |
| Duplicate song | Within the active provider (IDs are never compared across providers) |
| Queue full (`max_queue`) | The active provider's live requests |
| Per-viewer limit | The viewer's live requests for the active provider |
| Cooldown | Global, across providers, so switching cannot reset it |
| Safety ceiling | All live requests together: `max_queue × 3`. "Spindle is holding too many requests right now. Try again later." |

* The broadcaster is exempt from the numeric limits, but never from the duplicate check.
* Held requests (another provider's) never use the active provider's room. They are counted and
  shown as held. They are never deleted, moved or converted.
* With Apple Music as the only provider, this behaves exactly as before.

The counts come from SQL aggregates on the status index (section 8), so a long list of held
requests does not slow chat down.

Tests: `test_d_held_requests_do_not_use_the_active_providers_room`,
`…the_per_viewer_limit_is_per_provider_but_the_cooldown_is_shared`,
`…switching_provider_never_resets_the_cooldown`, `…all_live_requests_together_are_capped`,
`…the_check_before_search_and_the_save_use_the_same_rules`, and
`…a_duplicate_is_refused_even_for_the_broadcaster`.

**Switching as one transition** (`spindle/providers/runtime.py`, `ProviderRuntime`):

1. `summary(target)` counts the current provider's in-flight, unresolved, pending and accepted
   requests, plus those held for the target that would come back. `sentence()` states this in
   one line before switching.
2. `switch(target)` takes the engine's `intake_lock`, then the worker's attempt lock (0.5 s
   timeout). It refuses while any current-provider request is in flight or uncertain.
3. Under both locks, it changes the engine session, installs the worker session (which clears its
   observation tables and bumps its generation), wakes the worker and notifies listeners (the
   presenter and the artwork cache key).

What happens to each kind of request on a switch:
* Pending and accepted requests stay with their provider as held rows.
* Nothing is converted to the other provider.
* Switching back resumes them.

What protects against stale state:
* A chat request looked up before the switch is not saved for the new provider. The viewer is
  asked to send it again.
* A late result from the old provider fails the generation check and is dropped.
* Spindle never pauses, stops or switches a playback device.

Tests: `test_switching_is_blocked_while_a_request_is_unresolved_and_says_why`,
`…moves_intake_delivery_and_labels_together_and_back`, and
`test_a_request_looked_up_before_a_switch_is_not_saved_for_the_new_provider`.

### E. Seeing the same track playing was treated as proof

Apple Music keeps its verified Play Next semantics: the native bridge confirms the specific item
it placed.

For providers that only append (`ADD_TO_QUEUE` without `VERIFY_PLACEMENT`), the rules are now:
* A matching track that **starts** playing while an accepted request waits is recorded as a
  `matching_track_playing` observation. It goes on the oldest matching request that has not been
  observed yet, and is labelled "Matching track observed playing in {provider}. That is not proof
  this copy is the one playing."
* When playback moves on, an observed request is retired as `played` with the phase
  `observed_retired`, so history can tell it apart from an owner's "Mark played".
* An accepted request never seen playing is retired after 6 hours as `expired_unobserved`. It
  goes to history, not "played", and it never blocks the queue.
* What does not count:
  * A song that was already playing when the request was accepted.
  * A pause and resume of the same song.
  * Anything seen while delivery is paused.
* Observations are restored from the database after a restart.
* A late playback answer from a provider that has since been switched away is dropped.
* The engine's `set_current` marks requests played from Now Playing only for Apple Music.

**Limits.** Exact attribution is impossible for an append-only queue:
* A copy queued independently by the streamer looks identical to the requested one.
* A song repeated in quick succession is matched in order, oldest request first.

Tests: `test_e_a_song_already_playing_when_accepted_is_not_counted`,
`…a_pause_and_resume_of_the_same_song_is_not_a_song_change`,
`…an_independently_queued_copy_is_only_ever_matching_evidence`,
`…an_observed_request_is_retired_after_a_restart_when_playback_moves_on`,
`…an_accepted_request_never_seen_playing_expires_into_history_not_played`,
`…a_late_playback_answer_from_a_switched_provider_is_ignored`, and
`…the_engine_never_marks_another_providers_request_played_from_now_playing`.

### F. The Apple Music adapter was mostly mapping

`AppleMusicProvider` (`spindle/providers/apple.py`) now wraps the real `Catalog`, the
`NativeQueueBridge` and the Now Playing source. It does not rewrite them.

| Operation | Backed by |
| --- | --- |
| `search`, `resolve` | `Catalog` (results are remembered in a 512-entry LRU so `submit` has full metadata) |
| `playback()` | The app's Now Playing source, as a name-only snapshot (title, artist, album) |
| `deliver(track, first_request)` | `NativeQueueBridge.enqueue`: the existing UIA Play Next path, with focus protection and ordering |
| `deliver_gated(track, gate, position)` | `enqueue_background`, the existing background-alpha path |
| `verify(track)` | `check_present`, the existing placement verification |
| `submit(ref, capability)` | `preflight`, then `deliver`, mapped to a `SubmitResult`. It raises `NotSubmitted` when the track's metadata is unknown, because the bridge needs title and artist |
| `devices()`, `queue()` | Raise `Unsupported`. Apple Music offers neither, and the adapter says so |

* **Capabilities** are reported from what is actually wired: SEARCH, RESOLVE_LINK,
  PLAYBACK_SNAPSHOT, VERIFY_PLACEMENT, PLAY_NEXT and GATED_SUBMIT. READ_QUEUE was removed because
  Apple Music has no readable queue.
* **Gated delivery.** The native path delivers asynchronously, gated on the current song's
  position. That cannot honestly be flattened into one synchronous `submit`, so the contract
  gained `GATED_SUBMIT` and `VERIFY_PLACEMENT`. The worker keeps using its tested Apple state
  machine through `deliver`, `deliver_gated` and `verify`. Only one state machine exists.
* **One shared adapter.** `ui.py`, the command engine and the worker share a single adapter
  (`ProviderSession.apple(...)`), so they cannot disagree about Apple Music's state.

The retry and quarantine rules, background alpha, metadata, settings and command replies are
unchanged. The existing Apple tests pass unmodified.

Tests: `test_f_the_apple_adapter_reports_only_what_apple_music_can_do`,
`…submitting_through_the_adapter_is_verified_and_needs_known_metadata`, and
`…the_app_session_engine_and_worker_share_one_apple_adapter`, plus the whole existing Apple suite.

## 2. The developer preview

Launch it from the development checkout. It needs the project's virtual environment, and no
other setup:

```powershell
python tools/provider_preview.py
```

| Option | What it does |
| --- | --- |
| `--scenario KEY` | Starts in a scenario. The default is `first_launch` |
| `--list` | Lists the scenarios |
| `--keep DIR` | Keeps the profile in `DIR` and marks it with `PREVIEW_PROFILE.txt` |
| `--clean DIR` | Deletes a kept profile, but only if the marker file is there |

What it is:
* The **real** Spindle window, Listen, Mini and Micro, with the same pages, renderer and engine.
* It runs over two simulated players:
  * a simulated Apple Music, with an invented catalog and a bridge that returns real `Delivery`
    results;
  * a synthetic append-only provider built on the existing `FakeProvider`.
* Covers are drawn locally with QPainter, and every song and viewer is invented.
* A persistent, still badge reads **"Development preview — simulated provider"**. It sits at the
  top centre of the main window and in its title bar. Listen, Mini and Micro show a short
  "Preview" badge, with the full sentence as its tooltip and accessible name.
* A developer panel beside the window controls everything:
  * scenario, active provider and onboarding;
  * connect, disconnect and expire access;
  * device states: active, none or restricted;
  * a quota wait;
  * next song, pause, and play nothing;
  * clock steps for waits and retries;
  * one armed failure for the next add;
  * scripted chat, which goes through the real `CommandEngine`.

Its isolation:
* It refuses to run in a packaged build (`sys.frozen`).
* Before anything from `spindle` is imported, it points `LOCALAPPDATA` at a new temporary folder.
  The real profile is never read or written, and the folder is deleted on exit.
* Twitch is not connected, and cover and animated-cover lookups are off (`network=False`).
* `tests/test_stage3_ui.py::test_the_preview_never_touches_the_network` blocks sockets and urllib
  while a scenario runs.
* The preview code lives only in `tools/` (`provider_preview.py`, `preview_sim.py` and
  `preview_panel.py`). Nothing under `spindle/` imports it (`test_preview_code_stays_in_tools`),
  and `tools/` is not packaged (section 8).
* The window takes injected pieces through `SpindleWindow(services=...)`, which tests and this
  tool use. `app.py` passes nothing.
* Every session goes through `ensure_usable`, which refuses anything but Apple Music in a packaged
  build. There is no setting, environment variable or command-line flag that turns on another
  provider.

Scenarios (`--list`):

| Key | What it shows |
| --- | --- |
| `first_launch` | A fresh profile with Apple Music selected and nothing playing. Onboarding opens |
| `connected` | The synthetic provider connected and playing. History shows each way a request can end |
| `accepted` | An accepted request whose matching track is playing, labelled "not proof" |
| `unknown` | An add with no answer, which needs a look. Check, mark played, retry anyway (with the warning) and mark resolved all work |
| `held` | Apple Music requests held while the synthetic provider is active |
| `rate_limited` | The provider asked Spindle to wait 30 s. The panel counts down, and nothing is sent |
| `no_device` | No active device. Adds are refused, which proves nothing was added. "Retry now" is offered |
| `reconnect` | Access expired. Adds are refused before sending, and Reconnect opens the simulated consent |
| `missing_art` | No cover and an unknown length, plus an unavailable song that is set aside |
| `long_titles` | Very long song, artist, album and viewer names in every window |
| `apple` | Apple Music (simulated) with Play Next and confirmed rows |

## 3. Behaviour in the real windows

**Recovery controls** (`spindle/gui/data.py`, `thread.py`, `studio.py` and `ui.py`). These are in
the production window too, for Apple Music.
* Each row offers only the actions its state allows. One menu (`thread.request_menu`) is shared by
  the Now hover buttons, the Now context menu and the Studio table. The table menu also opens
  with the Menu key and Shift+F10.
* **Check queue**:
  * for Apple Music, the existing check through the native path;
  * for an append-only provider, one read-only, bounded check on the worker's thread
    (`request_check`). Nothing is sent.
* **Mark played** records the owner's decision (`owner_mark_played`, phase `owner_played`).
* **Mark resolved (stop tracking)** is offered only for a request that may already be in the
  player. It stops tracking and says that nothing is cancelled in the player (`owner_resolve`).
* **Retry anyway** is offered only for a quarantined request. It opens a dialog:
  * "Send it again?" with an explicit warning that the song could play twice.
  * **Cancel is the default and has focus.** Esc or closing the dialog also cancels.
  * Only "Send again" calls `retry_uncertain(..., acknowledge_duplicate_risk=True)`, then wakes
    the worker.
  * Dismissing the dialog never retries.
* **Remove** is refused on a request that is still being verified, because removing it cannot
  cancel it in the player.
* Every owner action passes the row's `(status, phase)` as shown. If the row changed in the
  meantime, the log says "Request #N changed before your action (now …). Nothing was done."
  Nothing goes around the delivery worker.
* History tells the endings apart:
  * "Marked played by you";
  * "Marked resolved. Not cancelled in {provider}";
  * "Matching track seen playing (not proof)";
  * "No longer tracked (never seen playing)".

  The stats never count the last two as confirmed or played.

**Queue and Now Playing:**
* Headers and rows use the active provider's own words. Apple Music keeps "Play Next … confirmed",
  while append-only providers say "accepted by {provider}. That is not proof it is in the queue
  or will play next".
* Held requests are filtered out of Now Playing and summed up as "N held for another provider".
  The Studio shows a **Held** tab only while held requests exist.
* Covers use provider-scoped keys (`synthetic:syn0001`), so a coincident ID never reuses an Apple
  Music image. With `network=False`, a bare Apple ID is stored as `apple_music:<id>`, never under
  Apple's own cache key.
* Long titles end with an ellipsis instead of being clipped. At the minimum size (1100×700) the
  hero title gets the remaining height.
* No new animation loop runs when idle. The badge is still.

**Onboarding and connection** (preview only):
* Two steps: "Where should requests go?", then "What changes".
  * Apple Music is preselected and recommended.
  * The synthetic provider lists its differences: Add to Queue, approximate order, accepted
    rather than confirmed, and a simulated approval.
  * A disabled **Spotify** card reads "design reference only, not available in Spindle".
  * The dialog has Back, Skip (which keeps Apple Music) and Continue.
* The consent dialog is simulated: Approve or Deny, with no text fields. It says that no account,
  password, browser or network is involved.
* Connection states shown: signed out, connecting, connected, no device, restricted device, access
  expired, permission refused, quota wait, disconnected and reconnected. They appear as quiet
  status lights, with no flashing and no modal error boxes.
* "Retry now" is offered only when the provider proved nothing was added, access is connected and
  no wait is running.

**Switching** (preview only):
* The switch dialog shows `ProviderRuntime.summary(...).sentence()`, for example: "1 waiting …
  request will be held until you switch back; 1 accepted … stays as it is; 3 held Apple Music
  requests resume. Nothing is moved or converted."
* It cannot be confirmed while a request is in flight or uncertain, and it says why.
* After a switch, the window follows the runtime's listener: media source, held filter, covers
  and status lines. The layout, presentation mode and playback preferences stay as they are.

**Settings.** The production Settings page is unchanged. Provider controls exist only in the
developer panel, and production settings never load or save tokens for any other provider.

## 4. Screenshots

All of these are in `docs/spotify-stage3/evidence/`, rendered offscreen from invented data by:

```powershell
python tools/stage3_evidence.py
```

Whole windows are saved as JPEG; dialogs and menus as PNG.

| File | Shows |
| --- | --- |
| `01-now-synthetic-accepted-and-matching.jpg` | Now Playing with the preview badge, an accepted request and a matching track seen playing ("not proof") |
| `02-studio-needs-a-look-recovery.jpg` | Studio inspector for a request that needs a look: Check queue, Mark played, Retry anyway and Mark resolved |
| `03-retry-warning-dialog.png` | The duplicate-risk warning, with Cancel as the default |
| `04-needs-a-look-menu.png` | The shared row menu |
| `05-onboarding-provider-choice.png`, `06-onboarding-what-changes.png` | Onboarding, including the disabled Spotify design reference |
| `07-simulated-consent.png` | Simulated consent with no credential fields |
| `08-studio-held-queue.jpg`, `09-now-held-count.jpg` | Held Apple Music requests while another provider is active |
| `10-switch-summary.png`, `11-switch-blocked.png` | The pre-switch summary, and a switch blocked by an unresolved request |
| `12-now-long-titles.jpg`, `13-listen-long-titles.jpg` | Long text in Now Playing and Listen |
| `14-mini-synthetic.png`, `15-micro-synthetic.png` | Mini and Micro with the compact badge |
| `16-micro-missing-art.png`, `17-mini-missing-art.png` | No cover and an unknown length |
| `18-main-1100x700.jpg` | The minimum window size |
| `19-now-apple-music-simulated.jpg` | Apple Music (simulated), with Play Next wording unchanged |
| `20-developer-panel.png` | The developer panel |

## 5. Apple Music compatibility, migration and restore

* **Startup.** Existing Apple Music users see the same startup: no provider choice, no sign-in
  and no new clicks.
* **Schema.** The schema is still version 1. Stage 3 adds two columns with defaults, `checks`
  and `claim_owner`, in the same locked migration. A Stage 2 database gains them on first open,
  and a 0.7.0 database is upgraded once, with a backup.
* **Spindle 0.7.0** opens an upgraded Apple-only database unchanged and ignores the new columns.
* **No real profile was opened** in this stage. All migration tests use throwaway databases
  created by the vendored 0.7.0 store.

To restore the backup (unchanged from Stage 2):

1. Quit Spindle completely, including the tray icon.
2. In `%LOCALAPPDATA%\Spindle`, move `requests.db`, `requests.db-wal` and `requests.db-shm` to a
   safe place.
3. Rename `requests.db.pre-v0-<stamp>.bak` to `requests.db`.
4. Start Spindle 0.7.0, or this build, which upgrades it again and makes a new backup.

## 6. Private Spotify check: **pending the owner**

No live Spotify call was made in this stage. The check needs the owner at the keyboard: they enter
the Client ID locally and consent in their own browser. The harness has no client secret field and
uses PKCE.

**Policy recheck (7 December 2026)** of Spotify's official pages:

* **Endpoint.** The Web API reference documents `POST /me/player/queue` with the scope
  `user-modify-playback-state`, Spotify Premium, and an optional `device_id`. The reference
  states no deprecation. It notes that the order of execution is not guaranteed when combined
  with other Player calls.
* **Development mode** (quota modes page and the February 2026 migration guide):
  * up to 5 allowlisted users;
  * the app owner must have Premium, and the app stops if it lapses;
  * new apps got one Client ID (February 2026; raised to 25 per developer account on 23 July 2026, with one shared quota; see the Stage 4 recheck);
  * search `limit` is capped at 10 (the harness already uses 10);
  * the Player and queue endpoints are unchanged;
  * extended quota is only for organizations (since 15 May 2025).
* **Developer Policy** (effective 15 May 2025):
  * no non-interactive webcasting (III.4);
  * no public or business broadcast (III.10);
  * no synchronizing recordings with visual media (III.6);
  * no commercial use for streaming SDAs (IV.2);
  * no integration with streams or content from another service (III.5).

  The policy does not mention third parties controlling a queue. This is why anything involving
  Twitch, chat, a stream, OBS or overlays stays out of scope until there is written clarification.
* **Outreach.** No inquiry was sent to Spotify. None is sent automatically.

**Steps for the owner.** Run these from the development checkout. Real values are entered only
at the local prompt and in the browser, never in chat.

```powershell
python -m experiments.spotify_personal --set-client-id <your Client ID>
```
```powershell
python -m experiments.spotify_personal --live
```

Checklist. Record only pass or fail for each step:

1. `login` opens Spotify's consent page in the browser and returns "Signed in".
2. `devices`, then `now`: an active device is listed, and the current playback is shown or
   "nothing playing".
3. `find <song>`, then `add <n>`, then answer `yes`. The answer is "Accepted", which is not
   proof of placement. Each add is chosen and confirmed by the owner.
4. `check`: read-only. It reports evidence and sends nothing.
5. Quit and start again: the sign-in persists, and a refresh works.
6. `unlink` reports the token as deleted.
7. Remove the app's access at spotify.com/account/apps.

Do not force a network failure during a real add.

What may be shared: sanitized pass or fail per step only. Never share listening history, artwork,
account identifiers, tokens, logs or personal screenshots.

Even a fully successful private test does not authorize any connection to Twitch, chat, a stream
or commercial use, and it does not license music for broadcast.

## 7. Tests

Environment: Windows 11, Python 3.12 (the project's `.venv`), PySide6 offscreen.

```powershell
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -q -p no:cacheprovider
```

* **Result: 888 passed in 86 s**, with no skips. That is 857 before the UI work plus 31 new UI
  tests. The Stage 3 total includes 35 tests in `tests/test_stage3_findings.py` and 31 in
  `tests/test_stage3_ui.py`.
* Stage 2 reported 822; the existing tests count from there.
* Five Stage 2 tests were updated deliberately to the new behaviour:
  * retry needs quarantine;
  * another owner's claim waits for its lease;
  * a matching song becomes evidence, then is retired;
  * a frozen build refuses a multi-provider store;
  * `ui.py` builds `ProviderSession.apple(`.
* No Apple Music test was changed.
* No test uses the network, the installed app, the real profile or real credentials.
* GitHub CI was not run for this push. Do not read it as passed.

## 8. Packaging isolation and performance

**Packaging smoke.** I ran
`python tools/build_candidate.py <scratch>/out --version 0.8.0rc0 --work <scratch>/work` and it
succeeded. The output was then deleted, and nothing was published.
* PyInstaller's module list (`PYZ-00.toc`) holds only the real `spindle` modules.
* It has no `spindle.providers.fake`, no `tools.*` (preview, simulation, panel or evidence), no
  `experiments.*` and no test fixtures.
* The packaging guards were not changed. The preview needed no new module under `spindle/`, so
  `build_candidate.py` is untouched.

**Performance.** A synthetic engine run, measured on this PC:

| Measure | Stage 3 | Stage 2 |
| --- | --- | --- |
| 300 requests end to end (chat, then delivery) | 0.74 s | 0.95 s |
| Chat request, median / p95 | 0.73 ms / 0.93 ms | 0.74 ms median |
| Delivery step, median / p95 | 1.70 ms / 2.04 ms | 1.84 ms median |
| Admission check with 2,000 held requests, median / p95 | 0.26 ms / 0.42 ms | — |
| Idle worker for 5 s with nothing to do | 4 loop passes, 0 provider calls | — |
| Quarantined request, worker thread for 5 s | 0 automatic queue reads | — |
| Preview window, idle CPU (offscreen, 15 s) | 0.10% of one core when connected; 0.21% during the 1 s rate-limit countdown | — |

The first Stage 3 measurement was slower: a 5.75 ms chat median, because the admission checks
loaded every live row. The checks now count in SQL, and the playback watcher checks its timer
before it reads the store. There is no idle polling: the worker sleeps until woken or until a
retry or watch time is due.

## 9. Known limitations

* An append-only provider cannot attribute a played song to a specific request (finding E).
  Spindle reports matching evidence and retires it conservatively.
* Apple Music has no readable queue. Its checks rely on the native verification path, as in 0.7.0.
* The cooldown is global across providers. A viewer cannot bypass it by asking the streamer to
  switch.
* The retained safety ceiling (`max_queue × 3`) can refuse requests while many held requests wait.
  The reply says so.
* Spotify-specific artwork and brand treatment is unknown. The preview uses invented, locally
  drawn covers and makes no claim about compliant Spotify presentation.
* The private Spotify check has not been run (section 6).

## 10. Authorization boundary

The following needs written clarification or authorization, plus the owner's approval, before
any work starts:
* any real Spotify connection to Twitch, chat commands or channel points;
* OBS, streaming, overlays, recording, audio capture or synchronized visuals;
* commercial use;
* a public Spotify support claim.

Developer credentials and a successful private test do not establish that authorization. Spindle
contains no hidden production toggle, proxy, scraping, private endpoint or unofficial protocol.

## 11. Proposed Stage 4

**If written authorization is granted:** integrate the harness's transport behind the existing
provider contract as an opt-in provider. That covers:
* real OAuth sign-in in a separate credential store;
* device selection;
* quota-aware pacing, with live tests against the five-user development mode;
* artwork treatment checked against Spotify's design guidelines.

**If it is not granted:** keep improving the generic and Apple paths:
* bring the recovery controls to Mini and Micro;
* add a history filter for owner actions versus observed and expired requests;
* add Apple Music diagnostics in Settings;
* write a short user guide to the recovery states;
* keep the preview as the design and test bench.

## 12. Design choices made without explicit direction

* **Limits model.** Duplicate, queue-full and per-viewer limits are per active provider. The
  cooldown is global. The safety ceiling is `max_queue × 3` across all live requests.
* **Retiring evidence.** An observed request is retired when playback moves on. An accepted
  request never seen playing is retired after 6 hours as `expired_unobserved`, which goes to
  history and does not count as played.
* **Automatic check bound.** Three automatic checks, at least 5 s apart. Owner checks never count
  toward it.
* **Claim lease.** 120 s before another worker's claim is treated as abandoned. This worker's own
  leftover claims are released at once.
* **Apple adapter.** The adapter exposes `deliver`, `deliver_gated` and `verify`. Apple Music's
  gated, asynchronous delivery is not forced into the synchronous `submit`.
* **Switching.** The switch is refused outright while anything is in flight or uncertain. It does
  not wait.
* **Preview badge.** The badge is a still pill with a hollow diamond in the "wait" tone, tinted by
  the album colours. Compact windows say "Preview", with the full sentence as tooltip and
  accessible name.
* **Retry dialog.** The filled (primary) button of the retry dialog is **Cancel**.
* **Onboarding.** Onboarding has two steps (choose, then what changes). Spotify appears only as a
  disabled design reference.
* **Covers.** The cover key is kept separate from `artwork_id`, so existing data stays unchanged.
* **Preview clock.** The preview clock never repeats a value. Windows' clock ticks in about 16 ms
  steps, and two reads with the same time would be read as no change.
* **Evidence format.** Screenshots of whole windows are saved as JPEG to keep the evidence light
  (1.5 MB in all).

**Usable today:**
* Apple Music, through this branch's source launch and through a build from it. It works as in
  0.7.0, with the new recovery controls.
* The synthetic preview, for developers only.
* The private Spotify harness, run locally by the owner (section 6).

**Not usable:**
* any Spotify provider in Spindle;
* any Spotify connection to Twitch or chat;
* any public or packaged alternate provider.

**Known gaps:**
* The preview's simulated Apple Music does not reproduce the background-delivery gate, and its
  Apple path uses real time rather than the preview clock.
* Songs advance in real time. The clock buttons affect only waits and retries.
* A scenario reset clears the preview database in place.
* The Studio's "Inspect Apple Music" diagnostics button is still shown while another provider is
  active.
* Idle CPU was measured offscreen, not on a real display.

## 13. Changed files

| File | Change |
| --- | --- |
| `spindle/queue_store.py` | Locked migration with a backup through a separate read connection. `checks` and `claim_owner` columns, owner actions with compare-and-set, `retire_observed`, per-provider admission counted in SQL, and the Apple-only provider guard |
| `spindle/auto_queue.py` | Preflight before the write intent, uncertain-by-default sends, claim owner and lease, bounded checks and owner checks, pause everywhere, playback evidence and retirement, and provider install and generation |
| `spindle/commands.py` | Session-aware intake under `intake_lock`, per-provider `!queue` and `!remove`, and Apple-only `set_current` marking |
| `spindle/models.py` | `checks`, `updated_at` and `attempts` on `Request` |
| `spindle/providers/contracts.py` | `NotSubmitted`, `VERIFY_PLACEMENT`, `GATED_SUBMIT`, `preflight()`, and name-only playback snapshots |
| `spindle/providers/apple.py` | The real `AppleMusicProvider` adapter |
| `spindle/providers/session.py` | `ProviderSession.apple(...)` builds and shares the adapter |
| `spindle/providers/runtime.py` | New. `ProviderRuntime` and `SwitchSummary` |
| `spindle/ui.py` | Shared Apple adapter, recovery handlers, the `services=` injection hook (tests and preview), switch listener and preview badge |
| `spindle/gui/data.py` | Row actions per state, provider wording, history labels, art keys and `expect` |
| `spindle/gui/thread.py` | Shared request menu |
| `spindle/gui/studio.py` | Recovery buttons, per-state notes, journey steps and the Held tab |
| `spindle/gui/now.py` | Provider-aware attribution, held summary, and long-title and minimum-size fixes |
| `spindle/gui/modes.py` | Badge and provider wording in Listen, Mini and Micro |
| `spindle/gui/covers.py` | Provider-scoped cover keys and local covers |
| `spindle/gui/dialogs.py` | `ConfirmDialog` (Cancel by default) |
| `spindle/gui/widgets.py` | Still `Badge` widget |
| `spindle/gui/icons.py` | "Resolve" icon |
| `tools/provider_preview.py` | New. Preview launcher (developer only) |
| `tools/preview_sim.py` | New. Simulated players, scenarios and covers |
| `tools/preview_panel.py` | New. Developer panel, onboarding, consent and switch dialogs |
| `tools/stage3_evidence.py` | New. Renders the screenshots |
| `tools/synthetic_provider_demo.py` | Owner "Mark played", and the evidence wording |
| `tests/test_stage3_findings.py` | New. 35 tests for A–F and switching |
| `tests/test_stage3_ui.py` | New. 31 tests for the UI, preview isolation and packaging guards |
| `tests/test_store_migration.py`, `tests/test_synthetic_engine.py` | Updated to the Stage 3 rules (listed in section 7) |
| `docs/spotify-stage3/` | This document and the screenshots |

No new dependencies. No Songify code or assets were used.
