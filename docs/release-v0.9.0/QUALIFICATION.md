# Spindle v0.9.0 release qualification

15 December 2026. Branch `feature/v0.9.0-spotify`, from `main` at `d6eb3dd` (Spindle 0.8.0, tag
`v0.8.0`). Scope: **Spotify through the streamer's own Spotify developer app**, alongside Apple
Music, which stays the default and works as in 0.8.0.

**Verdict: not yet approved. Waiting for the owner's live checks and approval.** Nothing has been
merged, tagged or published.

- **Candidate code:** `255610c` (the last commit that changes the app; later commits change
  documents and one test helper only). The candidate package is built from it (see [Candidate package](#candidate-package)).
- **Passed:** the automated tests (1100), GitHub Actions on the pushed branch, and a 150-minute
  simulated soak of the real window, worker and playback monitor against a simulated Spotify (see
  [Soak](#soak)).
- **Not done, needs the owner:** every check against real Spotify. Nothing in this pass ran against
  Spotify's servers, a Spotify account or a Spotify device (see [Real versus synthetic](#real-versus-synthetic)).
  The steps are in [OWNER_CHECKLIST.md](OWNER_CHECKLIST.md).
- **Owner decision on record:** Option B of [PLAN.md section 0](../v0.9.0/PLAN.md#0-the-owners-decision-before-building),
  build and release as opt-in with plain disclosure, chosen on 15 December 2026 with the unresolved
  Spotify policy and distribution risks accepted.

## What was built

Each item the owner asked for, and where it lives:

| Asked for | What 0.9.0 does | Code |
| :-- | :-- | :-- |
| Spotify authentication | Authorization code with PKCE against the streamer's own app. Spindle takes only a Client ID, never a secret. A one-shot listener on `127.0.0.1:43827` receives the browser's answer and checks `state` | `providers/spotify/auth.py`, `callback.py`, `pkce.py` |
| Song search | Search by words, or by a Spotify track link (`open.spotify.com/track/…`, `spotify:track:…`). Other links are refused with a reason. `(clean)` avoids versions marked explicit | `catalog.py`, `links.py`, `parse.py` |
| Automatic Twitch requests | The same engine, rules and replies as Apple Music. The provider decides only how a song is found and sent | `engine.py` (unchanged rules), `providers/session.py` |
| Queue delivery | One request at a time to Add Item to Playback Queue. An add is never retried blind: if the answer is lost, Spindle reads the queue, and if it still can't tell, holds the request for the streamer | `auto_queue.py` (append path), `provider.py` |
| Playback detection | Reads the current playback every few seconds while Spotify is the service in use, marks a request played when it is seen playing, and shows Spotify's cover | `media_monitor.py` |
| Provider switching | One switch moves intake, delivery and the window together. It waits while anything is being sent and refuses while a request of the current service is unresolved | `ui.py` (`switch_provider`), `providers/session.py` |
| Secure credential storage | The refresh token is kept in Windows Credential Manager under "Spindle Spotify", separate from "Spindle Twitch". The access token stays in memory | `tokens.py`, `account.py` |
| Account management | Settings > Music service: set the Client ID, sign in, sign out, **Disconnect and delete**. Settings > Twitch gains **Disconnect Twitch** | `music_service.py`, `gui/music_settings.py`, `twitch.py` |
| Interface | Status panel in Studio, Activity and Settings; counts say "added to Spotify" rather than "confirmed"; Delivery settings name the service in use and hide Apple Music's own options while Spotify is in use; neutral colours for Spotify covers | `gui/*`, `ui.py` |
| Rate limits | A 429 pauses every Spotify call, from every thread, until `Retry-After` has passed. Reads retry briefly within a short wait; the add never retries on its own | `api.py`, `limits.py` |
| Privacy | Finished Spotify requests are deleted after 5 days. Disconnect and delete removes every Spotify row, including from backup copies, then compacts the database. Spotify's own error text is never stored or shown | `queue_store.py`, `api.py` |

The Web API calls used: Search, Get Track, Get Playback State, Get Available Devices, Get the
User's Queue and Add Item to Playback Queue, plus the accounts service for sign-in and refresh.
Scopes: `user-read-playback-state`, `user-read-currently-playing`, `user-modify-playback-state`.
Spindle never starts playback, changes devices or reads profile, library or history data.

## How this pass was built, and the AI-tool gate

[PLAN.md section 0](../v0.9.0/PLAN.md#0-the-owners-decision-before-building) set a second gate: Spotify's Developer Terms
§IV.4 allow Spotify documentation and API material in an AI coding tool only under conditions the
owner has to confirm. **The owner has not confirmed them.** So in this pass:

- No Spotify documentation, terms page, API response, account data, token or identifier was fetched
  or put into the tool. The Spotify-specific code was written from general knowledge of the public
  Web API, and the endpoints, status codes and fields it relies on have **not** been checked against
  Spotify's current documentation.
- Every test and the soak use invented data from `tools/spotify_sim.py` (the band Hollow Orchard,
  the song "Paper Comets", made-up IDs and Client IDs).
- **Owner action:** review `spindle/providers/spotify/` against Spotify's current Web API reference,
  outside the tool, or confirm the §IV.4 conditions so it can be reviewed here. The live checks in
  OWNER_CHECKLIST.md are the other half of that verification.

Songify was used as an architectural reference only ([SONGIFY_REVIEW.md](../v0.9.0/SONGIFY_REVIEW.md)).
No Songify code was copied or translated.

## Blockers from the plan review

[PLAN.md section 5.3](../v0.9.0/PLAN.md#53-before-any-spotify-code-blockers-for-the-implementation-pass) listed eight items to settle before Spotify could ship.

| # | Item | Status |
| :-- | :-- | :-- |
| 1 | Retention and deletion | **Done.** 5-day retention for finished Spotify rows, pruned at start and while running. Disconnect and delete removes them from the database, `requests.db.pre-v*.bak` and `requests.db.before-restore-*.bak`, then runs `VACUUM`. Restoring a backup cannot bring them back, because the backups are rewritten too |
| 2 | Provider credentials | **Done**, with one gap. Separate Credential Manager entries, Disconnect that deletes and verifies, and a new Disconnect Twitch. **Gap:** changing the Twitch Client ID still leaves the old Twitch token until Disconnect Twitch is used |
| 3 | Provider error text | **Done.** Spotify's message text is dropped; Spindle keeps "Spotify refused the request (error N)" and its own descriptions |
| 4 | Attempt lock on the Apple Music path | **Done.** The Apple Music worker holds the attempt lock from choosing a request to sending it, and re-checks the active service under the lock. Both new tests fail on the old code |
| 5 | Store gate and schema | **Not done, by decision.** See [Database and downgrade](#database-and-downgrade) |
| 6 | Stats and chat commands | **Done.** Counts are labelled per service ("added to Spotify"); chat replies use title and artist only, as for Apple Music |
| 7 | `!unrequest` | **Done.** Filters by the service in use |
| 8 | Diagnostics | **Partly.** Spotify writes no diagnostic files. The cap on Apple Music's Inspect files was not added |

## Database and downgrade

0.9.0 keeps the 0.8.0 database layout (schema version 2). There is no database update and no new
backup on first start.

- **0.8.0** reads the database normally. It filters requests by service, so it keeps Spotify
  requests and never sends them.
- **0.7.0** knows no services. It would treat a waiting Spotify request as an Apple Music request
  and try to find it in Apple Music.

The plan (item 5) asked for a schema step that 0.7.0 and 0.8.0 refuse cleanly. That was **not built**:
a schema step would also lock out 0.8.0, the version users should go back to, and adds a migration
and restore path for one case. Instead the release notes and README say to go back to 0.8.0, not
0.7.0, and to use Disconnect and delete first if Spotify requests should not be kept. **This
departs from the plan and is the owner's to accept or reverse.**

## Tests

Run on Windows 11, Python 3.12, `QT_QPA_PLATFORM=offscreen`:

```
python -m pytest -q -p no:cacheprovider
1100 passed in 127.29s
```

GitHub Actions ("Tests and Windows preview") ran on the pushed branch: **passed** on `255610c` (unit tests and module compile; development branches are not packaged by CI). The next run, on the documents-only commit `a8f8b2e`, **failed one test**; see below. It passed again after the fix to the test helper.

`tests/test_v090_spotify.py` adds 35 tests: sign-in pieces and hosts, each add outcome and whether
anything can have landed, links, explicit filtering, chat-to-queue end to end, an answer lost after
the add (held, never re-sent), no active device, rate limits, `!unrequest` by service, playback
reads and pauses, retention and purge (including backup copies), in-memory covers, the Settings
flow from Client ID to Disconnect and delete, switching refused while a request is unresolved,
restart keeping Spotify, the two Apple Music attempt-lock races, Spotify error text never kept,
Disconnect Twitch, Delivery settings per service, and a playback read still out when the window
closes.

Intentional changes to existing tests:

- `test_stage3_ui.py`: the window knows two services (`apple_music`, `spotify`), and has no music
  session until Spotify is set up.
- `test_stage4_ui.py`: Spotify wording is allowed on the Settings page only; it checks for "music
  service" and "Not set up".
- `test_spotify_harness.py`: the check that the word "spotify" never appears in the released app is
  gone (it now does); the check that the released app never imports the private harness stays.
- `test_brand_leadin.py`: version 0.9.0.

### A fix found by the full run

The first full run passed but printed errors from the Spotify playback thread: a read still out when
a test window went away reported into a deleted window. The real window stops the monitor on close,
but a read already in flight could still report. The monitor now says nothing once stopped
(`255610c`). A test reproduces it and fails without the fix. The test fixtures now stop the monitor
as the real window does, and the full run is clean.

### A test that failed once on CI

On `a8f8b2e` (documents only, same code), CI failed one existing diagnostics test,
`test_a_pause_raised_from_a_read_reaches_the_panel_without_a_status_line_or_navigation`. It passes
locally. The cause is in the test helper, not the app. A pause reaches the panel in two passes of
the event loop: the worker's signal arrives, then a zero-delay timer redraws. The helper `pump`
stopped after 50 ms, so if one pass took longer than that on a slow runner, the second never ran.
Forcing `pump` to one pass reproduces the CI failure exactly. `pump` now runs at least five passes
as well as 50 ms. With every pass slowed to 60 ms, the old helper fails and the new one passes. The
app's code is unchanged: in the real window the panel simply updates one pass later.

## Soak

150 minutes, offscreen, with `tools/spotify_soak.py --minutes 150`. It used the real window,
request worker and playback monitor, with Spotify, Apple Music and Twitch chat simulated on this PC.
Nothing reached the network.

- A chat line every 25 to 70 seconds: 104 `!sr`, 23 `!sr` links, 30 `!queue`, 24 `!unrequest` and
  14 `!song`.
- A fault about every two minutes: 29 rate limits, 12 expired sign-ins, 8 server errors, 8 with no
  active device, 6 failed reads, 5 quota errors, and 5 adds whose answer was lost after the add.
- Every 30 minutes, 5 minutes on Apple Music and back. That made 8 switches, none refused.
- Every 60 minutes, Disconnect and delete, then setup again. That ran twice and removed 36 and 37
  Spotify requests. The next chat request was accepted 73 and 14 seconds later, depending on when
  the next one arrived.
- Adds that Spotify didn't clearly answer were held for the streamer. The simulated streamer
  resolved each one after three minutes: 12 over the run, with 1 still held at the end. The status
  line said Spindle would not send it again 25 times.

| Check | Result |
| :-- | :-- |
| Added twice (303 checks) | **0** |
| Calls while Spotify had asked Spindle to wait | **0** |
| Network outside the simulator | **0** |
| Exceptions | **0** |
| Adds that landed in Spotify / on Apple Music | 80 / 10 |
| Threads, first to last quarter (median) | 17 to 17 |
| Handles, first to last quarter (median) | 394 to 397 |
| Interface tick p50 / p99 / max | 9 / 25 / 150 ms in every hour |

**Memory.** Private memory rose from about 87 MB to 100 MB (median per 15 minutes), with a peak of
106 MB. The rise slowed, from about 2 MB per 15 minutes in the first hour to about 0.5 MB at the
end, but it had not stopped. This run doesn't show whether it levels off. A longer run would.

The run started before `255610c` and used `21ce3c3`. The two changes since (Delivery settings
wording, and the playback monitor staying quiet once stopped) are covered by tests. Earlier short
runs with intervals divided down (5, 9 and 10 minutes) also passed.

## Apple Music regression

0.9.0 changes the Apple Music path in one place: the attempt lock (blocker 4). Apple Music's search,
delivery and confirmation code is otherwise unchanged from 0.8.0.

- All Apple Music tests pass, including the 0.8.0 qualification tests.
- The soak spends 5 minutes in every 30 on Apple Music, through the real worker and the lock, with
  Apple Music simulated.
- **0.7.0's media soak was not repeated.** It needs real cover videos fetched from Apple's artwork
  service, and this pass sends no load to Apple. It measures cover video memory, which 0.9.0 does
  not change.
- Apple Music was not driven live in this pass. OWNER_CHECKLIST.md part A covers it.

## Real versus synthetic

| Evidence | Kind |
| :-- | :-- |
| 1100 automated tests | Synthetic. Simulated Spotify, Apple Music and Twitch |
| Soak | Synthetic. Real window and worker, simulated services, offscreen |
| Screenshots of Settings, Studio and the Spotify panel | Offscreen renders, not a physical monitor. Not published |
| Real Spotify sign-in, search, add, playback, rate limit, revoke | **Not done.** Needs the owner |
| Real Twitch chat | **Not done in this pass.** OWNER_CHECKLIST.md uses the request box instead |
| Physical display, scaling, other PCs | **Not done** |

## Candidate package

`Spindle-v0.9.0-rc1-Windows-x64.zip`, built with `tools/build_candidate.py --version 0.9.0rc1` from
`f3776c1`. That commit has the same code as `255610c`; only documents differ, including the
`NOTICE.md` the build copies. The later test-helper fix changes `tests/` only, which is not packaged. It is kept outside the repository with the other release builds.

```
949db24fbcca9049b8cc93acdc7aab512fb622629ad50eb5c1df155d7c089a56  Spindle-v0.9.0-rc1-Windows-x64.zip
```

- 79.3 MB zipped, 294 files. Windows reports file version `0.9.0rc1` ("release candidate, not
  published").
- It contains no test-only code: no simulated provider, Spotify simulator, soak tool, tests,
  database or settings file.
- **Start check:** started for 25 seconds with its profile redirected to a new empty folder, then
  closed from its window. It stayed up and exited with code 0. It created a fresh database
  (schema 2, integrity check ok) in that folder only. It connected nothing: the empty profile has no
  Twitch app and no Spotify app. This is the only time the package ran; it was not used for requests.

If anything under `spindle/`, `app.py`, `tools/build_candidate.py`, `tools/spindle.manifest.xml` or
`NOTICE.md` changes after `f3776c1`, this package is stale and must be rebuilt.

## Known limitations and open items

- **Spotify's terms.** Spotify has not approved Spindle. Policy §III.5 and §III.10 may forbid the
  Twitch use whoever owns the app. The owner chose to ship as opt-in with disclosure.
- **Unverified API details.** See [the AI-tool gate](#how-this-pass-was-built-and-the-ai-tool-gate).
- **Development-mode apps** work only for the accounts the streamer adds to them.
- **Append only.** Requests play after anything already in the Spotify queue.
- **Held adds block switching.** A request Spotify didn't answer stays held until the streamer marks
  it, and switching waits for that. This is deliberate: Spindle never sends an add twice.
- **Twitch Client ID change** leaves the old Twitch token in Credential Manager (use Disconnect
  Twitch).
- **Apple Music Inspect files** have no size cap.
- **Memory in the soak** was still rising slowly after 150 minutes (see [Soak](#soak)).
- **Going back to 0.7.0** with Spotify requests waiting would misread them.

## Decisions made without the owner

- No schema step (above).
- Finished Spotify requests are kept 5 days, then deleted.
- An unanswered Spotify add is held for the streamer rather than retried.
- Apple Music's delivery options are hidden, not disabled, while Spotify is in use.
- Spotify covers get neutral window colours, so no colours are derived from Spotify artwork.
- Disconnect Twitch was added alongside Disconnect and delete.
- The privacy notice and terms ([SPOTIFY_PRIVACY_AND_TERMS.md](../SPOTIFY_PRIVACY_AND_TERMS.md)) are
  a draft for the owner. They have not been checked against Spotify's terms and are not legal advice.

## Go/no-go

- **Go** from the engineering side: tests, CI and the soak pass on synthetic services.
- **Pending, needs the owner:**
  1. The live checks in OWNER_CHECKLIST.md, Apple Music and Spotify, in a throwaway profile.
  2. A review of the Spotify code against Spotify's current documentation (the AI-tool gate).
  3. The schema decision, the 5-day retention, and the privacy and terms draft.
  4. Approval to publish. Until then nothing is merged, tagged or released.
