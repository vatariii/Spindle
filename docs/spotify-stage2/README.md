# Stage 2: unified provider engine

Development branch only (`feature/spotify-foundation`). None of this is released, and the app does
not support Spotify. Apple Music is still the only provider the app uses. Nothing in the packaged app
can reach a synthetic provider or the experimental harness. Real Spotify transport stays in
`experiments/spotify_personal/`, outside the app, and is unconnected to Twitch, OBS, chat bots,
overlays or audio capture.

Stage 2 has three parts:

* It closes the Stage 1 review findings (A to E).
* It makes request storage provider-aware, with a versioned migration and a backup.
* It routes the real request engine and delivery worker through a provider seam. The demo and
  tests drive that seam end to end with a synthetic, append-only provider.

## 1. Stage 1 review findings

| | Finding | What changed | Tests |
| --- | --- | --- | --- |
| A | A queue observation was treated as confirmation | `reconcile.observe()` now returns evidence only: MATCHING_CHANGE, ALREADY_PRESENT, ABSENT, NO_VISIBLE_CHANGE or UNKNOWN. `settle()` never changes the outcome. ACCEPTED stays ACCEPTED, and UNCERTAIN stays UNCERTAIN. CONFIRMED is reserved for a provider that attributes the entry itself (Apple Music's Play Next verification). The harness's `check` only reads; `forget` (or `resolve`) stops tracking, and says it neither cancels nor confirms the add. | `test_providers.py`, `test_spotify_harness.py`, `test_synthetic_engine.py` |
| B | A pending uncertain add was lost on restart | The harness keeps a minimal note: track ID, outcome, time. It holds no titles or account data, lives in its own experimental folder, and expires after 24 h. The next run starts blocked until `check` and `forget`. Quitting with an unresolved add prints a warning. Mock mode keeps the note in memory only. In the app path, the durable `add_in_flight` row already survives restarts and is only ever observed. | `test_spotify_stage2_findings.py` (B), restart tests in `test_synthetic_engine.py` |
| C | Credential handling and unlink | Unlink bumps a generation, so a sign-in that finishes later is dropped. It never refreshes from a token it could not delete. It reports DELETED, ABSENT or FAILED separately and points to Credential Manager when needed. If the store fails while saving a rotated token, the harness switches to memory for the run, removes the stale entry and says so. Only `invalid_grant` on refresh deletes the token; `invalid_client` and `unauthorized_client` keep it and explain what to check. Errors are raised `from None`, so URLs and tokens never reach a traceback chain. | (C) tests |
| D | Rate limits and quota | Retry-After is accepted as seconds or an HTTP date and is never shortened (minimum 1 s). A missing, malformed, negative or non-finite value falls back to 30 s, or 1 h for QUOTA_EXCEEDED. One thread-safe pause covers every call from every thread. It only ever lengthens, keeps the quota kind, and adds bounded positive jitter. A throttled token endpoint pauses sign-in too. A call refused during a pause is NOT_SENT; a 429 from Spotify on the write is REJECTED. | (D) tests |
| E | Robustness | Any write answer that is neither 2xx nor 4xx (3xx, 5xx, no answer) is UNCERTAIN and never resent. Every 2xx counts as accepted. The queue, device and search answers are shape-checked (wrong types give Malformed). A restricted device is named in the error. | (E) tests |

## 2. Provider-aware storage (schema version 1)

`spindle/queue_store.py` is extended in place. It was not replaced.

* **Version.** `PRAGMA user_version` is set to 1. Every earlier database reads as 0.
  * A higher version fails closed: "made by a newer Spindle", and nothing is changed.
* **New columns.** All are additive with defaults:
  * `provider`: `apple_music` is written into every legacy row explicitly.
  * `delivery_outcome`: what the provider answered (confirmed, accepted, uncertain, not_sent,
    rejected or unavailable).
  * `observation`: the last read-only evidence, as JSON capped at 2,000 characters.
  * `attempts`: the number of writes actually sent.
  * `attempt_started_at`.
* **Identity.** `provider` plus `track_id` is the identity. The duplicate check compares IDs only
  within one provider. Spindle never infers a provider from an ID's format, never moves rows
  between providers, and never deduplicates across providers.
* **Indexes.** Two are added: `(viewer_id, id)` and `(status, id)`. The measurements are in section 6.
* **One transaction.** The migration runs in a single `BEGIN IMMEDIATE` transaction:
  * the missing legacy columns, the version 1 columns, the provider backfill, the indexes, and
    `user_version`;
  * on any error, everything rolls back and `StoreMigrationError` says so.
  * The app never resets the database or falls back to an empty one.
  * A locked database gives "another program is using it", and nothing is changed.
* **Backup.** It is taken before any schema change, only when the table already holds requests:
  * It uses SQLite's backup API on the live connection, so committed WAL content is included.
    The file is never copied directly.
  * The copy is switched to `journal_mode=DELETE`, so it is one self-contained file.
  * It is verified (`integrity_check` and the row count) before the upgrade continues. A copy that
    fails verification is deleted, and the upgrade does not start.
  * A free-space check comes first: at least twice the database size plus 10 MB.
  * Name: `requests.db.pre-v0-<UTC stamp>.bak`, in the same per-user `%LOCALAPPDATA%\Spindle`
    folder as the database.
  * `.gitignore` excludes `*.bak` and `*.db.pre-v*`. No evidence bundle includes it.
* **Pruning.** Finished requests lose their delivery evidence (queue snapshot, observation, token)
  30 days after they finish. The request itself is kept.
* **Downgrade.** Spindle 0.7.0 opens an upgraded database unchanged (tested against the real 0.7.0
  code in `tests/legacy_v070/`). It ignores the new columns, and its inserts get
  `provider='apple_music'` from the column default. Only synthetic rows would be misread by 0.7.0,
  and those exist only in throwaway development profiles.

### Restoring the backup

1. Quit Spindle completely, including the tray icon.
2. In `%LOCALAPPDATA%\Spindle`, move `requests.db`, `requests.db-wal` and `requests.db-shm` to a safe
   place. Do not delete them until you are satisfied.
3. Rename `requests.db.pre-v0-<stamp>.bak` to `requests.db`.
4. Start Spindle 0.7.0, or this build, which will upgrade it again and make a new backup.

`test_restoring_the_backup_brings_back_the_070_database` follows these steps.

No real profile was touched. Every migration test uses disposable databases created by the vendored
0.7.0 store.

## 3. Engine and delivery through the provider seam

* **`spindle/providers/session.py`.** Defines `ProviderProfile` (identity, wording, capabilities,
  placement) and `ProviderSession` (profile, catalog and, for append-only providers, the
  `MusicProvider`).
  * `ProviderSession.apple(catalog)` is the default everywhere.
  * `ProviderSession.synthetic(..., allow_synthetic=True)` is the only way to make another
    session. It is refused in a packaged build (`sys.frozen`), without the explicit flag, for any
    provider other than `synthetic`, and for a session built by hand.
  * There is no setting, flag or environment variable that selects a provider, and users are never
    asked to choose one.
* **`CommandEngine`.** It takes an optional `provider_session`.
  * Apple Music replies are byte-identical, and every existing command test passes unchanged.
  * Wording comes from the profile ("verified in Apple Music" against "sent to <provider>").
  * The background-alpha query limit and the direct native path apply to Apple Music only.
  * `set_current` only matches requests of the provider that is playing.
  * **Compatibility change:** a link from another service is now refused with "That link is not
    from Apple Music. Paste an Apple Music song link, or type the title and artist." Previously it
    was sent to Apple's search as text. It is never converted.
* **`AutoQueueService`.** Its Apple Music path is unchanged, except that it now reads only
  `apple_music` rows, so a row from another provider can never be sent through the Apple bridge.
  Append-only providers go through `_append_*`:
  1. Check the provider's pause (from Retry-After).
  2. Claim the request with a token.
  3. Take an optional read-only queue snapshot, stored as counts only.
  4. Commit `add_in_flight` (and increment `attempts`) before the write.
  5. Submit once.
  6. Map the result:
     * **ACCEPTED** is recorded as accepted, with the observation attached. It is never confirmed.
     * **UNCERTAIN** (a lost answer, a 5xx, an exception after sending) stays in `add_in_flight`.
       It is checked read-only, with backoff, and quarantined after 3 checks with the evidence.
       The line waits for a person, as Apple Music's does. Nothing is ever resent.
     * **NOT_SENT** and **REJECTED** go back to their place in line. Retry-After pauses all writes.
       With no active device, Spindle waits at least 60 s.
     * **UNAVAILABLE** is set aside, and the next request goes ahead.
* **Playback.** Played songs are noticed by a playback watch that runs only while accepted requests
  wait, at most every 15 s, and only on a song change seen in this run.
* **Switching providers.** `switch_provider()` (developer tools only) is refused while a write is
  in flight or a request of the current provider is unresolved. In-memory state is tied to a
  generation, so a late result cannot touch the new provider's tables.
* **Resolving uncertain requests.** In the store:
  * `retry_uncertain()` raises unless `acknowledge_duplicate_risk=True`.
  * "Mark played" or "remove" (`change`) sends nothing.
  * `release_refused()` accepts only provider-proven NOT_SENT, REJECTED or UNAVAILABLE results, and
    never an uncertain row.
* **Presenter (`gui/data.py`).** Apple Music labels are unchanged. Other providers' rows read:
  * "Accepted by X. That is not proof it is in the queue or will play next".
  * "Sent to X. Checking without sending it again".
  * "Needs a look: check X's queue…".
  * Rows of a provider that is not active are shown as **held**.
  * Cover art is looked up only for Apple Music IDs (`RequestView.artwork_id`), at all six call
    sites, because a synthetic numeric ID must never fetch Apple artwork.

## 4. Synthetic end-to-end demonstration (developer only)

```powershell
python tools/synthetic_provider_demo.py
```

* It points `LOCALAPPDATA` at a new temporary folder before importing Spindle, and deletes it
  afterwards.
* It makes no network calls and has no Twitch or OBS connection. The "chat" is typed by the script,
  and the songs and artists are invented.
* It refuses to run from a packaged build. `tools/` is not part of the app, and `build_candidate.py`
  excludes `spindle.providers.fake`.

It runs the real `QueueStore`, `CommandEngine.handle` and `AutoQueueService`, then shows the
presenter labels after each step:

1. Accepted adds, labelled as accepted and not confirmed.
2. A link from another service is refused, and an unplayable song is refused before saving.
3. Someone else queues the same song first, and the observation says it cannot be attributed.
4. With no active device, nothing is added, and the request waits and then goes in.
5. A lost answer after a write: checked read-only and quarantined. It was submitted once in total,
   and that held after a simulated restart too.
6. Retrying needs an explicit decision. Once the streamer resolves it, the line moves again.
7. Played songs leave the list.

`tests/test_synthetic_engine.py` uses the same environment and covers more:

* partial, stale and unreadable snapshots;
* a rate-limit pause;
* each uncertain kind (lost after write, lost before write, server error, an exception after the
  write);
* a restart at each write boundary: after the claim, after `add_in_flight`, and after acceptance;
* repeated wakes;
* two workers on one database;
* playback polling limits;
* provider switching, shutdown and the activation guards.

## 5. Private Spotify feasibility check: **not run**

The owner was not present for a permitted private listening session, so no live call was made, and
no live result is claimed. When you choose to run it, it must be private personal listening, with
every add started by you, and you need a Spotify Developer app you own in Development Mode, with
yourself under User Management:

```powershell
python -m experiments.spotify_personal --set-client-id <your Client ID>
```

```powershell
python -m experiments.spotify_personal --live
```

Then work through this checklist:

1. Run `login` and approve the three permissions.
2. Start playback in Spotify, then run `devices` and `now`.
3. Run `find <song>`, then `add 1`, and answer `yes`.
   * Expect "Accepted", plus what the queue showed. It must never say "Confirmed".
4. Run `check`, which only reads.
5. To exercise the unresolved path, disconnect the network just after an `add`, then `quit`.
   * Restart `--live`: it must start blocked.
   * Run `check`, then `forget`.
6. Run `unlink`, then remove the app at spotify.com/account/apps.

Never paste the Client ID, tokens or screenshots into a chat or commit them. The Client ID is kept in
`%LOCALAPPDATA%\Spindle\experiments\spotify_personal\`, outside the repository.

## 6. Validation and performance

**Tests.** The full suite passes: **822 passed** (741 before Stage 2, plus 81 new), with no network.
Every test runs with `LOCALAPPDATA` pointed at a temporary folder. New and changed test files:

* `test_store_migration.py`: 20 tests.
* `test_synthetic_engine.py`: 34 tests.
* `test_spotify_stage2_findings.py`: 23 tests.
* `test_providers.py`: 24 tests (5 rewritten for finding A, 3 added).
* `test_spotify_harness.py`: 82 tests (8 updated for the new semantics).

**Index timings.** Median of 200 runs, Python 3.12 and SQLite on this PC:

| Rows | Cooldown query for a first-time viewer | Active-requests query |
| --- | --- | --- |
| 2,000 | 0.21 ms → 0.07 ms | 0.42 ms → 0.16 ms |
| 20,000 | 1.35 ms → 0.06 ms | 2.66 ms → 0.16 ms |
| 100,000 | 14.4 ms → 0.06 ms | 17.9 ms → 0.15 ms |

**Engine throughput.** 300 synthetic requests through chat, store, worker and provider took
0.95 s. Chat handling had a median of 0.74 ms (p95 1.00 ms); one delivery step had a median of
1.84 ms (p95 2.19 ms). Each request was submitted exactly once.

**Migration time.** A 0.7.0 database with 5,000 requests upgrades in 26 ms, backup included. One
with 100,000 requests (7.6 MB) takes 367 ms. Reopening an upgraded database takes 8 to 36 ms.

**Build smoke.** `tools/build_candidate.py` was run into a scratch folder. The results are recorded
in the Stage 2 report, and the build is not kept.

## 7. Limitations

* **Order.** An append-only provider places songs after whatever is already queued, so order is
  approximate. Spindle never removes or reorders a song in the provider.
* **Played detection.** It matches by provider and track. If someone else queued the same song, the
  request is marked played when that copy starts. A song that is already playing when its own
  request starts is not detected, as with Apple Music today.
* **Quarantine.** A quarantined uncertain request stops further adds for that provider until a
  person resolves it. This deliberately matches Apple Music's behaviour.
* **No interface for synthetic mode.** The desktop app has no synthetic mode at all, by design. The
  provider seam is exercised by tests and the developer demo only.
* **Downgrade.** A database that contains synthetic rows is development-only. Spindle 0.7.0 would
  show those rows as Apple Music requests.

## 8. Recommendation for Stage 3

Do not start Spotify in the app until the written authorization question in
`docs/spotify-stage1/POLICY.md` has an answer that covers this use. Without that answer, the useful
Stage 3 work stays on Track A:

* a real `providers/apple.py` adapter that owns `Catalog` and `NativeQueueBridge` behind the
  `MusicProvider` contract (today the session only names them);
* a streamer-facing "check / mark resolved / retry with warning" control for uncertain requests;
* a design, but no implementation, for a provider choice that is off by default.

## 9. Changed files

**Production (`spindle/`)**

| File | Change |
| --- | --- |
| `models.py` | Adds `Track.provider` and `Request.provider`, `delivery_outcome` and `observation`. |
| `queue_store.py` | Schema version 1, migration, backup, pruning, provider filters, outcome methods. |
| `commands.py` | Provider session, provider wording, refusal of foreign links, provider-scoped `set_current`. |
| `auto_queue.py` | Apple Music path filtered to `apple_music`. Adds the append path, playback watch, `run_once`, `switch_provider`. |
| `gui/data.py` | Labels for other providers and held rows; `provider` and `artwork_id` on `RequestView`. |
| `ui.py`, `gui/modes.py`, `gui/studio.py`, `gui/thread.py` | Cover art looked up by `artwork_id`. |
| `providers/session.py` (new) | Profiles, sessions, activation guards, `ProviderCatalog`. |
| `providers/reconcile.py` | Evidence-only observations and `summarize()`. |
| `providers/contracts.py` | Outcome definitions. |
| `providers/fake.py` | Test controls only: more faults, two invented songs, outside adds, device switch. Excluded from builds. |

**Experimental harness (`experiments/spotify_personal/`)**

| File | Change |
| --- | --- |
| `limits.py` (new), `unresolved.py` (new) | Pause and Retry-After handling; the note kept for an unresolved add. |
| `auth.py`, `api.py`, `tokens.py`, `errors.py`, `transport.py`, `provider.py`, `session.py`, `__main__.py`, `mock.py` | Findings A to E. |

**Tools, tests and docs**

| File | Change |
| --- | --- |
| `tools/synthetic_provider_demo.py` (new) | The developer demo. |
| `tools/build_candidate.py` | Excludes `spindle.providers.fake`. |
| `.gitignore` | Ignores backups. |
| `tests/legacy_v070/` (new) | Spindle 0.7.0's store and models, copied unchanged from the `v0.7.0` tag (the project's own code). |
| Four new or rewritten test files | See section 6. |
| `docs/spotify-stage1/ARCHITECTURE.md`, `README.md` | Updated where finding A changed a claim. |

**Dependencies.** No new dependencies or third-party sources were added. Songify's code and assets
were not used, copied or translated, and no license file or licensing policy was added.
